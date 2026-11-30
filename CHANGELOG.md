# Changelog

The version is printed in every answer's Source block and by `sec.py doctor`.

## 1.3.0 (2026-11-29)

- The zip carries edgartools and its small dependencies (42 files, 24 MB), and `sec.py setup` installs them with
  no download. In a stand-in sandbox that already has pandas, numpy, pyarrow and lxml, the first answer's setup is
  5 to 6 seconds with PyPI unreachable; `pip install` from PyPI took 31 seconds in the same container. Where the
  sandbox's own pandas, pyarrow or lxml are older than edgartools asks for, they are kept (figures checked
  identical on pandas 2.2.3, pyarrow 17, lxml 5.3). Where one is missing, only that one is downloaded.
- Any command run before setup runs it first. `doctor` lists numpy, pyarrow and pydantic, and says whether the
  zip carries packages built for the sandbox's Python.
- `build_skill.py --pythons 3.12` builds a smaller zip for one Python; `--no-wheels` builds the 120 KB zip as before.

## 1.2.0 (2026-11-29)

- `ask`: a question in plain words ("what is driving margins", "tariffs", "customer concentration") returns the
  passages of the newest 10-K, 10-Q and earnings release that answer it, quoted, each with its filing. `--years 5`
  shows the topic in each of the last five annual reports; several tickers ask each company the same question.
- `whoami you@firm.com`: a person's own work address goes to the SEC for the conversation, in place of the firm's
  shared line. It must be at the firm's domain, is kept only in the sandbox's temp folder, and is never printed.

## 1.1.0 (2026-11-28)

Found by a lab day: 250 companies drawn at random (run before and after), forty companies at five past valuation
dates, ten simulated analysts given only SKILL.md, and a proxy made to fail seven ways. `lab/NOTEBOOK.md` has the experiments.

**Figures that were wrong**
- A line captioned "Net loss" or "Loss from operations" and printed positive was read as a profit.
- Operating lease liabilities counted as debt where the caption says "lease liabilities" under a capital-lease tag.
- Revenue taken before excise taxes (brewers, tobacco, fuel).
- Short-term investments and current marketable securities left out of cash.
- Intangibles amortization left out of D&A under a bare "Amortization" caption or beside a fixed-assets D&A line.
- Convertible notes, commercial paper and bank loans under their own tags left out of debt.
- A recast year (spin-off, sale) mixed with unrecast periods: the prior LTM now uses the later 10-K's restated
  year; where no LTM on one basis exists, year to date is compared with year to date and says so.
- EBIT without an operating income line now removes every non-operating line the statement shows, and handles a
  net interest line whichever way it is signed.

- A "Total long-term obligations" line that adds operating leases to borrowings is no longer taken as debt.
- A subsidiary co-registrant's shares are not added to the parent's (Alliant, MGE Energy); a combined filing is flagged.
- A 16-week first quarter is read as the year to date (restaurant chains were dropped from a set).
- A balance sheet rendered without its period-end column is rebuilt from the filing's tagged balances.
- Cash parts listed beside their subtotal are not added to it; a US bank's deposits are not debt.
- Free cash flow deducts capitalized software.

**Blanks filled**
- D&A and interest tagged only in the notes (GSK, Vodafone, Rio Tinto, Masco; Pfizer 2012).
- Revenue, depreciation, interest under a company's own tags (Exxon before 2018, PACCAR).
- Interest coverage from a net interest line.
- Asset managers and advisory firms (SIC 62xx) with a light balance sheet are operating companies.

**New**
- `doctor`: what is wrong when nothing works (packages, contact line, proxy, each domain, the SEC's block page).
- Companies with no ticker now: a name or CIK works in any comp set; `search` lists former filers.
- Misspelt names; the largest listed match first; "the ticker changed" as well as "taken over".
- `financials --as-of`, `filings --before`; old filings found by date; same-day 8-Ks named.
- `multiples` and `pack` print the lines used for EV and the price source; the workbook has a Flags sheet.
- Flags: a finance arm inside the debt, a deal closed after the share count, results released since the latest
  10-Q, a merger proxy on file, a possible Up-C.
- A note whose tables are lost is cut from the filing's text.
- `screen` lists every annual-report filer under a code (it stopped at the letter C), with total assets and a
  state filter; banks get ROA and the efficiency ratio; statistics leave out multiples over 100x; the workbook
  has a live debt / EBITDA column, the valuation date on each sheet and print setup.
- One-time lines inside EBITDA (a settlement, an impairment, restructuring) are named beside the multiples; a
  restatement notice, a company left out of a table and a combined amortization-and-impairment line are flagged.
- `LABEL=CIK` keeps an old symbol as the row label; a spreadsheet goes to a writable folder when the skill's is
  read-only; on Python 3.10 the install falls back to a version that runs there.
- A 429 from the SEC is waited out and retried; every failure has one message for its own cause.
- The install is pinned (`edgartools==6.4.0`).

## 1.0.0 (2026-11-27)

The first build used by more than one person: 21 MCP tools, the Skill and its CLI, the evaluation set.
