# Seven-hour improvement plan

Started 2026-11-27 13:50 CST; ends 20:50. The goal: by the end, an analyst can ask
Claude.ai anything about a company or a comp set that its filings can answer, and get a
right, sourced answer the first time, inside Claude.ai's sandbox.

Rules for the whole run: no figure the filings did not give; every output keeps its
Source block; no employer or client names anywhere in this repo; the SEC contact
email lives only in `dist/` (gitignored); commit after each phase; tests pass before
every commit. Update the log at the foot after each phase, so the plan survives a
context reset.

## Phase 1 (13:50-14:50): an evaluation set, and a baseline

The rest of the run is measured against this.

- `eval/questions.yaml`: about 40 real analyst questions, each with the command(s)
  that should answer it and what a correct output must contain. Spread across
  industries whose filings differ: industrials (CAT, DE), software (MSFT, CRM),
  retail with 52/53-week years (WMT, TGT), banks with no COGS (JPM, USB), insurers
  (TRV), REITs (O, PLD), utilities (XEL), a recent IPO, a spin-off, a company that
  changed fiscal year, a foreign filer on 20-F (IFRS) and 40-F, small caps.
- `eval/run.py`: runs every question through the CLI, records time, errors, blank
  cells and output size; writes `eval/report.md`.
- Baseline run. Every crash, blank and wrong-looking figure becomes a task for
  Phase 2.

## Phase 2 (14:50-16:20): make it right on every kind of company

- Fix each failure from the baseline, worst first. Expected ones:
  - banks and insurers: no gross margin; EBITDA is not meaningful; say so instead of blanks;
  - REITs: FFO lines;
  - 20-F/IFRS facts (ifrs-full taxonomy) in facts, history and statements;
  - 52/53-week fiscal years and fiscal-year changes in LTM and "same period a year earlier";
  - companies with no prior-year 10-Q;
  - multiple share classes in the EV share count.
- **Automated cross-check:** for every eval company, revenue, operating income and
  net income from the statement path must match the companyfacts value for the same
  period. Mismatches are bugs or are explained in the output.
- An offline test for each fix (recorded fixtures, no network).

## Phase 3 (16:20-17:20): run it the way Claude.ai will

- A clean Linux container (podman, python:3.12-slim, no cache): install exactly as
  SKILL.md says, unzip the built skill, run the eval from inside it.
- Measure cold start, pip time, memory peak, per-command time; Claude.ai's code
  tool has a per-command time limit, so any command over about 90 s gets a faster
  path or a `--quick` mode.
- Proxy: Claude.ai's egress goes through a proxy. Confirm edgartools and urllib honour
  `HTTPS_PROXY` and a custom CA bundle (test through a local proxy in the
  container). If they don't, patch it in `configure()`.
- Read-only or temporary home directory: edgartools' cache path must fall back
  to /tmp.
- SEC throttling: when sec.gov answers 403/429 (shared IPs), the message names the
  cause and the fix, and it retries with backoff.

## Phase 4 (17:20-18:50): what analysts ask that it cannot yet answer

In order of value for guideline-public-company work:

1. **Find comparables** (`screen`): companies by SIC code and revenue range from
   XBRL frames (`/api/xbrl/frames`), with FYE and latest filing. This is how a comp set is
   built, and today it has to come from memory.
2. **Ratios and trends** (`ratios`): leverage (debt/EBITDA), coverage, ROIC, working-capital
   days, CapEx/D&A, revenue CAGR, 5-year and LTM, from the filed figures, with the
   formula printed under the table.
3. **Ownership and insiders** (`owners`): Form 4 insider buys and sells over 12 months,
   13D/13G holders over 5%.
4. **What changed** (`diff`): risk factors and MD&A of this year's 10-K against
   last year's, added and removed paragraphs only.
5. **Comp-set pack** (`pack`): one command, one Excel workbook: peers, margins
   bridge, EV bridge (if prices are given), ratios, sources tab.
6. **Saved comp sets**: `--set comps.txt` anywhere a ticker list goes.

Each one gets the MCP tool, the CLI subcommand, a SKILL.md row, an eval question
and a test.

## Phase 5 (18:50-19:50): output an analyst trusts

- Excel: number formats, frozen headers, a Sources sheet with links, one sheet per
  command; checked by opening it with openpyxl and by eye.
- Token economy: outputs sized for a chat (defaults cut, `--full` for more), since
  long outputs crowd Claude's context on a 10-company comp set.
- Error messages: each says what to do next.
- A fresh-eyes review by a subagent playing an analyst on a comp set it has
  never seen, using only SKILL.md and the CLI; fix what confuses it.

## Phase 6 (19:50-20:50): finish

- Full eval re-run (local and in the container); the report goes in `eval/report.md`.
- README and SKILL.md current; SKILL.md stays under about 250 lines.
- Build `dist/sec-edgar.zip`, unzip-and-run test, scan for private names, commit, push.
- A short summary for Caleb: what changed, the eval numbers before and after,
  what is still unproven.

## Log

- 13:50 Plan written.
- 14:20 Baseline: 33 of 43 pass, with loose checks. Every margin set of three or more companies timed out at 600 s;
  20-F and 40-F filers failed everywhere; Deere's MD&A came back as a one-line cross-reference.
- 14:32 Cause of the slowness found: `Filing.period_of_report` downloads the whole submission. Cold six-company
  margins: over 10 minutes (318 MB) to 75 s (21 MB). Committed with foreign filers, banks, screen, ratios,
  owners, changes (9fd08f4).
- 14:45 Second eval: 49 of 52 with stricter checks (the three were fixed after it ran). Cross-check: revenue and
  operating income match companyfacts exactly for all 18 companies, both periods; D&A differences are
  companyfacts' own mis-tags (Salesforce: the statement says 3,631, companyfacts 1,491).
- 14:50 Added: pack (one workbook), formatted Excel with a Sources sheet, saved comp-set files, MD&A quotes
  with their segment heading, Deere's MD&A found through its caption. Next: container test, `multiples`
  (EV/revenue, EV/EBITDA, P/E, P/B with medians and quartiles: the GPC table itself), edge cases
  (share classes, recent IPOs, fiscal-year changes), a fresh-eyes analyst review.
- 15:05 multiples (live Excel formulas, checked by recalculating in Excel), CNH's unmapped debt line, share
  classes (Berkshire flagged), parsing two filings at a time, item text cached on disk (profile 11 s -> 2 s).
- 15:10 Container test passes 9 of 9 behind a TLS-intercepting proxy (lower-case https_proxy, CA in
  REQUESTS_CA_BUNDLE). Margins for four companies cold: 130 s, about 1 GB peak.
- 15:12 --as-of valuation dates (known or knowable).
- 15:17 First analyst review (pumps comp set) found: FLS and XYL D&A missing depreciation (my IFRS rule
  regressed them), a loss labelled a gain, ev silently replacing single prices with Yahoo's, a negative tax
  rate, stale 10-K notes. All fixed and checked live.
- 15:25 Quarterly trend (Q4 derived; four quarters add up to the bridge's LTM). Broad sweep over 48
  companies running; second review (software and consumer, ad hoc questions) running.
- 15:30 Sweep: 46 of 48 clean; FedEx (fiscal calendar change: last two fiscal years compared) and
  UnitedHealth (managed care is not an insurer) fixed.
- 15:38 Second review found: Salesforce's quarterly D&A negative (three-month cash flow column taken as
  year to date), Nike's debt note wrong (10-Q had none), EX-99.1 vs EX-99, quarters one ticker only, CLI
  hints naming MCP tools, 53-week years unflagged. All fixed.
- 15:45 Intuit's net income read as its pretax income (a mis-mapped row); every blank ratio now says why.
- 15:49 69-company cross-check with net income: 418 exact matches; fixed continuing-operations P/E
  (Middleby 163x -> 22.7x), recast year-earlier figures flagged (Honeywell), Flowserve's zero revenue tag in
  the screen, proxies read from the primary document (4 min 21 s -> 5 s for a search, 128 s -> 3 s to read).
- 16:07 Third review (Claude's whole answer, distributors): Ferguson's fiscal-year change gave a wrong LTM
  (now refused, latest fiscal year used); Grainger's $196M one-time loss now quoted; not-pro-forma also from
  acquisition cash; notes units, takeover hints, nearest-period --which, history --as-of.
- 16:26 Fourth review (small caps): Aebi Schmidt's EV understated by $490M (unmapped term-loan concept); P/E
  flagged when non-operating items dominate (Blue Bird); debt-note synonyms; wrong-match search warning.
- 16:33 Debt cross-check over 76 companies: two faults in the newest rule (FedEx's other liabilities taken
  for debt; lease lines), fixed. Eval 57 of 57. Final build: 14 of 14 commands in the proxied container,
  smoke test 21 tools.
- 17:00 Fifth review (banks, brokers, REITs, foreign): Toyota's yen labelled USD (Unit_JPY), brokers treated
  as insurers, same-day 8-Ks, Novartis' revenue, debt and interest, P/TBV for banks. Fixed.
- 17:19 Items read from the primary document when clearly the item: 3-8x faster (six-company margins with
  MD&A, fully cold, 117 s).
- 17:30-18:20 Four more 40-company sweeps (small caps, mid caps, industrials and hardware, services, REITs
  and utilities): 10-K/A amendments taken for annual reports, the year-earlier YTD column chosen by position,
  unmapped intangibles amortization (TransDigm), Kroger's and Con Edison's debt, AEP's totals, floorplan
  payables. Fixed, each with a test.
- 18:40 230-company cross-check: revenue matches companyfacts exactly in 430 of 452 comparable figures,
  operating income 369 of 389, net income 385 of 423 (net income now on one concept across LTM columns),
  debt 168 of 192.
- 18:53 Sixth review (the first comp set again, as of a valuation date): quarters --as-of, pack's flags,
  P/TBV n/m for thin tangible book, low-interest flag, --which on 10-Qs. Fixed.
- 19:30 Foreign-filer sweep (30 20-F and 40-F filers): UK balance sheets print liabilities negative, so
  Diageo's and AstraZeneca's EV subtracted their debt; BHP's "interest bearing liabilities"; TotalEnergies'
  interest under its own concept. Fixed; US filers unchanged.
- 19:40 Final: eval 57 of 57, 29 offline tests, smoke test 21 tools, final zip in the proxied container.
