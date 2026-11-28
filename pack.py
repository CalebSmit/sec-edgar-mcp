"""One command, one workbook: the comp-set pack.

For a comp set: the EBITDA margin bridge, ratios, and (when prices are given)
the EV bridge, each a formatted sheet, plus a Sources sheet listing every filing
used. The Markdown answer is the headline tables of each; the workbook has all
of it. The statements are extracted once per filing and shared, so the pack
costs little more than the margin bridge alone.
"""
from __future__ import annotations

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
    workbook.write(path, sheets, srcs)
    if mult:
        workbook.write_multiples(path, mult, append=True)
        sheets = {"Trading multiples": None, **sheets}
    # The flags (not pro forma, P/E resting on non-operating items, mixed tags, blank cells) are what make the
    # figures usable: printing only the tables dropped them all.
    flags = _flags(m_md) + _flags(mu_md, notes_block=True) + _flags(r_md)
    if flags:
        parts.append("**Flags to pass on**\n\n" + "\n".join(f"- {x}" for x in dict.fromkeys(flags)))
    return ("\n\n".join(parts) + f"\n\n**Workbook written: {path}** (sheets: {', '.join(sheets)}, Sources; "
            f"{len({s.get('accession_number') for s in srcs})} filings). The per-company detail, the lines inside \"other "
            "operating items\" and the 8-K events are in the margins command's output: run it for the full why.")
