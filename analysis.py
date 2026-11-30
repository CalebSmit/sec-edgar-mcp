"""Comp-set analysis: why EBITDA margin and enterprise value moved over the past year.

Both start from a *snapshot* of one company at one filing: LTM income and cash
flow lines, the balance sheet, and shares outstanding from the cover page. The
latest snapshot is compared with the one a year earlier (the filing for the
same fiscal period). Everything comes from the company's own XBRL statements,
matched by each line's standardized concept, and every snapshot names the
filings it used.

LTM from a 10-Q = the fiscal year in the 10-K before it + this year's YTD - last
year's YTD. From a 10-K, LTM is the fiscal year.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import math
import re
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone

import threading
from collections import OrderedDict

import tools
from tools import UserError, is_num, md_table, money, parsed

COMBINED_DA = ("DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "DepreciationAmortizationAndAccretionNet",
               "DepreciationAmortizationAndOther")


# ---------- reading lines out of one statement column ----------
def _frame(statement):
    df = statement.to_dataframe()
    if "dimension" in df.columns:
        df = df[~df["dimension"].astype(bool)]
    if "abstract" in df.columns:
        df = df[~df["abstract"].astype(bool)]
    return df


def _col(df, kind: str):
    cols = [c for c in df.columns if str(c).endswith(f"({kind})")]
    if kind == "YTD" and len(cols) < 2:   # a first-quarter 10-Q: the quarter is the year to date
        cols = [c for c in df.columns if re.search(r"\(Q\d\)$", str(c))]
    return cols


def _std(df, col, std: str, biggest=True):
    rows = [(r[col], r) for _, r in df.iterrows() if r.get("standard_concept") == std and is_num(r.get(col))]
    if not rows:
        return None
    return max(rows, key=lambda x: abs(x[0]))[0] if biggest else rows[0][0]


def _concept(df, col, *names):
    for _, r in df.iterrows():
        if any(str(r["concept"]).endswith("_" + n) for n in names) and is_num(r.get(col)):
            return r[col]
    return None


def orientation(df, col) -> float:
    """+1 if this statement shows costs as positive numbers, -1 if as negative.

    Filers differ: Caterpillar's 10-K shows cost of goods sold as 44,752, Terex's 10-Q as -5,083.
    Everything here works in "costs positive", so a negative cost-of-revenue or SG&A line flips
    the statement's cost lines. (Before this, Terex's SG&A came out with the wrong sign.)
    """
    for std in ("CostOfGoodsAndServicesSold", "SellingGeneralAndAdminExpenses", "CostsSubtotal"):
        v = _std(df, col, std)
        if is_num(v) and v != 0:
            return -1.0 if v < 0 else 1.0
    return 1.0


def income_lines(df, col) -> dict:
    L = _income_lines(df, col)
    _pretax_fallback(L, df, col)
    if not is_num(L.get("interest")):
        # interest expense under a company's own concept (TotalEnergies' tot_InterestExpenseNetOfHedgeIneffectiveness):
        # without it a filer with no operating income line had no EBIT at all
        for _, r in df.iterrows():
            name = str(r["concept"]).split("_")[-1]
            # (PACCAR: pcar_InterestAndOtherBorrowingExpense)
            if (name.startswith("InterestExpense") or re.fullmatch(r"Interest(And\w+)?(Borrowing|Debt)\w*Expenses?", name))                     and "Income" not in name and is_num(r.get(col)):
                L["interest"] = abs(r.get(col))
                break
    # A company with no operating income line (Thor Industries: gross profit, SG&A, amortization, then
    # "Interest expense, net" and "Other income, net" straight to pretax). Its net interest line maps to
    # NetInterestIncome, not InterestExpense, so no EBIT could be built and its EBITDA was blank; and pretax +
    # interest alone would have counted $78M of other income as operating. Both lines are kept, signed.
    L["net_interest_exp"], L["other_nonop_income"], L["interest_noted"] = None, None, 0.0
    # the net interest line always (interest coverage uses it); other non-operating income only without an operating income line
    for _, r in df.iterrows():
        name, v, lab = str(r["concept"]).split("_")[-1], r.get(col), str(r.get("label", ""))
        if not is_num(v) or lab.strip().lower().startswith("total"):
            continue
        if name in ("InterestIncomeExpenseNet", "InterestIncomeExpenseNonoperatingNet", "InterestRevenueExpenseNet") \
                and L["net_interest_exp"] is None:
            L["net_interest_exp"] = _net_interest(lab, v, L.get("op_income"), L.get("pretax"))
        elif not is_num(L.get("op_income")) and (
                r.get("standard_concept") in ("NonoperatingIncomeExpense", "LossOnDebtExtinguishment")
                or name in ("OtherNonoperatingIncomeExpense", "NonoperatingIncomeExpense", "OtherNonoperatingIncome",
                            "OtherNonoperatingExpense")):
            # every non-operating line the statement shows, not only "other income": Honeywell's nine months
            # held a gain on deconsolidating a subsidiary that put its EBITDA margin at 59%
            amt = _income_amount(lab, v)
            if amt:
                L["other_nonop_income"] = (L["other_nonop_income"] or 0.0) + amt
    if not is_num(L.get("op_income")) and not is_num(L.get("interest")) and not is_num(L.get("net_interest_exp")):
        by = _note_values(df, col)
        hit = next((by[n][1] for n in INTEREST_NOTE if n in by), None)
        if is_num(hit):
            L["interest"], L["interest_noted"] = abs(hit), 1.0
    # one interest figure per period for coverage: gross where the statement shows it, else net. Molson Coors'
    # 10-K shows gross interest and its 10-Q only net, so neither line alone could make an LTM.
    L["interest_eff"] = L["interest"] if is_num(L.get("interest")) else (
        L["net_interest_exp"] if is_num(L.get("net_interest_exp")) and L["net_interest_exp"] > 0 else None)
    L["no_interest_anywhere"] = 1.0 if not is_num(L.get("op_income")) and not is_num(L.get("interest"))         and not is_num(L.get("net_interest_exp")) and getattr(df, "attrs", {}).get("accession") else 0.0
    if not is_num(L.get("revenue")):
        # The top line under the company's own concept, which no standard concept covers: Exxon's
        # xom_SalesAndOtherOperatingRevenueIncludingSalesBasedTax left its revenue, growth and margins blank
        # in every period before 2018. The first such row near the top of the statement, by its caption.
        for n, (_, r) in enumerate(df.iterrows()):
            if n >= 4:
                break
            lab = str(r.get("label", "")).strip()
            if is_num(r.get(col)) and r.get(col) > 0 and str(r.get("standard_concept")) in ("", "nan", "None") and \
                    re.match(r"(?i)(total )?(net )?(sales|revenues?)\b", lab) and not re.search(r"(?i)cost|tax(es)?$", lab):
                L["revenue"] = r.get(col)
                break
    if not is_num(L.get("revenue")):
        # Novartis shows net sales and other revenues with no total and no standard mapping: gross profit +
        # cost of sales is the total (42,975 + 13,699 = 56,674 = 54,532 + 2,142)
        gp = L.get("gross_profit") if is_num(L.get("gross_profit")) else _std(df, col, "GrossProfit")
        if is_num(gp) and is_num(L.get("cogs")):
            L["revenue"] = gp + L["cogs"]
    # Discontinued operations (zero when there are none, so LTM arithmetic works across periods). Middleby's
    # net income of $3M for a quarter held a $129M loss from discontinued operations: P/E uses continuing.
    disc = _concept(df, col, "IncomeLossFromDiscontinuedOperationsNetOfTaxAttributableToReportingEntity",
                    "IncomeLossFromDiscontinuedOperationsNetOfTax", "DiscontinuedOperationIncomeLossFromDiscontinuedOperationNetOfTax",
                    "ProfitLossFromDiscontinuedOperations")
    if not is_num(disc):
        disc = _std(df, col, "DiscontinuedOperations", biggest=False)
    L["disc_ops"] = disc if is_num(disc) else 0.0
    tox = next((abs(r.get(col)) for _, r in df.iterrows() if is_num(r.get(col)) and (
        str(r["concept"]).split("_")[-1] in ("CostsAndExpenses", "OperatingExpenses", "OperatingCostsAndExpenses")
        or r.get("standard_concept") in ("TotalOperatingExpenses", "CostsSubtotal"))
        and re.match(r"(?i)total (operating )?(costs|expenses)", str(r.get("label", "")))), None)
    L["total_opex"] = tox
    eq = _std(df, col, "EquityMethodInvestmentIncome", biggest=False)
    L["equity_income"] = eq if is_num(eq) else 0.0      # zero when there is none, so LTM arithmetic works
    L["net_income_cont"] = L["net_income"] - L["disc_ops"] if is_num(L.get("net_income")) else None
    return L


def _expense_positive(label: str, default: bool) -> bool:
    """Does a positive number on this line mean an expense? Read from the caption, as a person does:
    "Interest expense, net" yes; "Other income (expense), net" no; "Other (income) expense" yes."""
    lab = label.lower()
    if re.search(r"\((income|gain)s?\)", lab):
        return True
    if re.search(r"\((expense|loss)(es)?\)", lab):
        return False
    i, e = lab.find("income"), lab.find("expense")
    if i >= 0 and (e < 0 or i < e):
        return False
    if e >= 0:
        return True
    return default


def _income_amount(label: str, v: float) -> float:
    """A non-operating line as an amount of income (negative = expense), read from its caption.
    "Other (income) expense" -389 is income of 389; "Other income (expense), net" -40 an expense of 40;
    "Gain on deconsolidation" is income and "Loss on debt extinguishment" an expense whatever sign they are
    printed with (a single-step statement lists losses as positive costs, a multi-step one as negatives)."""
    lab = label.lower()
    if re.search(r"\((income|gain)s?\)", lab):
        return -v
    if re.search(r"\((expense|loss|charge)(es|s)?\)", lab):
        return v
    inc_w = re.search(r"income|gain", lab)
    exp_w = re.search(r"expense|loss|charge|cost|impairment", lab)
    if exp_w and not inc_w:
        return -abs(v)
    if inc_w and not exp_w and "gain" in lab and "income" not in lab:
        return abs(v)
    return v


def _net_interest(label: str, v: float, op, pretax) -> float:
    """Net interest expense (positive = expense) from a net interest line. Captions and signs do not agree
    across filers: Ferguson shows "Interest expense, net" as -64, Wesco the standard caption "Interest Income
    (Expense), Nonoperating, Net" as +94, and both are expenses. Where operating and pretax income are both
    on the statement the arithmetic decides (pretax = operating income - net interest expense, nearly);
    otherwise the caption."""
    lab = label.lower()
    i_, e_ = lab.find("income"), lab.find("expense")
    if e_ >= 0 and i_ < 0:
        return abs(v)            # "Interest expense, net": an expense whatever sign it is printed with
    if is_num(op) and is_num(pretax) and v:
        # only when it settles it: Constellation's pretax income was above its operating income because of
        # an investee's gains, and the arithmetic alone called its interest expense income
        as_exp, as_inc = abs((op - abs(v)) - pretax), abs((op + abs(v)) - pretax)
        if min(as_exp, as_inc) <= 0.5 * abs(v):
            return abs(v) if as_exp <= as_inc else -abs(v)
    if re.search(r"\((income|gain)s?\)", lab):
        return v
    if re.search(r"\((expense|loss)(es)?\)", lab):
        return -v
    i, e = lab.find("income"), lab.find("expense")
    if e >= 0 and (i < 0 or e < i):
        return abs(v)            # "Interest expense, net", whatever sign it is printed with
    return -v


def built_ebit(L: dict) -> tuple[float | None, str]:
    """EBIT: operating income as reported; without that line, pretax income + interest expense, less other
    non-operating income when the statement shows it as its own line. The note says which."""
    if is_num(L.get("op_income")):
        return L["op_income"], ""
    p = L.get("pretax")
    i = L.get("interest") if is_num(L.get("interest")) else L.get("net_interest_exp")
    if not is_num(p) and is_num(L.get("revenue")) and is_num(L.get("total_opex")) and 0 < L["total_opex"] < 3 * L["revenue"]:
        # CubeSmart: revenues, total operating expenses, then other items straight to net income. No operating
        # income or pretax line, so it had no EBITDA at all.
        return L["revenue"] - L["total_opex"], "no operating income line: EBIT = revenue - total operating expenses"
    if is_num(p) and not is_num(i) and L.get("no_interest_anywhere"):
        # Chevron in 2012 capitalized all its interest: no interest line on the statement or in the notes
        o = L.get("other_nonop_income")
        return p - (o if is_num(o) else 0.0), ("no operating income line and no interest expense anywhere in the filing: "
                                               "EBIT = pretax income" + (" - other non-operating income (expense)" if is_num(o) and o else "")
                                               + " (any interest is still deducted)")
    if not is_num(p) or not is_num(i):
        return None, ""
    src = " (interest as tagged in the notes: the income statement has no interest line)" if L.get("interest_noted") else ""
    if is_num(L.get("other_nonop_income")) and L["other_nonop_income"]:
        return p + i - L["other_nonop_income"], ("no operating income line: EBIT = pretax income + interest expense "
                                                  "- other non-operating income (expense)" + src)
    return p + i, "no operating income line: EBIT = pretax income + interest expense" + src


def revenue_line(df, col):
    """Revenue: the largest line under the standard concept, except where the statement goes on to deduct
    excise taxes. Brewers, distillers, tobacco and fuel show "Sales", "Excise taxes", "Net sales": the
    multiples and margins belong on net sales (Molson Coors 2019: 13,270 gross against 10,741 net)."""
    rows = [(i, r) for i, (_, r) in enumerate(df.iterrows()) if r.get("standard_concept") == "Revenue" and is_num(r.get(col))]
    if not rows:
        return None
    top = max(rows, key=lambda x: abs(x[1][col]))
    excise = [i for i, (_, r) in enumerate(df.iterrows()) if is_num(r.get(col)) and
              (str(r["concept"]).endswith("ExciseAndSalesTaxes") or re.search(r"(?i)excise tax", str(r.get("label", ""))))]
    if excise:
        after = [r for i, r in rows if i > excise[0] and 0 < r[col] < top[1][col]]
        if after:
            return after[0][col]
    return top[1][col]


def _income_lines(df, col) -> dict:
    cost = lambda v: abs(v) if is_num(v) else None
    return {"revenue": revenue_line(df, col),
            "cogs": cost(_std(df, col, "CostOfGoodsAndServicesSold")),
            "gross_profit": _concept(df, col, "GrossProfit"),
            "sga": cost(_std(df, col, "SellingGeneralAndAdminExpenses")),
            "rnd": cost(_std(df, col, "ResearchAndDevelopmentExpenses")),
            # IFRS names it ProfitLossFromOperatingActivities; its standard concept is the same as US GAAP's.
            "op_income": _concept(df, col, "OperatingIncomeLoss", "ProfitLossFromOperatingActivities"),
            "pretax": _std(df, col, "PretaxIncomeLoss"),
            # IFRS often leaves interest expense unmapped (Novartis' ifrs-full_InterestExpense, Toyota's finance cost)
            "interest": cost(_std(df, col, "InterestExpense", biggest=False)) or
                        cost(_concept(df, col, "InterestExpense", "FinanceCosts", "InterestExpenseNonoperating", "InterestExpenseDebt")),
            "net_income": net_income(df, col)}


NET_INCOME_CONCEPTS = ("NetIncomeLossAvailableToCommonStockholdersBasic", "NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent")


def common_ltm(concepts, fy, cur, pri):
    """FY + current YTD - prior YTD on one concept present in all three columns. Picking the concept in each
    column separately mixed lines: a 10-K tagging income available to common and a 10-Q only net income gave
    Sun Communities an LTM of the wrong sign."""
    for name in concepts:
        vals = [_concept(df, col, name) for df, col in (fy, cur, pri)]
        if all(is_num(v) for v in vals):
            return vals[0] + vals[1] - vals[2]
    return None


def net_income(df, col):
    """Net income to the parent's shareholders. The exact concept first: Intuit's pretax line is tagged
    IncomeLossAttributableToParent, which maps to the same standard concept as net income, and taking the
    first such row put its net income at 6,017 instead of 4,566."""
    # to common shareholders first: a bank's preferred dividends come before the common's P/E (Fifth Third)
    v = _concept(df, col, "NetIncomeLossAvailableToCommonStockholdersBasic", "NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent")
    if is_num(v):
        return v
    return next((v for v in (_std(df, col, k, biggest=False) for k in
                             ("NetIncomeToCommonShareholders", "NetIncome", "ProfitLoss")) if is_num(v)), None)


def _pretax_fallback(L: dict, df, col) -> None:
    """No pretax line under its standard concept (Intuit): net income + income tax expense."""
    if not is_num(L.get("pretax")):
        tax = _std(df, col, "IncomeTaxes")
        if is_num(L.get("net_income")) and is_num(tax):
            L["pretax"] = L["net_income"] + abs(tax)


def da_line(df, col) -> tuple[float | None, str]:
    """D&A from the cash flow statement, and which line(s) it is.

    A combined D&A line is used alone. Otherwise depreciation and amortization
    of intangibles are added (AGCO reports them separately; taking depreciation
    alone understated its D&A). Last resort: the first line labelled with both
    words, named in the notes so the analyst can check it.
    """
    # Depreciation the company splits under its own concepts: PACCAR's "Equipment on operating leases and
    # other" (pcar_DepreciationAndAmortizationOfOtherAssets, $308M) sits beside the PP&E line and was left
    # out, understating D&A by half.
    own = [(r[col], str(r.get("label"))) for _, r in df.iterrows() if is_num(r.get(col))
           and str(r.get("standard_concept")) in ("", "nan", "None")
           and re.match(r"Depreciation(And|On|Of|Depletion)", str(r["concept"]).split("_")[-1])
           and not str(r["concept"]).startswith("us-gaap")
           and not re.search(r"(?i)^total|accumulated|financing|debt|discount", str(r.get("label", "")))]
    # Depreciation plus amortization when depreciation is its own line. The DepreciationAmortizationCF
    # standard concept is SAP's combined IFRS line but also Flowserve's and Xylem's amortization-only
    # line ("Amortization", AdjustmentForAmortization): taking it alone dropped their depreciation
    # ($79M and $267M) and understated EBITDA.
    dep = [(r[col], str(r.get("label"))) for _, r in df.iterrows()
           if r.get("standard_concept") == "DepreciationExpense" and is_num(r.get(col))]
    amort = [(r[col], str(r.get("label"))) for _, r in df.iterrows() if is_num(r.get(col)) and (
             r.get("standard_concept") == "AmortizationOfIntangibles" or
             (r.get("standard_concept") == "DepreciationAmortizationCF" and not re.search(r"(?i)deprec", str(r.get("label")) + str(r["concept"]))) or
             # intangibles amortization under the company's own or an unmapped concept: TransDigm's tdg_... ($254M)
             # and O-I's AmortizationOfDeferredCharges ($88M) were left out of D&A
             # and Brown & Brown's bare "Amortization" ($453M, bro_AdjustmentForAmortization...) and Aon's
             # "Amortization and impairment of intangible assets" ($686M): for acquisitive brokers the missing
             # line understated EBITDA by a fifth and put the comp set on two different bases.
             (str(r.get("standard_concept")) in ("", "nan", "None")
              and (re.search(r"(?i)^amortization( and impairment)? of (acquired |purchased |other |identifiable )?intangible", str(r.get("label", "")))
                   or re.fullmatch(r"(?i)\s*amortization( expense)?\s*", str(r.get("label", "")))
                   or re.search(r"Amortization\w*Intangible", str(r["concept"]).split("_")[-1]))
              and not re.search(r"(?i)financing|debt|lease|right.of.use|non-cash|premium|discount|contract|compensation|securit|film|content"
                                + ("" if re.search(r"(?i)intangible", str(r.get("label", ""))) else "|deferred"),
                                str(r.get("label", "")))))]      # (J&J Snack Foods: "Amortization of intangibles and deferred costs")
    for _, r in df.iterrows():
        if any(str(r["concept"]).endswith("_" + n) for n in COMBINED_DA) and is_num(r.get(col)):
            parts = [(r[col], str(r.get("label")))] + own
            # a combined line that covers fixed assets only, with intangibles amortization beside it (Marsh:
            # "Depreciation and amortization of fixed assets and capitalized software" + "Amortization of intangible assets")
            if re.search(r"(?i)fixed assets|property|equipment|software", str(r.get("label"))) and not re.search(r"(?i)intangible", str(r.get("label"))):
                parts += [a for a in amort if a[1] != str(r.get("label"))]
            return abs(sum(v for v, _ in parts)), " + ".join(lab for _, lab in parts)
    if dep:
        parts = dep + own + amort
        return abs(sum(v for v, _ in parts)), " + ".join(lab for _, lab in parts)
    for _, r in df.iterrows():      # IFRS filers: one combined D&A line under its own standard concept
        if r.get("standard_concept") == "DepreciationAmortizationCF" and is_num(r.get(col)) and \
                re.search(r"(?i)deprec", str(r.get("label")) + str(r["concept"])):
            return abs(r[col]), str(r.get("label"))
    for _, r in df.iterrows():      # a line labelled with both words, before settling for amortization alone
        lab = str(r.get("label", ""))   # (Northwest Pipe's D&A came out as its intangibles amortization only)
        if re.search(r"depreciation", lab, re.I) and re.search(r"amorti", lab, re.I) and is_num(r.get(col)):
            return abs(r[col]), lab
    deps = [(r[col], str(r.get("label"))) for _, r in df.iterrows()
            if re.search(r"(?i)^depreciation", str(r.get("label", ""))) and is_num(r.get(col))]
    if deps:
        parts = deps + amort
        return abs(sum(v for v, _ in parts)), " + ".join(lab for _, lab in parts)
    noted = da_from_notes(df, col)
    if noted[0] is not None:
        return noted
    if amort:
        return abs(sum(v for v, _ in amort)), " + ".join(lab for _, lab in amort) + " (amortization only: no depreciation line found)"
    return None, ""


COMBINED_DEBT = ("DebtAndCapitalLeaseObligations", "DebtLongtermAndShorttermCombinedAmount",
                 "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities", "DebtInstrumentCarryingAmount")
DEBT_PARTS = ("ShortTermBorrowings", "CommercialPaper", "DebtCurrent", "LongTermDebtCurrent", "LongTermDebtNoncurrent",
              "LongTermDebtAndCapitalLeaseObligationsCurrent", "LongTermDebtAndCapitalLeaseObligations", "NotesPayable",
              "OtherLongTermDebtNoncurrent", "SeniorNotes", "ConvertibleNotesPayable", "SecuredDebt", "UnsecuredDebt")


def balance_lines(df, col) -> dict:
    # ConvertibleDebtNonCurrent is its own standard concept: Weibo's $324M of convertible senior notes sat
    # beside its senior notes and loans and were left out of debt and EV.
    debt_stds = {"ShortTermDebt", "CurrentPortionOfLongTermDebt", "LongTermDebt", "ConvertibleDebtNonCurrent"}

    def leases_only(r):
        # Lease liabilities mapped as debt: Watsco's "Current portion of lease liabilities" (operating leases)
        # was its whole "debt". Finance leases are debt-like and stay; other lease lines are left out (EV here
        # excludes operating leases).
        # The caption decides before the concept: Watsco's "Current portion of lease liabilities" ($117M, mostly
        # operating leases) and Boston Beer's "Current lease liabilities" are tagged with capital-lease concepts,
        # and the concept name alone let them through as debt (a simulated analyst caught both, 2026-11-28).
        cap = str(r.get("label", ""))
        if re.search(r"(?i)lease", cap):
            return not re.search(r"(?i)finance lease|capital lease|financing lease|debt|borrowing|notes? payable", cap)
        lab = cap + " " + str(r["concept"])
        return bool(re.search(r"(?i)lease", lab)) and not re.search(r"(?i)FinanceLease|CapitalLease", lab)

    rows_ = [r for _, r in df.iterrows()]

    def lease_total(i) -> bool:
        """A "Total ..." line that only adds up lease lines above it (Watsco's "Total long-term obligations" =
        operating + finance lease liabilities): not a debt total."""
        v = rows_[i].get(col)
        if not is_num(v) or not v:
            return False
        acc, parts = 0.0, []
        for j in range(i - 1, max(i - 5, -1), -1):
            if not is_num(rows_[j].get(col)):
                break
            acc += rows_[j][col]
            parts.append(rows_[j])
            if abs(acc - v) <= 0.005 * abs(v):
                # every part a lease line, or any part an operating lease (Watsco in 2023: borrowings 15.4 +
                # operating leases 276.9 + finance leases 12.2 = "Total long-term obligations" 304.5): the
                # total is not debt, its non-lease parts are
                return all(re.search(r"(?i)lease", str(x.get("label", ""))) for x in parts) or any(leases_only(x) for x in parts)
        return False
    lease_totals = {id(rows_[i]) for i in range(len(rows_))
                    if str(rows_[i].get("label", "")).strip().lower().startswith("total") and rows_[i].get("standard_concept") in debt_stds
                    and lease_total(i)}

    def total(stds):
        seen, vals, labs = set(), [], []
        # a "Total ..." line under a standard concept replaces its parts (AEP's "Total Short-term Debt" had been
        # added to the short-term lines it totals)
        totals = {r.get("standard_concept") for r in rows_ if id(r) not in lease_totals
                  and str(r.get("label", "")).strip().lower().startswith("total") and r.get("standard_concept") in stds}
        for r in rows_:
            if id(r) in lease_totals:
                continue
            if set(stds) & debt_stds and r.get("standard_concept") in debt_stds and leases_only(r):
                continue
            if r.get("standard_concept") in totals and not str(r.get("label", "")).strip().lower().startswith("total"):
                continue
            if r.get("standard_concept") in stds and r["concept"] not in seen and is_num(r.get(col)):
                seen.add(r["concept"])
                vals.append(r[col])
                labs.append(str(r.get("label")))
        return (sum(vals) if vals else None), labs
    # us-gaap LongTermDebt (unlike LongTermDebtNoncurrent) already includes the current portion:
    # when it is the long-term line, the current portion is not added again.
    lt_total = any(str(r["concept"]).endswith("_LongTermDebt") and r.get("standard_concept") == "LongTermDebt" for _, r in df.iterrows())
    if lt_total:
        # ...unless the filer uses it for the noncurrent line: Xcel shows "Current portion of long-term debt"
        # among current liabilities and us-gaap:LongTermDebt below the current liabilities total, and its
        # fiscal-year debt came out 501 short.
        idx = {id(r): i for i, r in enumerate(rows_)}
        tot = next((i for i, r in enumerate(rows_) if r.get("standard_concept") == "CurrentLiabilitiesTotal"), None)
        ltd = next((idx[id(r)] for r in rows_ if str(r["concept"]).endswith("_LongTermDebt") and r.get("standard_concept") == "LongTermDebt"), None)
        cur = next((idx[id(r)] for r in rows_ if r.get("standard_concept") == "CurrentPortionOfLongTermDebt" and is_num(r.get(col))), None)
        if tot is not None and ltd is not None and cur is not None and cur < tot < ltd:
            lt_total = False
    debt, dl = total(("ShortTermDebt", "LongTermDebt", "ConvertibleDebtNonCurrent") if lt_total
                     else ("ShortTermDebt", "CurrentPortionOfLongTermDebt", "LongTermDebt", "ConvertibleDebtNonCurrent"))
    # UK-style balance sheets print liabilities as negative numbers (Diageo, AstraZeneca): debt read as -19,062
    # and EV subtracted it. Liability lines are taken as amounts.
    liab_neg = any(r.get("standard_concept") in ("Liabilities", "CurrentLiabilitiesTotal", "NonCurrentLiabilitiesTotal")
                   and is_num(r.get(col)) and r.get(col) < 0 for _, r in df.iterrows())
    if is_num(debt) and liab_neg:
        debt = abs(debt)
    if not lt_total:
        # Debt lines the standard mapping leaves out, added to those it found: Aebi Schmidt's term loans
        # ($488M) are its own concept, aebi_LongTermDebtExcludingCurrentMaturitiesAndLoansPayable, and only
        # its current portion and shareholder loans ($101M) were counted, understating EV by about $490M.
        extra = [(r.get(col), str(r.get("label"))) for _, r in df.iterrows()
                 if str(r.get("standard_concept")) in ("", "nan", "None") and is_num(r.get(col)) and (r.get(col) > 0 or liab_neg)
                 and re.search(r"(LongTermDebt|Borrowings|NotesPayable|LoansPayable|SeniorNotes|TermLoan|CreditFacility|"
                               r"ConvertibleNotes|DebtNoncurrent|DebtCurrent|CommercialPaper|BankLoans?|Lines? ?OfCredit|"
                               r"RevolvingCredit|Debentures|ShortTermDebt|MortgagesPayable|MortgageNotes|TermNotes)",
                               str(r["concept"]).split("_")[-1])   # (PACCAR's pcar_CommercialPaperAndBankLoans, $4.6B)
                 # ("other" as in OtherLiabilities, not Dream Finders' dfh_LineOfCreditFacilityAndOtherDebt, $1.2B)
                 and not re.search(r"(?i)interest|issuance|repayment|proceeds|capitalized|liabilit|other(?!\w*(debt|borrowings|notes|loans))|floorplan|floor_plan|assets", str(r["concept"]))
                 # an asset with "Borrowings" in its name (Sun Communities' collateralized receivables) is not debt
                 and not re.search(r"(?i)receivable", str(r.get("label", "")))
                 # Con Edison tags its balance-sheet "LONG-TERM DEBT" line ($26.8B) with the fair-value concept
                 and (not re.search(r"(?i)fairvalue", str(r["concept"])) or re.fullmatch(r"(?i)\s*long-term debt\s*", str(r.get("label", ""))))
                 # a lease line only when it is also debt: Kroger's kr_LongTermDebtAndFinanceLease ($15.2B) had been skipped
                 and (not re.search(r"(?i)lease", str(r["concept"])) or re.search(r"Debt", str(r["concept"]).split("_")[-1]))
                 and not re.search(r"(?i)floor ?plan", str(r.get("label", "")))     # dealers' inventory financing (Titan Machinery): working capital
                 and not str(r.get("label", "")).lower().startswith("total")]
        # (FedEx's "Total other long-term liabilities" was taken for debt and doubled its debt to $50.8B)
        if extra:
            debt = (debt or 0) + sum(abs(v) for v, _ in extra)
            dl = dl + [lab + " (not a standard debt concept: check)" for _, lab in extra]
    cash, cl = total(("CashAndMarketableSecurities",))
    if cash is None:
        cash, cl = total(("CashAndCashEquivalents",))
    if len(cl) > 1:
        # United Bancorp lists "Cash and due from banks", "Interest-bearing demand deposits" and then "Cash and
        # cash equivalents", their sum: adding the three gave 140.5 where the filing says 70.2
        whole = [r for r in rows_ if is_num(r.get(col)) and r.get("standard_concept") == "CashAndMarketableSecurities"
                 and re.fullmatch(r"(?i)\s*(total )?cash and cash equivalents\s*", str(r.get("label", "")))]
        if whole:
            cash, cl = whole[0][col], [str(whole[0].get("label"))]
    # Short-term investments and current marketable securities are cash for EV: Watsco's $200M of certificates
    # of deposit and Apple's current marketable securities were left out. Not when the cash line is already a
    # total that includes them (Microsoft's "Total cash, cash equivalents, and short-term investments").
    if is_num(cash) and not any(str(r["concept"]).endswith("CashCashEquivalentsAndShortTermInvestments") and is_num(r.get(col)) for r in rows_):
        sti, sl = total(("ShortTermInvestments",))
        if is_num(sti) and sti > 0:
            cash, cl = cash + sti, cl + sl
    ifrs = any(str(r["concept"]).startswith("ifrs") for r in rows_)
    if debt is None and ifrs:      # IFRS: borrowings, else financial liabilities (which can include leases and derivatives)
        # (only for IFRS statements: a US bank's deposits had matched "interest-bearing" and were listed as debt)
        rows = [(r["concept"], r.get(col), str(r.get("label"))) for _, r in df.iterrows() if is_num(r.get(col))]
        bor = [x for x in rows if re.search(r"_(Current|Noncurrent|Shortterm|Longterm)?Borrowings$|_CurrentPortionOfLongtermBorrowings$", str(x[0]))]
        fin = [x for x in rows if re.search(r"_(Current|Noncurrent)FinancialLiabilities$", str(x[0]))]
        if not bor and not fin:      # Novartis: "Financial debts" under OtherNoncurrentFinancialLiabilities
            fin = [x for x in rows if re.search(r"(?i)financial debt|borrowings|bonds payable|loans payable|interest[- ]bearing", x[2])]
            # (BHP: "Interest bearing liabilities")
        pick_ = bor or fin
        if pick_:
            debt = abs(sum(v for _, v, _ in pick_)) if liab_neg else sum(v for _, v, _ in pick_)
            dl = [lab + (" (IFRS financial liabilities: may include leases and derivatives)" if not bor else "") for _, _, lab in pick_]
    if debt is None:
        # US GAAP lines the standard mapping leaves unmapped. CNH shows one "Debt" line tagged
        # DebtAndCapitalLeaseObligations ($25.5 billion), so its EV had counted no debt at all.
        rows = {str(r["concept"]).split("_")[-1]: (r.get(col), str(r.get("label"))) for _, r in df.iterrows() if is_num(r.get(col))}
        combined = next((k for k in COMBINED_DEBT if k in rows), None)
        if combined:
            debt, dl = rows[combined][0], [rows[combined][1]]
        else:
            parts = [k for k in DEBT_PARTS if k in rows]
            if parts:
                debt, dl = sum(rows[k][0] for k in parts), [rows[k][1] for k in parts]
    nci, nl = total(("MinorityInterestBalance", "TemporaryAndMezzanineFinancing"))
    if is_num(nci) and liab_neg and nci < 0:
        nci = abs(nci)
    pref, pl = total(("PreferredStock",))
    equity = next((v for v in (_std(df, col, k, biggest=False) for k in ("AllEquityBalance", "AllEquityBalanceIncludingMinorityInterest"))
                   if is_num(v)), None)
    goodwill = _std(df, col, "Goodwill")
    intang = _std(df, col, "IntangibleAssets")
    if goodwill is None and intang is None:      # Raymond James: one line, "Goodwill and identifiable intangible assets, net"
        goodwill = _std(df, col, "GoodwillAndIntangiblesNet")
    return {"debt": debt, "cash": cash, "nci": nci, "pref": pref, "equity": equity,
            "tangible_equity": equity - (goodwill or 0) - (intang or 0) if is_num(equity) else None,
            "lines": {"Debt": dl, "Cash": cl, "Noncontrolling interest": nl, "Preferred": pl}}


def _cover_facts(xb) -> list:
    """The parent's share counts on the cover page. A combined filing lists each co-registrant's shares on a
    Legal Entity axis: Alliant Energy's 10-Q carries its own 259.4M shares and the 13.4M and 13.2M of its
    utility subsidiaries, which the parent owns. Adding them put its market cap 10% high and MGE Energy's 46%."""
    try:
        facts = xb.facts.query().by_concept("EntityCommonStockSharesOutstanding").execute()
    except Exception:
        return []
    vals = [f for f in facts if is_num(f.get("numeric_value"))]
    entity = lambda f: bool(f.get("dim_dei_LegalEntityAxis")) or "LegalEntityAxis" in str(f.get("dimension") or "")
    own = [f for f in vals if not entity(f)]
    if own:
        return own
    return [max(vals, key=lambda f: f["numeric_value"])] if vals else []      # every count is a registrant's: the parent's is the largest


def bs_col(bs):
    """The balance sheet's latest date column. Not the first: Twin Disc's 10-K lists the prior year first, and
    its EV was built on a balance sheet a year old (debt 31.4 for 29.8), with nothing to show it."""
    cols = [x for x in bs.columns if tools.PERIOD_COL.match(str(x))]
    return max(cols, key=lambda x: str(x)[:10])


def cover_shares(xb) -> tuple[float | None, str]:
    vals = _cover_facts(xb)
    if not vals:
        return None, ""
    latest = max(str(f.get("period_instant") or "") for f in vals)
    return sum(f["numeric_value"] for f in vals if str(f.get("period_instant") or "") == latest), latest


def share_classes(xb) -> list[tuple[str, float]]:
    """Each class of common stock on the cover page, when there is more than one."""
    vals = _cover_facts(xb)
    if not vals:
        return []
    latest = max(str(f.get("period_instant") or "") for f in vals)
    out = []
    for f in vals:
        if str(f.get("period_instant") or "") == latest:
            full = str(f.get("full_dimension_label") or "")
            m = re.search(r"(?i)class [a-z0-9]+|series [a-z0-9]+|ordinary shares|common stock", full)
            lab = m.group(0) if m else (full.split(": ")[-1] or "Common stock")
            out.append((lab, float(f["numeric_value"])))
    return out if len(out) > 1 else []


# ---------- statements, extracted once per filing ----------
# A parsed XBRL filing holds 50-100 MB; the three statements as tables are a few
# KB. A comp set touches four filings a company, so the tables are kept (by
# accession number: a filing never changes) and the parsed filing is let go.
# Before this, six companies took nine minutes, re-reading filings the
# four-entry parsed-filing cache had already evicted.
_ST: OrderedDict = OrderedDict()
_ST_LOCK = threading.Lock()


# The tables also go to disk, so the next command in the same conversation (margins, then ev, then ratios
# on one comp set) skips the download and parse. Bump the version when what is extracted changes.
STATEMENTS_VERSION = 9      # 7: co-registrants' shares are not added to the parent's; 8: the co-registrants are named


def _disk(key: str):
    import os
    from pathlib import Path
    base = os.environ.get("SEC_CACHE_DIR") or os.path.join(os.environ.get("EDGAR_LOCAL_DATA_DIR") or
                                                           os.path.join(os.path.expanduser("~"), ".edgar"), "mcp-statements")
    try:
        Path(base).mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return Path(base) / f"v{STATEMENTS_VERSION}-{key}.pkl"


def statements(f) -> dict:
    out = _statements(f)
    _FILINGS[f.accession_no] = f
    for k in ("inc", "cf", "bs"):
        if out.get(k) is not None:
            out[k].attrs["accession"] = f.accession_no
    unflip_losses(out.get("inc"))
    return out


def unflip_losses(inc) -> None:
    """Income lines as amounts of income, whatever the caption. A statement that captions a line "Net loss" or
    "Loss from operations" prints the loss as a positive number, and the frame holds it as printed, marked
    preferred_sign -1. Read as it stood, Paramount Gold's net loss of $4.6M was a profit and its operating
    loss a positive EBIT: every loss-making company that words its captions that way had the wrong sign
    (a 250-company random sample against companyfacts found them, 2026-11-28). Done once per frame."""
    if inc is None or inc.attrs.get("losses_signed") or "preferred_sign" not in inc.columns:
        return
    cols = [c for c in inc.columns if tools.PERIOD_COL.match(str(c))]
    for i, r in inc.iterrows():
        name = str(r["concept"]).split("_")[-1]
        # the caption up to "before"/"from", without brackets: "Net Loss Before Other Expense (Income)" is a loss line
        cap = re.split(r"(?i) before | from | attributable | per ", re.sub(r"[(].*?[)]", " ", str(r.get("label", ""))))[0]
        if r.get("preferred_sign") == -1 and re.search(r"IncomeLoss|ProfitLoss", name) and "Comprehensive" not in name                 and "Tax" not in name and re.search(r"(?i)loss", cap) and not re.search(r"(?i)income|earnings|profit|gain", cap):
            for c in cols:
                if is_num(inc.at[i, c]):
                    inc.at[i, c] = -inc.at[i, c]
            inc.at[i, "preferred_sign"] = 1.0      # the number is now as the element defines it
    inc.attrs["losses_signed"] = True


_FILINGS: dict = {}
# D&A tagged in the notes, for a filer whose cash flow statement starts from "cash generated from operations"
# and so shows no D&A line: GSK, Vodafone, Rio Tinto, KT and Masco had no EBITDA at all. In order of preference.
DA_NOTE = ("AdjustmentsForDepreciationAndAmortisationExpense", "DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
           "DepreciationAmortizationAndAccretionNet", "DepreciationAndAmortisationExpense")
DA_NOTE_PAIR = ("AdjustmentsForDepreciationExpense", "AdjustmentsForAmortisationExpense")
# Interest expense tagged in the notes, for an income statement with neither an operating income line nor an
# interest line (Pfizer and Chevron in 2012: interest sat inside "Other deductions-net"), which left no EBIT.
INTEREST_NOTE = ("InterestExpense", "InterestExpenseNonoperating", "InterestAndDebtExpense", "InterestExpenseDebt", "FinanceCosts")


def _da_notes(acc: str) -> list:
    """[concept, start, end, value] for every undimensioned D&A fact in the filing, kept on disk."""
    f = _FILINGS.get(acc)
    if f is None:
        return []

    def make():
        rows = []
        with _PARSE:
            xb = f.xbrl()
            if xb is None:
                return rows
            for x in xb.facts.query().execute():
                name = str(x.get("concept", "")).split(":")[-1].split("_")[-1]
                if name in DA_NOTE + DA_NOTE_PAIR + INTEREST_NOTE and not x.get("is_dimensioned") and x.get("period_start") \
                        and is_num(x.get("numeric_value")):
                    rows.append([name, str(x.get("period_start"))[:10], str(x.get("period_end"))[:10], float(x.get("numeric_value"))])
        return rows
    try:
        return tools.disk_cached("notefacts", acc, make)
    except Exception:
        return []


def _note_values(df, col) -> dict:
    """{concept: (days, value)} for the period of a statement column, from the facts tagged anywhere in the filing."""
    m = re.match(r"(\d{4}-\d\d-\d\d) \((FY|YTD|Q\d)\)", str(col))
    acc = getattr(df, "attrs", {}).get("accession")
    if not m or not acc:
        return {}
    end, kind = date.fromisoformat(m.group(1)), m.group(2)
    by = {}
    for name, ps, pe, v in _da_notes(acc):
        days = (date.fromisoformat(pe) - date.fromisoformat(ps)).days
        if abs((date.fromisoformat(pe) - end).days) > 3:
            continue
        if kind == "FY" and not 350 <= days <= 380:
            continue
        if kind != "FY" and days >= 350:
            continue
        if name not in by or days > by[name][0]:      # year to date: the longest period ending that day
            by[name] = (days, v)
    return by


def da_from_notes(df, col) -> tuple[float | None, str]:
    by = _note_values(df, col)
    for name in DA_NOTE:
        if name in by:
            return abs(by[name][1]), f"{name}, tagged in the notes (no D&A line on the cash flow statement)"
    if all(n in by for n in DA_NOTE_PAIR) and by[DA_NOTE_PAIR[0]][0] == by[DA_NOTE_PAIR[1]][0]:
        return abs(by[DA_NOTE_PAIR[0]][1] + by[DA_NOTE_PAIR[1]][1]), ("depreciation + amortisation adjustments, tagged in the notes "
                                                                      "(no D&A line on the cash flow statement)")
    return None, ""


def _statements(f) -> dict:
    key = f.accession_no
    with _ST_LOCK:
        if key in _ST:
            _ST.move_to_end(key)
            return _ST[key]
    import pickle
    path = _disk(key)
    if path is not None and path.exists():
        try:
            with open(path, "rb") as fh:
                out = pickle.load(fh)      # written by this module below, never a downloaded file
            with _ST_LOCK:
                _ST[key] = out
            return out
        except Exception:
            pass
    out = _extract(f)
    if path is not None:
        try:
            tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
            with open(tmp, "wb") as fh:
                pickle.dump(out, fh)
            tmp.replace(path)
        except Exception:
            pass
    return out


# A parsed XBRL filing takes a few hundred MB while it is being read. Four threads parsing at once took a
# process past 1.2 GB; parsing is mostly CPU under the GIL, so two at a time costs little speed (downloads
# still overlap) and keeps a sandbox's memory in bounds.
_PARSE = threading.Semaphore(int(__import__("os").environ.get("SEC_PARSE_PARALLEL", "2")))


def _extract(f) -> dict:
    key = f.accession_no
    from edgar.financials import Financials
    with _PARSE:
        xb = f.xbrl()
        if xb is None:
            raise UserError(f"The {f.form} filed {f.filing_date} has no XBRL financial data.")
        fin = Financials(xb)
        sts = {"inc": fin.income_statement(), "cf": fin.cash_flow_statement(), "bs": fin.balance_sheet()}
        missing = [{"inc": "income statement", "cf": "cash flow statement", "bs": "balance sheet"}[k] for k, v in sts.items() if v is None]
        if missing:
            raise UserError(f"The {f.form} filed {f.filing_date} has no {' or '.join(missing)} in its XBRL, so it cannot be used "
                            "(an amendment or a short-form filing).")
        out = {k: _frame(v) for k, v in sts.items()}
        # A balance sheet that comes back without the period's own column: Twin Disc's 10-K for June 2026 rendered
        # with June 2025 only, and its EV sat on the year-old balance sheet (debt 31.4 for 29.8) with no sign of
        # it. The filing does tag the period-end balances, so the column is rebuilt from them.
        try:
            pe = str(tools.period(f) or "")[:10]
            have = [str(x)[:10] for x in out["bs"].columns if tools.PERIOD_COL.match(str(x))]
            if pe and have and pe not in have:
                vals = {}
                for x in xb.facts.query().execute():
                    if not x.get("is_dimensioned") and str(x.get("period_instant") or "")[:10] == pe and is_num(x.get("numeric_value")):
                        vals.setdefault(str(x.get("concept", "")).replace(":", "_"), float(x["numeric_value"]))
                col = out["bs"]["concept"].map(vals)
                if col.notna().sum() >= 5:
                    out["bs"].insert(list(out["bs"].columns).index(next(x for x in out["bs"].columns if tools.PERIOD_COL.match(str(x)))), pe, col)
                    out["bs_rebuilt"] = pe
        except Exception:
            pass
        out["shares"], out["shares_date"] = cover_shares(xb)
        try:      # a combined filing: the parent and its subsidiary registrants in one document
            out["coregistrants"] = sorted({str(x.get("dimension_member_label") or "") for x in
                                           xb.facts.query().by_concept("EntityCommonStockSharesOutstanding").execute()
                                           if x.get("dim_dei_LegalEntityAxis")} - {""})
        except Exception:
            out["coregistrants"] = []
        out["classes"] = share_classes(xb)
        out["currency"] = tools.currency_of(xb)
        out["bs_shares"] = _std_any(out["bs"], ("SharesOutstanding",)) if out["bs"] is not None else None
        del xb, fin
    import gc
    gc.collect()
    with _ST_LOCK:
        _ST[key] = out
        while len(_ST) > 400:
            _ST.popitem(last=False)
    return out


def _year_before(df, cols):
    """(frame, the YTD column ending about a year before the first), or (frame, None)."""
    if not cols:
        return df, None
    end = datetime.fromisoformat(str(cols[0])[:10])
    for c in cols[1:]:
        if 350 <= (end - datetime.fromisoformat(str(c)[:10])).days <= 380:
            return df, c
    return df, None


def _year_ago_filing(f, all_filings):
    """The 10-Q for the same fiscal period a year before f, if there is one."""
    end = datetime.fromisoformat(tools.period(f))
    cands = [x for x in all_filings if x.form.startswith("10-Q") and tools.period(x)
             and 350 <= (end - datetime.fromisoformat(tools.period(x))).days <= 380]
    return cands[0] if cands else None


def _std_any(df, names):
    for _, r in df.iterrows():
        if any(str(r["concept"]).endswith("_" + n) or r.get("standard_concept") == n for n in names):
            cols = [c for c in df.columns if tools.PERIOD_COL.match(str(c))]
            if cols and is_num(r.get(cols[0])):
                return r[cols[0]]
    return None


# ---------- snapshots ----------
def _forms(c, forms=("10-K", "10-Q", "20-F", "40-F"), as_of: str | None = None):
    """The company's annual and quarterly reports, newest filed first. With as_of, only those filed on or
    before that date: what was known or knowable at a valuation date."""
    out = []
    for form in forms:
        fl = c.get_filings(form=form, amendments=False)      # a 10-K/A often has no statements (Part III only)
        if fl is not None and len(fl):
            items = list(fl.head(60 if as_of else 12))
            if as_of:
                items = [f for f in items if str(f.filing_date) <= as_of][:12]
            out += items
    return sorted(out, key=lambda f: str(f.filing_date), reverse=True)


# A company formed or listed within the year (a SPAC's first 10-K runs from inception): "list index out of
# range" was all the output said.
SHORT_YEAR = ("{name}: the {form} filed {filed} does not cover a full fiscal year (a company formed, listed or "
              "re-organized recently), so no annual or LTM figures can be built from it yet.")


def snapshot(c, f, all_filings) -> dict:
    st = statements(f)
    inc, cfs, bs = st["inc"], st["cf"], st["bs"]
    notes, used = [], [f]
    if f.form.startswith(tools.ANNUAL):
        if not _col(inc, "FY") or not _col(cfs, "FY"):
            raise UserError(SHORT_YEAR.format(name=c.name, form=f.form, filed=f.filing_date))
        icol, ccol = _col(inc, "FY")[0], _col(cfs, "FY")[0]
        lines = income_lines(inc, icol)
        is_rows = [(r["concept"], str(r.get("label")), r.get("standard_concept"), r.get(icol)) for _, r in inc.iterrows()]
        o = orientation(inc, icol)
        vals = {r["concept"]: r.get(icol) for _, r in inc.iterrows()}
        between = {cpt: (lab, charge_signs(inc, o).get(cpt, o) * vals.get(cpt) if is_num(vals.get(cpt)) else 0.0) for cpt, lab in range_rows(inc)}
        lines["da"], da_lab = da_line(cfs, ccol)
        basis = f"FY ended {icol[:10]}"
        prev_k = next((x for x in all_filings if x.form.startswith(tools.ANNUAL) and str(x.filing_date) < str(f.filing_date)), None)
        if prev_k is not None and tools.period(prev_k):
            days = (datetime.fromisoformat(icol[:10]) - datetime.fromisoformat(tools.period(prev_k))).days
            if days >= 369:
                notes.append(f"the fiscal year ended {icol[:10]} has 53 weeks ({days} days): about 2% more revenue than a "
                             "52-week year, which flatters growth against it and weakens growth in the year after")
    else:
        k = next((x for x in all_filings if x.form.startswith(tools.ANNUAL) and x.form.upper() != "10-KT"
                  and str(x.filing_date) < str(f.filing_date)), None)
        if k is None:
            raise UserError(f"{c.name}: no 10-K before the {f.form} of {f.filing_date}, so no LTM.")
        used.append(k)
        kst = statements(k)
        kinc, kcf = kst["inc"], kst["cf"]
        if not _col(kinc, "FY") or not _col(kcf, "FY"):
            raise UserError(SHORT_YEAR.format(name=c.name, form=k.form, filed=k.filing_date))
        kicol, kccol = _col(kinc, "FY")[0], _col(kcf, "FY")[0]
        # The fiscal year as a later 10-K restates it, when it does. Crown Castle put its fiber business into
        # discontinued operations during 2025: its September 2025 10-Q is recast in both columns, its 10-K for
        # 2024 is not, and fiscal year + YTD - prior YTD from those gave an operating loss of 2.9 billion for a
        # year in which it earned 2.1 billion. The 10-K for 2025 shows 2024 on the new basis.
        later = [x for x in all_filings if x.form.startswith(tools.ANNUAL) and x.form.upper() != "10-KT"
                 and str(x.filing_date) > str(f.filing_date)]
        if later:
            try:
                k2 = min(later, key=lambda x: str(x.filing_date))
                st2 = statements(k2)
                c2 = [x for x in _col(st2["inc"], "FY") if str(x)[:10] == str(kicol)[:10]]
                old, new = revenue_line(kinc, kicol), revenue_line(st2["inc"], c2[0]) if c2 else None
                if is_num(old) and is_num(new) and old and abs(new / old - 1) > 0.01:
                    cc2 = [x for x in _col(st2["cf"], "FY") if str(x)[:10] == str(kicol)[:10]]
                    notes.append(f"the fiscal year ended {str(kicol)[:10]} is taken as recast in the {k2.form} filed {k2.filing_date} "
                                 f"(revenue {money(new)}, against {money(old)} as first filed), to match the recast year-to-date columns")
                    kinc, kicol = st2["inc"], c2[0]
                    if cc2:
                        kcf, kccol = st2["cf"], cc2[0]
                    used.append(k2)
            except Exception:
                pass
        qi, qc = _col(inc, "YTD"), _col(cfs, "YTD")
        if not qi or not qc:
            # A first quarter of 16 weeks (Jack in the Box, most restaurant chains; 12 or 13 afterwards) comes
            # with bare dates for column names, neither "(Q1)" nor "(YTD)". In a first quarter the quarter is
            # the year to date, so those columns are it. Only then: later in the year a bare column could be
            # three months. (Jack in the Box had been dropped from a seven-company guideline set.)
            gap1 = (datetime.fromisoformat(tools.period(f)) - datetime.fromisoformat(tools.period(k))).days if tools.period(f) and tools.period(k) else 999
            bare = lambda df: [x for x in df.columns if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(x))]
            if 60 <= gap1 <= 130 and len(bare(inc)) >= 2 and len(bare(cfs)) >= 2:
                qi, qc = bare(inc), bare(cfs)
        if not qi or not qc:
            raise UserError(f"{c.name}: the {f.form} of {f.filing_date} has no year-to-date column, so no LTM.")
        # The year-earlier YTD column, chosen by date: Fortune Brands' 10-Q carries a stray June 2026 YTD column,
        # and "the second YTD column" was taken for the year-earlier one (its LTM revenue came out blank). When
        # the filing has none, the year-earlier 10-Q's own YTD column is used.
        pinc, pi_col = _year_before(inc, qi)
        pcf, pc_col = _year_before(cfs, qc)
        if pi_col is None or pc_col is None:
            ago = _year_ago_filing(f, all_filings)
            if ago is None:
                raise UserError(f"{c.name}: the {f.form} of {f.filing_date} has no prior-year YTD column, and there is no "
                                "10-Q for that period a year earlier, so no LTM.")
            ast_ = statements(ago)
            used.append(ago)
            if pi_col is None:
                pinc, pi_col = ast_["inc"], (_col(ast_["inc"], "YTD") or [None])[0]
            if pc_col is None:
                pcf, pc_col = ast_["cf"], (_col(ast_["cf"], "YTD") or [None])[0]
            notes.append(f"the year-earlier YTD figures come from the {ago.form} filed {ago.filing_date} (as first reported)")
            if pi_col is None or pc_col is None:
                raise UserError(f"{c.name}: no year-earlier YTD column could be found, so no LTM.")
        # The year to date must start where the 10-K's fiscal year ended: about 91 days a quarter. Ferguson
        # moved from a July to a December year-end; its fiscal year to July 2025 + calendar 2026 to June -
        # calendar 2025 to June skipped August to December 2025 and was taken for an LTM.
        qn = next((int(m.group(1)) for x in inc.columns for m in [re.search(r"\(Q(\d)\)$", str(x))] if m), None)
        gap = (datetime.fromisoformat(tools.period(f)) - datetime.fromisoformat(tools.period(k))).days
        if qn and abs(gap - 91 * qn) > 25:
            raise CalendarChange(f"{c.name}: the {f.form} for Q{qn} to {tools.period(f)} does not follow the fiscal year in the "
                                 f"{k.form} to {tools.period(k)} ({gap} days apart): the fiscal calendar changed, so no LTM can "
                                 "be built from these filings")
        fy_i, fy_c = income_lines(kinc, kicol), None
        cur_i, pri_i = income_lines(inc, qi[0]), income_lines(pinc, pi_col)
        lines = {}
        for key in fy_i:
            a, b, x = fy_i[key], cur_i[key], pri_i[key]
            lines[key] = a + b - x if all(is_num(v) for v in (a, b, x)) else None
        kcol = kicol
        ni = common_ltm(NET_INCOME_CONCEPTS, (kinc, kcol), (inc, qi[0]), (pinc, pi_col))
        if ni is not None:
            lines["net_income"] = ni
            lines["net_income_cont"] = ni - (lines.get("disc_ops") or 0)
        elif is_num(lines.get("net_income")):
            notes.append("LTM net income adds lines tagged differently in the 10-K and the 10-Q (no one net income concept "
                         "is in all three columns): check it against the filings before using P/E")
        kmap = {r["concept"]: r.get(kcol) for _, r in kinc.iterrows()}
        is_rows = []
        pmap = {r["concept"]: r.get(pi_col) for _, r in pinc.iterrows()}
        for _, r in inc.iterrows():
            a, b, x = kmap.get(r["concept"]), r.get(qi[0]), pmap.get(r["concept"])
            is_rows.append((r["concept"], str(r.get("label")), r.get("standard_concept"),
                            a + b - x if all(is_num(v) for v in (a, b, x)) else None))
        # A one-off line (an impairment, a loss on a sale) is often in the 10-K's year and absent from
        # this year's 10-Q because there was none this year. Requiring all three columns dropped it, so
        # here a line not presented in a period counts as zero, and lines come from both filings.
        qcur = {r["concept"]: r.get(qi[0]) for _, r in inc.iterrows()}
        qpri = pmap
        z = lambda v: v if is_num(v) else 0.0
        ok_, oq = orientation(kinc, kcol), orientation(inc, qi[0])
        between = {}
        sk, sq = charge_signs(kinc, ok_), charge_signs(inc, oq)
        for cpt, lab in range_rows(kinc) + range_rows(inc):
            between[cpt] = (lab, sk.get(cpt, ok_) * z(kmap.get(cpt)) + sq.get(cpt, oq) * (z(qcur.get(cpt)) - z(qpri.get(cpt))))
        fy_c, fl_lab = da_line(kcf, kccol)
        cur_c, da_lab = da_line(cfs, qc[0])
        pri_c, _ = da_line(pcf, pc_col)
        lines["da"] = fy_c + cur_c - pri_c if all(is_num(v) for v in (fy_c, cur_c, pri_c)) else None
        kprev = next((x for x in all_filings if x.form.startswith(tools.ANNUAL) and str(x.filing_date) < str(k.filing_date)), None)
        if kprev is not None and tools.period(kprev) and tools.period(k):
            days = (datetime.fromisoformat(tools.period(k)) - datetime.fromisoformat(tools.period(kprev))).days
            if days >= 369:
                notes.append(f"the LTM includes the 53-week fiscal year ended {tools.period(k)}: about one extra week of "
                             "revenue, which flatters growth and the comparison with a year earlier")
        basis = f"LTM ended {str(tools.period(f))[:10]}"
    # the fiscal year's lines too: Constellation's 10-Q shows only "Depreciation" and its 10-K also "Impairment
    # and amortization of intangible assets", so the note named one line while the LTM held both
    if not f.form.startswith(tools.ANNUAL) and locals().get("fl_lab") and len(str(locals().get("fl_lab"))) > len(da_lab or ""):
        da_lab = str(locals().get("fl_lab"))
    if da_lab and not re.fullmatch(r"(?i)depreciation,? (depletion )?and amortization", da_lab.strip()):
        notes.append(f'D&A = "{da_lab}"')
    if da_lab and re.search(r"(?i)impairment", da_lab):
        notes.append("the D&A line combines amortization with impairment, which the statement does not split: EBITDA here is "
                     "higher by any impairment inside it (find the amount with footnotes X \"impairment\")")
    # EBIT: operating income as reported; without one, pretax income + interest expense, and say so
    lines["ebit"], ebit_note = built_ebit(lines)
    if ebit_note:
        notes.append(ebit_note)
    if not is_num(lines.get("gross_profit")) and is_num(lines.get("revenue")) and is_num(lines.get("cogs")):
        lines["gross_profit"] = lines["revenue"] - lines["cogs"]
    lines["ebitda"] = lines["ebit"] + lines["da"] if is_num(lines.get("ebit")) and is_num(lines.get("da")) else None
    if not is_num(lines.get("da")):
        notes.append("no D&A line on the cash flow statement, so no EBITDA (it may be inside 'non-cash items': see notes X depreciation)")
    if is_num(lines.get("da")) and is_num(lines.get("revenue")) and lines["revenue"] > 0 and lines["da"] / lines["revenue"] < 0.006:
        notes.append(f"D&A is only {lines['da'] / lines['revenue']:.1%} of revenue: check the cash flow statement before using EBITDA")
    bcol = bs_col(bs)
    if st.get("bs_rebuilt"):
        notes.append(f"the balance sheet at {st['bs_rebuilt']} is taken from the filing's tagged balances (its statement table "
                     "could be read only for the prior year): check debt and cash against the filing")
    elif tools.period(f) and abs((datetime.fromisoformat(str(bcol)[:10]) - datetime.fromisoformat(str(tools.period(f))[:10])).days) > 45:
        notes.append(f"the balance sheet is as of {str(bcol)[:10]}, not the period end {str(tools.period(f))[:10]}: debt, cash "
                     "and EV are of that earlier date")
    if st.get("coregistrants"):
        # MGE Energy's filing is also its utility's: the noncontrolling interest of 160.4 in its EV is tagged for
        # the subsidiary only. Which lines are the parent's cannot be told from the statement alone.
        notes.append("a combined filing with subsidiary registrants (" + ", ".join(st["coregistrants"][:3]) + "): shares are the "
                     "parent's; check that the noncontrolling interest, debt and cash lines used are the parent's too")
    shares, shares_date = st["shares"], st["shares_date"]
    # Cover-page counts are sometimes tagged at the wrong scale (XBRL US rule DQC_0095 exists for it):
    # if the balance sheet's own count disagrees by more than 2x, flag it and use the balance sheet's.
    bsh = st.get("bs_shares")
    if is_num(shares) and is_num(bsh) and bsh > 0 and not 0.5 < shares / bsh < 2:
        notes.append(f"cover-page shares ({shares:,.0f}) disagree with the balance sheet's ({bsh:,.0f}); the balance sheet's are used")
        shares, shares_date = bsh, str(tools.period(f))[:10]
    if st.get("currency", "USD") != "USD":
        notes.append(f"figures in {st['currency']} millions")
    cls = st.get("classes") or []
    if cls:
        parts = ", ".join(f"{lab} {n / 1e6:,.1f}M" for lab, n in cls)
        big, small = max(n for _, n in cls), min(n for _, n in cls)
        # (a small class is usually a founders' or convertible class at one price, as Constellation's Class 1: only
        # a 1,000-fold gap, as between Berkshire's A and B, suggests different prices)
        warn = (" The counts differ by more than 1,000x: check whether the classes trade at one price (Berkshire's A converts "
                "into 1,500 B) before using the market cap.") if small and big / small > 1000 else ""
        notes.append(f"shares are the sum of {len(cls)} classes ({parts}), all at one price.{warn}")
    return {"filing": f, "used": used, "currency": st.get("currency", "USD"), "basis": basis, "is_rows": is_rows, "between": between, "period_end": str(tools.period(f))[:10], "lines": lines,
            "bs": balance_lines(bs, bcol), "bs_date": str(bcol)[:10], "shares": shares, "shares_date": shares_date, "notes": notes}


def an(word: str) -> str:
    if word == "bank":   # SIC 60-62 also holds lenders, broker-dealers and commodity trusts: "is a bank" was wrong for them
        return "a bank, lender or other balance-sheet financial company"
    return ("an " if word[:1].lower() in "aeiou" else "a ") + word


class CalendarChange(UserError):
    """The latest 10-Q does not continue the latest fiscal year: no LTM can be built."""


def latest_snapshot(c, fl) -> dict:
    """The newest snapshot; after a fiscal calendar change, the latest fiscal year instead, with a note."""
    try:
        return snapshot(c, fl[0], fl)
    except CalendarChange as e:
        annual = [f for f in fl if f.form.startswith(tools.ANNUAL) and f.form.upper() != "10-KT"]
        if not annual:
            raise
        s = snapshot(c, annual[0], fl)
        s["notes"].append(str(e).split(": ", 1)[-1] + "; the latest fiscal year is used instead of LTM")
        return s
    except UserError as e:
        # No LTM for another reason (a 10-Q without usable columns, no prior-year column): the latest fiscal
        # year with the reason, never a company silently missing from a multiples table.
        if "LTM" not in str(e):
            raise
        annual = [f for f in fl if f.form.startswith(tools.ANNUAL) and f.form.upper() != "10-KT"]
        if not annual:
            raise
        s = snapshot(c, annual[0], fl)
        s["notes"].append("no LTM could be built (" + str(e).split(": ", 1)[-1].rstrip(".") + "): the latest fiscal year is used, "
                          "which is older than the other companies' periods")
        return s


def financial_kind(c) -> str:
    """'bank' or 'insurer' when EBITDA and EV/EBITDA mean little for the company (SIC 6000-6299 and 6311-6411), else ''.

    For a bank, interest is the cost of its product, so EBIT and EBITDA are not operating measures; debt
    (deposits, borrowings) is its raw material, so EV is not a value of the operations. Brokers and asset
    managers (62xx) are included because their balance sheets carry client funding the same way.
    """
    try:
        sic = int(str(c.sic or "0")[:4])
    except ValueError:
        return ""
    if 6200 <= sic <= 6299:
        # Brokers, advisers and asset managers. Goldman and Schwab fund a balance sheet like a bank; Houlihan
        # Lokey, T. Rowe Price and LPL are service firms valued on EBITDA, and a random sample (2026-11-28)
        # showed the SIC code alone refusing them. The newest annual report decides.
        return "bank" if _balance_sheet_heavy(c) else ""
    if 6000 <= sic <= 6199:
        return "bank"
    if sic == 6798:
        # REITs: an equity REIT is an operating business (Prologis pays 11% of revenue in interest, Realty Income
        # 20%); a mortgage REIT funds a portfolio of loans (Rithm 33%, Starwood 69%) and has no EBITDA to speak of.
        return "bank" if _balance_sheet_heavy(c, assets_x=None, interest_share=0.30) else ""
    # 6324 is managed care (UnitedHealth, Elevance, Cigna): priced on EBITDA and earnings like an operating company
    # 6411 is agents and brokers (Gallagher, Brown & Brown, Aon), priced on EBITDA like any service business
    if 6311 <= sic <= 6399 and sic != 6324:
        return "insurer"
    return ""


_HEAVY: dict = {}


def _balance_sheet_heavy(c, assets_x: float | None = 10.0, interest_share: float = 0.08) -> bool:
    """True when total assets exceed ten times revenue or interest expense exceeds 8% of revenue in the newest
    annual report (Goldman 34x, Schwab 24x, Raymond James 13% interest; T. Rowe 2x and 0%). Unknown counts as
    heavy: refusing EBITDA is the safe mistake."""
    key = int(c.cik)
    if key not in _HEAVY:
        heavy = True
        try:
            annual = [f for f in _forms(c, forms=("10-K", "20-F", "40-F"))][:1]
            if annual:
                st = statements(annual[0])
                icol, bcol = _col(st["inc"], "FY")[0], bs_col(st["bs"])
                L = income_lines(st["inc"], icol)
                rev, assets, interest = L.get("revenue"), _std(st["bs"], bcol, "Assets"), L.get("interest")
                if is_num(rev) and rev > 0 and is_num(assets):
                    heavy = (assets_x is not None and assets > assets_x * rev) or (is_num(interest) and abs(interest) > interest_share * rev)
        except Exception:
            heavy = True
        _HEAVY[key] = heavy
    return _HEAVY[key]


FIN_ADVICE = {"bank": "use price / tangible book, P/E, ROE and ROA, the efficiency ratio and pre-provision net revenue instead "
                      "(financials and history give the lines)",
              "insurer": "use price / book, P/E, ROE, the combined ratio and book value growth instead (financials and facts "
                         "give the lines)"}


def pair(ticker: str, allow_financials: bool = False, as_of: str | None = None) -> tuple:
    """The latest snapshot and the one for the same fiscal period a year earlier."""
    c = tools.company(ticker)
    kind = financial_kind(c)
    if kind and not allow_financials:
        raise UserError(f"{c.name} is {an(kind)} (SIC {c.sic}): EBITDA, EBITDA margin and EV / EBITDA are not meaningful for it; "
                        + FIN_ADVICE[kind] + ".")
    fl = _forms(c, as_of=as_of)
    if not fl:
        raise UserError(f"{c.name} has no 10-K, 10-Q, 20-F or 40-F on EDGAR" + (
            f" filed by {as_of}. If it existed then, it filed under an earlier registrant (Medtronic plc dates from 2015; "
            "before that Medtronic Inc. filed, under another CIK): search the company's name for the other CIK and use that."
            if as_of else
                        ": it does not file financial reports with the SEC (many foreign companies whose shares trade "
                        "over the counter in the US do not), so its figures must come from its own annual report."))
    latest = fl[0]
    end = datetime.fromisoformat(str(tools.period(latest))[:10])
    target = end - timedelta(days=365)
    prior = min((f for f in fl[1:] if tools.period(f)), key=lambda f: abs((datetime.fromisoformat(str(tools.period(f))[:10]) - target).days),
                default=None)
    if prior is None or abs((datetime.fromisoformat(str(tools.period(prior))[:10]) - target).days) > 25:
        # No filing for the same period a year earlier: the fiscal calendar changed (FedEx's quarter now ends
        # 30 September; a year earlier it ended 31 August), or the company is new. An LTM built from year-to-date
        # columns of different lengths would be wrong, so the last two fiscal years are compared instead.
        annual = [f for f in fl if f.form.startswith(tools.ANNUAL)]
        if len(annual) >= 2:
            a0, a1 = annual[0], annual[1]
            gap = (datetime.fromisoformat(tools.period(a0)) - datetime.fromisoformat(tools.period(a1))).days
            if 340 <= gap <= 390:
                now, prev = snapshot(c, a0, fl), snapshot(c, a1, fl)
                near = f" (the nearest is {tools.period(prior)})" if prior is not None else ""
                now["notes"].append(f"no filing for the period a year before {end.date()}{near}, as after a fiscal calendar "
                                    "change: the last two fiscal years are compared instead of LTM")
                return c, now, prev
        raise UserError(f"{c.name}: no filing for the period a year before {end.date()}, and no two consecutive fiscal years "
                        "to compare (a recent listing or a changed fiscal calendar).")
    try:
        now = snapshot(c, latest, fl)
    except CalendarChange as e:
        annual = [f for f in fl if f.form.startswith(tools.ANNUAL) and f.form.upper() != "10-KT"]
        if len(annual) < 2:
            raise
        now, prev = snapshot(c, annual[0], fl), snapshot(c, annual[1], fl)
        now["notes"].append(str(e).split(": ", 1)[-1] + "; the last two fiscal years are compared instead")
        return c, now, prev
    try:
        prev = snapshot(c, prior, fl)
    except UserError as e:
        # Aebi Schmidt listed in 2025: its latest LTM exists (ratios and multiples use it), the year-earlier one
        # needs a 10-K it never filed. Say that, instead of only the low-level reason.
        raise UserError(f"{c.name}: the latest LTM ({now['basis']}) can be built, but not the one a year earlier "
                        f"({e}); a recent listing or merger. Use ratios, multiples and quarters for it.") from None
    _restated(latest, prior, now, prev)
    if now.pop("mixed_basis", None):
        _to_year_to_date(latest, now, prev)
    return c, now, prev


def _to_year_to_date(latest, now, prev) -> None:
    """Compare the year to date with the year to date a year earlier, both as the latest 10-Q shows them.

    After a spin-off or sale during the year (Honeywell, 2026) the 10-Q's two year-to-date columns are on the
    new basis and the last 10-K is on the old one: an LTM built from them holds a quarter of the departed
    business, and its margin means nothing (36% where the quarters run at 15%). The year-to-date pair is the
    one comparison the filings give on one basis. Flows only: balance sheets and shares stay as they were."""
    st = statements(latest)
    inc, cfs = st["inc"], st["cf"]
    qi, qc = _col(inc, "YTD"), _col(cfs, "YTD")
    _, pi = _year_before(inc, qi)
    _, pc = _year_before(cfs, qc)
    if not qi or not qc or pi is None or pc is None:
        return
    months = round((datetime.fromisoformat(str(qi[0])[:10]) - datetime.fromisoformat(tools.period(now["used"][1]))).days / 30.4) \
        if len(now["used"]) > 1 and tools.period(now["used"][1]) else None
    made = []
    for icol, ccol in ((qi[0], qc[0]), (pi, pc)):
        L = income_lines(inc, icol)
        L["da"] = da_line(cfs, ccol)[0]
        L["ebit"], _ = built_ebit(L)
        if not is_num(L.get("gross_profit")) and is_num(L.get("revenue")) and is_num(L.get("cogs")):
            L["gross_profit"] = L["revenue"] - L["cogs"]
        L["ebitda"] = L["ebit"] + L["da"] if is_num(L.get("ebit")) and is_num(L.get("da")) else None
        if not is_num(L.get("revenue")) or not is_num(L.get("ebit")):
            return
        o = orientation(inc, icol)
        vals = {r["concept"]: r.get(icol) for _, r in inc.iterrows()}
        made.append((L, [(r["concept"], str(r.get("label")), r.get("standard_concept"), r.get(icol)) for _, r in inc.iterrows()],
                     {cpt: (lab, charge_signs(inc, o).get(cpt, o) * vals.get(cpt) if is_num(vals.get(cpt)) else 0.0) for cpt, lab in range_rows(inc)}, str(icol)[:10]))
    span = f"{months} months" if months else "year to date"
    for snap, (L, rows, between, end) in zip((now, prev), made):
        snap["lines"], snap["is_rows"], snap["between"] = L, rows, between
        snap["basis"] = f"{span} ended {end}"
    now["notes"] = [n for n in now["notes"] if "as first filed" not in n and "taken as recast" not in n]
    now["notes"].append(f"the company recast its figures during the year (a spin-off, sale or accounting change), so no LTM on one "
                        f"basis can be built until the next 10-K: this compares the {span} to date with the same {span} a year "
                        "earlier, both as the latest 10-Q shows them. Amounts are for that span, not twelve months: do not use "
                        "them for an LTM multiple")


def _recast_annual(latest, prev) -> bool:
    """Replace the year-earlier fiscal year's flows with that year as the latest 10-K presents it."""
    st = statements(latest)
    inc, cfs = st["inc"], st["cf"]
    ic, cc = _col(inc, "FY"), _col(cfs, "FY")
    if len(ic) < 2:
        return False
    icol = ic[1]
    ccol = next((x for x in cc if str(x)[:10] == str(icol)[:10]), None)
    lines = income_lines(inc, icol)
    da = da_line(cfs, ccol)[0] if ccol is not None else None
    lines["da"] = da if is_num(da) else prev["lines"].get("da")      # D&A is rarely recast; keep the filed one if absent
    lines["ebit"], _ = built_ebit(lines)
    if not is_num(lines.get("gross_profit")) and is_num(lines.get("revenue")) and is_num(lines.get("cogs")):
        lines["gross_profit"] = lines["revenue"] - lines["cogs"]
    lines["ebitda"] = lines["ebit"] + lines["da"] if is_num(lines.get("ebit")) and is_num(lines.get("da")) else None
    if not is_num(lines.get("revenue")) or not is_num(lines.get("ebit")):
        return False
    o = orientation(inc, icol)
    vals = {r["concept"]: r.get(icol) for _, r in inc.iterrows()}
    prev["lines"] = lines
    prev["is_rows"] = [(r["concept"], str(r.get("label")), r.get("standard_concept"), r.get(icol)) for _, r in inc.iterrows()]
    prev["between"] = {cpt: (lab, charge_signs(inc, o).get(cpt, o) * vals.get(cpt) if is_num(vals.get(cpt)) else 0.0) for cpt, lab in range_rows(inc)}
    return True


def _restated(latest, prior, now, prev=None) -> None:
    """Flag year-earlier figures that the latest filing shows differently (a spin-off or sale recast as
    discontinued operations, an accounting change). The bridge compares with the year-earlier filing as it
    was filed: Honeywell's year-earlier revenue was 40,670 there and 36,889 recast."""
    try:
        a, b = statements(latest)["inc"], statements(prior)["inc"]
        kind = "FY" if latest.form.startswith(tools.ANNUAL) else "YTD"
        ca, cb = _col(a, kind), _col(b, kind)
        if len(ca) < 2 or not cb:
            return
        recast, orig = _std(a, ca[1], "Revenue"), _std(b, cb[0], "Revenue")
        if is_num(recast) and is_num(orig) and orig and abs(recast / orig - 1) > 0.01 and kind == "FY" and prev is not None \
                and _recast_annual(latest, prev):
            # Griffon sold a business: 2,520 as first filed, 1,795 recast, and the bridge showed revenue down 27%
            now["notes"].append(f"the year-earlier fiscal year is as recast in the latest {latest.form} (revenue {money(recast)}, "
                                f"against {money(orig)} as first filed: discontinued operations or an accounting change), so "
                                "both years are on one basis; its balance sheet is as first filed")
        elif is_num(recast) and is_num(orig) and orig and abs(recast / orig - 1) > 0.01:
            if kind == "YTD" and abs(recast / orig - 1) > 0.05 and not any("taken as recast" in n for n in now["notes"]):
                now["mixed_basis"] = True
            now["notes"].append(f"the latest filing shows the year-earlier {kind} revenue as {money(recast)} against {money(orig)} "
                                "as first filed (recast, e.g. for discontinued operations): the year-earlier column here is as "
                                "first filed, so growth and margin changes mix in the recast. The latest LTM itself adds a fiscal "
                                "year on the old basis to year-to-date columns on the new one until the next 10-K: treat its "
                                "revenue and margins with care, and see quarters for the recast run-rate")
    except Exception:
        pass


def _ratio(lines, key):
    r, v = lines.get("revenue"), lines.get(key)
    return v / r if is_num(r) and r and is_num(v) else None


def bps(x) -> str:
    return "" if x is None else f"{x * 1e4:+,.0f}"


# ---------- MD&A: the sentences where management explains margins ----------
DRIVER = re.compile(r"\b(margin|pric(e|ing)|volume|mix|cost|inflation|tariff|restructur|productivity|currency|foreign exchange|"
                    r"selling, general|SG&A|freight|material|labor|absorption|utilization)", re.I)
DIRECTION = re.compile(r"\b(increas|decreas|higher|lower|improv|declin|unfavorable|favorable|offset|driven|due to|primarily|"
                       r"reflect|partially)", re.I)


def _mdna(f) -> str:
    # item_text follows a cross-reference: Deere's Item 7 is one line pointing to a caption, so its
    # MD&A sentences were missing from the margin bridge.
    key = tools.ITEM_KEYS["mdna"].get(tools.kind_of(f))
    return tools.item_text(f, key) if key else ""


ONE_TIME = re.compile(r"(?i)\b(one-time|non-?recurring|divest|loss(es)? on (the )?(sale|disposal|divestiture|extinguishment)|"
                      r"gain(s)? on (the )?(sale|disposal)|impairment|restructuring|severance|settlement|write-?(down|off)|"
                      r"transaction(-related)? costs|integration costs|acquisition-related costs|litigation)")
AMOUNT = re.compile(r"\$\s?\d[\d,.]*\s*(million|billion|thousand)?|\d[\d,.]*\s*(million|billion)")


def _clip(s: str, max_len: int) -> str:
    """Cut at a word, not inside one: a one-time item's sentence had been cut at "based on our curren [...]"."""
    return s if len(s) <= max_len else s[:max_len].rsplit(" ", 1)[0] + " [...]"


def one_time_sentences(f, limit: int = 4, max_len: int = 600) -> list[str]:
    """MD&A sentences naming a one-time item with an amount: what an analyst may normalize."""
    text = tools._cached("mdna:" + f.accession_no, lambda: _mdna(f))
    out, seen = [], []
    for para in re.split(r"\n\s*\n", text):
        para = " ".join(para.split())
        if len(para) < 80 or re.search(r"(?i)forward-looking|critical accounting", para):
            continue
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", para):
            if len(s) < 50 or not ONE_TIME.search(s) or not AMOUNT.search(s) or len(re.findall(r"\d[\d,.]*", s)) > 6:
                continue      # (more than six numbers: a table row read as a sentence)
            if re.search(r"[─-╿]{3}", s) or sum(ch.isdigit() for ch in s) > 0.2 * len(s):
                continue
            words = set(re.findall(r"[a-z]+", s.lower()))
            if any(len(words & w) / max(1, len(words | w)) > 0.6 for w in seen):
                continue
            seen.append(words)
            out.append(_clip(s, max_len))
            if len(out) >= limit:
                return out
    return out


def acquisitions_paid(snap) -> float | None:
    """Cash paid for acquisitions over the snapshot's period (LTM or fiscal year), from the cash flow statements."""
    try:
        f = snap["filing"]
        cf_ = statements(f)["cf"]
        val = lambda df, col: abs(_std(df, col, "AcquisitionsNet") or 0.0)
        if f.form.startswith(tools.ANNUAL):
            return val(cf_, _col(cf_, "FY")[0])
        k = snap["used"][1]
        kcf = statements(k)["cf"]
        qc = _col(cf_, "YTD")
        return val(kcf, _col(kcf, "FY")[0]) + val(cf_, qc[0]) - val(cf_, qc[1])
    except Exception:
        return None


def driver_sentences(f, limit: int = 5, max_len: int = 420) -> list[str]:
    text = tools._cached("mdna:" + f.accession_no, lambda: _mdna(f))
    scored, seen = [], []
    n = 0
    heading = ""
    for para in re.split(r"\n\s*\n", text):
        para = " ".join(para.split())
        if len(para) < 80:        # headings, page numbers, table fragments
            # A short line without a full stop is a heading: often the segment the next paragraphs are about
            # ("Production & Precision Agriculture"). Deere's "Operating profit decreased..." meant nothing
            # without it.
            if 3 <= len(para) <= 70 and para[:1].isupper() and not para.endswith(".") and re.search(r"[A-Za-z]{3}", para) \
                    and "%" not in para and sum(ch.isdigit() for ch in para) <= 4 \
                    and not re.search(r"(?i)months ended|in millions|^\(?\$|^page|^table of contents", para)                     and not re.search(r"[a-z][A-Z]|[A-Za-z]\d|\d[A-Za-z]|[=—–|]|,$", para) and len(para.split()) <= 9:
                # (table debris read as headings: "FirstSecondThirdFourth", "Depreciation7 7 —", "NMF = Not a meaningful figure")
                heading = para.strip(" :")
            continue
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", para):
            n += 1
            if len(s) < 60 or not DIRECTION.search(s):
                continue
            # table headers and rows that came through as text ("Three Months Ended ... % Change ──────")
            if re.search(r"[─-╿]{3}", s) or sum(ch.isdigit() for ch in s) > 0.15 * len(s):
                continue
            # the safe-harbor list of everything that could ever matter is not an explanation
            if re.search(r"(?i)forward-looking|safe harbor|cautionary", heading + " " + s):
                continue
            hits = len(DRIVER.findall(s))
            if not hits:
                continue
            words = set(re.findall(r"[a-z]+", s.lower()))
            # the quarter and year-to-date versions of one sentence: keep the first
            if any(len(words & w) / max(1, len(words | w)) > 0.7 for w in seen):
                continue
            seen.append(words)
            score = hits + (2 if re.search(r"margin", s, re.I) else 0) + (1 if re.search(r"\d", s) else 0)
            body = _clip(s, max_len)
            if heading and heading.lower() not in s.lower():
                body = f"**{heading}:** {body}"
            scored.append((score, n, body))
    best = sorted(scored, key=lambda x: (-x[0], x[1]))[:limit]
    return [s for _, _, s in sorted(best, key=lambda x: x[1])]


# ---------- EBITDA margin bridge ----------
def _bridge(a: dict, b: dict) -> dict:
    """Change in EBITDA margin from a (prior) to b (latest), split by line, in decimal (x1e4 for bps).

    EBITDA margin = gross margin - SG&A% - R&D% - other operating items% + D&A%. "Other" is what is
    left between gross profit and EBIT, so the parts add up to the total exactly.
    """
    m = {}
    for key, lines in (("a", a), ("b", b)):
        gm, sga, rnd = _ratio(lines, "gross_profit"), _ratio(lines, "sga") or 0.0, _ratio(lines, "rnd") or 0.0
        ebit, da, ebitda = _ratio(lines, "ebit"), _ratio(lines, "da"), _ratio(lines, "ebitda")
        other = gm - sga - rnd - ebit if gm is not None and ebit is not None else None
        m[key] = {"gm": gm, "sga": sga, "rnd": rnd, "other": other, "ebit": ebit, "da": da, "ebitda": ebitda}
    pa, pb = m["a"], m["b"]
    out = {"margins": m}
    if pa["ebitda"] is None or pb["ebitda"] is None:
        return out
    out["total"] = pb["ebitda"] - pa["ebitda"]
    if pa["gm"] is not None and pb["gm"] is not None:
        out["parts"] = {"Gross margin": pb["gm"] - pa["gm"], "SG&A": -(pb["sga"] - pa["sga"]), "R&D": -(pb["rnd"] - pa["rnd"]),
                        "Other operating items": -(pb["other"] - pa["other"]), "D&A add-back": pb["da"] - pa["da"]}
    else:   # no cost of revenue line: operating margin and D&A only
        out["parts"] = {"Operating margin": pb["ebit"] - pa["ebit"], "D&A add-back": pb["da"] - pa["da"]}
    return out


NAMED = {"Revenue", "CostOfGoodsAndServicesSold", "SellingGeneralAndAdminExpenses", "ResearchAndDevelopmentExpenses",
         "CostsSubtotal", "OperatingIncomeLoss", "GrossProfit"}


def charge_signs(df, default: float) -> dict:
    """concept -> the factor that turns the printed number into a charge (positive) or income (negative).

    XBRL says what each line is: a debit-balance element is an expense, a credit-balance one income, and
    preferred_sign says whether the statement prints it negated. Guessing from the statement's general
    orientation called Prologis' gains on property sales "charges" (they are printed positive, like its costs).
    Lines without that information fall back to the statement's orientation."""
    out = {}
    if df is None or "balance" not in df.columns or "preferred_sign" not in df.columns:
        return out
    for _, r in df.iterrows():
        bal, ps = str(r.get("balance")), r.get("preferred_sign")
        if bal in ("debit", "credit") and ps in (1, -1, 1.0, -1.0):
            out[r["concept"]] = float(ps) if bal == "debit" else -float(ps)
    return out


def range_rows(df) -> list:
    """(concept, label) for the lines between gross profit (or cost of revenue) and operating income."""
    rows = [(r["concept"], str(r.get("label")), r.get("standard_concept")) for _, r in df.iterrows()]
    idx = [i for i, (cpt, _, std) in enumerate(rows) if std in ("CostOfGoodsAndServicesSold", "GrossProfit") or str(cpt).endswith("_GrossProfit")]
    end = next((i for i, (cpt, _, _) in enumerate(rows) if str(cpt).endswith(("_OperatingIncomeLoss", "_ProfitLossFromOperatingActivities"))), None)
    if not idx or end is None:
        return []
    return [(cpt, lab) for cpt, lab, std in rows[max(idx) + 1:end]
            if std not in NAMED and not re.match(r"(?i)total", lab) and not str(cpt).endswith("_GrossProfit")]


def _between(snap) -> dict:
    return snap.get("between", {})


def other_items(prev: dict, now: dict, top: int = 5) -> list[str]:
    """The lines between gross profit and EBIT that the bridge does not name, largest LTM change first.

    Lines from both periods are used: a charge taken a year ago and absent now (an impairment, a loss
    on a sale) is often the whole story, and it appears only in the earlier filing. A last line says
    how much of the bucket's change the listed lines do not explain.
    """
    a, b = _between(prev), _between(now)
    if not a and not b:
        return []
    moves = []
    for cpt in set(a) | set(b):
        lab = (b.get(cpt) or a.get(cpt))[0]
        va, vb = (a.get(cpt) or (None, None))[1], (b.get(cpt) or (None, None))[1]
        moves.append(((vb or 0) - (va or 0), lab, va, vb))
    moves.sort(key=lambda m: -abs(m[0]))
    shown = [m for m in moves[:top] if abs(m[0]) >= 1e6]
    def word(v):     # a charge is positive here (from the element's balance type), whatever the label says
        return "none" if not v else f"{money(abs(v))} {'charge' if v > 0 else 'income or gain'}"
    # Flowserve's "Loss on sale of business" came through as "Gain on sale of business: 123.9": the label is
    # the tag's, the sign is the filing's. The words now come from the sign.
    lines = [f"{lab}: {word(va)} -> {word(vb)} ($M)" for _, lab, va, vb in shown]
    oa, ob = prev["lines"], now["lines"]
    if all(is_num(oa.get(k)) for k in ("gross_profit", "ebit")) and all(is_num(ob.get(k)) for k in ("gross_profit", "ebit")):
        bucket = lambda L: L["gross_profit"] - L["ebit"] - (L.get("sga") or 0) - (L.get("rnd") or 0)
        change = bucket(ob) - bucket(oa)
        rest = change - sum(m[0] for m in shown)
        if abs(rest) >= 1e6:
            lines.append(f"Not explained by the lines above: {money(rest)} ($M) of the {money(change)} ($M) change in the bucket "
                         "(lines tagged differently in the two years, or not shown)")
    return lines


EVENT_ITEMS = {"1.01": "material agreement", "2.01": "acquisition or disposal completed", "2.05": "exit or restructuring costs",
               "2.06": "material impairment", "4.02": "NON-RELIANCE on past financial statements (possible restatement)"}


NOTES: dict = {}      # ticker -> the margin bridge's notes as a list (the pack lists them one per line)


def context_flags(c, s: dict, as_of: str | None = None) -> list[str]:
    """What happened around the figures that a table cannot show: a finance arm inside the debt, a deal that
    closed after the share count, results released after the latest 10-Q, a merger proxy on file. Each of
    these was missed by a simulated analyst reading the multiples alone (2026-11-28)."""
    out = []
    f = s["filing"]
    end = as_of or date.today().isoformat()
    try:
        for e in events(c, as_of=as_of):
            if "NON-RELIANCE" in e:      # it was in the margins detail only: the pack and the workbook never showed it
                out.append("NON-RELIANCE 8-K filed " + e[:10] + ": the company said past financial statements should not be "
                           "relied on (a restatement). Check which periods before using any figure")
    except Exception:
        pass
    try:
        age = (date.fromisoformat(end) - date.fromisoformat(str(s["period_end"])[:10])).days
        if age > 400:      # United Bancshares' last report on EDGAR is for 2022: priced at today's price with no word
            out.append(f"the latest report is for the period ended {s['period_end']}, {age // 30} months before "
                       + ("the valuation date" if as_of else "today") + ": the company has stopped filing or is late, and "
                       "these figures are too old to set against a current price")
    except Exception:
        pass
    try:
        bs = statements(f)["bs"]
        bcol = bs_col(bs)
        fr = [abs(r.get(bcol)) for _, r in bs.iterrows() if is_num(r.get(bcol)) and
              re.search(r"(?i)financ\w* receivable|receivables\W+financ|notes and accounts receivable.*financ|finance receivables", str(r.get("label", "")))]
        debt = s["bs"].get("debt")
        if fr and is_num(debt) and debt > 0 and max(fr) > 0.25 * debt:
            out.append(f"debt of {money(debt)} ($M) includes the borrowings of a captive finance arm (financing receivables of "
                       f"{money(max(fr))} on the balance sheet): EV, EV multiples and leverage mix the industrial and lending "
                       "businesses, and are not comparable with a company that has none")
    except Exception:
        pass
    try:
        fl = c.get_filings(form="8-K")
        agreements = []
        sd = str(s.get("shares_date") or "")[:10]
        for k in (list(fl.head(200 if as_of else 40)) if fl is not None and len(fl) else []):
            fd = str(k.filing_date)
            if fd > end:
                continue
            if fd <= str(f.filing_date):
                break
            items = [i.strip() for i in str(getattr(k, "items", "") or "").split(",")]
            if "2.01" in items and sd and fd > sd:
                out.append(f"an acquisition or disposal closed after the share count date ({sd}): 8-K filed {fd}. If shares or debt "
                           "were issued for it, market cap and EV here are from before the deal while the price is from after it")
            if "2.02" in items and (date.fromisoformat(fd) - date.fromisoformat(str(f.filing_date))).days >= 20:
                # (a release filed the day after its own quarter's 10-Q is not news)
                out.append(f"results for a later period were released on {fd} (8-K item 2.02), after the {f.form} used here: the LTM "
                           f"stops at {s['period_end']}; read the release with read --form 8-K --which {k.accession_no} --section EX-99.1")
                break
            if "1.01" in items and "2.02" not in items:
                agreements.append(f"{fd} ({k.accession_no})")
        if agreements:
            # Bob Evans signed a $200M sale-leaseback of 145 restaurants three weeks before a valuation date:
            # it had shown only as a routine item 1.01
            out.append("a material agreement was filed after the latest report, before the valuation date (8-K item 1.01): "
                       + ", ".join(agreements[:3]) + ". It may be a credit amendment or a deal that changes debt, cash or "
                       "earnings: read it (read --form 8-K --which <accession> --section 1.01)")
    except Exception:
        pass
    try:
        # An Up-C (Baldwin, Clear Secure): Class B shares stand for the partners' units, which the balance sheet
        # shows as noncontrolling interest. Summing the classes and adding NCI counts those units twice, and
        # net income to Class A alone understates earnings against the full share count.
        nci, eq = s["bs"].get("nci"), s["bs"].get("equity")
        if any("shares are the sum of" in n for n in s.get("notes", [])) and is_num(nci) and is_num(eq) and nci > 0                 and nci > 0.15 * (abs(eq) + nci):
            out.append(f"several share classes and a large noncontrolling interest ({money(nci)} $M): if this is an Up-C, "
                       "the Class B shares are the noncontrolling interest, so EV here counts it twice (in market cap and as "
                       "NCI) and P/E sets income to Class A against all shares; check the equity note before using either")
    except Exception:
        pass
    try:
        since = (date.fromisoformat(end) - timedelta(days=400)).isoformat()
        for form in ("DEFM14A", "SC TO-T", "SC 14D9"):
            fl = c.get_filings(form=form)
            hit = next((k for k in (list(fl.head(5)) if fl is not None and len(fl) else []) if since <= str(k.filing_date) <= end), None)
            if hit is not None:
                out.append(f"a {form} was filed {hit.filing_date} (a signed merger or tender offer): the share price may be a deal "
                           "price, not a minority trading price; consider leaving it out of the trading multiples")
                break
    except Exception:
        pass
    return out


def events(c, days: int = 400, as_of: str | None = None) -> list[str]:
    """8-Ks of the last ~13 months whose item numbers explain a margin or EV move, from the filing list
    (no documents downloaded). Item 4.02 is flagged loudly: the figures may be restated."""
    fl = c.get_filings(form="8-K")
    if fl is None or not len(fl):
        return []
    end = date.fromisoformat(as_of) if as_of else date.today()
    since = (end - timedelta(days=days)).isoformat()
    out, routine = [], []
    for f in list(fl.head(200 if as_of else 40)):
        if as_of and str(f.filing_date) > as_of:
            continue
        if str(f.filing_date) < since:
            break
        items = [i.strip() for i in str(getattr(f, "items", "") or "").split(",") if i.strip()]
        hits = [EVENT_ITEMS[i] for i in items if i in EVENT_ITEMS]
        if hits == [EVENT_ITEMS["1.01"]]:
            routine.append(str(f.filing_date))      # mostly credit agreements: dates only (their links were a third of the answer)
        elif hits:
            out.append(f"{f.filing_date}: {', '.join(hits)} ([8-K]({f.homepage_url}))")
    if routine:
        out.append("material agreements only (item 1.01, often a credit agreement or its amendment) filed "
                   + ", ".join(routine[:8]) + (f" and {len(routine) - 8} earlier" if len(routine) > 8 else "")
                   + ": filings TICKER --form 8-K lists them")
    return out


def _run_all(tickers, fn):
    ts = [t.strip().upper() for t in (tickers or []) if t and t.strip()][:20]
    if not ts:
        raise UserError("Give at least one ticker.")
    results, failed = {}, []
    with cf.ThreadPoolExecutor(max_workers=4) as ex:   # the SEC rate limit is shared; parsing is the slow part
        futs = {ex.submit(tools.patiently, lambda t=t: fn(t)): t for t in ts}
        for fut in cf.as_completed(futs):
            t = futs[fut]
            try:
                results[t] = fut.result()
            except UserError as e:
                results[t] = e
            except Exception as e:
                failed.append(e)
                results[t] = RuntimeError(tools.explain_error(e))
    if failed and len(failed) == len(ts):
        raise failed[0]      # nothing came back at all (the network): one message for the command, and a failing exit code
    return ts, results


def _drop_empty(head: list[str], rows: list[list]) -> str:
    """A table without the columns that are blank for every row ("Operating margin" is used only by
    companies with no cost-of-revenue line, and was an empty column in most comp sets)."""
    keep = [j for j in range(len(head)) if j < 2 or any(j < len(r) and str(r[j]).strip() for r in rows)]
    return md_table([head[j] for j in keep], [[r[j] for j in keep] for r in rows])


def ebitda_margin_bridge(tickers: list[str], include_mdna: bool = True, as_of: str | None = None) -> tuple[str, list[dict]]:
    ts, res = _run_all(tickers, lambda t: pair(t, as_of=as_of))
    summary, bridge, detail, errors, data, sources = [], [], [], [], [], []
    for t in ts:
        r = res[t]
        if isinstance(r, Exception):
            errors.append(f"- {t}: {r}")
            continue
        c, now, prev = r
        b = _bridge(prev["lines"], now["lines"])
        ma, mb = b["margins"]["a"], b["margins"]["b"]
        ra, rb = prev["lines"].get("revenue"), now["lines"].get("revenue")
        g = rb / ra - 1 if is_num(ra) and is_num(rb) and ra else None
        parts = b.get("parts", {})
        top = max(parts.items(), key=lambda kv: abs(kv[1]))[0] if parts else ""
        tlab = t + (f" ({now['currency']})" if now.get("currency", "USD") != "USD" else "")
        summary.append([tlab, now["basis"], tools.pct(g), money(prev["lines"].get("ebitda")), money(now["lines"].get("ebitda")),
                        tools.pct(ma["ebitda"]), tools.pct(mb["ebitda"]), bps(b.get("total")), top])
        cols = ["Gross margin", "SG&A", "R&D", "Other operating items", "Operating margin", "D&A add-back"]
        bridge.append([t, bps(b.get("total"))] + [bps(parts.get(k)) if k in parts else "" for k in cols])
        notes = list(dict.fromkeys(now["notes"] + [n for n in prev["notes"] if not n.startswith(("shares are the sum", "D&A ="))]))
        try:      # results released since, a later agreement, a stale report (the multiples said so; margins did not)
            notes += [n for n in context_flags(c, now, as_of) if n.startswith(("results for", "a material agreement", "the latest report"))]
        except Exception:
            pass
        NOTES[t] = list(notes)
        data.append({"ticker": t, "company": c.name, "basis_latest": now["basis"], "basis_prior": prev["basis"],
                     "revenue_prior": ra, "revenue_latest": rb, "revenue_growth": g,
                     "ebitda_prior": prev["lines"].get("ebitda"), "ebitda_latest": now["lines"].get("ebitda"),
                     "ebitda_margin_prior": ma["ebitda"], "ebitda_margin_latest": mb["ebitda"], "change_bps": (b.get("total") or 0) * 1e4 if "total" in b else None,
                     **{f"bps_{k}": v * 1e4 for k, v in parts.items()}, "notes": "; ".join(notes)})
        block = [f"### {t}: {c.name}" + (f" (figures in {now['currency']} millions)" if now.get("currency", "USD") != "USD" else ""), "",
                 f"{prev['basis']} vs {now['basis']}" + (f". Notes: {'; '.join(notes)}." if notes else ""), ""]
        rows = []
        cu = "$M" if now.get("currency", "USD") == "USD" else f"{now['currency']} M"
        for lab, key in ((f"Revenue ({cu})", "revenue"), (f"Gross profit ({cu})", "gross_profit"), (f"EBIT ({cu})", "ebit"),
                         (f"D&A ({cu})", "da"), (f"EBITDA ({cu})", "ebitda")):
            rows.append([lab, money(prev["lines"].get(key)), money(now["lines"].get(key)), ""])
        for lab, key in (("Gross margin", "gm"), ("SG&A % of revenue", "sga"), ("R&D % of revenue", "rnd"),
                         ("Other operating items % of revenue", "other"), ("EBIT margin", "ebit"), ("D&A % of revenue", "da"),
                         ("EBITDA margin", "ebitda")):
            a_, b_ = ma[key], mb[key]
            rows.append([lab, tools.pct(a_), tools.pct(b_), bps(b_ - a_) if a_ is not None and b_ is not None else ""])
        block += [md_table(["", prev["basis"], now["basis"], "Change in the ratio (bps)"], rows), "",
                  "_A cost ratio that rose shows + here and - in the bridge above, which shows the effect on EBITDA margin._", ""]
        oth = other_items(prev, now)
        if oth and "Other operating items" in parts and abs(parts["Other operating items"]) >= 0.0025:
            block += ["Inside \"other operating items\" (LTM, a year earlier -> latest; \"charge\" lowers EBIT, \"income\" raises it):", ""] + [f"- {x}" for x in oth] + [""]
        ev_ = events(c, as_of=as_of)
        acq = acquisitions_paid(now)
        big_acq = is_num(acq) and is_num(rb) and rb and acq / rb > 0.02
        if (g is not None and g > 0.15 and any("acquisition" in e for e in ev_)) or big_acq:
            # SiteOne and Ferguson buy businesses every quarter without an item 2.01 8-K: the cash paid for
            # acquisitions is the wider test.
            why = (f"{money(acq)} ($M) was paid for acquisitions in the window ({acq / rb:.1%} of revenue)" if big_acq
                   else f"revenue grew {g:.0%} and an acquisition closed in the window")
            block += [f"**Not pro forma: {why}. The LTM figures include acquired businesses only from their closing dates, "
                      "so growth and margins mix the deals with the existing business.**", ""]
        if ev_:
            block += ["8-K events in the last 13 months:", ""] + [f"- {x}" for x in ev_] + [""]
        if include_mdna:
            # The 10-Q's MD&A explains the quarter and year to date; the 10-K's explains the fiscal year
            # that makes up the rest of the LTM window. Both are shown, each labelled.
            mds = [now["filing"]] + [x for x in now["used"][1:] if x.form.startswith("10-K")]
            for f in mds:
                sents = driver_sentences(f, limit=4 if len(mds) > 1 else 6)
                if sents:
                    what = "the fiscal year" if f.form.startswith("10-K") else "the quarter and year to date"
                    block += [f"What management says about {what} ({f.form} filed {f.filing_date}, MD&A):", ""]
                    block += [f"> {x}" for x in sents] + [""]
            # One-time items with an amount, from the same MD&As: Grainger's $196M divestiture loss sat in SG&A
            # and was the whole of its SG&A move, and the margin-driver sentences did not include it.
            once = []
            for f in mds:
                once += [(f, x) for x in one_time_sentences(f)]
            if once:
                block += ["One-time items management names, with amounts (candidates for normalizing; check which period each falls in):", ""]
                block += [f"> {x} ({f.form} filed {f.filing_date})" for f, x in once[:6]] + [""]
        detail += block
        for f in {x.accession_no: x for x in now["used"] + prev["used"]}.values():
            sources.append(f"| {t} | {f.form} | {f.filing_date} | {tools.period(f)} | {f.accession_no} | {f.homepage_url} |")
    out = ["## EBITDA margin: latest twelve months vs the same period a year earlier"
           + (f" (filings made public by {as_of})" if as_of else ""), "",
           md_table(["Ticker", "Latest period", "Revenue growth", "EBITDA prior ($M)", "EBITDA latest ($M)", "Margin prior",
                     "Margin latest", "Change (bps)", "Biggest driver"], summary), "",
           "**Where the change came from (basis points of revenue; the parts add up to the change)**", "",
           _drop_empty(["Ticker", "Change", "Gross margin", "SG&A", "R&D", "Other operating items", "Operating margin", "D&A add-back"], bridge), "",
           "_EBITDA here is reported EBIT (operating income) + D&A from the cash flow statement: unadjusted, before any "
           "add-backs. LTM = fiscal year + current YTD - prior YTD from the company's own XBRL statements; the prior period is the "
           "filing for the same fiscal period a year earlier. A positive SG&A, R&D or other figure means those costs fell as a "
           "share of revenue. \"Other operating items\" is everything between gross profit and EBIT not named (for example "
           "restructuring, amortization shown separately, other operating income)._", ""]
    if errors:
        out += ["**Not included**", ""] + errors + [""]
    out += detail
    out += ["---", "**Sources (SEC EDGAR)**", "", "| Ticker | Form | Filed | Period | Accession number | URL |", "|---|---|---|---|---|---|"]
    out += sources
    return "\n".join(out), data


# ---------- prices ----------
def yahoo_close(ticker: str, on: date) -> tuple[float | None, str]:
    """The closing price on or before a date, from Yahoo Finance's public chart endpoint.

    Unofficial and not licensed for redistribution: fine for a quick look, but use the firm's
    licensed source (Capital IQ, FactSet, Bloomberg) for anything that goes in a report.
    """
    sym = ticker.replace(".", "-")
    p2 = int(datetime(on.year, on.month, on.day, tzinfo=timezone.utc).timestamp()) + 86400
    p1 = p2 - 12 * 86400
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1={p1}&period2={p2}&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; sec-edgar-mcp)"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            j = json.load(r)
        res = j["chart"]["result"][0]
        pts = [(ts, c_) for ts, c_ in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]) if c_ is not None]
        ts, close = pts[-1]
        return float(close), datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()
    except Exception:
        return None, ""


# ---------- EV bridge ----------
def ev_bridge(tickers: list[str], prices: dict | None = None, as_of: str | None = None) -> tuple[str, list[dict]]:
    """prices: {"CAT": [price_now, price_year_ago], ...} from the firm's own source; otherwise Yahoo is tried."""
    today = date.fromisoformat(as_of) if as_of else date.today()
    year_ago = today.replace(year=today.year - 1) if not (today.month == 2 and today.day == 29) else today - timedelta(days=365)
    prices = {k.upper(): v for k, v in (prices or {}).items()}
    ts, res = _run_all(tickers, lambda t: pair(t, as_of=as_of))
    summary, mult, detail, errors, data, sources = [], [], [], [], [], []
    yahoo_used = False
    for t in ts:
        r = res[t]
        if isinstance(r, Exception):
            errors.append(f"- {t}: {r}")
            continue
        c, now, prev = r
        cur = now.get("currency", "USD")
        if cur != "USD" and t not in prices:
            errors.append(f"- {t}: reports in {cur}. Pass its prices in {cur} per ordinary share (TICKER=now:year_ago); a US "
                          "quote is often an ADR in USD, which may represent more or less than one share.")
            continue
        if t in prices and len(prices[t]) != 2:
            errors.append(f"- {t}: the EV bridge needs two prices, now and a year ago ({t}=now:year_ago); got one. "
                          "For today's multiples alone, use the multiples command.")
            continue
        if t in prices and len(prices[t]) == 2:
            p_now, p_prev = float(prices[t][0]), float(prices[t][1])
            d_now, d_prev, psrc = today.isoformat(), year_ago.isoformat(), "supplied"
        else:
            (p_now, d_now), (p_prev, d_prev) = yahoo_close(t, today), yahoo_close(t, year_ago)
            psrc = "Yahoo Finance (unofficial)"
            yahoo_used = True
        if not (is_num(p_now) and is_num(p_prev)):
            errors.append(f"- {t}: no share price (pass prices as [now, a year ago] from your market data source).")
            continue
        snaps = []
        for snap, p in ((prev, p_prev), (now, p_now)):
            bs, sh = snap["bs"], snap["shares"]
            if not is_num(sh):
                raise_ = f"no shares outstanding on the cover of the {snap['filing'].form} filed {snap['filing'].filing_date}"
                snaps.append(None)
                errors.append(f"- {t}: {raise_}.")
                break
            mcap = p * sh
            ev = mcap + (bs["debt"] or 0) + (bs["pref"] or 0) + (bs["nci"] or 0) - (bs["cash"] or 0)
            ebitda = snap["lines"].get("ebitda")
            snaps.append({"price": p, "shares": sh, "mcap": mcap, "ev": ev, "ebitda": ebitda,
                          "mult": ev / ebitda if is_num(ebitda) and ebitda > 0 else None})
        if None in snaps or len(snaps) < 2:
            continue
        a, b = snaps
        d_ev = b["ev"] - a["ev"]
        price_eff = (b["price"] - a["price"]) * a["shares"]
        share_eff = (b["shares"] - a["shares"]) * b["price"]
        debt_eff = (now["bs"]["debt"] or 0) - (prev["bs"]["debt"] or 0)
        cash_eff = -((now["bs"]["cash"] or 0) - (prev["bs"]["cash"] or 0))
        other_eff = ((now["bs"]["nci"] or 0) + (now["bs"]["pref"] or 0)) - ((prev["bs"]["nci"] or 0) + (prev["bs"]["pref"] or 0))
        summary.append([t, money(a["ev"]), money(b["ev"]), tools.pct(b["ev"] / a["ev"] - 1 if a["ev"] else None),
                        money(price_eff), money(share_eff), money(debt_eff), money(cash_eff), money(other_eff)])
        if a["mult"] and b["mult"]:
            growth_eff = a["mult"] * (b["ebitda"] - a["ebitda"])
            mult_eff = (b["mult"] - a["mult"]) * b["ebitda"]
            mult.append([t, f"{a['mult']:.1f}x", f"{b['mult']:.1f}x", money(a["ebitda"]), money(b["ebitda"]), money(growth_eff), money(mult_eff)])
        else:
            growth_eff = mult_eff = None
            mult.append([t, "n/m", "n/m", money(a["ebitda"]), money(b["ebitda"]), "", ""])
        data.append({"ticker": t, "company": c.name, "price_source": psrc, "price_prior": a["price"], "price_prior_date": d_prev,
                     "price_latest": b["price"], "price_latest_date": d_now, "shares_prior": a["shares"], "shares_latest": b["shares"],
                     "debt_prior": prev["bs"]["debt"], "debt_latest": now["bs"]["debt"], "cash_prior": prev["bs"]["cash"],
                     "cash_latest": now["bs"]["cash"], "nci_pref_prior": (prev["bs"]["nci"] or 0) + (prev["bs"]["pref"] or 0),
                     "nci_pref_latest": (now["bs"]["nci"] or 0) + (now["bs"]["pref"] or 0), "ev_prior": a["ev"], "ev_latest": b["ev"],
                     "ev_change": d_ev, "price_effect": price_eff, "share_count_effect": share_eff, "debt_effect": debt_eff,
                     "cash_effect": cash_eff, "nci_pref_effect": other_eff, "ltm_ebitda_prior": a["ebitda"], "ltm_ebitda_latest": b["ebitda"],
                     "ev_ebitda_prior": a["mult"], "ev_ebitda_latest": b["mult"], "ebitda_growth_effect": growth_eff, "multiple_effect": mult_eff})
        rows = [["Share price ($)", f"{a['price']:,.2f} ({d_prev})", f"{b['price']:,.2f} ({d_now})"],
                ["Shares outstanding (M, cover page)", f"{a['shares'] / 1e6:,.1f} ({prev['shares_date']})", f"{b['shares'] / 1e6:,.1f} ({now['shares_date']})"],
                ["Market cap ($M)", money(a["mcap"]), money(b["mcap"])],
                [f"+ Debt ($M)", money(prev["bs"]["debt"]), money(now["bs"]["debt"])],
                ["+ Preferred and noncontrolling interest ($M)", money((prev["bs"]["nci"] or 0) + (prev["bs"]["pref"] or 0)),
                 money((now["bs"]["nci"] or 0) + (now["bs"]["pref"] or 0))],
                ["- Cash ($M)", money(prev["bs"]["cash"]), money(now["bs"]["cash"])],
                ["Enterprise value ($M)", money(a["ev"]), money(b["ev"])],
                ["LTM EBITDA ($M)", money(a["ebitda"]), money(b["ebitda"])],
                ["EV / LTM EBITDA", f"{a['mult']:.1f}x" if a["mult"] else "n/m", f"{b['mult']:.1f}x" if b["mult"] else "n/m"]]
        lines = now["bs"]["lines"]
        warn = []
        if now["bs"]["debt"] is None or prev["bs"]["debt"] is None:
            warn.append("**No debt line was found on a balance sheet, so debt counts as zero there: check the balance sheet "
                        "(financials) before using this EV.**")
        if cur != "USD":
            warn.append(f"Amounts in {cur} millions; prices as supplied, which must be {cur} per ordinary share.")
        detail += [f"### {t}: {c.name}", ""] + [w + "\n" for w in warn] + [f"Balance sheet at {prev['bs_date']} and {now['bs_date']}; prices: {psrc}.", "",
                   md_table(["", "A year earlier", "Latest"], rows), "",
                   "Lines used (latest balance sheet): " + "; ".join(f"{k}: {', '.join(v) or 'none'}" for k, v in lines.items()), ""]
        ev_ = events(c, as_of=as_of)
        if ev_:
            detail += ["8-K events in the last 13 months (acquisitions, disposals and financings move debt and cash):", ""] + [f"- {x}" for x in ev_] + [""]
        notes = list(dict.fromkeys(now["notes"] + [n for n in prev["notes"] if not n.startswith(("shares are the sum", "D&A ="))]))
        if notes:
            detail += ["Notes: " + "; ".join(notes) + ".", ""]
        for f in {x.accession_no: x for x in [now["filing"], prev["filing"]]}.values():
            sources.append(f"| {t} | {f.form} | {f.filing_date} | {tools.period(f)} | {f.accession_no} | {f.homepage_url} |")
    out = ["## Enterprise value: latest vs a year earlier" + (f" (filings made public by {as_of})" if as_of else ""), "",
           "**What moved EV ($M; the effects add up to the change)**", "",
           md_table(["Ticker", "EV a year earlier", "EV latest", "Change", "Share price", "Share count", "Debt", "Cash", "NCI and preferred"], summary), "",
           "**Multiple or earnings? (EV change split into LTM EBITDA growth at the old multiple, and the change in multiple)**", "",
           md_table(["Ticker", "EV/EBITDA a year earlier", "EV/EBITDA latest", "LTM EBITDA prior ($M)", "LTM EBITDA latest ($M)",
                     "From EBITDA growth", "From multiple change"], mult), "",
           "_EV = share price x cover-page shares outstanding + debt (short-term, current portion and long-term, excluding "
           "operating leases) + preferred stock + noncontrolling interest - cash and marketable securities, each from the "
           "balance sheet in the latest filing and in the filing for the same period a year earlier. Prices are on the two "
           "dates shown, so balance sheets lag prices by up to a quarter. Companies with a captive finance arm carry its debt "
           "on the balance sheet; adjust if your convention excludes it. Price effect = change in price x prior shares; share "
           "count effect = change in shares x latest price._", ""]
    if yahoo_used:
        out += ["**Prices came from Yahoo Finance's unofficial public endpoint.** Check them against the firm's licensed source "
                "before using them, or pass prices explicitly.", ""]
    if errors:
        out += ["**Not included**", ""] + errors + [""]
    out += detail + ["---", "**Sources (SEC EDGAR)**", "", "| Ticker | Form | Filed | Period | Accession number | URL |", "|---|---|---|---|---|---|"] + sources
    return "\n".join(out), data


def to_xlsx(path: str, sheets: dict[str, list[dict]], md: str = "") -> str:
    """A formatted workbook (millions, percentages, multiples, frozen headers) with a Sources sheet."""
    import workbook
    return workbook.write(path, sheets, workbook.sources_from_md(md) if md else None)
