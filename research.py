"""General-purpose access to anything in a company's filings.

The other tools answer specific questions (statements, segments, peers, margin
and EV bridges). These answer the rest: any filing (not just the latest), its
items and exhibits, the notes to the financial statements, any tagged XBRL
figure in a filing or over the years, and full-text search across EDGAR.
"""
from __future__ import annotations

import re
import urllib.parse
from datetime import date, timedelta

import tools
from tools import UserError, clean_text, company, is_num, md_table, source, window

ACCESSION = re.compile(r"^\d{10}-\d{2}-\d{6}$")


# ---------- choosing a filing ----------
PICK_NOTES: dict = {}      # accession -> a line to print when the pick was one of several


def pick_filing(c, form: str = "10-K", which: str | None = None):
    """The filing to read: the latest of a form, or the one named by `which`.

    which: None or "latest"; an accession number ("0000880266-26-000077"); a fiscal year
    ("2024": the filing whose period of report falls in 2024, latest filed); a period or
    filing date ("2025-09-30" or "2025-10-31"); or "previous" (the one before the latest).
    """
    w = (which or "latest").strip()
    if ACCESSION.match(w):
        from edgar import find
        f = find(w)
        if f is None:
            raise UserError(f"No filing with accession number {w}.")
        return f
    fl = c.get_filings(form=form.upper().strip(), amendments=form.upper().strip().endswith("/A"))
    if (fl is None or not len(fl)) and form.upper().strip() in tools.ANNUAL:
        alt = tools.annual_forms(c)          # a foreign filer's annual report is a 20-F or 40-F
        fl = c.get_filings(form=alt[0], amendments=False) if alt else fl
    if fl is None or not len(fl):
        raise UserError(f"{c.name} has no {form} on EDGAR.")
    items = list(fl.head(60))
    if re.fullmatch(r"\d{4}(-\d{2}-\d{2})?", w) and len(fl) > 60:
        # An old date: Boston Beer's 8-K of 2019-05-09 is far past the 60 newest. Add the filings around it.
        lo, hi = (f"{int(w) - 0}-01-01", f"{int(w) + 1}-12-31") if len(w) == 4 else \
            ((date.fromisoformat(w) - timedelta(days=12)).isoformat(), (date.fromisoformat(w) + timedelta(days=100)).isoformat())
        try:
            have = {f.accession_no for f in items}
            items += [f for f in fl.filter(filing_date=f"{lo}:{hi}") if f.accession_no not in have]
        except Exception:
            pass
    if w == "latest":
        return items[0]
    if w == "previous":
        if len(items) < 2:
            raise UserError(f"{c.name} has only one {form}.")
        return items[1]
    by_period = [f for f in items if str(tools.period(f) or "").startswith(w)]
    by_filed = [f for f in items if str(f.filing_date).startswith(w)]
    hit = (by_period or by_filed)
    if form.upper().startswith("8-K") and len(w) == 10:
        # An 8-K's period is its event date and it is filed days later: a date means either (the margin
        # bridge prints filing dates). Several on one day (CNH's earnings release and a notes offering): the
        # earnings release first, and the others are named so a wrong pick is visible.
        hit = list({f.accession_no: f for f in by_period + by_filed}.values())
        hit = sorted(hit, key=lambda f: "2.02" not in str(getattr(f, "items", "") or ""))
        if len(hit) > 1:
            PICK_NOTES[hit[0].accession_no] = (
                f"_{len(hit)} 8-Ks match {w}. This is {hit[0].accession_no} (items {getattr(hit[0], 'items', '') or 'n/a'}). The other"
                + ("s" if len(hit) > 2 else "") + ": " + "; ".join(f"{f.accession_no} (items {getattr(f, 'items', '') or 'n/a'})" for f in hit[1:6])
                + ". Pass the accession number as --which to read one of them._")
    if not hit and re.fullmatch(r"\d{4}-\d{2}-\d{2}", w):
        # a period end given as a calendar date: SiteOne's quarter ended 2026-06-28, not 06-30
        target = date.fromisoformat(w)
        near = [f for f in items if tools.period(f) and abs((date.fromisoformat(tools.period(f)) - target).days) <= 10]
        hit = sorted(near, key=lambda f: abs((date.fromisoformat(tools.period(f)) - target).days))
    if not hit and form.upper().strip() == "10-K" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", w):
        # a quarter-end date with the default form: the 10-Q for it (Flowserve's 2026-06-30)
        try:
            return pick_filing(c, "10-Q", w)
        except UserError:
            pass
    if not hit:
        have = ", ".join(f"{tools.period(f)} (filed {f.filing_date})" for f in items[:8])
        raise UserError(f"No {form} of {c.name} for {w}. Recent ones: {have}.")
    return hit[0]


def _contents(f, doc) -> list[str]:
    out = []
    items = getattr(doc, "items", None) if doc is not None else None
    if items:
        out.append("**Items:** " + ", ".join(items))
    ex = []
    try:
        for a in f.attachments:
            dt = str(getattr(a, "document_type", "") or "")
            desc_ = str(getattr(a, "description", "") or "")
            if dt and dt != f.form and dt.upper().startswith("EX-") and not dt.upper().startswith("EX-101") and "IDEA" not in desc_.upper():
                desc = str(getattr(a, "description", "") or "")
                ex.append(f"{dt}{(' (' + desc + ')') if desc and desc != dt else ''}")
    except Exception:
        pass
    if ex:
        out.append("**Exhibits:** " + ", ".join(dict.fromkeys(ex)))
    return out


def read_filing(ticker: str, form: str = "10-K", which: str | None = None, section: str | None = None,
                offset: int = 0, max_chars: int = 15000) -> str:
    c = company(ticker)
    f = pick_filing(c, form, which)
    sec = (section or "").strip()
    # A proxy or registration statement has no item structure, and parsing it or listing its attachments
    # downloads the whole submission (Starbucks' DEF 14A: 128 s). Read its primary document instead, unless
    # an exhibit is asked for.
    core = str(f.form).upper().startswith(tools.CORE_FORMS)
    doc = None
    if core or sec.upper().startswith("EX-") or (sec and sec.lower() != "full"):
        try:
            doc = tools.parsed(f)
        except Exception:
            doc = None
    head = [f"## {c.name}: {f.form} filed {f.filing_date}" + (f" (period {tools.period(f)})" if tools.period(f) else ""), ""]
    head += (_contents(f, doc) if core or sec.upper().startswith("EX-") else
             ["_Search it with footnotes (--form \"" + f.form + "\"); ask for an exhibit by name (--section EX-...) to list them._"]) + [""]
    text, label = "", "Document"
    if sec.upper().startswith("EX-"):
        for a in f.attachments:
            dt = str(getattr(a, "document_type", "")).upper()
            if dt.startswith(sec.upper()) or (sec.upper().startswith("EX-99") and dt == "EX-99"):    # Target files "EX-99"
                text, label = a.text() or "", f"Exhibit {a.document_type}"
                break
        if not text:
            raise UserError(f"No exhibit {sec} in this filing. " + (" ".join(_contents(f, doc)) or "It has no exhibits."))
    elif sec and sec.lower() != "full":
        want = sec if sec.lower().startswith(("item", "part")) else "Item " + sec
        text = tools.item_text(f, want, doc) if doc is not None else ""
        label = want
        if not text:
            raise UserError(f"{want} not found. " + (" ".join(_contents(f, doc)) or "This form has no item structure; read it without a section."))
    else:
        text = tools.full_text(f) if not core else (f.text() or "")
        label = "Full document" if sec else "Document (from the start; use section= for an item or exhibit)"
    part, note = window(text, offset, max_chars)
    if f.accession_no in PICK_NOTES:
        head += [PICK_NOTES[f.accession_no], ""]
    if str(f.form).upper().startswith("8-K") and not sec:
        head += ["_An 8-K's text starts with its cover page. For the event itself pass --section with an item number from the "
                 "list above (for example 2.01), or --section EX-99.1 for the press release._", ""]
    return "\n".join(head + [f"### {label}", "", part, "", note]) + source(c, f)


def newest_periodic(c):
    """The newest 10-K, 10-Q, 20-F or 40-F: what "the latest filing" means when no form is named."""
    cands = []
    for fm in ("10-K", "10-Q", "20-F", "40-F"):
        fl = c.get_filings(form=fm, amendments=False)
        if fl is not None and len(fl):
            cands.append(fl.latest())
    if not cands:
        raise UserError(f"{c.name} has no 10-K, 10-Q, 20-F or 40-F on EDGAR.")
    return max(cands, key=lambda x: str(x.filing_date))


NOTE_SYNONYMS = {"debt": ["debt", "notes payable", "borrowing", "long-term obligations", "loans", "credit", "financing"],
                 "leases": ["lease"], "acquisitions": ["acquisition", "business combination"],
                 "taxes": ["income tax", "taxes"], "pension": ["pension", "retirement", "postretirement", "benefit plans"],
                 "revenue": ["revenue"], "segments": ["segment"], "commitments": ["commitment", "contingenc"]}


def _title_match(notes, key):
    if key.isdigit():
        return next((n for n in notes if str(n.number) == key), None)
    syn = NOTE_SYNONYMS.get(key.lower().rstrip("s") + "s", NOTE_SYNONYMS.get(key.lower()))
    if syn:
        # Miller Industries' debt is in "Long-Term Obligations"; "debt" alone fell through to the note that
        # mentioned it most, the business-combination note
        for w in syn:
            hit = [n for n in notes if w in n.title.lower()]
            if hit:
                return min(hit, key=lambda n: len(n.title))
    words = key.lower().split()
    scored = [(sum(w in n.title.lower() for w in words), -len(n.title), n) for n in notes]
    scored = [x for x in scored if x[0] > 0]
    return max(scored, key=lambda x: (x[0], x[1]))[2] if scored else None


# ---------- notes to the financial statements ----------
def get_notes(ticker: str, note: str | None = None, form: str | None = None, which: str | None = None,
              offset: int = 0, max_chars: int = 15000) -> str:
    c = company(ticker)
    newest = not form and not which
    if newest:
        # The newest notes: a 10-Q filed after the 10-K updates debt, leases, commitments. ITT's 10-K note
        # said $783M of debt; its 10-Q, after an acquisition, $3.5 billion.
        f = newest_periodic(c)
    else:
        f = pick_filing(c, form or "10-K", which)
    doc = tools.parsed(f)
    notes = list(getattr(doc, "notes", None) or [])
    if not notes:
        raise UserError(f"No notes could be read from {c.name}'s {f.form} filed {f.filing_date}.")
    if not note:
        rows = [[n.number, n.title, n.table_count or ""] for n in notes]
        return (f"## {c.name}: notes to the financial statements, {f.form} filed {f.filing_date}\n\n"
                + md_table(["Note", "Title", "Tables"], rows)
                + "\n\n_Read one with note= its number or a word from its title (\"debt\", \"leases\", \"income taxes\")._" + source(c, f))
    key = str(note).strip()
    pick = _title_match(notes, key)
    lead = ""
    if pick is None and newest and not f.form.startswith(tools.ANNUAL):
        # A 10-Q carries only the notes that changed: Nike's had no debt note, and the note mentioning debt
        # most was fair value. The annual report has them all.
        try:
            k = pick_filing(c, "10-K")
            knotes = list(getattr(tools.parsed(k), "notes", None) or [])
            kpick = _title_match(knotes, key)
        except Exception:
            kpick = None
        if kpick is not None:
            f, notes, pick = k, knotes, kpick
            lead = (f"_The latest 10-Q has no note titled \"{note}\", so this is the {k.form} filed {k.filing_date}. "
                    "Check the 10-Q (footnotes ... --form 10-Q) for changes since._\n\n")
    if pick is None:
        # No note is titled that way (Prologis' leases sit inside "Real Estate"): the note that mentions it most.
        pat = re.compile(re.escape(key.rstrip("s")), re.I)
        counts = []
        for n in notes:
            try:
                counts.append((len(pat.findall(n.to_markdown() or "")), n))
            except Exception:
                continue
        counts = [x for x in counts if x[0] > 0]
        if counts:
            best = max(counts, key=lambda x: x[0])
            pick = best[1]
            others = ", ".join(f"{n.number} {n.title} ({k})" for k, n in sorted(counts, key=lambda x: -x[0])[1:4])
            lead = (f'_No note is titled "{note}". Note {pick.number} ({pick.title}) mentions it most ({best[0]} times)'
                    + (f"; also: {others}" if others else "") + "."
                    + (" A 10-Q carries only the notes that changed: the annual report has them all (--form 10-K --which <year>)."
                       if not f.form.startswith(tools.ANNUAL) else "") + "_\n\n")
    if pick is None:
        raise UserError(f'No note matching "{note}". Notes: ' + "; ".join(f"{n.number} {n.title}" for n in notes))
    md = pick.to_markdown()
    # A note whose tables did not come through: Deere's pension note printed thirty lead-ins ("The benefit plan
    # obligations, funded status ... follow:") with nothing after them, so the funded status was not in the note
    # that exists to state it. The note is then cut from the filing's text, each table row on a line.
    leadins = len(re.findall(r"(?m)(follows?|following|below):\s*$", md))
    if "|" not in md and (leadins >= 2 or (getattr(pick, "table_count", 0) or 0) >= 2):
        alt = _note_from_text(f, pick, notes)
        if len(alt) > len(md):
            md = alt
            lead += ("_This note's tables could not be laid out as tables: below is the note as plain text, each table row "
                     "on its own line (columns in the order of the filing's column headings)._\n\n")
    if re.search(r"(?i)in thousands", md[:4000]) and not re.search(r"(?i)in millions", md[:4000]):
        # Watsco's notes are in thousands; everything else this Skill prints is in millions
        lead += "**Amounts in this note are in thousands, as the filing states them.**\n\n"
    part, nt = window(md, offset, max_chars)
    units = ("\n\n_Amounts in a note are as the filing prints them, in the units its statements use (often thousands, not "
             "millions): check the units before comparing with the millions elsewhere in these tools._")
    return f"## {c.name}: {f.form} filed {f.filing_date}\n\n{lead}{part}\n\n{nt}{units}" + source(c, f)


def _note_from_text(f, pick, notes) -> str:
    """The note's text from the filing's full text: from its heading to the next note's heading."""
    try:
        text = tools.full_text(f)
    except Exception:
        return ""
    flex = lambda t: r"\s+".join(re.escape(w) for w in str(t).split())
    head = re.compile(r"(?im)^[ \t]*(?:note\s*)?\d{0,2}[.:)]?\s*" + flex(pick.title) + r"[ \t]*$")
    starts = [m.start() for m in head.finditer(text)]
    if not starts:
        return ""
    i = notes.index(pick) if pick in notes else -1
    nxt = notes[i + 1].title if 0 <= i < len(notes) - 1 else None
    best = ""
    for st in starts:      # the table of contents names the note too: the longest stretch is the note itself
        end = len(text)
        if nxt:
            m = re.compile(r"(?im)^[ \t]*(?:note\s*)?\d{0,2}[.:)]?\s*" + flex(nxt) + r"[ \t]*$").search(text, st + 50)
            if m:
                end = m.start()
        chunk = text[st:min(end, st + 120000)]
        if len(chunk) > len(best):
            best = chunk
    return best.strip()


# ---------- tagged figures in one filing ----------
CURRENCY_UNIT = re.compile(r"(?i)(?:iso4217[:_]|unit_standard_|^u_|^)(usd|eur|cad|gbp|jpy|chf|aud|cny|sek|nok|dkk|inr|brl|mxn|krw|hkd|twd|ils|zar|sgd)(?![a-z])")


def _fmt(v, unit: str) -> str:
    u = (unit or "").lower()
    if not is_num(v):
        return str(v)
    # Filers name units freely: Boston Beer's "Unit_USD" printed 1.057e+09, Watsco's "U_shares" 5.74e+04, and
    # "U_UnitedStatesOfAmericaDollarsShare" is dollars per share.
    dollars = "usd" in u or "dollars" in u
    if "share" in u and dollars:
        return f"${v:,.2f} per share"
    if "share" in u:
        return f"{v / 1e6:,.2f}M shares" if abs(v) >= 1e5 else f"{v:,.0f} shares"
    if dollars and not CURRENCY_UNIT.search(u):
        return f"${v / 1e6:,.1f}M" if abs(v) >= 1e5 else f"${v:,.2f}"
    m = CURRENCY_UNIT.search(u)          # filings name units many ways: "usd", "iso4217:EUR", "Unit_Standard_EUR_x8f..."
    if m and "shares" not in u and "per" not in u:
        u = m.group(1).lower()
        unit = u.upper()
    if u in ("usd", "iso4217:usd") and abs(v) >= 1e5:
        return f"${v / 1e6:,.1f}M"
    if re.fullmatch(r"(iso4217:)?[a-z]{3}", u) and abs(v) >= 1e5:      # EUR, CAD, JPY... (SAP printed 3.68e+10 EUR)
        return f"{v / 1e6:,.1f}M {unit.split(':')[-1].upper()}"
    if "pure" in u or u in ("percent",):
        return f"{v:.4g}" + (f" ({v * 100:.1f}%)" if abs(v) <= 1.5 else "")
    if "shares" in u and abs(v) >= 1e5:
        return f"{v / 1e6:,.2f}M shares"
    plain = re.sub(r"^(u_|unit_?)", "", unit or "", flags=re.I)
    return (f"{v:,.0f}" if abs(v) >= 1000 else f"{v:,.4g}") + (f" {plain}" if plain else "")


def find_facts(ticker: str, keyword: str, form: str | None = None, which: str | None = None, limit: int = 40) -> str:
    kw = (keyword or "").strip()
    if len(kw) < 3:
        raise UserError("Give a keyword of three characters or more (for example backlog, employees, repurchase).")
    c = company(ticker)
    f = newest_periodic(c) if not form and not which else pick_filing(c, form or "10-K", which)
    xb = f.xbrl()
    if xb is None:
        raise UserError(f"{c.name}'s {f.form} filed {f.filing_date} has no XBRL data.")
    pat = re.compile(re.escape(kw).replace(r"\ ", r"[\s_-]*"), re.I)
    hits = []
    for x in xb.facts.query().execute():
        in_label = bool(pat.search(" ".join(str(x.get(k) or "") for k in ("label", "original_label"))))
        in_name = bool(pat.search(re.sub(r"(?<!^)(?=[A-Z])", " ", str(x.get("concept", "")).split(":")[-1])))
        if in_label or in_name:
            x = dict(x, _rank=0 if in_label else 1)
            hits.append(x)
    if not hits:
        raise UserError(f'No tagged figure in this filing matches "{kw}". Many figures (headcount, backlog, store counts) are only '
                        f'in the text: use search_filing_footnotes. For backlog, also try "remaining performance obligation".')
    # a match in the figure's label (what the filing calls it) ranks above a match inside a concept name:
    # "employees" otherwise led with EmployeeServiceShareBasedCompensation... tags
    hits.sort(key=lambda x: (x["_rank"], bool(x.get("is_dimensioned")), str(x.get("concept")), str(x.get("period_end") or x.get("period_instant"))))
    seen, rows = set(), []
    for x in hits:
        per = x.get("period_instant") or f"{x.get('period_start')} to {x.get('period_end')}"
        dims = x.get("full_dimension_label") or ""
        k = (x.get("concept"), per, dims)
        if k in seen:
            continue
        seen.add(k)
        val = x.get("numeric_value") if is_num(x.get("numeric_value")) else x.get("value")
        if not is_num(val):
            # A text block is a whole note in HTML: Microsoft's "repurchase" answer was 98,000 characters of it.
            txt = " ".join(re.sub(r"<[^>]+>", " ", str(val or "")).split())
            val = (txt[:160] + " [...] (text block: read it with get_notes)") if len(txt) > 160 else txt
        rows.append([x.get("label") or x.get("concept"), str(x.get("concept")).split(":")[-1], per,
                     _fmt(val, str(x.get("unit_ref") or "")) if is_num(val) else val, dims])
        if len(rows) >= max(1, min(int(limit or 40), 150)):
            break
    more = f" (first {len(rows)} shown)" if len(seen) < len(hits) or len(rows) >= limit else ""
    return (f'## "{kw}" in {c.name}\'s {f.form} filed {f.filing_date}: tagged figures{more}\n\n'
            + md_table(["Label", "Concept", "Period", "Value", "Breakdown"], rows)
            + "\n\n_Values as tagged in the filing's XBRL, label matches first. If none of these is what you meant, the figure "
              "is probably only in the text: use search_filing_footnotes._"
            + source(c, f))


# ---------- one figure over the years ----------
def _companyfacts(cik: int) -> dict:
    from edgar.httprequests import download_json
    return download_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json")


# Tags that mean the same thing. Companies moved between them (most to RevenueFromContractWithCustomer... in
# 2018 under ASC 606), so a series on one tag alone stops: Oshkosh's "Revenues" ended in 2018.
SYNONYMS = [
    ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax",
     "SalesRevenueNet", "SalesRevenueGoodsNet", "Revenue", "RevenueFromContractsWithCustomers"],   # the last two IFRS (Toyota)
    ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"],
    ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "DepreciationAmortizationAndAccretionNet"],
    ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"],
    ["LongTermDebt", "LongTermDebtAndCapitalLeaseObligations"],
    ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
]


def fact_history(ticker: str, concept: str, period: str = "annual", limit: int = 12, as_of: str | None = None) -> str:
    """One XBRL concept over time, from the SEC's company facts, each value with the filing it came from.

    Where a period was reported more than once (a later 10-K restating it), the latest filed value is
    shown. This is one tagged concept, not a standardized line: companies switch concepts (Revenues to
    RevenueFromContractWithCustomer...), so check the candidates list when a series stops.
    """
    c = company(ticker)
    data = _companyfacts(c.cik).get("facts", {})
    q = (concept or "").strip().split(":")[-1]
    if not q:
        raise UserError("Give a concept name or a word (for example Revenues, backlog, ShareBasedCompensation).")
    cands = []
    for tax, concepts in data.items():
        for name, body in concepts.items():
            label = body.get("label") or ""
            n_points = sum(len(v) for v in body.get("units", {}).values())
            latest = max((p.get("filed", "") for v in body.get("units", {}).values() for p in v), default="")
            exact = name.lower() == q.lower()
            if exact or q.lower() in name.lower() or q.lower() in label.lower():
                cands.append((exact, latest, n_points, tax, name, label, body))
    if not cands:
        raise UserError(f'{c.name} has never tagged a concept matching "{concept}".')
    cands.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    exact, latest, _, tax, name, label, body = cands[0]
    group = next((g for g in SYNONYMS if name in g), None)
    merged = [name]
    if group:   # merge the same item's other tags into one series; each row says which tag it came from
        bodies = [(name, body)]
        for t2, concepts in data.items():
            for n2, b2 in concepts.items():
                if n2 in group and n2 != name:
                    bodies.append((n2, b2))
                    merged.append(n2)
    else:
        bodies = [(name, body)]
    quarterly = period.lower().startswith("q")
    rows_by_period = {}
    for tag, b_ in bodies:
      for unit, pts in b_.get("units", {}).items():
        for p in pts:
            p = dict(p, tag=tag)
            start, end = p.get("start"), p.get("end")
            if start:
                days = (date.fromisoformat(end) - date.fromisoformat(start)).days
                ok = (80 <= days <= 100) if quarterly else (350 <= days <= 380)
            else:   # instants: balance sheet figures; quarterly takes every one, annual only 10-K year ends
                ok = True if quarterly else str(p.get("form", "")).startswith(("10-K", "20-F", "40-F")) and p.get("fp") == "FY"
            if not ok or (as_of and str(p.get("filed", "")) > as_of):     # known by the valuation date
                continue
            key = (start, end, unit)
            if key not in rows_by_period or p.get("filed", "") > rows_by_period[key].get("filed", ""):
                rows_by_period[key] = dict(p, unit=unit)
    pts = sorted(rows_by_period.values(), key=lambda p: p["end"], reverse=True)[: max(1, min(int(limit or 12), 60))]
    if not pts:
        raise UserError(f"{name} has no {'quarterly' if quarterly else 'annual'} values; try period=" + ("annual" if quarterly else "quarterly") + ".")
    rows = []
    for p in pts:
        acc = p.get("accn", "")
        url = f"https://www.sec.gov/Archives/edgar/data/{int(c.cik)}/{acc.replace('-', '')}/{acc}-index.html" if acc else ""
        rows.append([(p.get("start", "") + " to " if p.get("start") else "at ") + p["end"], _fmt(p.get("val"), p["unit"]),
                     p.get("tag", name), p.get("form", ""), p.get("filed", ""), acc, url])
    others = [f"{t}:{n} ({lab})" for e, l, _, t, n, lab, _b in cands[1:8] if n not in merged]
    out = [f"## {c.name}: {label or name}, {'quarterly' if quarterly else 'annual'}" + (f" (tags merged: {', '.join(merged)})" if len(merged) > 1 else f" ({tax}:{name})"), "",
           md_table(["Period", "Value", "Tag", "Form", "Filed", "Accession number", "URL"], rows), "",
           "_From the SEC's company facts: each value as tagged, the latest filed where a period was reported more than once. "
           "Quarterly durations are three-month periods; many companies tag Q4 only inside the annual figure._"]
    if others:
        out += ["", "**Other matching concepts** (pass one exactly to see it): " + "; ".join(others)]
    return "\n".join(out) + source(c)


# ---------- full-text search across EDGAR ----------
def search_edgar(query: str, tickers: list[str] | None = None, forms: list[str] | None = None,
                 start_date: str | None = None, end_date: str | None = None, limit: int = 20) -> str:
    """EDGAR full-text search (filings since 2001). Multi-word queries are searched as a phrase unless they
    already contain quotes or OR/AND/NOT."""
    from edgar.httprequests import download_json
    q = (query or "").strip()
    if len(q) < 3:
        raise UserError("Give a word or phrase to search for.")
    if " " in q and '"' not in q and not re.search(r"\b(OR|AND|NOT)\b", q):
        q = f'"{q}"'
    params = {"q": q}
    ciks = []
    for t in tickers or []:
        ciks.append(f"{int(company(t).cik):010d}")
    if ciks:
        params["ciks"] = ",".join(ciks)
    if forms:
        params["forms"] = ",".join(x.upper() for x in forms)
    if start_date or end_date:
        # "today" in US Eastern time, EDGAR's clock: a sandbox on UTC is already on tomorrow in the evening, so the
        # default end date said so; EDGAR accepts it either way, but the output's date range should be EDGAR's
        from datetime import datetime, timedelta, timezone
        today_et = (datetime.now(timezone.utc) - timedelta(hours=5)).date().isoformat()
        params.update({"dateRange": "custom", "startdt": start_date or "2001-01-01", "enddt": min(end_date or today_et, today_et)})
    url = "https://efts.sec.gov/LATEST/search-index?" + urllib.parse.urlencode(params)
    d = download_json(url)
    hits = (d.get("hits") or {}).get("hits") or []
    total = ((d.get("hits") or {}).get("total") or {}).get("value", len(hits))
    rows = []
    for h in hits[: max(1, min(int(limit or 20), 100))]:
        s = h.get("_source", {})
        adsh, _, fname = h.get("_id", "").partition(":")
        cik = (s.get("ciks") or [""])[0]
        link = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{adsh.replace('-', '')}/{fname}" if cik and adsh else ""
        rows.append([", ".join(re.sub(r"\s+\(CIK \d+\)", "", n) for n in s.get("display_names", [])), s.get("form", ""),
                     s.get("file_date", ""), s.get("period_ending", "") or "", adsh, link])
    filt = "; ".join(f"{k}={v}" for k, v in params.items() if k != "q")
    return (f"## EDGAR full-text search: {q}{(' (' + filt + ')') if filt else ''}\n\n{total:,} documents match; "
            f"{len(rows)} shown, most relevant first.\n\n"
            + md_table(["Company", "Form", "Filed", "Period", "Accession number", "Document"], rows)
            + "\n\n_To read the passage, use search_filing_footnotes or read_filing with which=<accession number>._")
