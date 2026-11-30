"""Find comparable companies: everyone filing under an SIC code, with size and margin.

Building a guideline-company set starts with "who else files under this industry
code, and how big are they". EDGAR answers that in a few requests, without the
SEC's multi-gigabyte bulk files:

1. EDGAR's company browse lists every filer with a given SIC code (Atom feed,
   40 per page).
2. The SEC's ticker file says which of them trade (and under what ticker).
3. XBRL frames give one fiscal-year value per company for a calendar year
   (`/api/xbrl/frames/us-gaap/Revenues/USD/CY2025.json`): revenue and
   operating income for every filer at once.

The screen is a starting list, not a comp set: SIC codes are coarse and
self-assigned, and frames cover only companies that tag the concept for a
period close to the calendar year. Every name still needs the analyst's
judgement and a read of its business description.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import date

import tools
from tools import UserError, md_table, money

ATOM = "{http://www.w3.org/2005/Atom}"
REVENUE_TAGS = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
                "RevenueFromContractWithCustomerIncludingAssessedTax"]


def _get_text(url: str) -> str:
    from edgar.httprequests import download_text
    return download_text(url)


def _get_json(url: str) -> dict:
    from edgar.httprequests import download_json
    return download_json(url)


def companies_by_sic(sic: str, max_pages: int = 10) -> list[dict]:
    """Every EDGAR filer under an SIC code: CIK, name, state (40 a page from EDGAR's company browse)."""
    out, seen = [], set()
    for page in range(max_pages):
        url = (f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&SIC={sic}&type=&dateb=&owner=include"
               f"&count=40&start={page * 40}&output=atom")
        try:
            root = ET.fromstring(_get_text(url).encode("latin-1", "replace"))
        except ET.ParseError:
            break
        entries = root.findall(f"{ATOM}entry")
        for e in entries:
            info = e.find(f"{ATOM}content/{ATOM}company-info")
            if info is None:
                continue
            cik = int(info.findtext(f"{ATOM}cik") or 0)
            if cik and cik not in seen:
                seen.add(cik)
                out.append({"cik": cik, "name": info.findtext(f"{ATOM}name") or "", "state": info.findtext(f"{ATOM}state") or "",
                            "sic": sic})
        if len(entries) < 40:
            break
    return out


def annual_filers(sic: str, months: int = 20) -> list[dict]:
    """Every company that filed an annual report (10-K, 20-F, 40-F) under an SIC code in the last ~20 months,
    from EDGAR full-text search with no search words: a few requests of 100 filings each.

    EDGAR's browse-by-SIC page lists every filer the code ever had, alphabetically, 40 a page: for software
    (7372) the first 400 end at the letter C, so a screen built on it returned "33 listed filers" from 3D
    Systems to CS Disco and nothing after (a simulated analyst caught it, 2026-11-28)."""
    from datetime import timedelta
    start = (date.today() - timedelta(days=30 * months)).isoformat()
    # The end date is put in the future by a number of days taken from the code. Responses to this endpoint are
    # cached somewhere on the way by q, forms and dates but not by sics: asking for 6022 after 7372 on the same
    # dates returned the software companies again, labelled as banks. A date range unique to the code avoids it.
    end = (date.today() + timedelta(days=int(sic) % 2000 + 1)).isoformat()
    out, seen, frm, total = [], set(), 0, None
    while total is None or frm < min(total, 3000):
        j = _get_json("https://efts.sec.gov/LATEST/search-index?q=&forms=10-K,20-F,40-F"
                      f"&sics={sic}&dateRange=custom&startdt={start}&enddt={end}&from={frm}")
        hits = (j.get("hits") or {})
        total = int(((hits.get("total") or {}).get("value")) or 0)
        rows = hits.get("hits") or []
        for h in rows:
            src = h.get("_source") or {}
            if sic not in [str(x) for x in (src.get("sics") or [])]:
                continue      # never a company of another code, whatever was served
            for cik, name in zip(src.get("ciks") or [], src.get("display_names") or []):
                k = int(cik)
                if k not in seen:
                    seen.add(k)
                    out.append({"cik": k, "name": re.sub(r"\s*\([^()]*\)\s*$", "", re.sub(r"\s*\(CIK \d+\)\s*$", "", name)).strip(), "sic": sic,
                                "state": ((src.get("biz_states") or [""])[0] or "")})
        if not rows:
            break
        frm += len(rows)
    return out


def _tickers() -> dict[int, str]:
    j = _get_json("https://www.sec.gov/files/company_tickers.json")
    out = {}
    for row in j.values():
        out.setdefault(int(row["cik_str"]), row["ticker"])   # the first listed is the primary class
    return out


def _frame(tag: str, year: int) -> dict[int, dict]:
    try:
        j = _get_json(f"https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/USD/CY{year}.json")
    except Exception:
        return {}
    return {int(r["cik"]): dict(r, tag=tag) for r in j.get("data", [])}


def _filing_link(cik: int, accn: str | None) -> str:
    if accn:
        return f"[{accn}](https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/{accn}-index.html)"
    return f"[filings](https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik})"


def find_peers(sic: str | None = None, like: str | None = None, min_revenue_m: float | None = None,
               max_revenue_m: float | None = None, year: int | None = None, listed_only: bool = True, limit: int = 40,
               min_assets_m: float | None = None, max_assets_m: float | None = None, states: str | None = None) -> str:
    """Companies under one or more SIC codes (or the subject company's), with revenue and operating margin.

    sic: "3531" or "3523,3531"; like: a ticker whose SIC code to use; revenue bounds in USD millions;
    year: the calendar year for the frames (default: last year).
    """
    subject = None
    if like:
        subject = tools.company(like)
        sic = sic or str(subject.sic or "")
    codes = [s.strip() for s in re.split(r"[,\s]+", sic or "") if s.strip()]
    if not codes or not all(re.fullmatch(r"\d{3,4}", s) for s in codes):
        raise UserError("Give an SIC code (e.g. 3531) or a ticker to take one from (like=CAT).")
    yr = int(year or date.today().year - 1)
    pool, partial = {}, False
    for s in codes:
        try:
            found = annual_filers(s)
        except Exception:      # the old listing only if full-text search fails, and the output says so
            found, partial = companies_by_sic(s), True      # (a code with no filers is an answer, not a failure)
        for co in found:
            pool.setdefault(co["cik"], co)
    if not pool:
        raise UserError(f"No EDGAR filers under SIC {', '.join(codes)}.")
    tick = _tickers()
    rev = {}

    def take(tag, year):
        # the largest positive figure across the revenue tags: Flowserve tags Revenues as 0 and its revenue
        # under the ASC 606 tag, so the first tag found showed it at 0.0 and a revenue floor dropped it
        for cik, r in _frame(tag, year).items():
            if cik in pool and (r.get("val") or 0) > 0 and (cik not in rev or r["val"] > rev[cik]["val"]):
                rev[cik] = r
    for tag in REVENUE_TAGS:
        take(tag, yr)
    if not rev and yr == date.today().year - 1:      # early in the year, few companies have filed last year's 10-K
        yr -= 1
        for tag in REVENUE_TAGS:
            take(tag, yr)
    opi = {cik: r for cik, r in _frame("OperatingIncomeLoss", yr).items() if cik in pool}
    # total assets at the year end: how banks, insurers and REITs are sized (their "revenue" tag means little)
    assets = {}
    try:
        ja = _get_json(f"https://data.sec.gov/api/xbrl/frames/us-gaap/Assets/USD/CY{yr}Q4I.json")
        assets = {int(r["cik"]): r["val"] for r in ja.get("data", []) if int(r["cik"]) in pool}
    except Exception:
        pass
    want_states = {x.strip().upper() for x in re.split(r"[,\s]+", states or "") if x.strip()}
    rows, skipped = [], 0
    for cik, co in pool.items():
        t = tick.get(cik, "")
        if listed_only and not t:
            continue
        if want_states and (co.get("state") or "").upper() not in want_states:
            continue
        ta = assets.get(cik)
        if (min_assets_m is not None or max_assets_m is not None) and (
                ta is None or (min_assets_m is not None and ta < min_assets_m * 1e6) or (max_assets_m is not None and ta > max_assets_m * 1e6)):
            continue
        r = rev.get(cik)
        v = r["val"] if r else None
        if (min_revenue_m is not None or max_revenue_m is not None) and v is None:
            skipped += 1
            continue
        if min_revenue_m is not None and v < min_revenue_m * 1e6 or max_revenue_m is not None and v > max_revenue_m * 1e6:
            continue
        o = opi.get(cik, {}).get("val")
        by_assets = min_assets_m is not None or max_assets_m is not None      # sized by assets: sorted by them too
        rows.append(((ta or -1) if by_assets else (v or ta or -1), [t or "(none)", co["name"], co["sic"], co["state"], money(v) if v is not None else "",
                                     tools.pct(o / v) if v and o is not None else "", money(ta) if ta is not None else "",
                                     (r or {}).get("end", ""), _filing_link(cik, (r or {}).get("accn"))]))
    rows.sort(key=lambda x: -x[0])
    shown = [r for _, r in rows[: max(1, min(int(limit or 40), 200))]]
    head = f"## Companies under SIC {', '.join(codes)}" + (f" (the code of {subject.name})" if subject else "")
    bounds = ""
    if min_revenue_m is not None or max_revenue_m is not None:
        bounds = f", revenue {money((min_revenue_m or 0) * 1e6)} to {money(max_revenue_m * 1e6) if max_revenue_m is not None else 'any'} $M"
    out = [head, ""] + (["**The complete listing was not available just now, so this comes from EDGAR's alphabetical list of "
                         "filers, which is cut off after 400 names: companies late in the alphabet may be missing. Run it again "
                         "in a minute.**", ""] if partial else []) + [
           f"{len(rows)} {'listed ' if listed_only else ''}filers{bounds}; {len(shown)} shown, largest first. Revenue and operating "
           f"income are each company's fiscal year closest to calendar {yr}, from XBRL frames.", "",
           md_table(["Ticker", "Company", "SIC", "State", f"Revenue CY{yr} ($M)", "Operating margin", f"Total assets ($M, end {yr})",
                     "Period end", "Filing"], shown), "",
           (f"{len(rows) - len(shown)} more not shown: raise --limit or narrow the revenue or asset range.\n" if len(rows) > len(shown) else "") +
           "_Latest figures: the screen cannot be run as of a past date, so for an old valuation date check each name "
           "existed and filed then (filings TICKER --before DATE). "
           "A starting list, not a comp set: SIC codes are assigned by the filer and coarse. Read each business description "
           "(profile) before keeping a name. Blank revenue: the company did not tag revenue for that year under the common "
           "tags (banks, insurers and REITs use others), or files in IFRS."
           + (f" {skipped} filers without a revenue figure were left out by the revenue bounds." if skipped else "") + "_",
           "", "---", "**Source:** every company that filed an annual report under the code in the last 20 months (EDGAR full-text search), the SEC ticker file, "
           f"and XBRL frames (data.sec.gov/api/xbrl/frames, CY{yr}), retrieved {date.today().isoformat()}."]
    return "\n".join(out)
