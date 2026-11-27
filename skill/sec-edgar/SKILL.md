---
name: sec-edgar
description: Live SEC EDGAR data for valuation work - 10-K/10-Q/8-K text, as-reported statements with LTM, segments, filing keyword search and guideline public company peer tables, each with its source filing.
---

# SEC EDGAR for guideline public company (GPC) research

Use this whenever the user asks about a US public company's SEC filings,
financial statements, segments, risk factors, footnotes, or comparable
companies. It fetches from sec.gov at the moment you run it, so it is always
current. Prefer it over web search for anything in an SEC filing.

## Setup (once per conversation)

```bash
pip install -q edgartools 2>/dev/null || pip install -q --break-system-packages edgartools
```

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
  must allow `www.sec.gov` and `data.sec.gov` under network egress; do not
  fall back to guessing.
- Long text sections end with an offset to read further; read on only if
  the question needs it.
