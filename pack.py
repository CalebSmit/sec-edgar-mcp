"""One command, one workbook: the comp-set pack.

For a comp set: the EBITDA margin bridge, ratios, and (when prices are given)
the EV bridge, each a formatted sheet, plus a Sources sheet listing every filing
used. The Markdown answer is the headline tables of each; the workbook has all
of it. The statements are extracted once per filing and shared, so the pack
costs little more than the margin bridge alone.
"""
from __future__ import annotations

import re

import analysis
import ratios
import workbook
from tools import UserError


def _flags(md: str, notes_block: bool = False) -> list[str]:
    """The per-company notes and bold flags of an analysis's Markdown, each prefixed with its ticker."""
    out, ticker, in_notes = [], "", False
    for line in md.splitlines():
        if line.startswith("### "):
            ticker = line[4:].split(":")[0].strip()
        elif notes_block and line.startswith("**Notes**"):
            in_notes = True
        elif in_notes and line.startswith("- "):
            out.append(line[2:])
        elif in_notes and line.startswith(("---", "**")):
            in_notes = False
        elif line.startswith("**Not pro forma") or ("Notes:" in line and " vs " in line) or line.startswith("Notes: "):
            text = line.strip("*")
            text = text.split("Notes: ", 1)[-1] if "Notes:" in text else text
            out.append(f"{ticker}: {text}")
    return out


def _head(md: str) -> str:
    """An analysis's opening tables and notes, up to the per-company detail."""
    cut = md.find("\n### ")
    return md if cut < 0 else md[:cut]


def pack(tickers: list[str], path: str = "comp_set.xlsx", prices: dict | None = None, as_of: str | None = None,
         years: int = 3, include_mdna: bool = False) -> str:
    ts = [t.strip().upper() for t in tickers if t.strip()]
    if not ts:
        raise UserError("Give at least one ticker.")
    m_md, m_data = analysis.ebitda_margin_bridge(ts, include_mdna, as_of)
    r_md, r_data = ratios.ratios(ts, years, as_of)
    sheets = {"EBITDA margin bridge": m_data, "Ratios": r_data}
    parts = [_head(m_md), _head(r_md)]
    mds = [m_md, r_md]
    if prices and any(len(v) == 2 for v in prices.values()):      # the EV bridge needs a price a year ago too
        e_md, e_data = analysis.ev_bridge(ts, prices, as_of)
        sheets["EV bridge"] = e_data
        parts.append(_head(e_md))
        mds.append(e_md)
    import multiples      # without prices it tries Yahoo and says so, as the multiples command does
    mu_md, mult = multiples.multiples(ts, {k: v[:1] for k, v in (prices or {}).items()}, as_of)
    parts.insert(0, _head(mu_md.split("\n**Notes**")[0]))
    mds.append(mu_md)
    srcs = [s for md in mds for s in workbook.sources_from_md(md)]
    basis = (f"Valuation date {as_of}: filings made public by then. " if as_of else "Latest filings. ") + \
            "Money in millions of the reporting currency. See the Flags sheet before using a figure."
    workbook.write(path, sheets, srcs, notes={name: basis for name in sheets})
    if mult:
        note = (f"Valuation date {as_of}: only filings made public by then. " if as_of else "Latest filings. ") + \
               "Prices: see the Price source column. Flags for each company are in the last column and on the Flags sheet."
        workbook.write_multiples(path, mult, note=note, append=True)
        sheets = {"Trading multiples": None, **sheets}
    # The flags (not pro forma, P/E resting on non-operating items, mixed tags, blank cells) are what make the
    # figures usable: printing only the tables dropped them all.
    listed = [f"{t}: {n}" for t in ts for n in analysis.NOTES.get(t, [])]
    # a company that is in no table must be on the Flags sheet: Jack in the Box was missing from a seven-company
    # set and the workbook did not say so
    for md, what in ((mu_md, "the trading multiples"), (m_md, "the margin bridge")):
        block = md.split("**Not included**")
        if len(block) > 1:
            started = False
            for line in block[1].splitlines():
                if line.startswith("- ") and ": " in line:
                    started = True
                    t0, why = line[2:].split(": ", 1)
                    listed.insert(0, f"{t0}: NOT IN {what.upper()}: {why}")
                elif started or line.strip():      # the list ends at the first line that is not an item
                    if line.strip():
                        break
    flags = _dedupe(listed + _flags(mu_md, notes_block=True) + [f"{t}: {n}" for t in ts for n in ratios.NOTES.get(t, [])])
    if flags:
        parts.append("**Flags to pass on**\n\n" + "\n".join(f"- {x}" for x in flags))
        _flags_sheet(path, flags)
    src = mu_md.split("**Sources (SEC EDGAR)**")
    return ("\n\n".join(parts) + f"\n\n**Workbook written: {path}** (sheets: {', '.join(sheets)}, "
            + ("Flags, " if flags else "") + f"Read me, Sources; {len({s.get('accession_number') for s in srcs})} filings). "
            "The per-company detail, the lines inside \"other operating items\" and the 8-K events are in the margins "
            "command's output: run it for the full why."
            + ("\n\n---\n**Sources (SEC EDGAR)** (latest filing per company; every filing used is on the Sources sheet)"
               + src[1] if len(src) > 1 else ""))


def _dedupe(flags: list[str]) -> list[str]:
    """One line per flag. The margin bridge joins a company's notes with "; " and the multiples list them one by
    one, so every flag came out two or three times; ratios repeat a note per year with a different figure."""
    out, seen = [], set()
    for line in flags:
        t, _, rest = line.partition(": ")
        for part in [rest.strip().rstrip(".")]:
            key = (t, re.sub(r"[\d.,%$()]+", "#", part.lower())[:60])
            if part and key not in seen:
                seen.add(key)
                out.append(f"{t}: {part}.")
    return out


def _flags_sheet(path: str, flags: list[str]) -> None:
    from openpyxl import load_workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = load_workbook(path)
    ws = wb.create_sheet("Flags", 1 if "Trading multiples" in wb.sheetnames else 0)
    ws.append(["Ticker", "Flag: read before using the figures"])
    for j in (1, 2):
        ws.cell(1, j).font, ws.cell(1, j).fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A5F")
    for line in flags:
        t, _, rest = line.partition(": ")
        ws.append([t, rest])
        ws.cell(ws.max_row, 2).alignment = Alignment(wrap_text=True, vertical="top")
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 12, 130
    ws.freeze_panes = "A2"
    wb.save(path)
