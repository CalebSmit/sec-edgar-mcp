"""SEC EDGAR MCP server for guideline public company (GPC) valuation research.

    python server.py                      # stdio, for Claude Desktop on this computer
    python server.py --transport http     # Streamable HTTP on $PORT (default 8000), for Claude.ai

Over HTTP the MCP endpoint is /mcp and /health answers without auth (for the
host's health check). Auth, checked on every MCP request:

- MCP_API_KEY: requests must send "Authorization: Bearer <key>". In Claude.ai
  this is the custom connector's Request headers setting (a beta some
  organizations do not have yet).
- MCP_PATH_SECRET: additionally serves the endpoint at /<secret>/mcp with no
  header, for organizations without Request headers. The URL is then the
  credential: anyone who has it can query (public SEC data) through this
  server, so treat it like a password and rotate it if it leaks.

The HTTP server refuses to start with neither set, unless ALLOW_NO_AUTH=true.
"""
from __future__ import annotations

import argparse
import hmac
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

import anyio  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402
from starlette.responses import JSONResponse, PlainTextResponse  # noqa: E402

import tools  # noqa: E402

INSTRUCTIONS = """Live SEC EDGAR data for guideline public company (GPC) valuation work: why EBITDA margins and enterprise values
moved across a comp set, company lookup, 10-K business and risk text, as-reported financial statements with 10-Q year-to-date and LTM, segments and MD&A, keyword search of a
filing (for EBITDA add-backs and normalization), a side-by-side peer table, candidate comparables by SIC code, ratios,
insiders and 5% holders, trading multiples with medians and quartiles, the last eight quarters, and what changed in risk factors
or MD&A year over year. Pass as_of (a valuation date) to use only filings made public by then. Foreign filers (20-F, 40-F) are covered, in
their reporting currency. Each answer is fetched from sec.gov when
asked and ends with a Source block (company, CIK, form, filing date, accession number, sec.gov URL). Cite that block when
you use a figure, and never fill a figure the tools did not return. USD figures are in millions unless marked."""

mcp = MCPServer(name="SEC EDGAR (GPC research)", instructions=INSTRUCTIONS, version="1.0.0")
READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True)


async def _run(fn, *args):
    """edgartools is synchronous: run it in a worker thread so one slow filing does not stall other analysts."""
    try:
        return await anyio.to_thread.run_sync(lambda: fn(*args))
    except tools.UserError as e:
        raise ToolError(str(e)) from e
    except Exception as e:  # anything else: say what failed, without a traceback
        raise ToolError(f"{type(e).__name__}: {e}") from e


@mcp.tool(annotations=READ)
async def search_company(query: str) -> str:
    """Look up a company by name, ticker or CIK. Returns its CIK, tickers, exchange, SIC code and industry, fiscal
    year-end, filer category, and the dates and links of its three most recent 10-K, 10-Q and 8-K filings.
    Use this first when you only have a company name."""
    return await _run(tools.search_company, query)


@mcp.tool(annotations=READ)
async def get_gpc_business_profile(ticker: str, max_chars: int = 15000, risk_offset: int = 0) -> str:
    """Item 1 (Business) and Item 1A (Risk Factors) from the company's latest 10-K, to judge whether it is a
    comparable guideline company: products and services, end markets, customer concentration, geography.
    Text is split evenly within max_chars; Risk Factors are long, so pass risk_offset (given at the end of the
    section) to read further."""
    return await _run(tools.get_gpc_business_profile, ticker, max_chars, risk_offset)


@mcp.tool(annotations=READ)
async def get_financial_statements(ticker: str, years: int = 3, as_of: str | None = None) -> str:
    """Income statement, balance sheet and cash flow statement for the last `years` fiscal years (1 to 10), as the
    company reported them in its 10-Ks (its own line items and labels), plus year-to-date figures from the latest
    10-Q and an LTM column (fiscal year + current YTD - prior YTD) when a 10-Q is newer than the 10-K.
    USD millions except per-share figures."""
    return await _run(tools.get_financial_statements, ticker, years, as_of)


@mcp.tool(annotations=READ)
async def get_segment_and_mda(ticker: str, max_chars: int = 15000, offset: int = 0) -> str:
    """Revenue (and operating income where tagged) by business segment, geography and product for the latest two
    fiscal years with growth, from the latest 10-K's XBRL, followed by Item 7 (MD&A) text on the key drivers.
    Pass offset to read further into MD&A."""
    return await _run(tools.get_segment_and_mda, ticker, max_chars, offset)


@mcp.tool(annotations=READ)
async def search_filing_footnotes(ticker: str, keyword: str, filing_type: str = "10-K", max_matches: int = 8,
                                  which: str | None = None) -> str:
    """Search the latest filing of filing_type (10-K, 10-Q or 8-K; for an 8-K the press-release exhibits are
    included) for a term such as "restructuring", "stock-based compensation", "non-GAAP", "impairment",
    "acquisition", "litigation" or "one-time". Returns each matching paragraph with the paragraphs around it,
    to find EBITDA add-backs and normalization adjustments. Works on any form (DEF 14A for executive pay, S-4,
    20-F...). which: a past filing ("2024", "previous", a date or an accession number); default the latest."""
    return await _run(tools.search_filing_footnotes, ticker, keyword, filing_type, max_matches, which)


@mcp.tool(annotations=READ)
async def compare_gpc_peers(tickers: list[str]) -> str:
    """Side-by-side table for up to 15 peer tickers from each one's latest 10-K: SIC code, fiscal year-end, revenue,
    revenue growth, gross margin, operating margin, D&A and CapEx, with a source row per company and notes on any
    figure that had to be derived or is missing."""
    return await _run(tools.compare_gpc_peers, tickers)


@mcp.tool(annotations=READ)
async def list_filings(ticker: str, form: str = "10-K", limit: int = 10, before: str | None = None) -> str:
    """List a company's filings of one form type (10-K, 10-Q, 8-K, DEF 14A, S-1, 20-F, ...), newest first, with
    filing date, period, accession number and sec.gov link."""
    return await _run(tools.list_filings, ticker, form, limit, before)


@mcp.tool(annotations=READ)
async def get_filing_section(ticker: str, item: str, form: str = "10-K", offset: int = 0, max_chars: int = 15000) -> str:
    """Any item from the latest 10-K or 10-Q by number, e.g. "7A" (market risk), "8" (financial statements and notes),
    "2" (properties), "3" (legal proceedings). Pass offset to page through a long item."""
    return await _run(tools.get_filing_section, ticker, item, form, offset, max_chars)


@mcp.tool(annotations=READ)
async def explain_ebitda_margin_change(tickers: list[str], include_mdna: bool = True, as_of: str | None = None) -> str:
    """Why each company's EBITDA margin moved over the past year, for a whole comp set (up to 20 tickers) in one call.
    For each: LTM EBITDA and margin now vs the same period a year earlier, a basis-point bridge (gross margin, SG&A,
    R&D, other operating items, D&A) whose parts add up to the change, the actual lines inside "other operating
    items" (impairments, restructuring, gains on sales), 8-K events of the last 13 months (acquisitions, impairments,
    restructurings, and any non-reliance / restatement warning), and the MD&A sentences where management explains
    margins, from both the latest 10-Q and the 10-K. Takes about 20 seconds per company; run the whole set at once.
    as_of = "YYYY-MM-DD" (a valuation date) uses only filings made public by then."""
    import analysis
    return await _run(lambda: analysis.ebitda_margin_bridge(tickers, include_mdna, as_of)[0])


@mcp.tool(annotations=READ)
async def explain_ev_change(tickers: list[str], prices: dict[str, list[float]] | None = None, as_of: str | None = None) -> str:
    """Why each company's enterprise value moved over the past year, for a comp set: EV a year ago vs now, split
    into share price, share count, debt, cash and NCI/preferred effects (they add up to the change), and into LTM
    EBITDA growth vs change in the EV/EBITDA multiple. prices = {"TICKER": [price_now, price_a_year_ago]} from the
    firm's market data (Capital IQ, FactSet); if omitted, Yahoo Finance's unofficial endpoint is tried and the
    output says so. as_of = "YYYY-MM-DD" for the later price date (default today)."""
    import analysis
    return await _run(lambda: analysis.ev_bridge(tickers, prices, as_of)[0])


@mcp.tool(annotations=READ)
async def read_filing(ticker: str, form: str = "10-K", which: str | None = None, section: str | None = None,
                      offset: int = 0, max_chars: int = 15000) -> str:
    """Read any filing of any form (10-K, 10-Q, 8-K, DEF 14A proxy, S-1, S-4, 20-F, 6-K, 425...), latest or past.
    which: None (latest), "previous", a fiscal year ("2024"), a period or filing date ("2025-09-30"), or an accession
    number. section: an item ("7", "1A", "Part II, Item 1A"), an exhibit ("EX-99.1" = an 8-K's press release,
    "EX-21" = subsidiaries), or "full". Without a section it lists the filing's items and exhibits and starts reading
    from the top. Pass offset to page through long text."""
    import research
    return await _run(research.read_filing, ticker, form, which, section, offset, max_chars)


@mcp.tool(annotations=READ)
async def get_notes(ticker: str, note: str | None = None, form: str | None = None, which: str | None = None,
                    offset: int = 0, max_chars: int = 15000) -> str:
    """Notes to the financial statements of a 10-K or 10-Q (latest or past via which). Without note: the list of notes.
    With note = a number or words from a title ("debt", "leases", "income taxes", "acquisitions", "revenue",
    "segment", "commitments", "pension", "goodwill"): that note in full, with its tables."""
    import research
    return await _run(research.get_notes, ticker, note, form, which, offset, max_chars)


@mcp.tool(annotations=READ)
async def find_facts(ticker: str, keyword: str, form: str | None = None, which: str | None = None, limit: int = 40) -> str:
    """Every figure tagged in a filing's XBRL whose label or concept matches a word: e.g. "remaining performance
    obligation" (backlog), "repurchase", "effective tax rate", "operating lease", "goodwill", "warranty",
    "unrecognized tax", "maturities". Values with periods and breakdowns. For figures only in the text (headcount,
    store counts), use search_filing_footnotes."""
    import research
    return await _run(research.find_facts, ticker, keyword, form, which, limit)


@mcp.tool(annotations=READ)
async def fact_history(ticker: str, concept: str, period: str = "annual", limit: int = 12, as_of: str | None = None) -> str:
    """One tagged figure over many years or quarters (period="annual" or "quarterly"), each value with the filing
    it came from; where a period was restated, the latest filed value. concept: an XBRL name
    ("RevenueFromContractWithCustomerExcludingAssessedTax", "ShareBasedCompensation", "PaymentsForRepurchaseOfCommonStock")
    or a word ("dividends"). Tags that mean the same thing (Revenues and its ASC 606 successor) are merged."""
    import research
    return await _run(research.fact_history, ticker, concept, period, limit, as_of)


@mcp.tool(annotations=READ)
async def search_edgar(query: str, tickers: list[str] | None = None, forms: list[str] | None = None,
                       start_date: str | None = None, end_date: str | None = None, limit: int = 20) -> str:
    """Full-text search of EDGAR filings since 2001: which filings mention a phrase, optionally only for some
    tickers (a comp set), forms and dates ("YYYY-MM-DD"). E.g. "tariff refund" across the comp set's 10-Qs this
    year, or "going concern". Returns filings with links; read the passage with search_filing_footnotes using
    which=<accession number>."""
    import research
    return await _run(research.search_edgar, query, tickers, forms, start_date, end_date, limit)


@mcp.tool(annotations=READ)
async def ask_filings(question: str, tickers: list[str], years: int = 1, forms: list[str] | None = None, limit: int = 8,
                      as_of: str | None = None) -> str:
    """Ask a question of one or more companies' filings in plain words ("what is driving margins", "tariffs",
    "customer concentration") and get the passages that answer it, quoted, each with its filing. Reads the newest
    annual report, the 10-Q after it and the latest earnings release; years=5 gives the same topic in each of the
    last five annual reports, to see how what the company says has changed. Answer from the passages and cite them."""
    import ask
    return await _run(ask.ask_many, tickers, question, years, forms, limit, as_of)


@mcp.tool(annotations=READ)
async def find_comparable_companies(sic: str | None = None, like: str | None = None, min_revenue_m: float | None = None,
                                    max_revenue_m: float | None = None, year: int | None = None, limit: int = 40,
                                    min_assets_m: float | None = None, max_assets_m: float | None = None,
                                    states: str | None = None) -> str:
    """Candidate guideline companies: every listed SEC filer under one or more SIC codes ("3531" or "3523,3531"),
    or under the subject's code (like="CAT"), with fiscal-year revenue and operating margin from XBRL frames,
    filtered by revenue in USD millions. A starting list for building a comp set; read each business description."""
    import screen
    return await _run(screen.find_peers, sic, like, min_revenue_m, max_revenue_m, year, True, limit, min_assets_m, max_assets_m, states)


@mcp.tool(annotations=READ)
async def get_ratios(tickers: list[str], years: int = 3, as_of: str | None = None) -> str:
    """Ratios and trends for a comp set from the filed statements: LTM and fiscal years of margins (gross, EBIT,
    EBITDA, net, FCF), leverage (debt and net debt / EBITDA, debt / equity), EBIT / interest, ROIC, ROE, tax rate,
    working-capital days (DSO, DIO, DPO), CapEx / revenue and / D&A, SBC, shareholder returns, revenue CAGR.
    Formulas are printed with the table. Same lines as explain_ebitda_margin_change."""
    import ratios
    return await _run(lambda: ratios.ratios(tickers, years, as_of)[0])


@mcp.tool(annotations=READ)
async def get_trading_multiples(tickers: list[str], prices: dict[str, float] | None = None, as_of: str | None = None) -> str:
    """The guideline public company multiples table: for each company market cap, EV, and EV / revenue, EV / EBITDA,
    EV / EBIT, P / E and P / B on LTM figures from its latest filing, with high, quartiles, median, mean and low.
    prices = {"TICKER": price} from the firm's market data; if omitted, Yahoo's unofficial endpoint is tried and the
    output says so. Banks and insurers get P/E and P/B only."""
    import multiples
    return await _run(lambda: multiples.multiples(tickers, {k: [v] for k, v in (prices or {}).items()}, as_of)[0])


@mcp.tool(annotations=READ)
async def get_quarterly_trend(ticker: str, n: int = 8, as_of: str | None = None) -> str:
    """The last n fiscal quarters (default 8): revenue, growth on the year, gross, EBIT and EBITDA margins. Q4 is
    derived (fiscal year less nine months) and marked; quarterly D&A is the difference of year-to-date figures.
    For "is the trend turning" and seasonality, which an LTM view hides."""
    import quarters
    return await _run(quarters.quarters, ticker, n, as_of)


@mcp.tool(annotations=READ)
async def get_ownership(ticker: str, days: int = 365, max_filings: int = 80) -> str:
    """Insiders and 5% holders: open-market buys and sells from Form 4s over the last `days`, by insider, with the
    10b5-1 flag (grants and exercises counted separately), and each holder's latest Schedule 13D or 13G stake."""
    import owners
    return await _run(owners.ownership, ticker, days, max_filings)


@mcp.tool(annotations=READ)
async def compare_filing_sections(ticker: str, section: str = "1A", form: str = "10-K", which: str | None = None,
                                  max_items: int = 12) -> str:
    """What changed in a section from the year before: new, rewritten (with the old wording) and removed
    paragraphs. section: "1A" risk factors, "7" MD&A, "1" business, "3" legal proceedings, "7A" market risk.
    form "10-Q" compares with the same quarter a year earlier. which: the later filing (default the latest)."""
    import changes
    return await _run(changes.compare, ticker, section, form, which, max_items)


# ---------- HTTP: health check and auth ----------
@mcp.custom_route("/health", methods=["GET"], include_in_schema=False)
async def health(_request):
    return JSONResponse({"ok": True})


class Auth:
    """Bearer key on /mcp, and optionally /<secret>/mcp with no header. Everything else but /health is 404."""

    def __init__(self, app, api_key: str, path_secret: str):
        self.app, self.key, self.secret = app, api_key, path_secret

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if path == "/health":
            return await self.app(scope, receive, send)
        if self.secret and (path == f"/{self.secret}/mcp" or path == f"/{self.secret}/mcp/"):
            scope = dict(scope, path="/mcp", raw_path=b"/mcp")
            return await self.app(scope, receive, send)
        if path.rstrip("/") == "/mcp":
            if not self.key and not self.secret:
                return await self.app(scope, receive, send)        # ALLOW_NO_AUTH
            got = dict(scope.get("headers") or []).get(b"authorization", b"").decode("latin-1")
            if self.key and hmac.compare_digest(got.encode(), f"Bearer {self.key}".encode()):
                return await self.app(scope, receive, send)
            return await PlainTextResponse("Unauthorized", status_code=401,
                                           headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
        return await PlainTextResponse("Not found", status_code=404)(scope, receive, send)


def http_app():
    key = os.environ.get("MCP_API_KEY", "").strip()
    secret = os.environ.get("MCP_PATH_SECRET", "").strip().strip("/")
    if not key and not secret and os.environ.get("ALLOW_NO_AUTH", "").lower() != "true":
        sys.exit("Refusing to serve HTTP without auth: set MCP_API_KEY and/or MCP_PATH_SECRET (or ALLOW_NO_AUTH=true).")
    if secret and not re.fullmatch(r"[A-Za-z0-9_-]{24,}", secret):
        sys.exit("MCP_PATH_SECRET must be 24 or more letters, digits, - or _ (it is the password, and it goes in a URL).")
    # host="0.0.0.0" keeps the SDK from turning on localhost-only Host checks, which would
    # reject requests that reach a cloud server under its public name.
    app = mcp.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0")
    return Auth(app, key, secret)


def main() -> None:
    ap = argparse.ArgumentParser(description="SEC EDGAR MCP server")
    ap.add_argument("--transport", choices=["stdio", "http"], default=os.environ.get("MCP_TRANSPORT", "stdio"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    a = ap.parse_args()
    tools.configure()
    if a.transport == "stdio":
        mcp.run("stdio")
        return
    import uvicorn
    uvicorn.run(http_app(), host="0.0.0.0", port=a.port, proxy_headers=True, forwarded_allow_ips="*", log_level="info")


if __name__ == "__main__":
    main()
