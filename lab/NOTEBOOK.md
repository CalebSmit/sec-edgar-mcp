# Lab notebook

One entry per experiment: question, method, numbers, what changed.

## E1: companies nobody chose (2026-11-28, 11:50-12:55)

**Question.** Yesterday's 270 companies were picked by hand. What breaks on companies drawn at random?

**Method.** `lab/random_sample.py`: 250 filers from the SEC's ticker file, 50 from each of five size bands
(rank 0-500 down to 5,000-8,000), margins + ratios + the companyfacts cross-check on each; `lab/classify.py`
groups the results.

**Numbers (before any fix).** 243 ran, one crash. Where companyfacts had a figure to compare: revenue 248 of 261,
operating income 234 of 250, net income 221 of 275, debt 79 of 92. About half the differences are foreign filers
(companyfacts holds their US-dollar convenience translation; the tool reports the reporting currency) or a
companyfacts LTM that cannot be built (Comfort Systems: the tool's 12,543 equals the sum of its four quarters).

**What it found and what changed.**
- A line captioned as a loss and printed positive was read as a profit (Paramount Gold, HeartBeam-like small caps):
  net loss as income, operating loss as positive EBIT. Now signed from the frame's `preferred_sign`.
- Asset managers and advisory firms (SIC 62xx) refused as banks: now judged by the balance sheet.
- No operating income line plus a net interest line: blank EBITDA (Thor). EBIT now built with net interest and
  less other non-operating income.
- Convertible notes under their own standard concept left out of debt (Weibo).
- D&A in the notes only: blank EBITDA for GSK, Vodafone, Rio Tinto, KT, Masco. Now read from the tagged notes.
- A SPAC's first 10-K (less than a year): index error. Now a sentence.
- OTC foreign companies with no SEC reports: now says so.
- A recast prior fiscal year (Griffon): compared on the recast basis for fiscal-year comparisons.

## E2 and E3: valuation dates in the past (12:05-13:00)

**Method.** Forty long-lived companies as of 2012-06-30, 2015-12-31, 2018-12-31, 2020-12-31, 2022-12-31
(`lab/as_of_history.sh`), with companyfacts limited to what was filed by each date. Taken-over companies by hand.

**Numbers.** 2012: 38 of 40 ran clean; 2015: 39 of 40; 2018: 35 of 35 so far. Differences are almost all the
year-earlier column: the tool shows it as first filed, companyfacts as later recast (flagged in the output).

**What changed.**
- Exxon's revenue before 2018 is under its own tag: blank revenue. Now read from the caption.
- PACCAR splits depreciation, interest and commercial paper under its own tags: D&A, EBIT and debt each understated.
- Pfizer and Chevron in 2012 show no interest line: interest from the notes, or pretax income as EBIT, said in a note.
- Medtronic plc did not exist before 2015: the message now points to the predecessor registrant.
- Companies with no ticker now (Activision, Xilinx, Tiffany, Craft Brew Alliance): a name or CIK works everywhere,
  with a readable label; `search` lists former filers.
- Before about 2010 there is no XBRL: the tool says so ("has no XBRL financial data").

## E6 and E7: the first minute (12:00-12:10)

- `pip install edgartools openpyxl` in a bare python:3.12-slim container: 153 s. On top of the usual data stack
  (pandas, numpy, pyarrow, lxml): 29 s. uv: 113 s (the time is download and unpack of pyarrow, 170 MB).
  Nothing to gain by changing installer; the version is now pinned (edgartools==6.4.0), since an upstream
  release would otherwise reach every user the same day.
- `sec.py doctor`: packages, contact line (never printed), proxy, cache folder, and each domain with the reason
  it fails. Every Source block carries the tool version.

## E8: four simulated coworkers (12:12-12:30)

Each had only SKILL.md and the CLI. Their 31 findings are in `lab/BACKLOG.md`. Fixed the same hour: leases counted
as debt (Watsco $457M, Boston Beer $31M), revenue before excise tax (brewers), short-term investments left out of
cash (Aon $13.3B, Watsco $200M), intangibles amortization left out of D&A (Brown & Brown $453M, Aon $686M),
net-interest coverage, the EV lines not printed, duplicate flags, old filings not found by date, `financials` and
`filings` at a valuation date, misspelt names, and the instructions for prices, private subjects and what filings
cannot answer.

## E5: a proxy made to fail seven ways (12:50-13:15)

**Question.** With a hundred people behind shared addresses, what does a colleague see when the SEC throttles, a
domain is blocked, or sec.gov is slow?

**Method.** `lab/fault_test.sh`: the clean container and TLS-intercepting proxy of the sandbox test, with a proxy
script answering sec.gov with the SEC's 403 throttle page, a 403 from the egress policy, 429 with Retry-After, 500,
the block page under status 200, a 25-second stall, and one request in three failing. Four commands per mode.

**Numbers.** 28 runs: no traceback, no figure built from a bad response, in either run.

**What changed.** A 500 was reported as a blocked domain (the library's hint text contains "403"); the block page
under status 200 surfaced as "JSONDecodeError"; a comp-set command printed raw errors per company and exited 0 with
an empty table; one 429 failed a command outright. Now each cause has one message (`tools.explain_error`), a
command with nothing to show exits non-zero, a 429 is waited out up to three times, and `doctor` recognises the
block page and a 429.

## E6b: Python versions (13:10-13:20)

`lab/pyver_test.sh`. edgartools 6.4.0 needs Python 3.11: on 3.10 the pinned install fails and every command said
"Missing package". 3.11 and 3.13 pass. On 3.10 the unpinned install brings 5.62.1, with which the six commands
tried gave the same figures; SKILL.md's install line now falls back to it.

## E8b: three more simulated coworkers (13:00-13:25)

Software small caps; a 2016 estate-tax date with restaurant chains since taken over; REITs, community banks,
utilities and a one-paragraph question. Findings 40-70 in `lab/BACKLOG.md`. Fixed: a 16-week first quarter (Jack
in the Box dropped from the set), co-registrants' shares added to the parent's (Alliant +10%, MGE Energy +46%),
deposits listed as a bank's debt, no EBITDA without an operating income or pretax line (CubeSmart), capitalized
software left out of free cash flow (Procore 355 against 285), capital leases in some companies' debt and not
others, flags about an old year or the wrong event, a stale 2022 filing priced today, the screen cut off at the
letter C (now every annual-report filer under the code, with total assets and a state filter), bank ROA and
efficiency ratio, statistics without 500x multiples, live debt / EBITDA in the workbook.

One thing found on the way: EDGAR's full-text search endpoint is cached somewhere by search words, forms and
dates but not by SIC code, so two SIC queries on the same dates returned the same companies. `screen` gives each
code its own date range and drops any hit whose SIC is not the one asked for.

## E2, complete

Forty companies at five dates, 200 runs: 2012: 38 clean; 2015: 39; 2018: 40; 2020: 40; 2022: 40. Where
companyfacts (limited to what was filed by the date) had a figure: revenue 348 of 382, operating income 242 of 260,
net income 321 of 333. The differences are the year-earlier column (as first filed here, as later recast there).

## E1 again, after the fixes (2026-11-28 13:40-14:40)

The same 250 companies with the day's code. Crashes: 1 before, 0 after. Companies with a blank EBITDA: 22 before,
9 after (the nine have no revenue, or are business development companies). Where companyfacts had a figure:

| | Before | After |
|---|---|---|
| Revenue | 253 of 268 | 251 of 264 |
| Operating income | 242 of 258 | 246 of 258 |
| Net income | 226 of 281 | 226 of 277 |
| Debt | 82 of 95 | 82 of 94 |

The match rates barely move because most of what differs is the reference, not the tool: foreign filers
(companyfacts holds a dollar translation), preferred dividends and noncontrolling interests, and LTM values
companyfacts cannot build (Comfort Systems, QuinStreet). What moved is in the detail: the loss-making companies
whose sign was wrong now match, and a company that recast mid-year (Hornbeck) is now compared year to date, which
this check, built on twelve months, counts as a difference.

## E8c: a third round, on the fixed build (13:45, finished 2026-11-29)

The first two requests again, by an agent told to find what was still wrong. Of the earlier findings it confirmed
as fixed: Watsco's leases out of debt and its CDs in cash, Boston Beer's debt none, all four brewers on net sales,
Constellation's P/E flagged, every share count, the debt lines printed, the price source and valuation date on
the workbook. Still wrong, and fixed after: Constellation's EBITDA holds a line that combines amortization with
impairment (now said in a note; the line cannot be split), the restatement notice was only in the margins detail
(now in multiples, the pack and the Flags sheet), Watsco's 2023 debt on the ratios sheet held operating leases
through a "Total long-term obligations" line (304.5, now 27.6), the workbook showed "n/m" where the Markdown
showed 0.0x for a company with no debt, the screen warned of a partial listing when a code simply had no filers,
and a company with no ticker could not carry its old symbol as a label (now `BREW=892222`).

## E8c, the two that finished later (2026-11-29)

Banks, brokers and utilities again: 29 figures checked, 24 matched. Healthcare, an ESOP update, snack foods with
foreign names, and a manager checking two Oshkosh numbers: 27 checked, 25 matched. What did not match, fixed the
same evening: MGE Energy's EV held a noncontrolling interest tagged for its subsidiary registrant (now flagged as a
combined filing; which lines are the parent's cannot be told from the statement), United Bancorp's cash was its
parts plus their subtotal (140.5 for 70.2), Otter Tail's 103.5 legal settlement sat in EBITDA with no word (one-time
lines over 5% of EBITDA are now named beside the multiples), Twin Disc's EV used the prior-year balance sheet (the
statement came back without the period-end column; now rebuilt from the tagged balances), J&J Snack Foods'
amortization was left out of D&A, and a search for "select medical" returned Outset Medical.

Left as they are: Baldwin's current portion of debt (20.1) is not a line on its balance sheet; a company renamed
(Lancaster Colony to Marzetti, Allied Motion to Allient) is not found by its old name, and the instructions say to
use full-text search for it; the `financials` command has no balance sheet for the latest 10-Q (`facts` has it).

## Where it stands

Eval 71 of 71. Offline tests 57. Sandbox 20 of 20 behind the proxy, the last as an ordinary user from a read-only
skill folder. Fault test: seven failure modes, no traceback and no figure from a bad response.

## E4: requests per command (2026-11-29, counted in the proxy, cold cache)

search 6; profile 1; financials 12; margins for one company 4 (its filings were already read); quarters 23;
notes 2; owners 62 (one per Form 4); margins for three companies cold 95, over 55 seconds; pack on the same three
afterwards 11. At most two requests in any command went to a URL it had already fetched. A cold three-company
margins run averages under two requests a second, so five analysts doing that in the same minute from one address
stay under the SEC's ten a second.

With one request in three answered 429, search, margins and full-text search all completed (waiting as asked and
retrying); before the retry was added, the first 429 failed the command.
