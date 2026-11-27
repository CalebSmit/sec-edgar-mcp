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

    def test_debt_is_not_counted_twice(self):
        # us-gaap LongTermDebt already includes the current portion
        bs = frame(["2026-09-30"], [("us-gaap_LongTermDebtCurrent", "Current portion", "CurrentPortionOfLongTermDebt", [100.0]),
                                    ("us-gaap_LongTermDebt", "Long-term debt", "LongTermDebt", [900.0]),
                                    ("us-gaap_CashAndCashEquivalentsAtCarryingValue", "Cash", "CashAndMarketableSecurities", [50.0])])
        self.assertEqual(analysis.balance_lines(bs, "2026-09-30")["debt"], 900.0)
        split = frame(["2026-09-30"], [("us-gaap_LongTermDebtCurrent", "Current portion", "CurrentPortionOfLongTermDebt", [100.0]),
                                       ("us-gaap_LongTermDebtNoncurrent", "Long-term debt", "LongTermDebt", [800.0])])
        self.assertEqual(analysis.balance_lines(split, "2026-09-30")["debt"], 900.0)

    def test_other_items_names_a_charge_that_is_gone_and_reconciles(self):
        prev = {"between": {"x_Impairment": ("Impairment charges", 370e6), "x_Eng": ("Engineering", 460e6)},
                "lines": {"gross_profit": 2500e6, "ebit": 100e6, "sga": 1310e6, "rnd": 0}}
        now = {"between": {"x_Eng": ("Engineering", 527e6)},
               "lines": {"gross_profit": 2530e6, "ebit": 570e6, "sga": 1300e6, "rnd": 0}}
        out = analysis.other_items(prev, now)
        self.assertTrue(out[0].startswith("Impairment charges: 370.0 -> none"))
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


if __name__ == "__main__":
    unittest.main()
