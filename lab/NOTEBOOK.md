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
