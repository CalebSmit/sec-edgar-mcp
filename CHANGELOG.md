# Changelog

The version is printed in every answer's Source block and by `sec.py doctor`.

## 1.1.0 (2026-11-28)

Found by a lab day: 400 companies drawn at random, forty companies at five past valuation dates, seven simulated
analysts given only SKILL.md, and a proxy made to fail seven ways. `lab/NOTEBOOK.md` has the experiments.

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
- A 429 from the SEC is waited out and retried; every failure has one message for its own cause.
- The install is pinned (`edgartools==6.4.0`).

## 1.0.0 (2026-11-27)

The first build used by more than one person: 21 MCP tools, the Skill and its CLI, the evaluation set.
