"""Ask a question of a company's filings in plain words, and get the passages that answer it.

    ask("OSK", "what is driving demand in the access segment")        the newest 10-K, 10-Q and earnings release
    ask("OSK", "tariffs", years=5)                                    the same topic in each of the last five years

Every other command needs the reader to know where in a filing the answer lives (which item, which note,
which exhibit). A person asking "what are they saying about pricing?" does not know, and neither does a
model until it has read the filing. This reads the filings that usually hold the answer, splits them into
passages, and returns the ones that match the question best, each with the filing it came from. The model
then answers from those passages and cites them: the same shape as a research assistant over filings,
with nothing between the user and the text the company filed.

Ranking is plain term matching (BM25 over the passages of the filings read), with no embeddings and no
outside service: a filing is a few hundred passages, the question's own words are the best key into it,
and the sandbox has no model to call. A phrase in double quotes must appear as written.
"""
from __future__ import annotations

import math
import re

import tools
from tools import UserError, company, source

STOP = set("""a an and are as at be been but by can could did do does for from had has have how i if in into is it its may me might
more most much my no not of on or our over should so some such than that the their them then there these they this those to under up
was we were what when where which who why will with would you your about any all also am per vs versus company companies say says
saying said tell show give explain describe discuss mention there's what's they're does""".split())


def _terms(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z][a-z0-9&'-]+|\d[\d.,%]*", text.lower()):
        w = w.strip("'-")
        if w in STOP or len(w) < 2:
            continue
        for suf in ("ies", "ing", "ed", "es", "s"):      # a light stem: "tariffs" finds "tariff", "pricing" "price"
            if len(w) > len(suf) + 3 and w.endswith(suf) and not w[0].isdigit():
                w = w[: -len(suf)] + ("y" if suf == "ies" else "")
                break
        out.append(w)
    return out


def _passages(text: str, size: int = 900) -> list[str]:
    """Paragraphs, with short ones (a heading, a lead-in) joined to what follows so a passage stands alone."""
    paras = [" ".join(p.split()) for p in re.split(r"\n\s*\n", text) if p.strip()]
    out, buf = [], ""
    for p in paras:
        if len(p) < 15 and not re.search(r"[A-Za-z]{4}", p):      # page numbers, rules
            continue
        buf = f"{buf} {p}".strip() if buf else p
        if len(buf) >= 280:
            while len(buf) > size * 1.6:      # a wall of text: cut at a sentence
                cut = buf.rfind(". ", 0, size)
                cut = cut + 1 if cut > size * 0.5 else size
                out.append(buf[:cut].strip())
                buf = buf[cut:].strip()
            out.append(buf)
            buf = ""
    if buf:
        out.append(buf)
    return out


def _filings(c, years: int, forms: list[str] | None, as_of: str | None) -> list:
    """What to read. One year: the newest annual report, the newest 10-Q after it, the newest earnings release.
    Several years: the annual report of each (a topic over time), plus the newest 10-Q."""
    want = [x.strip().upper() for x in (forms or []) if x.strip()]
    out = []

    def take(form, n):
        try:
            fl = c.get_filings(form=form, amendments=False)
        except Exception:
            return []
        if fl is None or not len(fl):
            return []
        if as_of:
            fl = fl.filter(filing_date=f":{as_of}")
            if fl is None or not len(fl):
                return []
        return list(fl.head(n))
    if want:
        for form in want:
            out += take(form, max(1, years))
        return out
    annual = (tools.annual_forms(c) or ["10-K"])[0]
    ks = take(annual, max(1, years))
    out += ks
    qs = take("10-Q", 1)
    if qs and (not ks or str(qs[0].filing_date) > str(ks[0].filing_date)):
        out += qs
    if years <= 1:      # the earnings release: guidance, segment commentary, adjusted figures
        for f in take("8-K", 40):
            if "2.02" in str(getattr(f, "items", "") or ""):
                out.append(f)
                break
    return out


def ask(ticker: str, question: str, years: int = 1, forms: list[str] | None = None, limit: int = 8,
        as_of: str | None = None, max_chars: int = 900) -> str:
    q = (question or "").strip()
    phrases = [p.lower() for p in re.findall(r'"([^"]{3,})"', q)]
    terms = list(dict.fromkeys(_terms(q.replace('"', " "))))
    if not terms and not phrases:
        raise UserError("Ask in a few words what you want to know (for example: what is driving margin, tariffs, customer "
                        "concentration, \"remaining performance obligations\").")
    c = company(ticker)
    years = max(1, min(int(years or 1), 10))
    filings = _filings(c, years, forms, as_of)
    if not filings:
        raise UserError(f"{c.name} has no annual or quarterly reports on EDGAR" + (f" filed by {as_of}." if as_of else "."))
    docs, read, failed = [], [], []
    for f in filings:
        try:
            text = tools.full_text(f)
        except Exception as e:
            failed.append(f"{f.form} {f.filing_date} ({type(e).__name__})")
            continue
        ps = _passages(text)
        read.append((f, len(ps)))
        docs += [(f, i, p) for i, p in enumerate(ps)]
    if not docs:
        raise UserError(f"None of {c.name}'s filings could be read just now: " + "; ".join(failed))
    # BM25 over these passages
    toks = [_terms(p) for _, _, p in docs]
    n = len(docs)
    avg = sum(len(t) for t in toks) / max(1, n)
    df = {t: sum(1 for d in toks if t in d) for t in terms}
    scored = []
    for (f, i, p), t in zip(docs, toks):
        low = p.lower()
        if phrases and not all(ph in low for ph in phrases):
            continue
        s = 0.0
        hit = 0
        for term in terms:
            tf = t.count(term)
            if not tf:
                continue
            hit += 1
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            s += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(t) / avg))
        if not s and not phrases:
            continue
        s *= 1 + 0.35 * (hit - 1)                      # a passage with more of the question's words
        if re.search(r"(?i)forward-looking statements|safe harbor|table of contents", p[:200]):
            s *= 0.3
        if p.count(";") >= 5 and re.search(r"(?i)risks? (that|of|related)|ability to|uncertaint", p):
            s *= 0.35      # the cautionary list of everything that could matter: it matches every question
        if sum(ch.isdigit() for ch in p) > 0.3 * len(p):      # a table read as text: rarely an answer by itself
            s *= 0.6
        scored.append((s, f, i, p))
    if not scored:
        words = ", ".join(terms + [f'"{p}"' for p in phrases])
        raise UserError(f"Nothing in the filings read matches {words}. Try other words for it, or fulltext to search every "
                        "filing on EDGAR. Read: " + "; ".join(f"{f.form} filed {f.filing_date}" for f, _ in read))
    limit = max(1, min(int(limit or 8), 20))
    out = [f"## {c.name}: \"{q}\"", ""]
    if years > 1 and not forms:
        # a topic over time: the best passages of each year, oldest first, so a change in what is said shows
        by = {}
        for s, f, i, p in sorted(scored, key=lambda x: -x[0]):
            by.setdefault(f.accession_no, []).append((s, f, i, p))
        per = max(1, min(3, limit // max(1, len(by)) or 1))
        counts = {f.accession_no: sum(1 for x in scored if x[1].accession_no == f.accession_no) for f, _ in read}
        out += ["**How often it comes up** (passages that match, of all passages in the filing):", ""]
        out += [tools.md_table(["Filing", "Filed", "Period", "Matching passages", "Of"],
                               [[f.form, str(f.filing_date), str(tools.period(f) or ""), counts.get(f.accession_no, 0), k]
                                for f, k in sorted(read, key=lambda x: str(x[0].filing_date))]), ""]
        for f, _ in sorted(read, key=lambda x: str(x[0].filing_date)):
            hits = by.get(f.accession_no, [])[:per]
            out += [f"### {f.form} for {tools.period(f) or f.filing_date} (filed {f.filing_date})", ""]
            if not hits:
                out += ["_Not mentioned._", ""]
            for s, _, i, p in hits:
                out += [f"> {_show(p, terms, phrases, max_chars)}", "", f"_Passage {i + 1}; [{f.accession_no}]({f.homepage_url})_", ""]
    else:
        for rank, (s, f, i, p) in enumerate(sorted(scored, key=lambda x: -x[0])[:limit], start=1):
            out += [f"### {rank}. {f.form} filed {f.filing_date}" + (f" (period {tools.period(f)})" if tools.period(f) else ""), "",
                    f"> {_show(p, terms, phrases, max_chars)}", "", f"_Passage {i + 1}; [{f.accession_no}]({f.homepage_url})_", ""]
    out += ["_Passages are quoted from the filings as filed, best match first, by the words of the question (not by meaning: "
            "if these miss the point, ask with the company's own terms). Read more around one with read or footnotes. "
            "Filings read: " + "; ".join(f"{f.form} filed {f.filing_date}" for f, _ in read)
            + ("; not read: " + "; ".join(failed) if failed else "") + "._"]
    return "\n".join(out) + source(c, note="Text quoted from the filings named above; it is the company's wording, not a summary.")


def _show(p: str, terms: list[str], phrases: list[str], max_chars: int) -> str:
    """The passage, cut around its densest match when long."""
    if len(p) > max_chars:
        low = p.lower()
        pos = [m.start() for t in terms for m in re.finditer(re.escape(t), low)] + [low.find(ph) for ph in phrases if ph in low]
        mid = sorted(pos)[len(pos) // 2] if pos else 0
        a = max(0, min(mid - max_chars // 2, len(p) - max_chars))
        p = ("[...] " if a else "") + p[a:a + max_chars].strip() + (" [...]" if a + max_chars < len(p) else "")
    return p.replace("\n", " ")


def ask_many(tickers: list[str], question: str, years: int = 1, forms: list[str] | None = None, limit: int = 8,
             as_of: str | None = None) -> str:
    """The same question of each company of a comp set, one after another."""
    ts = [t for t in tickers if t.strip()]
    if len(ts) == 1:
        return ask(ts[0], question, years, forms, limit, as_of)
    per = max(2, min(4, 16 // max(1, len(ts))))
    parts = []
    for t in ts[:12]:
        try:
            parts.append(tools.patiently(lambda t=t: ask(t, question, years, forms, per, as_of, 600)))
        except UserError as e:
            parts.append(f"## {t}\n\n{e}")
        except Exception as e:
            parts.append(f"## {t}\n\n{tools.explain_error(e)}")
    return "\n\n".join(parts)
