"""What changed in a 10-K section from one year to the next: new, removed and rewritten paragraphs.

Risk factors and MD&A are mostly carried forward word for word, so the year's
news is in the paragraphs that are new or rewritten. Paragraphs are matched by
word overlap (Jaccard similarity of their word sets): above 0.85 is the same
paragraph, 0.5 to 0.85 a rewrite (shown with the old version), below 0.5 new.
Paragraphs under 120 characters (headings, captions) are ignored.
"""
from __future__ import annotations

import re

import research
import tools
from tools import UserError, source

SECTIONS = {"1a": "Item 1A", "risk": "Item 1A", "risks": "Item 1A", "7": "Item 7", "mda": "Item 7", "md&a": "Item 7",
            "1": "Item 1", "business": "Item 1", "7a": "Item 7A", "3": "Item 3", "legal": "Item 3"}


def _paras(text: str) -> list[str]:
    """Paragraphs, rejoined where a page break split one: a piece that starts in lower case, or follows
    one that does not end a sentence, continues it. (Without this, "propulsion choices will require us..."
    was matched as a rewrite of an unrelated half-paragraph.)"""
    merged = []
    for p in re.split(r"\n\s*\n", text or ""):
        p = " ".join(p.split()).lstrip("•●▪·-* ")
        if not p:
            continue
        if merged and len(merged[-1]) >= 40 and (p[0].islower() or not re.search(r"[.:;!?)\"”]$", merged[-1])):
            merged[-1] = merged[-1] + " " + p
        else:
            merged.append(p)
    return [p for p in merged if len(p) >= 120]


def _words(p: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}", p.lower()))


def _jac(a: set, b: set) -> float:
    return len(a & b) / max(1, len(a | b))


def _section(f, key: str) -> str:
    doc = tools.parsed(f)
    for k in (key, f"Part I, {key}", f"Part II, {key}"):
        try:
            t = str(doc[k] or "")
        except Exception:
            t = ""
        if t:
            return tools.clean_text(t)
    return ""


def compare(ticker: str, section: str = "1A", form: str = "10-K", which: str | None = None, max_items: int = 12,
            max_len: int = 700) -> str:
    key = SECTIONS.get(section.lower().replace("item", "").strip(), "Item " + section.upper().replace("ITEM", "").strip())
    c = tools.company(ticker)
    new_f = research.pick_filing(c, form, which)
    fl = c.get_filings(form=form)
    older = [f for f in fl.head(60) if str(f.filing_date) < str(new_f.filing_date)]
    if not older:
        raise UserError(f"{c.name} has no {form} before the one filed {new_f.filing_date}.")
    old_f = older[0]
    if form.startswith("10-Q"):      # a 10-Q compares with the same quarter a year earlier, not the quarter before
        target = str(tools.period(new_f))[5:]
        same_q = [f for f in older if str(tools.period(f))[5:7] == target[:2]]
        old_f = same_q[0] if same_q else old_f
    a, b = _paras(_section(old_f, key)), _paras(_section(new_f, key))
    if not b:
        raise UserError(f"{key} could not be read from the {form} filed {new_f.filing_date}.")
    if not a:
        raise UserError(f"{key} could not be read from the {form} filed {old_f.filing_date}.")
    wa, wb = [_words(p) for p in a], [_words(p) for p in b]
    new, rewritten, matched_old = [], [], set()
    for i, w in enumerate(wb):
        best, j = max(((_jac(w, x), j) for j, x in enumerate(wa)), default=(0.0, -1))
        if best >= 0.85:
            matched_old.add(j)
        elif best >= 0.5:
            matched_old.add(j)
            rewritten.append((i, j, best))
        else:
            new.append(i)
    removed = [j for j in range(len(a)) if j not in matched_old and max((_jac(wa[j], x) for x in wb), default=0) < 0.5]
    cut = lambda p: p if len(p) <= max_len else p[:max_len] + " [...]"
    out = [f"## {c.name}: {key}, {form} filed {new_f.filing_date} vs {old_f.filing_date}", "",
           f"{len(b)} paragraphs now, {len(a)} a year earlier: **{len(new)} new**, **{len(rewritten)} rewritten**, "
           f"**{len(removed)} removed**, {len(b) - len(new) - len(rewritten)} carried forward unchanged or nearly so.", ""]
    if new:
        out += [f"### New ({min(len(new), max_items)} of {len(new)} shown, in filing order)", ""] + [f"> {cut(b[i])}\n" for i in new[:max_items]]
    if rewritten:
        out += [f"### Rewritten ({min(len(rewritten), max_items)} of {len(rewritten)}, most changed first)", ""]
        for i, j, s in sorted(rewritten, key=lambda x: x[2])[:max_items]:
            out += [f"**Now:** {cut(b[i])}", "", f"**A year earlier:** {cut(a[j])}", ""]
    if removed:
        out += [f"### Removed ({min(len(removed), max_items)} of {len(removed)})", ""] + [f"> {cut(a[j])}\n" for j in removed[:max_items]]
    out += ["_Matched by word overlap, so a paragraph that only changed a number or a date counts as unchanged: "
            "use footnotes or read on the section for figures. Quote from the filing, not from this summary, in a report._"]
    return "\n".join(out) + source(c, new_f, note=f"Compared with the {old_f.form} filed {old_f.filing_date}, "
                                                  f"accession {old_f.accession_no}: {old_f.homepage_url}")
