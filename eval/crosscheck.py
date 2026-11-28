"""Check the snapshot figures against a second, independent path: the SEC's companyfacts.

    SEC_EDGAR_USER_AGENT="Name you@example.com" python eval/crosscheck.py CAT DE MSFT ...

The snapshots read each filing's own statements (analysis.statements); companyfacts
is the SEC's pooled database of every tagged value. For the latest and the
year-earlier snapshot, LTM revenue, operating income and D&A are rebuilt from
companyfacts (FY + YTD - prior YTD, from the values' own start and end dates) and
compared. A difference over 0.5% is printed with both numbers: either a bug, or a
company whose tags differ from its statement lines, which the output should then
explain.
"""
import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import analysis  # noqa: E402
import research  # noqa: E402
import tools  # noqa: E402

GROUPS = {
    "revenue": research.SYNONYMS[0] + ["RevenuesNetOfInterestExpense", "OperatingLeasesIncomeStatementLeaseRevenue"],
    "op_income": ["OperatingIncomeLoss"],
    "da": research.SYNONYMS[2] + ["DepreciationAmortizationAndOther"],
    "net_income": ["NetIncomeLoss"],
}


def d(s):
    return date.fromisoformat(s[:10])


def points(facts, names):
    out = []
    g = facts.get("facts", {}).get("us-gaap", {})
    for n in names:
        for p in g.get(n, {}).get("units", {}).get("USD", []):
            if p.get("start"):
                out.append(dict(p, tag=n))
    return out


def value(pts, start, end, tol=7):
    """The latest-filed value whose period matches (start, end) within tol days."""
    hits = [p for p in pts if abs((d(p["end"]) - end).days) <= tol and abs((d(p["start"]) - start).days) <= tol]
    return max(hits, key=lambda p: p["filed"])["val"] if hits else None


def ltm(pts, end):
    """FY ending near `end`, else the latest FY before it + the YTD ending at `end` - the YTD a year earlier."""
    fy = [p for p in pts if 350 <= (d(p["end"]) - d(p["start"])).days <= 380]
    exact = [p for p in fy if abs((d(p["end"]) - end).days) <= 7]
    if exact:
        return max(exact, key=lambda p: p["filed"])["val"]
    ytd = [p for p in pts if abs((d(p["end"]) - end).days) <= 7 and 80 <= (d(p["end"]) - d(p["start"])).days < 350]
    if not ytd:
        return None
    cur = max(ytd, key=lambda p: (d(p["end"]) - d(p["start"])).days)
    s, e = d(cur["start"]), d(cur["end"])
    prev_fy = [p for p in fy if d(p["end"]) < e and (e - d(p["end"])).days < 370]
    if not prev_fy:
        return None
    f = max(prev_fy, key=lambda p: (p["end"], p["filed"]))
    pri = value(pts, s.replace(year=s.year - 1), e.replace(year=e.year - 1), tol=10)
    return f["val"] + cur["val"] - pri if pri is not None else None


def check(t, as_of=None):
    """With as_of, both sides use only what was filed by then (companyfacts keeps each value's filing date)."""
    c, now, prev = analysis.pair(t, as_of=as_of)
    facts = research._companyfacts(c.cik)
    rows = []
    for snap in (now, prev):
        end = d(snap["period_end"])
        for k, names in GROUPS.items():
            mine = snap["lines"].get(k)
            ref = ltm([p for p in points(facts, names) if not as_of or p["filed"] <= as_of], end)
            if mine is None and ref is None:
                continue
            ok = mine is not None and ref is not None and abs(mine - ref) <= 0.005 * max(abs(ref), 1)
            rows.append((t, snap["period_end"], k, mine, ref, "ok" if ok else "DIFF"))
    return rows


def debt_ref(facts, end):
    """Total debt at a balance-sheet date from companyfacts: LongTermDebt (which includes the current
    portion) or the noncurrent and current pieces, plus short-term borrowings."""
    def at(tag):
        pts = [p for p in facts.get("facts", {}).get("us-gaap", {}).get(tag, {}).get("units", {}).get("USD", [])
               if not p.get("start") and abs((d(p["end"]) - end).days) <= 7]
        return max(pts, key=lambda p: p["filed"])["val"] if pts else None
    st = sum(v for v in (at("ShortTermBorrowings"), at("CommercialPaper")) if v) or 0
    total = at("LongTermDebt")
    if total is None:
        parts = [at(t) for t in ("LongTermDebtNoncurrent", "LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligations",
                                 "DebtCurrent")]
        total = sum(v for v in parts if v) or None
    return (total + st) if total is not None else None


def check_debt(t):
    c, now, prev = analysis.pair(t)
    facts = research._companyfacts(c.cik)
    mine, ref = now["bs"]["debt"], debt_ref(facts, d(now["bs_date"]))
    if mine is None and ref is None:
        return None
    ok = mine is not None and ref is not None and abs(mine - ref) <= 0.15 * max(abs(ref), 1)
    return (t, now["bs_date"], mine, ref, "ok" if ok else "DIFF", "; ".join(now["bs"]["lines"]["Debt"])[:160])


def debt_main(tickers):
    bad = 0
    for t in tickers:
        try:
            r = check_debt(t)
        except Exception as e:
            print(f"{t:6} FAILED {type(e).__name__}: {str(e)[:150]}")
            bad += 1
            continue
        if r is None:
            continue
        bad += r[4] != "ok"
        m = "-" if r[2] is None else f"{r[2] / 1e6:,.1f}"
        x = "-" if r[3] is None else f"{r[3] / 1e6:,.1f}"
        print(f"{r[0]:6} {r[1]} debt  snapshot {m:>12}  companyfacts {x:>12}  {r[4]}  | {r[5]}")
    print(f"\n{bad} debt differences or failures")


if __name__ == "__main__" and sys.argv[1:2] == ["--debt"]:
    tools.configure()
    debt_main(sys.argv[2:])
    sys.exit(0)

if __name__ == "__main__":
    tools.configure()
    bad = 0
    for t in sys.argv[1:]:
        try:
            for r in check(t):
                bad += r[-1] != "ok"
                m = "-" if r[3] is None else f"{r[3] / 1e6:,.1f}"
                x = "-" if r[4] is None else f"{r[4] / 1e6:,.1f}"
                print(f"{r[0]:6} {r[1]} {r[2]:10} snapshot {m:>12}  companyfacts {x:>12}  {r[5]}")
        except Exception as e:
            bad += 1
            print(f"{t:6} FAILED {type(e).__name__}: {str(e)[:200]}")
    print(f"\n{bad} differences or failures")

