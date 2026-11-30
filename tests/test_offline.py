"""Tests that need no network: auth, formatting, and the as-reported statement join.

    python -m unittest discover tests
"""
import asyncio
import os
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SEC_EDGAR_USER_AGENT", "test test@example.com")
import server  # noqa: E402
import tools  # noqa: E402


def call(app, path, headers=None):
    """Drive the ASGI app once and return the status code."""
    out = {}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]

    scope = {"type": "http", "method": "POST", "path": path, "raw_path": path.encode(), "query_string": b"",
             "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]}
    asyncio.run(app(scope, receive, send))
    return out.get("status")


class Inner:
    """Stands in for the MCP app: records the path it was given and answers 200."""

    def __init__(self):
        self.paths = []

    async def __call__(self, scope, receive, send):
        self.paths.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.inner = Inner()
        self.app = server.Auth(self.inner, "k" * 32, "s" * 30)

    def test_health_is_open(self):
        self.assertEqual(call(self.app, "/health"), 200)

    def test_mcp_needs_the_key(self):
        self.assertEqual(call(self.app, "/mcp"), 401)
        self.assertEqual(call(self.app, "/mcp", {"Authorization": "Bearer nope"}), 401)
        self.assertEqual(call(self.app, "/mcp", {"Authorization": "k" * 32}), 401)   # the scheme is required
        self.assertEqual(call(self.app, "/mcp", {"Authorization": "Bearer " + "k" * 32}), 200)

    def test_secret_path_is_rewritten_to_mcp(self):
        self.assertEqual(call(self.app, "/" + "s" * 30 + "/mcp"), 200)
        self.assertEqual(self.inner.paths[-1], "/mcp")
        self.assertEqual(call(self.app, "/" + "s" * 29 + "/mcp"), 404)

    def test_nothing_else_is_served(self):
        self.assertEqual(call(self.app, "/", {"Authorization": "Bearer " + "k" * 32}), 404)
        self.assertEqual(call(self.app, "/docs"), 404)

    def test_refuses_to_start_without_auth(self):
        old = {k: os.environ.pop(k, None) for k in ("MCP_API_KEY", "MCP_PATH_SECRET", "ALLOW_NO_AUTH")}
        try:
            with self.assertRaises(SystemExit):
                server.http_app()
            os.environ["MCP_PATH_SECRET"] = "has/a/slash/and/is/long/enough"
            with self.assertRaises(SystemExit):
                server.http_app()
        finally:
            os.environ.pop("MCP_PATH_SECRET", None)
            for k, v in old.items():
                if v is not None:
                    os.environ[k] = v


class Formatting(unittest.TestCase):
    def test_money_in_millions_with_negatives_in_brackets(self):
        self.assertEqual(tools.money(67_589_000_000), "67,589.0")
        self.assertEqual(tools.money(-2_000_000), "(2.0)")
        self.assertEqual(tools.money(18.9, per_share=True), "18.90")
        self.assertEqual(tools.money(float("nan")), "")

    def test_table_escapes_pipes(self):
        self.assertIn("a \\| b", tools.md_table(["x"], [["a | b"]]))

    def test_window_says_how_to_continue(self):
        part, note = tools.window("x" * 100, 0, 40)
        self.assertEqual(len(part), 40)
        self.assertIn("offset=40", note)
        self.assertIn("end of section", tools.window("x" * 100, 80, 40)[1])


class FakeStatement:
    def __init__(self, df):
        self.df = df

    def to_dataframe(self):
        return self.df


def stmt(cols, rows):
    recs = []
    for concept, label, vals in rows:
        r = {"concept": concept, "label": label, "abstract": vals is None, "dimension": False, "level": 1}
        for c, v in zip(cols, vals or [None] * len(cols)):
            r[c] = v
        recs.append(r)
    return FakeStatement(pd.DataFrame(recs))


class AsReported(unittest.TestCase):
    def test_older_years_fill_in_and_the_newest_figure_wins(self):
        new = stmt(["2025-12-31 (FY)", "2024-12-31 (FY)"], [
            ("h", "Revenue section", None),
            ("us-gaap_Revenues", "Total sales", [300e6, 200e6]),
            ("us-gaap_CostOfRevenue", "Cost of goods sold", [150e6, 110e6])])
        old = stmt(["2024-12-31 (FY)", "2023-12-31 (FY)"], [
            ("us-gaap_Revenues", "Sales (old label)", [199e6, 100e6]),       # 2024 restated in the newer filing
            ("us-gaap_CostOfRevenue", "COGS", [109e6, 60e6])])
        md = tools._as_reported([new, old], 3)
        self.assertIn("| 2025-12-31 | 2024-12-31 | 2023-12-31 |", md.replace("USD millions | ", ""))
        self.assertIn("Total sales | 300.0 | 200.0 | 100.0 |", md)          # 200 (restated), not 199
        self.assertNotIn("old label", md)
        self.assertIn("**Revenue section**", md)


import analysis  # noqa: E402


def frame(cols, rows):
    """rows: (concept, label, standard_concept, [values...])"""
    recs = []
    for concept, label, std, vals in rows:
        r = {"concept": concept, "label": label, "standard_concept": std, "abstract": False, "dimension": False}
        r.update(dict(zip(cols, vals)))
        recs.append(r)
    return pd.DataFrame(recs)


class Bridge(unittest.TestCase):
    def lines(self, rev, cogs, sga, rnd, ebit, da):
        return {"revenue": rev, "cogs": cogs, "gross_profit": rev - cogs, "sga": sga, "rnd": rnd, "ebit": ebit,
                "da": da, "ebitda": ebit + da}

    def test_parts_add_up_to_the_change(self):
        a = self.lines(1000, 700, 120, 30, 100, 40)
        b = self.lines(1100, 750, 125, 30, 160, 45)
        br = analysis._bridge(a, b)
        self.assertAlmostEqual(sum(br["parts"].values()), br["total"], places=12)
        self.assertGreater(br["parts"]["Gross margin"], 0)          # 30.0% -> 31.8%
        self.assertGreater(br["parts"]["SG&A"], 0)                  # 12.0% -> 11.4% of revenue: costs fell, margin up

    def test_negative_costs_are_read_as_costs(self):
        # Terex's 10-Q shows costs as negative numbers; Caterpillar's 10-K as positive.
        neg = frame(["Y"], [("us-gaap_Revenues", "Sales", "Revenue", [100.0]),
                            ("us-gaap_CostOfRevenue", "COGS", "CostOfGoodsAndServicesSold", [-60.0]),
                            ("us-gaap_SellingGeneralAndAdministrativeExpense", "SG&A", "SellingGeneralAndAdminExpenses", [-20.0])])
        self.assertEqual(analysis.orientation(neg, "Y"), -1.0)
        L = analysis.income_lines(neg, "Y")
        self.assertEqual((L["cogs"], L["sga"]), (60.0, 20.0))

    def test_da_adds_depreciation_and_amortization_when_there_is_no_combined_line(self):
        cf_ = frame(["Y"], [("us-gaap_Depreciation", "Depreciation", "DepreciationExpense", [250.0]),
                            ("us-gaap_AmortizationOfIntangibleAssets", "Amortization of intangibles", "AmortizationOfIntangibles", [80.0])])
        self.assertEqual(analysis.da_line(cf_, "Y")[0], 330.0)
        both = frame(["Y"], [("us-gaap_DepreciationDepletionAndAmortization", "D&A", "DepreciationExpense", [400.0]),
                             ("us-gaap_AmortizationOfIntangibleAssets", "Amortization of intangibles", "AmortizationOfIntangibles", [80.0])])
        self.assertEqual(analysis.da_line(both, "Y")[0], 400.0)      # the combined line already includes it
        # Flowserve: the amortization-only line carries the DepreciationAmortizationCF standard concept
        fls = frame(["Y"], [("us-gaap_Depreciation", "Depreciation", "DepreciationExpense", [79.2]),
                            ("us-gaap_AdjustmentForAmortization", "Amortization of intangible and other assets", "DepreciationAmortizationCF", [16.2])])
        self.assertAlmostEqual(analysis.da_line(fls, "Y")[0], 95.4)

    def test_debt_is_not_counted_twice(self):
        # us-gaap LongTermDebt already includes the current portion
        bs = frame(["2026-09-30"], [("us-gaap_LongTermDebtCurrent", "Current portion", "CurrentPortionOfLongTermDebt", [100.0]),
                                    ("us-gaap_LongTermDebt", "Long-term debt", "LongTermDebt", [900.0]),
                                    ("us-gaap_CashAndCashEquivalentsAtCarryingValue", "Cash", "CashAndMarketableSecurities", [50.0])])
        self.assertEqual(analysis.balance_lines(bs, "2026-09-30")["debt"], 900.0)
        split = frame(["2026-09-30"], [("us-gaap_LongTermDebtCurrent", "Current portion", "CurrentPortionOfLongTermDebt", [100.0]),
                                       ("us-gaap_LongTermDebtNoncurrent", "Long-term debt", "LongTermDebt", [800.0])])
        self.assertEqual(analysis.balance_lines(split, "2026-09-30")["debt"], 900.0)
        # CNH: one unmapped "Debt" line
        cnh = frame(["2026-09-30"], [("us-gaap_DebtAndCapitalLeaseObligations", "Debt", None, [25478.0]),
                                     ("us-gaap_OtherLiabilities", "Other liabilities", "OtherNonOperatingCurrentLiabilities", [5363.0])])
        b = analysis.balance_lines(cnh, "2026-09-30")
        self.assertEqual((b["debt"], b["lines"]["Debt"]), (25478.0, ["Debt"]))

    def test_debt_rules_found_by_the_sweeps(self):
        D = "2026-09-30"
        debt = lambda rows: analysis.balance_lines(frame([D], rows), D)["debt"]
        # Aebi Schmidt: its own concept for term loans, beside mapped lines
        self.assertEqual(debt([("us-gaap_LongTermDebtAndCapitalLeaseObligationsCurrent", "Current portion", "CurrentPortionOfLongTermDebt", [44.8]),
                               ("aebi_LongTermDebtExcludingCurrentMaturitiesAndLoansPayable", "Long-term debt", None, [488.3])]), 533.1)
        # FedEx: a liabilities total is not debt
        self.assertEqual(debt([("us-gaap_LongTermDebtNoncurrent", "LT debt", "LongTermDebt", [19.0]),
                               ("us-gaap_OtherLiabilitiesNoncurrent", "Total other long-term liabilities", None, [25.0])]), 19.0)
        # Kroger: a lease line that is also debt counts
        self.assertEqual(debt([("kr_LongTermDebtAndFinanceLease", "Long-term debt including finance leases", None, [15159.0])]), 15159.0)
        # Con Edison: the debt line tagged with the fair-value concept, plainly labelled
        self.assertEqual(debt([("us-gaap_NotesPayableCurrent", "Notes payable", "ShortTermDebt", [392.0]),
                               ("us-gaap_LongTermDebtFairValue", "LONG-TERM DEBT", None, [26844.0])]), 27236.0)
        # Sun Communities: an asset with Borrowings in its name; Titan: floorplan payable
        self.assertEqual(debt([("us-gaap_UnsecuredDebt", "Unsecured debt", "LongTermDebt", [1788.4]),
                               ("us-gaap_TransfersAccountedForAsSecuredBorrowingsAssetsCarryingAmount", "Collateralized receivables, net", None, [37.6]),
                               ("titn_FloorplanNotesPayable", "Floorplan payable", None, [600.0])]), 1788.4)
        # Weibo: convertible notes under their own standard concept, beside senior notes and loans
        self.assertEqual(debt([("us-gaap_ConvertibleDebtNoncurrent", "Convertible senior notes", "ConvertibleDebtNonCurrent", [323.9]),
                               ("us-gaap_UnsecuredLongTermDebt", "Unsecured senior notes", "LongTermDebt", [745.6]),
                               ("us-gaap_LongTermLoansPayable", "Long-term loans", "LongTermDebt", [794.0])]), 1863.5)
        # PACCAR: commercial paper under the company's own concept, beside mapped term notes
        self.assertEqual(debt([("pcar_CommercialPaperAndBankLoans", "Commercial paper and bank loans", None, [4559.1]),
                               ("us-gaap_NotesPayable", "Term notes", "LongTermDebt", [10400.0]),
                               ("us-gaap_NotesReceivableNet", "Finance and other receivables, net", None, [19521.2])]), 14959.1)
        # Dream Finders: "and other debt" in a company concept is still debt
        self.assertEqual(debt([("dfh_LineOfCreditFacilityAndOtherDebt", "Revolving credit facility and other borrowings", None, [1237.7]),
                               ("us-gaap_SeniorNotes", "Senior unsecured notes, net", "LongTermDebt", [593.0]),
                               ("us-gaap_OtherLiabilitiesNoncurrent", "Other liabilities", None, [80.0])]), 1830.7)
        # AEP: a Total line replaces its parts
        self.assertEqual(debt([("us-gaap_OtherShortTermBorrowings", "Other short-term debt", "ShortTermDebt", [300.0]),
                               ("us-gaap_ShortTermBorrowings", "Total Short-term Debt", "ShortTermDebt", [1300.0]),
                               ("us-gaap_LongTermDebtNoncurrent", "Long-term debt", "LongTermDebt", [40000.0])]), 41300.0)
        # Diageo: liabilities printed as negative numbers; debt is an amount, and the unmapped current line counts
        self.assertEqual(debt([("ifrs-full_CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings", "Borrowings and bank overdrafts", None, [-2449.0]),
                               ("ifrs-full_LongtermBorrowings", "Borrowings", "LongTermDebt", [-19062.0]),
                               ("ifrs-full_Liabilities", "Total liabilities", "Liabilities", [-30000.0])]), 21511.0)

    def test_other_items_names_a_charge_that_is_gone_and_reconciles(self):
        prev = {"between": {"x_Impairment": ("Impairment charges", 370e6), "x_Eng": ("Engineering", 460e6)},
                "lines": {"gross_profit": 2500e6, "ebit": 100e6, "sga": 1310e6, "rnd": 0}}
        now = {"between": {"x_Eng": ("Engineering", 527e6)},
               "lines": {"gross_profit": 2530e6, "ebit": 570e6, "sga": 1300e6, "rnd": 0}}
        out = analysis.other_items(prev, now)
        self.assertTrue(out[0].startswith("Impairment charges: 370.0 charge -> none"))
        self.assertTrue(any(x.startswith("Not explained") for x in out))   # 1,090 -> 660 is -430; lines explain -303


import research  # noqa: E402


class FactHistory(unittest.TestCase):
    def test_a_renamed_tag_does_not_end_the_series(self):
        # Oshkosh's revenue moved from Revenues to the ASC 606 tag in 2018; on one tag the series stopped there.
        def pt(start, end, val, filed, accn):
            return {"start": start, "end": end, "val": val, "filed": filed, "accn": accn, "form": "10-K", "fp": "FY"}
        facts = {"facts": {"us-gaap": {
            "Revenues": {"label": "Revenues", "units": {"USD": [pt("2017-01-01", "2017-12-31", 6.8e9, "2018-02-20", "0000000001-18-000001")]}},
            "RevenueFromContractWithCustomerExcludingAssessedTax": {"label": "Revenue from contracts", "units": {"USD": [
                pt("2025-01-01", "2025-12-31", 10.4e9, "2026-02-17", "0000000001-26-000001"),
                pt("2024-01-01", "2024-12-31", 10.7e9, "2025-02-20", "0000000001-25-000001"),
                pt("2024-01-01", "2024-12-31", 10.73e9, "2026-02-17", "0000000001-26-000001")]}}}}}

        class C:
            name, cik, tickers = "TestCo", 1, ["TST"]
        old_c, old_f = research.company, research._companyfacts
        research.company, research._companyfacts = (lambda t: C()), (lambda cik: facts)
        try:
            md = research.fact_history("TST", "Revenues")
        finally:
            research.company, research._companyfacts = old_c, old_f
        self.assertIn("tags merged", md)
        self.assertIn("$10,400.0M", md)
        self.assertIn("$10,730.0M", md)          # 2024 as restated in the later 10-K, not the first report
        self.assertNotIn("$10,700.0M", md)
        self.assertIn("$6,800.0M", md)           # the old tag's years are still there

    def test_other_currencies_print_in_millions(self):
        self.assertEqual(research._fmt(3.68e10, "EUR"), "36,800.0M EUR")       # was "3.68e+10 EUR"
        self.assertEqual(research._fmt(2.5e9, "iso4217:CAD"), "2,500.0M CAD")


class NetIncome(unittest.TestCase):
    def test_pretax_tagged_as_net_income_is_not_taken(self):
        # Intuit: pretax income is tagged IncomeLossAttributableToParent, which maps to NetIncome too
        inc = frame(["Y"], [("us-gaap_Revenues", "Revenue", "Revenue", [21400.0]),
                            ("us-gaap_IncomeLossAttributableToParent", "Income before taxes", "NetIncome", [6017.0]),
                            ("us-gaap_IncomeTaxExpenseBenefit", "Income taxes", "IncomeTaxes", [1451.0]),
                            ("us-gaap_NetIncomeLoss", "Net income", "NetIncome", [4566.0])])
        L = analysis.income_lines(inc, "Y")
        self.assertEqual(L["net_income"], 4566.0)
        self.assertEqual(L["pretax"], 6017.0)       # rebuilt as net income + tax
        self.assertEqual((L["disc_ops"], L["net_income_cont"]), (0.0, 4566.0))

    def test_discontinued_operations_are_taken_out_for_pe(self):
        # Middleby's 10-K: the line has no standard concept
        inc = frame(["Y"], [("us-gaap_IncomeLossFromDiscontinuedOperationsNetOfTaxAttributableToReportingEntity", "Discontinued", None, [-645.0]),
                            ("us-gaap_NetIncomeLoss", "Net income", "NetIncome", [-210.0])])
        L = analysis.income_lines(inc, "Y")
        self.assertEqual(L["net_income_cont"], 435.0)


class ForeignFilers(unittest.TestCase):
    def test_ifrs_da_and_cash_and_borrowings(self):
        cf_ = frame(["Y"], [("ifrs-full_AdjustmentsForDepreciationAndAmortisationExpense", "Depreciation and amortization",
                             "DepreciationAmortizationCF", [1200.0])])
        self.assertEqual(analysis.da_line(cf_, "Y")[0], 1200.0)
        bs = frame(["2025-12-31"], [("ifrs-full_CashAndCashEquivalents", "Cash", "CashAndCashEquivalents", [8220.0]),
                                    ("ifrs-full_CurrentFinancialLiabilities", "Financial liabilities", None, [2050.0]),
                                    ("ifrs-full_NoncurrentFinancialLiabilities", "Financial liabilities", None, [6021.0])])
        b = analysis.balance_lines(bs, "2025-12-31")
        self.assertEqual((b["cash"], b["debt"]), (8220.0, 8071.0))
        self.assertIn("may include leases", b["lines"]["Debt"][0])           # said, not hidden
        bor = frame(["2025-12-31"], [("ifrs-full_NoncurrentBorrowings", "Borrowings", None, [500.0]),
                                     ("ifrs-full_CurrentBorrowings", "Borrowings", None, [100.0]),
                                     ("ifrs-full_NoncurrentFinancialLiabilities", "Financial liabilities", None, [9999.0])])
        self.assertEqual(analysis.balance_lines(bor, "2025-12-31")["debt"], 600.0)    # borrowings preferred


class ItemText(unittest.TestCase):
    def test_the_item_not_the_table_of_contents(self):
        text = ("Item 4. Information on the Company ..... 25\nItem 5. Operating Review ..... 60\n\n"
                "Item 4. Information on the Company\n\nWe make software for " + "enterprises. " * 50 +
                "\n\nItem 5. Operating and Financial Review\n\nRevenue rose.")
        got = tools._by_heading(text, "4")
        self.assertTrue(got.startswith("Item 4. Information"))
        self.assertIn("software", got)
        self.assertNotIn("Revenue rose", got)

    def test_a_caption_reference_is_followed(self):
        # Deere's Item 7 is one line pointing to a caption elsewhere in the 10-K
        text = ("Item 7. MANAGEMENT’S DISCUSSION\n\nSee the information under the caption “Management’s Discussion "
                "and Analysis.”\n\nItem 8. Financial statements\n\n" + "x " * 100 +
                "\n\nMANAGEMENT'S DISCUSSION AND ANALYSIS\n\nNet sales rose 5% on price. " + "More detail. " * 40 +
                "\n\nItem 15. Exhibits")
        got = tools._by_caption(text, "Management’s Discussion and Analysis.")
        self.assertIn("Net sales rose 5%", got)
        self.assertNotIn("Exhibits", got)


import changes  # noqa: E402


class Changes(unittest.TestCase):
    def test_a_page_break_does_not_split_a_paragraph(self):
        text = ("Our business is cyclical and depends on construction spending, rental company financing and the "
                "timing of fleet\n\nreplacement, which can change quickly and without warning to us or our customers.\n\n"
                "Short heading\n\n" + "A separate risk about suppliers and the cost of steel and components. " * 3)
        ps = changes._paras(text)
        self.assertEqual(len(ps), 2)
        self.assertIn("timing of fleet replacement", ps[0])


import ratios  # noqa: E402


class Ratios(unittest.TestCase):
    def test_compute(self):
        L = {"revenue": 1000.0, "cogs": 600.0, "gross_profit": None, "op_income": 150.0, "da": 50.0, "interest": 30.0,
             "pretax": 120.0, "tax": 30.0, "net_income": 90.0, "cfo": 180.0, "capex": 60.0, "dividends": 20.0, "buybacks": -40.0, "sbc": 10.0}
        B = {"debt": 400.0, "cash": 100.0, "equity": 500.0, "cur_assets": 300.0, "cur_liab": 200.0, "receivables": 100.0,
             "inventory": 120.0, "payables": 60.0}
        r = ratios.compute(L, B)
        self.assertAlmostEqual(r["EBITDA margin"], 0.20)
        self.assertAlmostEqual(r["Net debt / EBITDA"], 1.5)
        self.assertAlmostEqual(r["ROIC (after tax)"], 150 * 0.75 / 800)
        self.assertAlmostEqual(r["DIO (days)"], 120 / 600 * 365)
        self.assertEqual(r["Dividends + net buybacks ($M)"], 60.0)
        self.assertIsNone(ratios.compute(dict(L, op_income=-500.0, pretax=None), B)["Debt / EBITDA"])   # negative EBITDA: n/m


import workbook  # noqa: E402


class Workbook(unittest.TestCase):
    def test_scaled_formatted_and_sourced(self):
        import tempfile
        from openpyxl import load_workbook
        md = ("## x\n\n---\n**Sources (SEC EDGAR)**\n\n| Ticker | Form | Filed | Period | Accession number | URL |\n|---|---|---|---|---|---|\n"
              "| CAT | 10-Q | 2026-11-04 | 2026-09-30 | 0000018230-26-000057 | https://www.sec.gov/x |\n")
        src = workbook.sources_from_md(md)
        self.assertEqual(src[0]["accession_number"], "0000018230-26-000057")
        rows = [{"ticker": "CAT", "revenue_latest": 77_773e6, "ebitda_margin_latest": 0.214, "change_bps": 36.4,
                 "ev_ebitda_latest": 14.2, "Debt / EBITDA": 2.7}]
        with tempfile.TemporaryDirectory() as d:
            p = workbook.write(d + "/t.xlsx", {"Margins": rows}, src)
            wb = load_workbook(p)
            ws = wb["Margins"]
            heads = [c.value for c in ws[1]]
            self.assertIn("Revenue latest ($M)", heads)
            row = {h: c for h, c in zip(heads, ws[2])}
            self.assertAlmostEqual(row["Revenue latest ($M)"].value, 77_773.0)
            self.assertIn("%", row["EBITDA margin latest"].number_format)
            self.assertIn('"x"', row["Debt / EBITDA"].number_format)
            self.assertEqual(wb["Sources"]["F2"].hyperlink.target, "https://www.sec.gov/x")


import multiples  # noqa: E402


class Multiples(unittest.TestCase):
    def test_quartiles_and_articles(self):
        v = [5.0, 8.6, 10.8, 11.2, 12.1, 17.6]
        self.assertAlmostEqual(multiples._q(v, 0.5), 11.0)
        self.assertAlmostEqual(multiples._q(v, 0.25), 9.15)
        self.assertEqual(multiples._q([7.0], 0.75), 7.0)
        self.assertEqual((analysis.an("insurer"), analysis.an("bank")), ("an insurer", "a bank, lender or other balance-sheet financial company"))


import quarters  # noqa: E402


class Quarters(unittest.TestCase):
    def test_q4_is_derived_and_da_comes_from_ytd_differences(self):
        def inc(cols, rev, ebit):
            return frame(cols, [("us-gaap_Revenues", "Revenue", "Revenue", rev), ("us-gaap_OperatingIncomeLoss", "EBIT", "OperatingIncomeLoss", ebit)])

        def cf(cols, da):
            return frame(cols, [("us-gaap_DepreciationDepletionAndAmortization", "D&A", "DepreciationExpense", da)])

        class F:
            def __init__(self, form, filed, acc):
                self.form, self.filing_date, self.accession_no, self.homepage_url, self.report_date = form, filed, acc, "u", filed
        q2, q1, k = F("10-Q", "2026-07-30", "q2"), F("10-Q", "2026-04-30", "q1"), F("10-K", "2026-02-20", "k")
        q3prev = F("10-Q", "2025-10-30", "q3p")
        st = {
            "q2": {"inc": inc(["2026-06-30 (Q2)", "2025-06-30 (Q2)", "2026-06-30 (YTD)", "2025-06-30 (YTD)"], [110, 100, 210, 190], [11, 10, 20, 18]),
                   "cf": cf(["2026-06-30 (YTD)", "2025-06-30 (YTD)"], [8, 7])},
            "q1": {"inc": inc(["2026-03-31 (Q1)", "2025-03-31 (Q1)"], [100, 90], [9, 8]), "cf": cf(["2026-03-31 (Q1)", "2025-03-31 (Q1)"], [4, 3])},
            "k": {"inc": inc(["2025-12-31 (FY)", "2024-12-31 (FY)"], [400, 380], [40, 36]), "cf": cf(["2025-12-31 (FY)", "2024-12-31 (FY)"], [16, 14])},
            "q3p": {"inc": inc(["2025-09-30 (Q3)", "2024-09-30 (Q3)", "2025-09-30 (YTD)", "2024-09-30 (YTD)"], [105, 99, 295, 280], [10, 9, 28, 26]),
                    "cf": cf(["2025-09-30 (YTD)", "2024-09-30 (YTD)"], [11, 10])},
        }
        for v in st.values():
            v["currency"] = "USD"

        class C:
            name = "TestCo"
        old = (analysis.statements, analysis._forms, tools.company)
        analysis.statements, analysis._forms, tools.company = (lambda f: st[f.accession_no]), (lambda c, **kw: [q2, q1, k, q3prev]), (lambda t: C())
        try:
            md = quarters.quarters("TST")
        finally:
            analysis.statements, analysis._forms, tools.company = old
        rows = {tuple(c.strip() for c in l.strip("|").split("|")[:2]): l for l in md.splitlines() if l.startswith("| Q")}
        q4 = rows[("Q4 (derived)", "2025-12-31")]
        self.assertIn("| 5.0% |", q4)                 # Q4 revenue 400 - 295 = 105, on Q4 2024's 380 - 280 = 100
        self.assertTrue(q4.rstrip().endswith("16.2% |"))   # EBIT 40 - 28 = 12, D&A 16 - 11 = 5: 17 / 105
        q2 = rows[("Q2", "2026-06-30")]
        self.assertIn("| 10.0% |", q2)                # 110 on 100
        self.assertTrue(q2.rstrip().endswith("13.6% |"))   # EBITDA = 11 + (YTD D&A 8 - Q1 4) = 15 on 110


import screen  # noqa: E402


class Screen(unittest.TestCase):
    def test_sic_feed_is_read(self):
        feed = ('<?xml version="1.0" encoding="ISO-8859-1" ?><feed xmlns="http://www.w3.org/2005/Atom"><entry><content type="text/xml">'
                '<company-info><cik>0000018230</cik><name>CATERPILLAR INC</name><sic>3531</sic><state>TX</state></company-info>'
                '</content></entry></feed>')
        old = screen._get_text
        screen._get_text = lambda url: feed
        try:
            got = screen.companies_by_sic("3531")
        finally:
            screen._get_text = old
        self.assertEqual(got, [{"cik": 18230, "name": "CATERPILLAR INC", "state": "TX", "sic": "3531"}])


class BuiltEbitTests(unittest.TestCase):
    """No operating income line: EBIT from pretax income, net interest and other non-operating income (Thor)."""

    def test_thor(self):
        import analysis
        C = "2026-07-31 (FY)"
        rows = [("us-gaap_RevenueFromContractWithCustomerExcludingAssessedTax", "Net sales", "Revenue", 9608.1),
                ("us-gaap_GrossProfit", "Gross profit", "GrossProfit", 1212.6),
                ("us-gaap_SellingGeneralAndAdministrativeExpense", "SG&A", "SellingGeneralAndAdminExpenses", 903.4),
                ("us-gaap_AmortizationOfIntangibleAssets", "Amortization of intangible assets", "AmortizationOfIntangibles", 112.2),
                ("us-gaap_InterestIncomeExpenseNonoperatingNet", "Interest expense, net", "NetInterestIncome", 36.8),
                ("us-gaap_OtherNonoperatingIncomeExpense", "Other income, net", "NonoperatingIncomeExpense", 78.5),
                ("us-gaap_IncomeLossFromContinuingOperationsBeforeIncomeTaxes", "Income before income taxes", "PretaxIncomeLoss", 238.7)]
        df = pd.DataFrame([{"concept": c, "label": l, "standard_concept": s, C: v} for c, l, s, v in rows])
        L = analysis.income_lines(df, C)
        ebit, note = analysis.built_ebit(L)
        self.assertAlmostEqual(ebit, 1212.6 - 903.4 - 112.2, places=1)      # 197.0: what an analyst would compute
        self.assertIn("other non-operating", note)

    def test_every_non_operating_line_comes_out_of_built_ebit(self):
        import analysis
        C = "2026-09-30 (YTD)"
        rows = [("us-gaap_RevenueFromContractWithCustomerExcludingAssessedTax", "Net sales", "Revenue", 1000.0),
                ("us-gaap_CostOfGoodsAndServicesSold", "Cost of products sold", "CostOfGoodsAndServicesSold", 600.0),
                ("us-gaap_SellingGeneralAndAdministrativeExpense", "SG&A", "SellingGeneralAndAdminExpenses", 200.0),
                ("us-gaap_GainsLossesOnExtinguishmentOfDebt", "Loss on debt extinguishment", "LossOnDebtExtinguishment", 10.0),
                ("us-gaap_DeconsolidationGainOrLossAmount", "Gain on deconsolidation of subsidiary", "NonoperatingIncomeExpense", -500.0),
                ("us-gaap_OtherNonoperatingIncomeExpense", "Other (income) expense", "NonoperatingIncomeExpense", -40.0),
                ("us-gaap_InterestExpenseNonoperating", "Interest and other financial charges", "InterestExpense", 30.0),
                ("us-gaap_IncomeLossFromContinuingOperationsBeforeIncomeTaxes", "Income before taxes", "PretaxIncomeLoss", 700.0)]
        df = pd.DataFrame([{"concept": c, "label": l, "standard_concept": s_, C: v} for c, l, s_, v in rows])
        ebit, _ = analysis.built_ebit(analysis.income_lines(df, C))
        self.assertAlmostEqual(ebit, 200.0)       # 1000 - 600 - 200: the gain, the other income and the debt loss are out

    def test_net_interest_sign(self):
        import analysis
        n = analysis._net_interest
        self.assertEqual(n("Interest expense, net", -64.0, 869.0, 805.0), 64.0)                          # Ferguson
        self.assertEqual(n("Interest Income (Expense), Nonoperating, Net", 93.6, 448.9, 355.3), 93.6)      # Wesco
        self.assertEqual(n("Interest income, net", 20.0, 100.0, 120.0), -20.0)                           # net income, by arithmetic
        self.assertEqual(n("Interest expense, net", -36.8, None, 238.7), 36.8)                           # no operating income: caption
        self.assertEqual(n("Interest income (expense), net", -62.9, None, 342.2), 62.9)
        self.assertEqual(n("Interest expense", 164.7, 2409.5, 2820.5), 164.7)                           # Constellation: pretax above operating income

    def test_captions_decide_the_sign(self):
        import analysis
        e = analysis._expense_positive
        self.assertTrue(e("Interest expense, net", False))
        self.assertFalse(e("Other income (expense), net", True))
        self.assertTrue(e("Other (income) expense, net", False))
        self.assertFalse(e("Interest and other income, net", True))
        self.assertTrue(e("Other expense (income), net", False))


class OwnConceptTests(unittest.TestCase):
    """Lines a company tags under its own concepts, which no standard concept covers (found as of 2012)."""

    def test_exxon_revenue_under_its_own_tag(self):
        import analysis
        C = "2012-03-31 (Q1)"
        rows = [("xom_SalesAndOtherOperatingRevenueIncludingSalesBasedTaxes", "Sales and other operating revenue", None, 119189.0),
                ("xom_TotalRevenuesAndOtherIncome", "Total revenues and other income", None, 124053.0),
                ("us-gaap_IncomeLossFromContinuingOperationsBeforeIncomeTaxes", "Income before income taxes", "PretaxIncomeLoss", 17515.0)]
        df = pd.DataFrame([{"concept": c, "label": l, "standard_concept": s, C: v} for c, l, s, v in rows])
        self.assertEqual(analysis.income_lines(df, C)["revenue"], 119189.0)

    def test_paccar_depreciation_split_under_its_own_concepts(self):
        import analysis
        C = "2026-09-30 (YTD)"
        rows = [("us-gaap_DepreciationDepletionAndAmortization", "Depreciation and amortization, Property, plant and equipment", "DepreciationExpense", 324.1),
                ("pcar_DepreciationAndAmortizationOfOtherAssets", "Depreciation and amortization, Other assets", None, 307.5),
                ("pcar_AmortizationOfDebtDiscount", "Total accumulated depreciation", None, 9999.0)]
        df = pd.DataFrame([{"concept": c, "label": l, "standard_concept": s, C: v} for c, l, s, v in rows])
        self.assertAlmostEqual(analysis.da_line(df, C)[0], 631.6, places=1)


class NotesDepreciationTests(unittest.TestCase):
    """No D&A line on the cash flow statement (GSK, Vodafone, Masco): the figure tagged in the notes is used."""

    def test_notes_figure_by_period(self):
        import analysis
        cf = pd.DataFrame([{"concept": "ifrs-full_CashFlowsFromUsedInOperations", "label": "Cash generated from operations",
                            "standard_concept": None, "2025-12-31 (FY)": 9000.0, "2026-09-30 (YTD)": 7000.0}])
        cf.attrs["accession"] = "T-1"
        old = analysis._da_notes
        analysis._da_notes = lambda acc: [["AdjustmentsForDepreciationExpense", "2025-01-01", "2025-12-31", 1056.0],
                                          ["AdjustmentsForAmortisationExpense", "2025-01-01", "2025-12-31", 1258.0],
                                          ["DepreciationDepletionAndAmortization", "2026-07-01", "2026-09-30", 37.0],
                                          ["DepreciationDepletionAndAmortization", "2026-01-01", "2026-09-30", 112.0]]
        try:
            v, lab = analysis.da_line(cf, "2025-12-31 (FY)")
            self.assertEqual(v, 2314.0)                       # GSK: depreciation + amortisation adjustments
            self.assertIn("tagged in the notes", lab)
            self.assertEqual(analysis.da_line(cf, "2026-09-30 (YTD)")[0], 112.0)   # year to date, not the quarter
            self.assertEqual(analysis.da_line(cf, "2024-12-31 (FY)")[0], None)     # no fact for that year: stays blank
        finally:
            analysis._da_notes = old


class SimulatedAnalystFindings(unittest.TestCase):
    """What four simulated coworkers caught on 2026-11-28: each changed an EV or a multiple."""

    def test_lease_liabilities_are_not_debt(self):
        import analysis
        D = "2025-09-30"
        wso = frame([D], [("us-gaap_CashAndCashEquivalentsAtCarryingValue", "Cash and cash equivalents", "CashAndMarketableSecurities", [324.3]),
                          ("us-gaap_ShortTermInvestments", "Short-term cash investments", "ShortTermInvestments", [200.0]),
                          ("us-gaap_LongTermDebtAndCapitalLeaseObligationsCurrent", "Current portion of lease liabilities", "CurrentPortionOfLongTermDebt", [116.7]),
                          ("wso_OperatingLeaseLiabilitiesNetOfCurrentPortion", "Operating lease liabilities, net of current portion", None, [328.2]),
                          ("us-gaap_FinanceLeaseLiabilityNoncurrent", "Finance lease liabilities, net of current portion", "LongTermDebt", [12.6]),
                          ("us-gaap_LongTermDebtAndCapitalLeaseObligations", "Total long-term obligations", "LongTermDebt", [340.8])])
        b = analysis.balance_lines(wso, D)
        self.assertEqual(b["debt"], 12.6)                 # Watsco: only the finance lease; it was 457.5
        self.assertAlmostEqual(b["cash"], 524.3)          # certificates of deposit count as cash
        sam = frame([D], [("us-gaap_CapitalLeaseObligationsCurrent", "Current lease liabilities", "ShortTermDebt", [3.7]),
                          ("us-gaap_CapitalLeaseObligationsNoncurrent", "Non-current lease liabilities", "LongTermDebt", [27.2])])
        self.assertIsNone(analysis.balance_lines(sam, D)["debt"])     # Boston Beer 2019: no borrowings

    def test_a_total_that_mixes_operating_leases_with_borrowings(self):
        import analysis
        D = "2023-12-31"
        wso = frame([D], [("us-gaap_LongTermLineOfCredit", "Borrowings under revolving credit agreement", "LongTermDebt", [15.4]),
                          ("wso_OperatingLeaseLiabilitiesNetOfCurrentPortion", "Operating lease liabilities, net of current portion", "LongTermDebt", [276.9]),
                          ("us-gaap_FinanceLeaseLiabilityNoncurrent", "Finance lease liabilities, net of current portion", "LongTermDebt", [12.2]),
                          ("us-gaap_LongTermDebtAndCapitalLeaseObligations", "Total long-term obligations", "LongTermDebt", [304.5])])
        self.assertAlmostEqual(analysis.balance_lines(wso, D)["debt"], 27.6)      # was 304.5 on the ratios sheet

    def test_the_analysts_own_label_for_a_company_with_no_ticker(self):
        labels, mapping = tools.idents(["SAM", "BREW=892222"])
        try:
            self.assertEqual(labels, ["SAM", "BREW"])
            self.assertEqual(tools._ALIAS["BREW"], 892222)
            self.assertEqual(mapping["892222"], "BREW")
        finally:
            tools._ALIAS.clear()

    def test_cash_parts_beside_their_subtotal(self):
        import analysis
        D = "2026-09-30"
        ubcp = frame([D], [("us-gaap_CashAndDueFromBanks", "Cash and due from banks", "CashAndMarketableSecurities", [8.5]),
                           ("us-gaap_InterestBearingDepositsInBanks", "Interest-bearing demand deposits", "CashAndMarketableSecurities", [61.7]),
                           ("us-gaap_CashCashEquivalentsAndFederalFundsSold", "Cash and cash equivalents", "CashAndMarketableSecurities", [70.2])])
        self.assertEqual(analysis.balance_lines(ubcp, D)["cash"], 70.2)      # United Bancorp: was 140.5

    def test_a_cash_total_already_holds_the_investments(self):
        import analysis
        D = "2026-09-30"
        msft = frame([D], [("us-gaap_CashAndCashEquivalentsAtCarryingValue", "Cash and cash equivalents", "CashAndMarketableSecurities", [20.0]),
                           ("us-gaap_ShortTermInvestments", "Short-term investments", "ShortTermInvestments", [44.0]),
                           ("us-gaap_CashCashEquivalentsAndShortTermInvestments", "Total cash, cash equivalents, and short-term investments",
                            "CashAndMarketableSecurities", [64.0])])
        self.assertEqual(analysis.balance_lines(msft, D)["cash"], 64.0)

    def test_revenue_is_net_of_excise_taxes(self):
        import analysis
        C = "2019-03-31 (Q1)"
        tap = frame([C], [("us-gaap_Revenues", "Sales", "Revenue", [2800.1]),
                          ("us-gaap_ExciseAndSalesTaxes", "Excise taxes", "CostOfGoodsAndServicesSold", [-496.8]),
                          ("us-gaap_RevenueFromContractWithCustomerIncludingAssessedTax", "Net Sales", "Revenue", [2303.3])])
        self.assertEqual(analysis.revenue_line(tap, C), 2303.3)
        plain = frame([C], [("us-gaap_Revenues", "Total revenues", "Revenue", [100.0]), ("us-gaap_Revenues2", "Product", "Revenue", [60.0])])
        self.assertEqual(analysis.revenue_line(plain, C), 100.0)

    def test_broker_amortization_is_in_d_and_a(self):
        import analysis
        C = "2026-09-30 (YTD)"
        bro = frame([C], [("bro_AdjustmentForAmortizationExcludingAccretionAmortizationOfDebtDiscount", "Amortization", None, [337.0]),
                          ("us-gaap_Depreciation", "Depreciation", "DepreciationExpense", [53.0]),
                          ("us-gaap_AmortizationOfFinancingCosts", "Amortization of debt discount", None, [9.0])])
        self.assertEqual(analysis.da_line(bro, C)[0], 390.0)
        mrsh = frame([C], [("us-gaap_DepreciationDepletionAndAmortization", "Depreciation and amortization of fixed assets and capitalized software", "DepreciationExpense", [268.0]),
                           ("us-gaap_AmortizationOfIntangibleAssets", "Amortization of intangible assets", "AmortizationOfIntangibles", [417.0]),
                           ("mrsh_LeasesRightOfUseAssetAmortization", "Non-cash lease expense", None, [223.0])])
        self.assertEqual(analysis.da_line(mrsh, C)[0], 685.0)
        whole = frame([C], [("us-gaap_DepreciationDepletionAndAmortization", "Depreciation and amortization", "DepreciationExpense", [500.0]),
                            ("us-gaap_AmortizationOfIntangibleAssets", "Amortization of intangible assets", "AmortizationOfIntangibles", [100.0])])
        self.assertEqual(analysis.da_line(whole, C)[0], 500.0)        # a true combined line is not added to


class LossCaptionTests(unittest.TestCase):
    """A line captioned as a loss is printed positive: it must be read as a loss."""

    def test_net_loss_printed_positive(self):
        import analysis
        C = "2026-09-30 (Q1)"
        df = pd.DataFrame([
            {"concept": "us-gaap_OperatingIncomeLoss", "label": "Net Loss Before Other Expense (Income)", "standard_concept": "OperatingIncomeLoss", C: 1878027.0, "preferred_sign": -1.0},
            {"concept": "us-gaap_NetIncomeLoss", "label": "Net Loss", "standard_concept": "NetIncome", C: 4562549.0, "preferred_sign": -1.0},
            {"concept": "us-gaap_OperatingExpenses", "label": "Total Expenses", "standard_concept": "TotalOperatingExpenses", C: 1878027.0, "preferred_sign": 1.0},
            {"concept": "us-gaap_IncomeTaxExpenseBenefit", "label": "Income tax benefit", "standard_concept": "IncomeTaxes", C: 5.0, "preferred_sign": -1.0}])
        analysis.unflip_losses(df)
        analysis.unflip_losses(df)      # twice changes nothing more
        self.assertEqual(list(df[C]), [-1878027.0, -4562549.0, 1878027.0, 5.0])

    def test_income_or_loss_captions_are_left_alone(self):
        import analysis
        C = "2026-09-30 (YTD)"
        df = pd.DataFrame([{"concept": "us-gaap_NetIncomeLoss", "label": "Net income (loss)", "standard_concept": "NetIncome", C: -12.0, "preferred_sign": -1.0}])
        analysis.unflip_losses(df)
        self.assertEqual(df[C][0], -12.0)


class ErrorMessages(unittest.TestCase):
    """Each network failure gets the message for its own cause (lab/fault_test.sh makes a proxy fail seven ways)."""

    def test_causes_are_told_apart(self):
        import json
        ex = tools.explain_error
        hint = "Suggestions: a 404 means the path is wrong, a 403 from SEC usually means the identity was rejected"
        self.assertIn("HTTP 500", ex(RuntimeError("HTTP 500 from https://efts.sec.gov/x " + hint)))      # was reported as a 403
        self.assertIn("refused the request (HTTP 403)", ex(RuntimeError("HTTP 403 from https://www.sec.gov/x " + hint)))
        self.assertIn("limiting requests", ex(RuntimeError("HTTP 429 from https://www.sec.gov/x")))
        self.assertIn("did not answer in time", ex(TimeoutError("The read operation timed out")))
        try:
            json.loads("<html>Your Request Originated from an Undeclared Automated Tool</html>")
        except Exception as e:
            self.assertIn("web page instead of data", ex(e))


class Patience(unittest.TestCase):
    """One "too many requests" from the SEC is waited out, not reported as a failure."""

    def test_retries_a_429_then_succeeds(self):
        import time
        calls, old = [], time.sleep
        time.sleep = lambda s_: calls.append(s_)

        class TooManyRequestsError(Exception):
            retry_after = 2

        def flaky():
            if len(calls) < 2:
                raise TooManyRequestsError("HTTP 429")
            return "ok"
        try:
            self.assertEqual(tools.patiently(flaky), "ok")
            self.assertEqual(calls, [2.0, 4.0])
            with self.assertRaises(ValueError):          # anything else is not retried
                tools.patiently(lambda: (_ for _ in ()).throw(ValueError("x")))
        finally:
            time.sleep = old


class ChargeOrIncome(unittest.TestCase):
    """The lines named inside "other operating items" say charge or gain from the element's balance type."""

    def test_gain_printed_positive_and_loss_printed_negated(self):
        import analysis
        df = pd.DataFrame([
            {"concept": "us-gaap_GainLossOnSaleOfProperties", "label": "Gains on dispositions", "balance": "credit", "preferred_sign": 1.0},
            {"concept": "us-gaap_GainLossOnDispositionOfAssets", "label": "Loss on sale of business", "balance": "credit", "preferred_sign": -1.0},
            {"concept": "us-gaap_RestructuringCharges", "label": "Restructuring", "balance": "debit", "preferred_sign": 1.0},
            {"concept": "x_NoInfo", "label": "Other", "balance": None, "preferred_sign": None}])
        sg = analysis.charge_signs(df, 1.0)
        self.assertEqual(sg["us-gaap_GainLossOnSaleOfProperties"] * 929.7, -929.7)      # Prologis: income, was "charge"
        self.assertEqual(sg["us-gaap_GainLossOnDispositionOfAssets"] * 123.9, 123.9)     # Flowserve: a loss, printed positive
        self.assertEqual(sg["us-gaap_RestructuringCharges"] * 50.0, 50.0)
        self.assertNotIn("x_NoInfo", sg)


class RoundTwoFindings(unittest.TestCase):
    """From three more simulated analysts (restaurants in 2016, software, utilities, banks, REITs)."""

    def test_co_registrants_shares_are_not_the_parents(self):
        import analysis

        class Q:
            def __init__(self, rows):
                self.rows = rows

            def query(self):
                return self

            def by_concept(self, _):
                return self

            def execute(self):
                return self.rows

        class XB:
            pass
        xb = XB()
        xb.facts = Q([{"numeric_value": 259361652.0, "period_instant": "2026-09-30"},
                      {"numeric_value": 13370788.0, "period_instant": "2026-09-30", "dim_dei_LegalEntityAxis": "lnt:IplMember", "dimension": "dei:LegalEntityAxis"},
                      {"numeric_value": 13236601.0, "period_instant": "2026-09-30", "dim_dei_LegalEntityAxis": "lnt:WplMember", "dimension": "dei:LegalEntityAxis"}])
        self.assertEqual(analysis.cover_shares(xb)[0], 259361652.0)       # Alliant: was 286.0M
        self.assertEqual(analysis.share_classes(xb), [])
        xb.facts = Q([{"numeric_value": 5888e6, "period_instant": "2026-10-21", "full_dimension_label": "Class of Stock: Class A"},
                      {"numeric_value": 827e6, "period_instant": "2026-10-21", "full_dimension_label": "Class of Stock: Class B"}])
        self.assertEqual(analysis.cover_shares(xb)[0], 6715e6)            # real share classes are still added

    def test_ebit_from_total_operating_expenses(self):
        import analysis
        C = "2026-09-30 (YTD)"
        cube = frame([C], [("us-gaap_Revenues", "Total revenues", "Revenue", [1145.1]),
                           ("us-gaap_CostsAndExpenses", "Total operating expenses", "CostsSubtotal", [677.6]),
                           ("us-gaap_NetIncomeLoss", "Net income attributable to the Company", "NetIncome", [350.0])])
        ebit, note = analysis.built_ebit(analysis.income_lines(cube, C))
        self.assertAlmostEqual(ebit, 467.5)
        self.assertIn("total operating expenses", note)

    def test_long_term_debt_tag_used_for_the_noncurrent_line(self):
        import analysis
        D = "2025-12-31"
        xel = frame([D], [("us-gaap_LongTermDebtCurrent", "Current portion of long-term debt", "CurrentPortionOfLongTermDebt", [501.0]),
                          ("us-gaap_LiabilitiesCurrent", "Total current liabilities", "CurrentLiabilitiesTotal", [9000.0]),
                          ("us-gaap_LongTermDebt", "Long-term debt", "LongTermDebt", [31832.0])])
        self.assertEqual(analysis.balance_lines(xel, D)["debt"], 32333.0)

    def test_a_us_banks_deposits_are_not_debt(self):
        import analysis
        D = "2026-09-30"
        bank = frame([D], [("us-gaap_InterestBearingDepositsInBanks", "Interest-bearing deposits in financial institutions", None, [60.0]),
                           ("us-gaap_NoninterestBearingDepositLiabilities", "Noninterest-bearing checking", None, [400.0]),
                           ("us-gaap_InterestBearingDepositLiabilities", "Interest-bearing deposits", None, [1500.0])])
        self.assertIsNone(analysis.balance_lines(bank, D)["debt"])


class ScreenTests(unittest.TestCase):
    """The screen lists every annual-report filer under a code, and never one of another code."""

    def test_pages_until_the_total_and_drops_other_codes(self):
        import screen
        calls = []

        def fake(url):
            calls.append(url)
            frm = int(url.rsplit("from=", 1)[1])
            hit = lambda cik, name, sic, st: {"_source": {"ciks": [f"{cik:010d}"], "display_names": [f"{name}  (TKR)  (CIK {cik:010d})"],
                                                          "sics": [sic], "biz_states": [st]}}
            page = {0: [hit(1, "ALPHA BANCORP", "6022", "IA"), hit(2, "WORKIVA INC", "7372", "IA")],
                    2: [hit(3, "ZEBRA BANCSHARES", "6022", "MN"), hit(1, "ALPHA BANCORP", "6022", "IA")]}.get(frm, [])
            return {"hits": {"total": {"value": 4}, "hits": page}}
        old = screen._get_json
        screen._get_json = fake
        try:
            got = screen.annual_filers("6022")
        finally:
            screen._get_json = old
        self.assertEqual([(g["cik"], g["name"], g["state"]) for g in got], [(1, "ALPHA BANCORP", "IA"), (3, "ZEBRA BANCSHARES", "MN")])
        self.assertEqual(len(calls), 2)
        self.assertIn("sics=6022", calls[0])


class PackFlags(unittest.TestCase):
    def test_one_line_per_flag(self):
        import pack
        got = pack._dedupe(["OSK: D&A is only 0.6% of revenue: check it.", "OSK: D&A is only 0.5% of revenue: check it", "CAT: a note; with a semicolon."])
        self.assertEqual(got, ["OSK: D&A is only 0.6% of revenue: check it.", "CAT: a note; with a semicolon."])


class AskTests(unittest.TestCase):
    """A question in plain words finds the passage that answers it, with its filing."""

    class F:
        def __init__(self, form, filed, acc):
            self.form, self.filing_date, self.accession_no, self.homepage_url, self.report_date = form, filed, acc, "https://x/" + acc, filed

    def run_ask(self, question, **kw):
        import ask

        class C:
            name, cik, tickers = "TEST CO", 1, ["TST"]
        texts = {"K": ("Item 1. Business\n\nWe make widgets for the construction market and sell them through dealers across North America, "
                       "where we hold a leading share in several product lines and have done so for many years now.\n\n"
                       "Tariffs on imported steel raised our costs by $40 million in the year, which we offset in part through "
                       "price increases to dealers, and we expect further tariff costs next year unless the measures are withdrawn.\n\n"
                       "Our employees are our greatest asset and we invest in their development through training programmes and "
                       "a range of benefits that we believe are competitive within the industries in which we operate today."),
                 "Q": ("Dealer inventories fell during the quarter as dealers held back orders in the face of high interest rates, "
                       "and we lowered production in response while keeping prices broadly unchanged across our product lines.")}
        old = ask.company, ask._filings, ask.tools.full_text, ask.tools.period, ask.source
        ask.company = lambda t: C()
        ask._filings = lambda c, years, forms, as_of: [self.F("10-K", "2026-02-17", "K"), self.F("10-Q", "2026-10-29", "Q")]
        ask.tools.full_text = lambda f: texts[f.accession_no]
        ask.tools.period = lambda f: f.filing_date
        ask.source = lambda c, note="": ""
        try:
            return ask.ask("TST", question, **kw)
        finally:
            ask.company, ask._filings, ask.tools.full_text, ask.tools.period, ask.source = old

    def test_finds_the_passage_and_names_the_filing(self):
        out = self.run_ask("what did tariffs cost them")
        first = out.split("### 1.")[1].split("### 2.")[0]
        self.assertIn("10-K filed 2026-02-17", first)
        self.assertIn("$40 million", first)
        out = self.run_ask("are dealer inventories falling?")
        self.assertIn("10-Q filed 2026-10-29", out.split("### 1.")[1].split("_Passage")[0])

    def test_a_quoted_phrase_must_appear_and_a_miss_says_so(self):
        out = self.run_ask('"price increases"')
        self.assertIn("price increases to dealers", out)
        self.assertNotIn("greatest asset", out)
        with self.assertRaises(tools.UserError):
            self.run_ask("cryptocurrency mining")


class FormerFilerTests(unittest.TestCase):
    """A comp set at a past valuation date holds companies with no ticker now: a CIK gets a readable label."""

    class C:
        not_found = False

        def __init__(self, cik, name, tickers):
            self.cik, self.name, self.tickers = cik, name, tickers

    def test_cik_gets_a_label_that_resolves_back(self):
        made = {718877: self.C(718877, "Activision Blizzard, Inc.", []), 18230: self.C(18230, "CATERPILLAR INC", ["CAT"])}
        old = tools.Company
        tools.Company = lambda k: made[k] if k in made else self.C(0, "", [])
        try:
            labels, mapping = tools.idents(["718877", "0000018230", "DE"])
            self.assertEqual(labels, ["ACTIVISION", "CAT", "DE"])
            self.assertEqual(mapping["718877"], "ACTIVISION")
            self.assertEqual(tools.company("ACTIVISION").cik, 718877)
        finally:
            tools.Company = old
            tools._ALIAS.clear()


class FinancialKindTests(unittest.TestCase):
    """Brokers and asset managers (SIC 62xx) are judged by their balance sheet, not the code alone."""

    class C:
        def __init__(self, cik, sic):
            self.cik, self.sic, self.name = cik, sic, "X"

    def kind(self, cik, sic, rev, assets, interest):
        import analysis
        inc = pd.DataFrame([{"label": "Revenue", "standard_concept": "Revenue", "concept": "us-gaap_Revenues", "2025-12-31 (FY)": rev},
                            {"label": "Interest expense", "standard_concept": "InterestExpense", "concept": "us-gaap_InterestExpense",
                             "2025-12-31 (FY)": interest}])
        bs = pd.DataFrame([{"label": "Total assets", "standard_concept": "Assets", "concept": "us-gaap_Assets", "2025-12-31": assets}])
        old = analysis._forms, analysis.statements
        analysis._forms = lambda c, forms=None, as_of=None: ["f"]
        analysis.statements = lambda f: {"inc": inc, "bs": bs, "cf": bs}
        try:
            return analysis.financial_kind(self.C(cik, sic))
        finally:
            analysis._forms, analysis.statements = old

    def test_advisory_firm_is_an_operating_company(self):
        self.assertEqual(self.kind(900001, "6282", 2600.0, 4300.0, 0.0), "")       # Houlihan Lokey's shape

    def test_broker_with_a_funded_balance_sheet_is_not(self):
        self.assertEqual(self.kind(900002, "6211", 23900.0, 491000.0, 3750.0), "bank")   # Schwab's shape
        self.assertEqual(self.kind(900003, "6211", 17500.0, 94400.0, 1750.0), "bank")    # Raymond James: interest 10% of revenue

    def test_a_bank_is_never_asked(self):
        self.assertEqual(self.kind(900004, "6021", 100.0, 100.0, 0.0), "bank")

if __name__ == "__main__":
    unittest.main()
