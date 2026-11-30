# sec-edgar-mcp

Live SEC EDGAR data inside Claude.ai, for guideline public company (GPC)
valuation and market research. Ask Claude about a company's 10-K, 10-Q or
8-K and it calls this server, which fetches the filing from sec.gov at that
moment. There's no copy to keep up to date: a filing the SEC posted a minute
ago is found.

Every answer ends with a **Source** block naming the filing it came from:
company, CIK, ticker, form, filing date, period, accession number and the
sec.gov link. Use it to trace any figure to the filing.

## The tools

| Tool | What it returns |
|---|---|
| `find_comparable_companies(sic or like, min_revenue_m, max_revenue_m)` | Candidate guideline companies: every listed filer under one or more SIC codes (or the subject's), largest first, with fiscal-year revenue and operating margin from XBRL frames. Five requests, whatever the industry's size. |
| `get_trading_multiples(tickers, prices)` | The guideline public company table: market cap, EV, and EV / revenue, EV / EBITDA, EV / EBIT, P / E and P / B on LTM figures, with high, quartiles, median, mean and low. n/m (zero or negative denominators) is left out of the statistics; banks and insurers get P/E and P/B only; share classes are listed, and flagged when they are not one-for-one. |
| `get_ratios(tickers, years=3)` | LTM and fiscal years of margins, leverage (debt and net debt / EBITDA), EBIT / interest, ROIC, ROE, tax rate, DSO / DIO / DPO, CapEx, SBC, shareholder returns and revenue CAGR, from the same filed statements as the margin bridge. Formulas print with the table. |
| `get_quarterly_trend(ticker, n=8)` | The last eight fiscal quarters: revenue, growth on the year, gross, EBIT and EBITDA margins. Q4 is derived (fiscal year less nine months) and marked; quarterly D&A is the difference of year-to-date cash flow figures. The last four quarters add up to the LTM in the margin bridge. |
| `get_ownership(ticker)` | Insider open-market buys and sells from Form 4s over a year, by insider, with the 10b5-1 flag (grants and exercises counted apart), and each 5% holder's latest Schedule 13D or 13G. |
| `compare_filing_sections(ticker, section="1A")` | What changed in risk factors (or MD&A, business, legal) since last year's filing: new, rewritten (with the old wording) and removed paragraphs. |
| `explain_ebitda_margin_change(tickers)` | For a whole comp set: LTM EBITDA margin now vs a year earlier, a basis-point bridge whose parts add up (gross margin, SG&A, R&D, other operating items, D&A), the lines inside "other operating items" (impairments, restructuring, gains), 8-K events of the last 13 months (acquisitions, impairments, restatement warnings), and management's own MD&A explanation from the 10-Q and the 10-K. |
| `explain_ev_change(tickers, prices)` | For a comp set: EV a year ago vs now, split into share price, share count, debt, cash and NCI/preferred (adding up to the change), and into EBITDA growth vs change in the EV/EBITDA multiple. Pass prices from your market data; without them it tries Yahoo Finance's unofficial endpoint and says so. |
| `search_company(query)` | A company by name, ticker or CIK: SIC code and industry, fiscal year-end, filer category, and the latest three 10-K, 10-Q and 8-K filings with links. |
| `get_gpc_business_profile(ticker)` | Item 1 (Business) and Item 1A (Risk Factors) from the latest 10-K, for judging comparability. Long sections page with `risk_offset`. |
| `get_financial_statements(ticker, years=3)` | Income statement, balance sheet and cash flow statement **as the company reported them** (its own lines and labels) for up to 10 years, joined across 10-Ks. Also year-to-date figures from the latest 10-Q, and an LTM column (fiscal year + current YTD − prior YTD). |
| `get_segment_and_mda(ticker)` | Revenue by segment, geography and product for two years with growth, from the 10-K's XBRL, then Item 7 (MD&A). |
| `search_filing_footnotes(ticker, keyword, filing_type="10-K")` | Every paragraph mentioning a term ("restructuring", "stock-based compensation", "non-GAAP", "impairment", "acquisition"), with the paragraphs around it. On an 8-K it searches the press release exhibits too. |
| `compare_gpc_peers(tickers)` | Up to 15 peers side by side: SIC, fiscal year-end, revenue, growth, gross and operating margin, D&A, CapEx. Includes a source row per company, and notes on any figure that had to be calculated or is missing. |
| `read_filing(ticker, form, which, section)` | Any filing of any form, latest or past (a year, a date, `previous` or an accession number): its items and exhibits, any item, any exhibit (an 8-K's press release is `EX-99.1`), or the whole text. |
| `get_notes(ticker, note)` | The notes to the financial statements: the list, or one note in full with its tables (debt, leases, taxes, acquisitions, pensions, revenue). |
| `find_facts(ticker, keyword)` | Every figure tagged in a filing matching a word: backlog ("remaining performance obligation"), buybacks, tax rate, warranty, goodwill. |
| `fact_history(ticker, concept)` | One figure over up to 60 years or quarters, each value with its accession number. Tags that mean the same thing are merged: Oshkosh's revenue moved from `Revenues` to the ASC 606 tag in 2018, and the series would otherwise stop there. |
| `search_edgar(query, tickers, forms, dates)` | EDGAR full-text search since 2001: which filings mention a phrase, across a comp set or all of EDGAR. |
| `list_filings(ticker, form)` | Any form type (10-K, 10-Q, 8-K, DEF 14A, S-1, 20-F...), newest first. |
| `get_filing_section(ticker, item, form="10-K")` | Any item by number, such as 7A (market risk), 8 (statements and notes) or 3 (legal proceedings). |

Example prompts in Claude.ai:

> Find guideline public companies for a mid-sized agricultural equipment
> maker. Start with CAT, DE, CNH and AGCO: compare them, then check each
> one's business description for end markets and customer concentration.

> Pull AGCO's statements for five years and LTM, then search its latest 10-K
> for restructuring and impairment charges I might add back to EBITDA.

> Here's our comp set for the subject: CAT, DE, CNH, AGCO, TEX, OSK. Why did each one's EBITDA margin
> move over the last year? Then explain their EV changes; prices are CAT 561.31 now vs 573.73 a year ago, ...

### How the figures are built (read this before relying on them)

- **LTM** comes from each company's own XBRL statements: the fiscal year in the
  10-K, plus this year's YTD, minus last year's YTD from the latest 10-Q. It is
  compared with the filing for the same fiscal period a year earlier.
- **EBITDA** is reported operating income plus D&A from the cash flow
  statement, unadjusted. D&A is the combined line if there is one; otherwise it
  is depreciation plus amortization of intangibles (under whatever caption or
  company tag: a broker's bare "Amortization" is its acquired intangibles).
  Where the cash flow statement shows none, the figure tagged in the notes is
  used and named. Companies without an operating income line use pretax income
  plus interest expense, less every non-operating line the statement shows (or
  revenue less total operating expenses when there is no pretax line either),
  and the output says which.
- **A loss is a loss.** A line captioned "Net loss" is printed as a positive
  number; it is read from the element's own sign, not the caption's.
- **Revenue** is net of excise taxes where the statement shows both.
- **Signs:** filers differ. Caterpillar shows costs as positive numbers and
  Terex's 10-Q as negative. Each statement is normalized to costs-positive
  before anything is compared.
- **Other operating items** lists its actual lines from both years. A one-off
  charge a year ago, such as AGCO's $369.5M of impairments, is often the whole
  story. A last line states anything the listed lines don't explain.
- **EV** = price x cover-page shares + debt (short-term, current portion and
  long-term, never counting the current portion twice; operating leases
  excluded, by the caption and not the tag) + preferred + noncontrolling
  interest - cash, short-term investments and current marketable securities.
  Shares are the parent's (a subsidiary co-registrant's are not added) and are
  checked against the balance sheet's count. Captive finance debt is included
  and flagged. The multiples and the pack print the lines used for each
  company, so debt can be checked against the debt note.
- **Recasts.** After a spin-off or sale, the year-earlier period is taken as
  the later filing restates it; where no twelve months on one basis exist yet,
  year to date is compared with year to date and labelled as such.

- **Statements are as reported.** They are built from the XBRL statements
  in the company's own 10-Ks, not the SEC's pooled "company facts". In
  testing, the pooled data put Caterpillar's cost of revenue at $49M.
- **Later years win.** The latest 10-K sets the lines and labels. Earlier
  years come from earlier 10-Ks, and if a year was restated, the newer
  figure is used.
- **LTM** is computed only where the same XBRL line is in both the 10-K and
  the 10-Q. Otherwise the cell is left blank. Per-share figures are never
  summed.
- **Peer table:** a figure the 10-K doesn't report is left blank, and a note
  says why. Deere, for example, has no operating income line. Gross margin
  calculated as revenue minus cost of revenue is marked as calculated, and
  so is a D&A taken from a company-specific line.
- **Nothing is normalized.** Add-backs and adjustments are the analyst's
  call. The keyword search finds the disclosures to base them on.
- **Valuation dates.** `as_of` (`--as-of` in the Skill) on the margin and EV bridges, ratios, multiples and
  the pack uses only filings made public on or before that date: what was known or knowable then.
- **Foreign filers** (20-F, 40-F) are read like 10-K filers: their IFRS
  statements, in the reporting currency, which every table names. They file
  no 10-Q, so their latest period is the fiscal year. EV needs their price
  per ordinary share in that currency, not the US ADR quote, and refuses to
  guess one.
- **Banks and insurers** get no EBITDA bridge or EV (EBITDA means nothing
  when interest is the cost of the product); the output says what to use
  instead.
- **Ratios** come from the filed statements too. A first version read the
  pooled company facts, and Caterpillar came out with 135,087 days of
  inventory.
- **Debt** is the balance sheet's short-term, current and long-term debt, plus
  any line under a company's own debt concept (Aebi Schmidt's term loans), named
  and marked for checking. Finance leases count; operating leases and liability
  totals never do. Without a debt line, the EV output says so rather than
  counting zero.
- **P/E** uses net income to common shareholders, from continuing operations
  when there are discontinued ones, and is flagged when non-operating items
  are over a quarter of pretax income. Banks get P/TBV and P/B, not EV multiples.
- **Around the figures**, the multiples and the margin bridge say what a table
  cannot: a finance arm inside the debt, a deal closed after the share count,
  results or a material agreement filed after the latest 10-Q, a merger proxy
  on file (the price is then a deal price), a report more than a year old, a
  possible Up-C. A company left out of a table is named with the reason.
- **What the output flags**, so a move is not read as the business changing:
  acquisitions inside the window (not pro forma; from 8-K item 2.01 or cash
  paid above 2% of revenue), 53-week years, year-earlier figures the latest
  filing recasts, D&A that looks too low, EBIT built from pretax income, a
  fiscal calendar change (then the latest fiscal year is used, never a spliced
  LTM), one-time items management names with amounts, share classes that are
  not one-for-one.
- **Checked five ways** (`eval/`, `lab/`, and `lab/NOTEBOOK.md` for what each found):
  1. *An evaluation set*: `eval/questions.py`, 74 analyst questions across industries whose filings differ;
     `python eval/run.py` writes `eval/report.md` (74 of 74 pass).
  2. *A second source*: `eval/crosscheck.py` rebuilds LTM revenue, operating income, D&A, net income and debt from
     the SEC's company facts. On 250 companies drawn at random by size (`lab/random_sample.py`), where company
     facts has a figure: revenue 251 of 264, operating income 246 of 258, net income 226 of 277, debt 82 of 94. The differences left were read one by one: foreign filers (company facts holds
     a dollar translation), preferred dividends and noncontrolling interests, and the reference's own gaps.
  3. *Past valuation dates*: forty companies as of 2012, 2015, 2018, 2020 and 2022 (`lab/as_of_history.sh`).
  4. *Simulated analysts*: sixteen passes by agents given only SKILL.md and a request written the way people
     write them (a private HVAC distributor, a 2019 litigation date, a 2016 estate, insurance brokers, software,
     REITs, banks, utilities). What they found is in `lab/BACKLOG.md` and the commit log.
  5. *The sandbox*: `eval/sandbox_test.sh` runs the built zip in a clean container whose only way out is a
     TLS-intercepting proxy, the last command as an ordinary user from a read-only skill folder (20 of 20 commands);
     `lab/fault_test.sh` makes that proxy fail seven ways (throttle page, blocked domain, 429, 500, a block page
     under status 200, a stall, one request in three failing) to check the message each gives;
     `lab/pyver_test.sh` runs it on Python 3.10, 3.11 and 3.13.

The Skill has one more command, `pack`, which writes the whole comp set (margin bridge, ratios, multiples-ready EV
bridge when prices are given) into one formatted workbook with a Sources sheet. A file of tickers (`comps.txt`) can
stand in for the ticker list in any command.

## No server at all: install it as a Claude.ai Skill

Claude.ai can run Python in its own sandbox. Packaged as a Skill, the same
code runs there whenever someone asks about a filing: nothing to host,
nothing stored, always current.

1. Build the zip, with your contact line for the SEC:
   `python build_skill.py --user-agent "Your Name you@yourfirm.com"`
   This writes `dist/sec-edgar.zip`. The `dist/` folder is git-ignored, so your
   email never enters the repository.
2. **Let the sandbox reach sec.gov.** On Team or Enterprise, an Owner goes to
   **Organization settings > Capabilities** and makes sure **Code execution
   and file creation** is on. They then set network egress to **package
   managers and specific domains** and add `www.sec.gov`, `data.sec.gov` and `efts.sec.gov` (full-text search).
   The zip carries edgartools and its small dependencies; package managers are needed only where the
   sandbox lacks pandas, numpy, pyarrow or lxml.
3. **Add the Skill.**
   - **For everyone:** an Owner goes to **Organization settings > Plugins &
     skills**, clicks **Add > Upload a skill** and picks the zip.
   - **Just for you:** go to **Customize > Skills**, click **+ > Create skill**
     and choose **Upload a skill**.
4. Ask something like "Compare CAT, DE and AGCO as guideline companies." Claude
   runs the Skill, which installs edgartools from its own files (`sec.py setup`) and fetches from sec.gov.

The Skill's commands (`scripts/sec.py`; SKILL.md tells Claude which to use for what):

| Comp set | One company | Finding and reading |
|---|---|---|
| `screen` comparables by SIC code | `profile` business and risks | `search` a company |
| `peers` side-by-side table | `financials` statements, YTD, LTM | `filings` any form, 8-K items named |
| `margins` why EBITDA margin moved | `quarters` the last eight quarters | `read` any filing, item or exhibit |
| `ev` why EV moved | `segments` segments and MD&A | `footnotes` keyword search in a filing |
| `ratios` leverage, returns, working capital | `notes` notes to the statements | `fulltext` across all of EDGAR |
| `multiples` the GPC table, live in Excel | `facts`, `history` any tagged figure | `changes` what is new this year |
| `pack` all of it in one workbook | `owners` insiders and 5% holders | `section` any item by number |
| `ask` the same question of each company | `ask` any question, answered with quoted passages | `ask --years 5` a topic over time |
|  | `whoami` your own address to the SEC | `doctor` what is wrong when nothing works |

For the people who will use it: [docs/USING.md](docs/USING.md) (how to ask, what to check, what it cannot do).
For the Owner: [docs/ADMIN.md](docs/ADMIN.md) (the contact line, network access, what to expect with many users).
What changed in each version: [CHANGELOG.md](CHANGELOG.md).

Tested in a clean `python:3.12-slim` container whose only way out is a TLS-intercepting proxy
(`eval/sandbox_test.sh`): `pip install` from PyPI about 2.5 minutes through the proxy (setup from the zip's own
files is 5 to 6 seconds where pandas, numpy, pyarrow and lxml are there already: `lab/bundle_test.sh`), margins for four companies
130 seconds cold with MD&A (about 1 GB of memory at peak), most other commands under 30 seconds. A
second question about the same filings is much faster: statements and text are kept on disk for the
rest of the conversation.

Anthropic's own pages describe these settings:
[using Skills](https://support.claude.com/en/articles/12512180-using-skills-in-claude),
[provisioning Skills for an organization](https://support.claude.com/en/articles/13119606-provisioning-and-managing-skills-for-your-organization),
and [code execution and network access](https://support.claude.com/en/articles/12111783-create-and-edit-files-with-claude).

The server below suits firms that would rather not open network egress, or
that want the tools inside Claude Desktop and other MCP clients too.

## Run it in the cloud (always on, always current)

Claude.ai connects to a server at a public HTTPS address, so this has to
run somewhere other than your laptop. The instructions below use
**Render**: its Starter plan (about $7 a month when this was written; check
current pricing) keeps the server always on, and it redeploys
itself whenever this repository changes. Any host that runs a Dockerfile
works the same way (Azure Container Apps, Google Cloud Run, Railway, Fly.io).

1. Sign in at [render.com](https://render.com). Click **New > Blueprint** and
   pick this repository. Render reads `render.yaml`.
2. When asked, fill in:
   - `SEC_EDGAR_USER_AGENT`: your firm's name and a contact email, for example
     `Acme Valuation Research research@acme.com`. The SEC requires this. It's
     how they contact you instead of blocking you.
   - `MCP_PATH_SECRET`: leave it blank for now. See step 5.
3. Click **Apply**. The first build takes a few minutes. The **Logs** tab
   should end with `Uvicorn running`.
4. Go to **Environment** and copy `MCP_API_KEY`. Render generated it. Treat it
   like a password.
5. Your server address is `https://<service-name>.onrender.com/mcp`.

**Memory: give it 1 GB.** Measured peak was about 440 MB with the default cache, during a six-company comparison plus a five-year statement pull; two people asking at once can double that.

**One instance only.** The SEC allows 10 requests a second per IP. The
server holds itself to 8 inside one process, and a second instance would
double that.

## Connect it in Claude.ai

The steps follow Anthropic's
[custom connector guide](https://claude.com/docs/connectors/custom) and
[authentication notes](https://claude.com/docs/connectors/building/authentication).

**Team or Enterprise:** an Owner adds it once for everyone.

1. Go to **Organization settings > Connectors**, then **Add > Custom**, and
   choose **Web**.
2. Name it `SEC EDGAR`. For the server URL, enter
   `https://<service-name>.onrender.com/mcp`.
3. Under **Authentication**, choose **No sign-in**.
4. Open **Request headers** and choose `authorization`. For the value, enter
   `Bearer ` followed by the key: the word Bearer, a space, then the key.
   Claude sends exactly what you type. Mark it **Required**.
5. Click **Add**. Each person then turns it on from the tools and connectors
   menu in a chat.

**If there is no Request headers section:** that option is a beta, and not
every organization has it yet. Use the secret path instead:

1. Generate a secret:
   `python -c "import secrets; print(secrets.token_urlsafe(32))"`
2. In Render, set `MCP_PATH_SECRET` to the secret, and save. Render restarts
   the server.
3. In Claude.ai, add the connector with **No sign-in** and the URL
   `https://<service-name>.onrender.com/<secret>/mcp`.

With the secret path, the URL itself is the password. Anyone who has the
URL can query public SEC data through your server, and it will appear in
Render's request logs. Share it only with the person adding the connector.
If it leaks, change it in Render and update the connector.

**Pro or Max (one person):** go to **Settings > Connectors > Add custom
connector** and use the same URL and auth.

You can't edit a connector's authentication after adding it. To change the
key, delete the connector and add it again.

## Test it on your own computer first (Claude Desktop)

```bash
git clone https://github.com/CalebSmit/sec-edgar-mcp
cd sec-edgar-mcp
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env          # then set SEC_EDGAR_USER_AGENT in .env
```

Then, in Claude Desktop, open **Settings > Developer > Edit Config**
(`claude_desktop_config.json`) and add the server, using your own paths:

```json
{
  "mcpServers": {
    "sec-edgar": {
      "command": "C:\\path\\to\\sec-edgar-mcp\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\sec-edgar-mcp\\server.py"]
    }
  }
}
```

Restart Claude Desktop. The tools appear under the connectors icon.

To run the HTTP server locally and check it end to end:

```bash
set MCP_API_KEY=anything-long
python server.py --transport http            # http://localhost:8000/mcp
python tests/smoke_http.py http://localhost:8000 anything-long
python -m unittest discover tests            # offline tests
```

## Settings

| Variable | Needed | What |
|---|---|---|
| `SEC_EDGAR_USER_AGENT` | yes | `"Company Name contact@company.com"`. The SEC blocks requests without it. |
| `MCP_API_KEY` | for HTTP | Requests must send `Authorization: Bearer <key>`. |
| `MCP_PATH_SECRET` | optional | Also serves the server at `/<secret>/mcp` with no header. At least 24 characters, using only letters, digits, `-` and `_`. |
| `SEC_RATE_LIMIT_PER_SEC` | optional | Defaults to 8. The SEC's limit is 10. |
| `EDGAR_LOCAL_DATA_DIR` | optional | The HTTP cache folder. Defaults to `/data/edgar` in Docker. |
| `PARSED_FILING_CACHE` | optional | How many parsed filings to keep in memory (default 4). Each can take 50 to 100 MB. |
| `SEC_CACHE_DIR` | optional | Where extracted statements are kept (small pickles, one per filing). |
| `HTTPS_PROXY` / `https_proxy`, `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` | optional | Behind a proxy. edgartools reads only the upper-case proxy variable and `SSL_CERT_FILE`, so the lower-case and `REQUESTS_CA_BUNDLE` forms are copied over at start-up. |

Without `MCP_API_KEY` or `MCP_PATH_SECRET`, the HTTP server refuses to
start, unless `ALLOW_NO_AUTH=true`.

## Freshness and caching

- A company's filing list and XBRL facts are re-fetched after 30 seconds
  (edgartools' cache rules). "Latest 10-K" therefore always means the latest
  one on EDGAR.
- A filed document never changes. Once downloaded it is cached, and once
  parsed it is kept in memory, keyed by accession number. A second question
  about the same filing takes a fraction of a second. The statements taken
  from a filing are also kept on disk (`SEC_CACHE_DIR`, default inside
  `EDGAR_LOCAL_DATA_DIR`), so margins, EV and ratios on one comp set parse
  each filing once.
- A filing's period is read from the company's filing list. edgartools'
  `period_of_report` downloads the whole submission to find it, and reading
  it for every candidate filing made a cold six-company run take over ten
  minutes; it takes about 75 seconds now.

## What leaves the server

Only requests to sec.gov, carrying your `SEC_EDGAR_USER_AGENT`. The server
stores nothing about the people using it. The host's logs record each
request (time and path, not the question asked). The tool calls themselves
name tickers: anyone with access to the host can see which companies were
looked up.

## Built with

[edgartools](https://github.com/dgunning/edgartools) (MIT) for EDGAR access and
XBRL parsing, and the [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk).
This is not affiliated with or endorsed by the SEC.
