---
name: sec-edgar
description: Live SEC EDGAR data for valuation comp sets - why EBITDA margins and EVs moved, as-reported statements with LTM, segments, filing text search and peer tables, each with its source filing.
---

# SEC EDGAR for guideline public company (GPC) research

Use this whenever the user asks about a US public company's SEC filings,
financial statements, segments, risk factors, footnotes, or comparable
companies. It fetches from sec.gov at the moment you run it, so it is always
current. Prefer it over web search for anything in an SEC filing.

## Setup (once per conversation)

```bash
pip install -q edgartools openpyxl 2>/dev/null || pip install -q --break-system-packages edgartools openpyxl
```

## Why did margins or EV move across a comp set?

The two questions analysts ask most. Run the whole comp set in one command:

```bash
python scripts/sec.py margins CAT DE CNH AGCO TEX OSK --xlsx margin_bridge.xlsx
python scripts/sec.py ev CAT DE CNH AGCO --prices CAT=NOW:YEAR_AGO,DE=NOW:YEAR_AGO --xlsx ev_bridge.xlsx
```

- `margins` compares LTM EBITDA margin with the same period a year earlier and splits the change in basis points
  (gross margin, SG&A, R&D, other operating items, D&A; the parts add up). It names the lines inside "other
  operating items", lists 8-K events of the last 13 months, and quotes MD&A from the 10-Q and the 10-K.
  About 20 seconds a company. Use `--no-mdna` for a shorter answer.
- `ev` splits the EV change into share price, share count, debt, cash and NCI/preferred, and into EBITDA growth
  vs multiple change. **Ask the user for prices** (now and a year ago, from Capital IQ, FactSet or Bloomberg) and
  pass them as `TICKER=now:year_ago` (numbers only, e.g. `CAT=561.31:573.73`). Without them it tries Yahoo Finance's unofficial endpoint and says so; never
  present those prices as authoritative.

Answering "why", in this order:
1. Lead with the comp-set table, then one short paragraph per company.
2. Say which bridge part drove the change (e.g. "-314 bps from gross margin").
3. Explain it only with what the output shows: the named lines (an impairment a year ago, restructuring), the
   8-K events (an acquisition explains revenue growth and new debt), and MD&A sentences, quoted with the filing.
4. If the output does not explain a move, say so. Never invent a reason.
5. If any company shows a NON-RELIANCE 8-K, warn first: its figures may be restated.
6. Offer the spreadsheet (`--xlsx`) and give it to the user as a file to download.

## Commands

Run from this skill's folder; each prints Markdown ending in a Source block.

| Need | Command |
|---|---|
| Find a company (name, ticker or CIK): SIC, industry, fiscal year-end, latest filings | `python scripts/sec.py search "caterpillar"` |
| Comparability: Item 1 Business and Item 1A Risk Factors of the latest 10-K | `python scripts/sec.py profile CAT` (more risks: `--risk-offset N`) |
| Statements as reported, N years, plus 10-Q YTD and LTM | `python scripts/sec.py financials CAT --years 5` |
| Revenue by segment, geography, product, then MD&A | `python scripts/sec.py segments CAT` |
| Find add-backs and normalization items in a filing | `python scripts/sec.py footnotes CAT "restructuring" --form 10-K` (8-K includes the press release) |
| Peer table: SIC, FYE, revenue, growth, margins, D&A, CapEx | `python scripts/sec.py peers CAT DE CNH AGCO` |
| List filings of a form | `python scripts/sec.py filings CAT --form 8-K` |
| Any item by number (7A, 8, 2, 3...) | `python scripts/sec.py section CAT 7A` |

Run several commands in one step when you need several companies; a peer
table for ten tickers takes about half a minute.

## Rules

- **Never state a figure the commands did not return.** If a cell is blank,
  say so and why (the output's notes explain it). Do not fill gaps from memory.
- **Cite the Source block** (form, filing date, accession number, sec.gov
  link) next to figures you use, and pass the "Lines used" and LTM notes on
  to the user.
- Figures are USD millions unless marked. Statements are as reported in the
  10-Ks, not normalized; add-backs are the analyst's call.
- If a command says it cannot reach sec.gov, tell the user a Claude.ai Owner
  must allow `www.sec.gov` and `data.sec.gov` under network egress (and
  `query1.finance.yahoo.com` only if prices are not supplied); do not
  fall back to guessing.
- Long text sections end with an offset to read further; read on only if
  the question needs it.
