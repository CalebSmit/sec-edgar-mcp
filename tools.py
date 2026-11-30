"""SEC EDGAR lookups for guideline public company (GPC) work, returned as Markdown.

Every function here takes plain arguments and returns a Markdown string, so it
can be tested without MCP. Every answer ends in a "Source" block naming the
exact filing (company, CIK, form, dates, accession number, sec.gov link), so a
figure in a workpaper can be traced back to the document it came from.

Freshness: edgartools re-fetches a company's filing list and XBRL facts after
30 seconds, so a filing the SEC posted a minute ago is found. Filed documents
never change, so a parsed filing is kept in memory by accession number.
"""
from __future__ import annotations

import math
import os
import re
import threading
from collections import OrderedDict
from datetime import date

__version__ = "1.3.0"   # shown in every Source block and by `sec.py doctor`, so a pasted answer says which build made it

# Must be set before edgar is imported: its shared rate limiter reads it once.
# The SEC allows 10 requests a second per IP; 8 leaves headroom when several
# analysts use the server at the same time.
os.environ.setdefault("EDGAR_RATE_LIMIT_PER_SEC", os.environ.get("SEC_RATE_LIMIT_PER_SEC", "8"))


def _proxy_env() -> None:
    """Sandboxes reach the internet through a proxy, often one that re-signs TLS with its own CA.

    edgartools' HTTP layer reads only the upper-case HTTPS_PROXY, and trusts only SSL_CERT_FILE or
    SSL_CERT_DIR (never REQUESTS_CA_BUNDLE or certifi). Sandboxes commonly set https_proxy in lower case
    and the CA as REQUESTS_CA_BUNDLE, which would leave every SEC request failing. Map them over.
    """
    if not os.environ.get("HTTPS_PROXY"):
        for k in ("https_proxy", "ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy"):
            if os.environ.get(k):
                os.environ["HTTPS_PROXY"] = os.environ[k]
                break
    if not os.environ.get("SSL_CERT_FILE") and not os.environ.get("SSL_CERT_DIR"):
        for k in ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS"):
            p = os.environ.get(k)
            if p and os.path.isfile(p):
                os.environ["SSL_CERT_FILE"] = p
                break


_proxy_env()

import pandas as pd  # noqa: E402
from edgar import Company, find_company, set_identity  # noqa: E402

_identity_set = False


def configure() -> None:
    """The SEC blocks requests without a User-Agent that names who is asking."""
    global _identity_set
    ua = os.environ.get("SEC_EDGAR_USER_AGENT", "").strip()
    if not ua or "@" not in ua:
        raise RuntimeError('Set SEC_EDGAR_USER_AGENT to "Company Name contact@company.com" (the SEC requires it).')
    set_identity(ua)
    _identity_set = True


class UserError(Exception):
    """A problem the analyst can fix (unknown ticker, no such filing): shown as is."""


EGRESS = ("a Claude.ai Owner must allow www.sec.gov, data.sec.gov and efts.sec.gov under Organization settings > "
          "Capabilities > Code execution > network egress")


def throttled(e: Exception) -> float:
    """Seconds to wait if this is the SEC asking us to slow down (HTTP 429), else 0. The library raises on the
    first 429; with a hundred people behind a few addresses one is common and passes in seconds."""
    if "TooManyRequests" in type(e).__name__ or re.search(r"\bHTTP 429\b|Too Many Requests", str(e)):
        ra = getattr(e, "retry_after", None)
        return float(min(max(ra if isinstance(ra, (int, float)) and ra > 0 else 4, 2), 20))
    return 0.0


def patiently(fn, tries: int = 3):
    """Run fn; when the SEC says slow down, wait as long as it asks (2 to 20 s) and try again, up to `tries`.
    Work already done is on disk, so a second try only fetches what the first did not."""
    import time
    for attempt in range(tries):
        try:
            return fn()
        except Exception as e:
            wait = throttled(e)
            if not wait or attempt == tries - 1:
                raise
            time.sleep(wait * (attempt + 1))


def explain_error(e: Exception) -> str:
    """What went wrong, in words a colleague can act on. One place, so a comp-set command says the same thing
    per company as a single command does. Written against a proxy made to fail seven ways (lab/fault_test.sh):
    a server error had been reported as a blocked domain because the library's hint text contains "403"."""
    msg, kind = str(e), type(e).__name__
    m = re.match(r"\s*(?:HTTP|Client error|Server error)?\s*'?(\d{3})\b", msg) or re.search(r"\bHTTP (\d{3})\b", msg)
    status = int(m.group(1)) if m else getattr(getattr(e, "response", None), "status_code", None)
    short = " ".join(msg.split())[:160]
    if status == 429 or "TooManyRequests" in kind:
        return ("The SEC is limiting requests from this address (HTTP 429). Sandboxes share addresses, so colleagues' requests "
                "count too: wait a minute and run the command again, for fewer companies at a time if it repeats.")
    if status == 403:
        return ("sec.gov refused the request (HTTP 403). Either the sandbox may not reach it (" + EGRESS + "), or the SEC is "
                "throttling this address: wait ten minutes. Run `python scripts/sec.py doctor` to see which.")
    if status and 500 <= status < 600:
        return (f"The SEC's server answered with an error (HTTP {status}). That is on its side: run the command again in a few "
                "minutes.")
    if "JSONDecodeError" in kind or "Undeclared Automated Tool" in msg or "Request Rate Threshold" in msg:
        return ("sec.gov answered with a web page instead of data: its block page for an address it is throttling or a "
                "contact line it does not accept. Wait ten minutes and run the command again; if it repeats, run "
                "`python scripts/sec.py doctor`.")
    if "Timeout" in kind or "timed out" in msg.lower():
        return "sec.gov did not answer in time. Run the command again; if it repeats, run `python scripts/sec.py doctor`."
    if "ConnectError" in kind or "resolve" in msg.lower() or "Proxy" in kind or "CERTIFICATE" in msg.upper() or "SSL" in kind:
        return f"Could not reach sec.gov from this sandbox: {EGRESS}. ({kind}: {short})"
    return f"{kind}: {msg[:400]}. If this repeats, run `python scripts/sec.py doctor`."


# ---------- caching parsed filings ----------
# Parsing a 10-K's XBRL takes seconds. A filing is immutable once filed, so the
# parsed object is kept by accession number; which filing is "latest" is always
# looked up fresh.
_LOCK = threading.Lock()
_PARSED: OrderedDict[str, object] = OrderedDict()
_MAX_PARSED = int(os.environ.get("PARSED_FILING_CACHE", "4"))   # each parsed 10-K can hold 50-100 MB


def _cached(key: str, make):
    with _LOCK:
        if key in _PARSED:
            _PARSED.move_to_end(key)
            return _PARSED[key]
    value = make()
    with _LOCK:
        _PARSED[key] = value
        while len(_PARSED) > _MAX_PARSED:
            _PARSED.popitem(last=False)
    return value


# ---------- helpers ----------
# A guideline set as of a past valuation date holds companies since taken over (Activision, Tiffany, Twitter).
# Their tickers have left the SEC's list, but the filings are all there under the CIK. _ALIAS lets a comp set
# carry a readable label for such a company ("ACTIVISION") that still resolves to its CIK.
_ALIAS: dict[str, int] = {}


def edgar_names(query: str, limit: int = 6) -> list[tuple[int, str]]:
    """Every EDGAR filer whose name matches, current or not: (CIK, name). EDGAR's own name lookup, which
    unlike the ticker list keeps companies that were taken over or delisted."""
    from urllib.parse import quote
    from edgar.httprequests import download_json
    try:
        j = download_json(f"https://efts.sec.gov/LATEST/search-index?keysTyped={quote(query.strip())}")
    except Exception:
        return []
    out = []
    for h in (j.get("hits") or {}).get("hits") or []:
        try:
            out.append((int(h["_id"]), str(h["_source"].get("entity") or "")))
        except (KeyError, ValueError, TypeError):
            continue
    # EDGAR lists people too (insiders file Forms 3 and 4): "kubota" led with a Mr Kubota, the company fourth
    # and a listed company (EDGAR shows its ticker in brackets) before its subsidiaries: "john deer" led with
    # John Deere Capital Corp
    out.sort(key=lambda x: (not re.search(r"\([A-Z][A-Z0-9.,\- ]*\)\s*$", x[1]), not re.search(_CORP, x[1])))
    return out[:limit]


def listed_matches(query: str, n: int = 6) -> list[tuple[str, str, int]]:
    """Listed companies whose name holds every word of the query (as a word or the start of one), largest
    first: the SEC's ticker file is in order of market value. "marsh" is Marsh McLennan before John Marshall
    Bancorp. Returns (ticker, name, CIK)."""
    from edgar.httprequests import download_json
    words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if w not in ("inc", "corp", "co", "the", "company", "ltd", "plc")]
    if not words or len("".join(words)) < 3:
        return []
    try:
        rows = list(download_json("https://www.sec.gov/files/company_tickers.json").values())
    except Exception:
        return []
    out, seen = [], set()
    for r in rows:
        tw = re.findall(r"[a-z0-9]+", str(r["title"]).lower())
        if r["cik_str"] not in seen and all(any(t.startswith(w) for t in tw) for w in words):
            seen.add(r["cik_str"])
            out.append((r["ticker"], r["title"], int(r["cik_str"])))
            if len(out) >= n:
                break
    return out


_CORP = (r"(?i)\b(inc|corp|corporation|co|company|ltd|limited|plc|llc|lp|l\.p|group|holdings?|n\.?v|s\.?a|ag|se|trust|fund|bancorp|"
         r"bank|partners|industries|international|technologies|systems|brands|enterprises)\b\.?")


def close_names(query: str, n: int = 5) -> list[tuple[str, str, int]]:
    """Listed companies whose name is close to a misspelt one ("caterpiller", "john deer"): (ticker, name, CIK)."""
    import difflib
    from edgar.httprequests import download_json
    try:
        rows = list(download_json("https://www.sec.gov/files/company_tickers.json").values())
    except Exception:
        return []
    strip = lambda s: re.sub(r"\s+", " ", re.sub(_CORP + r"|[^a-z0-9 ]", " ", s.lower())).strip()
    q = strip(query)
    if len(q) < 4:
        return []
    names = {}
    for r in rows:
        names.setdefault(strip(str(r["title"])), r)
    keys = list(names)
    hits = difflib.get_close_matches(q, keys, n=n, cutoff=0.78)
    # a first word that is nearly right ("john deer" -> "deere") when the whole name is not close
    if not hits:
        first = {k.split(" ")[0]: k for k in keys if k}
        for w in q.split(" "):
            hits += [first[m] for m in difflib.get_close_matches(w, list(first), n=2, cutoff=0.85) if len(w) >= 4]
    return [(names[k]["ticker"], names[k]["title"], int(names[k]["cik_str"])) for k in dict.fromkeys(hits)][:n]


def company(ident: str) -> Company:
    ident = (ident or "").strip()
    if not ident:
        raise UserError("Give a ticker, CIK or company name.")
    key = _ALIAS.get(ident.upper(), ident)
    try:
        c = Company(int(key) if str(key).isdigit() else ident.upper())
    except Exception:
        c = None
    if c is None or getattr(c, "not_found", False):
        # a name lookup on a short ticker finds look-alikes (ATVI -> "ATVISO LTD"), so only for longer text
        names = edgar_names(ident) if not ident.isdigit() and (len(ident) > 5 or " " in ident) else []
        words = set(re.findall(r"[a-z0-9]+", ident.lower()))
        exact = [(k, n) for k, n in names if words and words <= set(re.findall(r"[a-z0-9]+", n.lower()))]
        if len(ident) > 5 and len(exact) == 1:      # a full name with one match ("activision blizzard"): use it
            try:
                c = Company(exact[0][0])
            except Exception:
                c = None
            if c is not None and not getattr(c, "not_found", False):
                return c
        hint = ""
        if names:
            hint = (" EDGAR filers with a matching name, including companies since taken over: "
                    + "; ".join(f"{n} (CIK {k})" for k, n in names) + ". Use the CIK in place of the ticker in any command.")
        if not names and not ident.isdigit() and len(ident) > 5:
            near = close_names(ident)
            if len(near) == 1 or (near and " " not in ident and near[0][1].lower().startswith(ident.lower()[:4])):
                try:      # one close name for a misspelling ("caterpiller"): use it; the output's heading shows the name
                    c = Company(near[0][2])
                    if not getattr(c, "not_found", False):
                        return c
                except Exception:
                    pass
            if near:
                hint = " Close names among listed companies: " + "; ".join(f"{n} ({t})" for t, n, _ in near) + "."
        raise UserError(f'No current SEC ticker or registrant "{ident}". Either the ticker changed (Marsh McLennan went from '
                        "MMC to MRSH: search for the company's name to get the new one), or the company was taken over or "
                        "delisted, in which case its filings stay under its CIK."
                        + (hint or " Search for the company's full name with search_company to get its ticker or CIK."))
    return c


def idents(tickers: list[str]) -> tuple[list[str], dict[str, str]]:
    """Give a CIK or a full name in a comp set a readable label, and remember what it stands for.

    "718877" printed as the row label of a comp table tells the reader nothing. A company with a current
    ticker gets the ticker; one without gets the first word or two of its name ("ACTIVISION"). Returns the
    labels and {what was typed: label}, so prices keyed by what was typed can follow."""
    out, mapping = [], {}
    for t in tickers:
        raw = t.strip()
        m = re.fullmatch(r"([A-Za-z][A-Za-z0-9.\- ]{0,14})[=:](\d{3,10})", raw)
        if m:      # BREW=892222: the analyst's own label for a company with no ticker now (its old symbol)
            label = m.group(1).strip().upper()
            _ALIAS[label] = int(m.group(2))
            mapping[m.group(2)] = label
            mapping[raw.upper()] = label
            out.append(label)
            continue
        if not (raw.isdigit() or " " in raw or len(raw) > 6):
            out.append(raw.upper())
            continue
        try:
            c = company(raw)
        except UserError:
            out.append(raw.upper())      # let the command report it with the full message
            continue
        label = ticker_of(c)
        if not label:
            w = [x for x in re.findall(r"[A-Za-z0-9&]+", c.name.upper()) if x not in ("THE", "INC", "CORP", "CO", "LTD", "PLC")]
            label = w[0] if w and len(w[0]) >= 5 else " ".join(w[:2]) or str(c.cik)
            if label in _ALIAS and _ALIAS[label] != int(c.cik):
                label = f"{label} {c.cik}"
        _ALIAS[label.upper()] = int(c.cik)
        mapping[raw.upper()] = label
        out.append(label)
    return list(dict.fromkeys(out)), mapping


# A foreign private issuer files its annual report on 20-F (or 40-F from Canada) instead of a 10-K.
# Asking for "10-K" means "the annual report", so those are used when there is no 10-K. Before this,
# SAP and Canadian Natural Resources failed every tool with "has no 10-K".
ANNUAL = ("10-K", "20-F", "40-F")


def annual_forms(c: Company) -> list[str]:
    """The annual form(s) this company files, 10-K first."""
    out = []
    for form in ANNUAL:
        fl = c.get_filings(form=form, amendments=False)
        if fl is not None and len(fl):
            out.append(form)
    return out


def latest_filing(c: Company, form: str):
    form = form.upper().strip()
    # an amendment (10-K/A) often holds only Part III and no statements: Standex's and National Presto's
    # were filed after the 10-K and taken for the annual report, which broke their LTMs
    filings = c.get_filings(form=form, amendments=form.endswith("/A"))
    f = filings.latest() if filings is not None and len(filings) else None
    if f is None and form in ANNUAL:
        for alt in ANNUAL:
            fl = c.get_filings(form=alt, amendments=False) if alt != form else None
            if fl is not None and len(fl):
                return fl.latest()
    if f is None and form == "10-Q" and any(x != "10-K" for x in annual_forms(c)):
        raise UserError(f"{c.name} is a foreign filer: it files no 10-Q (interim reports go on 6-K, usually untagged). "
                        f"Use its annual report ({', '.join(annual_forms(c))}).")
    if f is None:
        raise UserError(f"{c.name} has no {form} on EDGAR.")
    return f


def currency_of(xb) -> str:
    """The reporting currency from the XBRL units of the revenue or assets facts (USD if unclear)."""
    from collections import Counter
    seen = Counter()
    for concept in ("Revenue", "Revenues", "Assets", "RevenueFromContractWithCustomerExcludingAssessedTax"):
        try:
            facts = xb.facts.query().by_concept(concept).execute()
        except Exception:
            continue
        for x in facts[:50]:
            # "iso4217:EUR", "Unit_Standard_EUR_x8f...", "Unit_JPY", "U_USD": Toyota's Unit_JPY was missed and its
            # yen printed as "USD millions", so a trillion-yen revenue read as dollars
            m = re.search(r"(?:^|[_:])(USD|EUR|JPY|GBP|CHF|CAD|AUD|CNY|SEK|NOK|DKK|INR|BRL|MXN|KRW|HKD|TWD|ILS|ZAR|SGD|NZD|PLN|TRY|RUB|IDR|THB|CLP|COP|ARS|PHP|MYR|SAR|AED)(?=$|[_\s])", str(x.get("unit_ref") or "").upper())
            if m:
                seen[m.group(1)] += 1
        if seen:
            break
    return seen.most_common(1)[0][0] if seen else "USD"


# ---------- reading one item of a filing ----------
ITEM_HEAD = re.compile(r"(?im)^[ \t]*(?:part\s+[iv]+\s*[,.\-\u2013\u2014]?\s*)?item[ \t]*(\d{1,2}[a-d]?)\b[ \t]*[.:\-\u2013\u2014]?")
# what an item is called in each annual form: business, risk factors, MD&A
ITEM_KEYS = {
    "business": {"10-K": "Item 1", "20-F": "Item 4", "40-F": "Description Of The Business"},
    "risk": {"10-K": "Item 1A", "20-F": "Item 3", "40-F": "Risk Factors"},
    "mdna": {"10-K": "Item 7", "10-Q": "Item 2", "20-F": "Item 5"},
}


def _by_heading(text: str, num: str) -> str:
    """The longest stretch of text from an "Item <num>" heading to the next item heading. The table of
    contents has the same headings with a page number between, so the longest stretch is the item."""
    heads = [(m.start(), m.group(1).upper()) for m in ITEM_HEAD.finditer(text)]
    best = ""
    for i, (pos, n) in enumerate(heads):
        if n == num.upper():
            end = heads[i + 1][0] if i + 1 < len(heads) else len(text)
            if end - pos > len(best):
                best = text[pos:end]
    return best


SECTION_END = re.compile(r"(?im)^[ \t]*(report of independent registered public accounting firm|management['’]s report on internal control|"
                         r"(consolidated )?statements? of (consolidated )?(income|operations|earnings)|supplemental information \(unaudited\))[ \t]*$")


def _by_caption(text: str, caption: str) -> str:
    """Text under a caption, for 10-Ks whose item only says 'See the information under the caption
    "Management's Discussion and Analysis"' (Deere). The longest run after any occurrence, to the next
    item heading or 150,000 characters."""
    esc = re.escape(caption).replace("\\ ", "\\s+")
    pat = re.compile(re.sub("['\u2019]", lambda m: "['\u2019]", esc), re.I)     # either apostrophe
    heads = [m.start() for m in ITEM_HEAD.finditer(text)]
    best, best_key = "", (False, 0)
    for m in pat.finditer(text):
        # A heading stands on its own line; a mention inside a sentence ("...the MD&A section of our 2023
        # Form 10-K") does not, and starting there began Deere's MD&A halfway through.
        ls = text.rfind("\n", 0, m.start()) + 1
        le = text.find("\n", m.end())
        line = text[ls: le if le >= 0 else len(text)].strip()
        heading = len(line) <= len(caption) + 25
        end = next((h for h in heads if h > m.end() + 200), len(text))
        stop = SECTION_END.search(text, m.end() + 2000, end)      # the auditor's report or the statements follow it
        end = stop.start() if stop else end
        key = (heading, end - m.start())
        if key > best_key:
            best_key, best = key, text[ls if heading else m.start(): min(end, m.start() + 150000)]
    return best


def disk_cached(kind: str, key: str, make):
    """A value worked out from a filing, kept on disk for the next command.

    Each Skill command is a new process, so the in-memory caches start empty every time: a follow-up
    question on the same 10-K parsed it again (about 7 seconds for Item 7). A filing never changes, so
    its text is saved by accession number. Values are strings; nothing downloaded is unpickled.
    """
    import hashlib
    import json
    from pathlib import Path
    base = os.environ.get("SEC_CACHE_DIR") or os.path.join(os.environ.get("EDGAR_LOCAL_DATA_DIR") or
                                                           os.path.join(os.path.expanduser("~"), ".edgar"), "mcp-statements")
    name = hashlib.sha1(f"{kind}:{key}".encode()).hexdigest()[:20] + ".json"
    path = Path(base) / "text" / name
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    val = make()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(val), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        pass
    return val


def full_text(f) -> str:
    return _cached("text:" + f.accession_no, lambda: disk_cached("text", f.accession_no, lambda: clean_text(_filing_text(f))))


def item_text(f, key: str, doc=None) -> str:
    return disk_cached("item", f"{f.accession_no}:{key}", lambda: _item_text(f, key, doc))


# the words an item's own heading carries, to tell the item from a running page header that repeats its number
ITEM_TITLE = {"Item 1": "business", "Item 1A": "risk", "Item 1C": "cyber", "Item 2": "management", "Item 3": "legal",
              "Item 7": "management", "Item 7A": "market risk"}


def _fast_item(f, key: str) -> str:
    """The item from the primary document's plain text, found by heading: 3-8 times faster than parsing the
    filing (Caterpillar's Item 7: 1.0 s against 7.3 s), and it found all of Grainger's 10-Q MD&A where the
    parser returned 4,292 characters. Accepted only when the stretch is long and starts with the item's own
    title: Microsoft repeats "PART II Item 7" atop every page, and Deere's Item 7 is a cross-reference."""
    if key not in ITEM_TITLE or not str(f.form).upper().startswith(("10-K", "10-Q")) or str(f.form).upper() == "10-KT":
        return ""
    try:
        txt = disk_cached("primary", f.accession_no, lambda: primary_html_text(f))
    except Exception:
        return ""
    num = key.split()[-1].upper()
    # the item's heading repeated on every page (Microsoft): each page is a stretch, so the longest is one page
    limit = 5 if str(f.form).upper().startswith("10-Q") else 3      # a 10-Q has two Item 2s (Part I and II), each in the contents
    if not txt or sum(1 for m in ITEM_HEAD.finditer(txt) if m.group(1).upper() == num) > limit:
        return ""
    found = _by_heading(txt, num)
    head = found[:250].lower().replace("’", "'")
    if len(found) >= 3000 and ITEM_TITLE[key] in head:
        return found
    return ""


def _item_text(f, key: str, doc=None) -> str:
    """An item's text: from the primary document by heading when that is clearly the item, else the parser's,
    else found by heading in the full text, else (for an item that points to a caption elsewhere in the
    document) the text under that caption."""
    fast = _fast_item(f, key)
    if fast:
        return clean_text(fast)
    doc = doc if doc is not None else parsed(f)
    text = ""
    for k in (key, f"Part I, {key}", f"Part II, {key}"):
        try:
            text = str(doc[k] or "")
        except Exception:
            text = ""
        if text:
            break
    if len(text) < 2500:
        m = re.search(r"(?i)(?:caption|heading|section)s?\s*[\"\u201c]([^\"\u201d]{8,120})[\"\u201d]", text)
        full = None
        if m or not text:
            full = full_text(f)
        if m:
            # 'under the caption "Management's Discussion and Analysis."': the period is the sentence's, and
            # with it the caption matched only the cross-reference itself, never the heading.
            found = _by_caption(full, m.group(1).strip().rstrip(".,;:").strip())
            if len(found) > len(text):
                text = found
        elif not text and key.lower().startswith("item"):
            text = _by_heading(full, key.split()[-1])
    return clean_text(text)


def kind_of(f) -> str:
    return "20-F" if f.form.startswith("20-F") else "40-F" if f.form.startswith("40-F") else "10-Q" if f.form.startswith("10-Q") else "10-K"


def period(f) -> str:
    """A filing's period of report, from the company's filing list when it has one.

    edgartools' Filing.period_of_report reads the filing's full SGML submission (5-20 MB) to get the date,
    and the filing list already carries it as report_date. Reading it for every candidate filing downloaded
    whole filings back to 2017: a cold margin run on six companies took over ten minutes.
    """
    r = getattr(f, "report_date", None)
    if r:
        return str(r)[:10]
    try:
        return str(f.period_of_report or "")[:10]
    except Exception:
        return ""


def parsed(f):
    return _cached("obj:" + f.accession_no, f.obj)


def ticker_of(c: Company) -> str:
    t = getattr(c, "tickers", None) or []
    return t[0] if t else ""


def source(c: Company, f=None, note: str = "") -> str:
    lines = ["\n", "---", "**Source (SEC EDGAR)**", "",
             "| Field | Value |", "|---|---|",
             f"| Company | {c.name} |", f"| CIK | {c.cik} |", f"| Ticker | {ticker_of(c) or 'n/a'} |"]
    if f is not None:
        lines += [f"| Filing type | {f.form} |", f"| Filing date | {f.filing_date} |"]
        por = period(f)
        if por:
            lines.append(f"| Period of report | {por} |")
        lines += [f"| Accession number | {f.accession_no} |", f"| URL | {f.homepage_url} |"]
    lines.append(f"| Tool | sec-edgar {__version__} |")
    if note:
        lines += ["", note]
    return "\n".join(lines)


def md_table(header: list[str], rows: list[list[str]]) -> str:
    def cell(x):
        return str(x).replace("|", "\\|").replace("\n", " ")
    out = ["| " + " | ".join(cell(h) for h in header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(cell(x) for x in r) + " |" for r in rows]
    return "\n".join(out)


def is_num(v) -> bool:
    return isinstance(v, (int, float)) and not (isinstance(v, float) and math.isnan(v))


def money(v, per_share: bool = False) -> str:
    """USD millions with one decimal; per-share and ratio figures as reported."""
    if not is_num(v):
        return ""
    if per_share:
        return f"{v:,.2f}"
    m = v / 1e6
    s = f"{abs(m):,.1f}"
    return f"({s})" if m < 0 else s


def pct(v) -> str:
    return "" if not is_num(v) else f"{v * 100:.1f}%"


PER_SHARE = re.compile(r"Per\w*Share|EarningsPerShare", re.I)      # ...PerBasicShare too: Oshkosh's EPS printed as 0.0
SHARE_COUNT = re.compile(r"Shares|WeightedAverageNumber", re.I)


def clean_text(s: str) -> str:
    s = (s or "").replace("\xa0", " ")
    s = re.sub("[\u200b\u200c\u200d\u2060\ufeff]", "", s)      # zero-width characters some filers' HTML carries
    s = re.sub(r"[ \t]+", " ", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def window(text: str, offset: int, max_chars: int) -> tuple[str, str]:
    """A slice of a long section, and a note saying how to read the rest."""
    text = clean_text(text)
    total = len(text)
    offset = max(0, min(offset, total))
    part = text[offset: offset + max_chars]
    end = offset + len(part)
    note = (f"_Characters {offset:,} to {end:,} of {total:,}. For more, call again with offset={end}._"
            if end < total else f"_Characters {offset:,} to {end:,} of {total:,} (end of section)._")
    return part, note


# ---------- tools ----------
def search_company(query: str) -> str:
    q = (query or "").strip()
    if not q:
        raise UserError("Give a ticker, CIK or company name.")
    cands: list[Company] = []
    looks_like_id = q.isdigit() or re.fullmatch(r"[A-Za-z]{1,5}([.-][A-Za-z])?", q)
    if looks_like_id:
        try:
            cands = [company(q)]
        except Exception:
            cands = []
    others, warn = "", ""
    former = ""
    if not cands:
        listed = listed_matches(q)
        norm = lambda x: re.sub(r"[^a-z0-9]+", " ", str(x).lower()).strip()
        exact = [(k, n_) for k, n_ in edgar_names(q) if norm(re.sub(r"\s*\([^()]*\)\s*$", "", n_)) == norm(q)]
        if exact and not (listed and norm(listed[0][1]) == norm(q)):
            # the name as typed is a filer's whole name: "sonic corp" is Sonic Corp (taken over in 2018), not
            # Sonic Automotive, the largest listed company with "sonic" in its name
            cands = [company(str(exact[0][0]))]
            if listed:
                others = "\n\n**Listed companies with a similar name**\n\n" + md_table(["Ticker", "Name", "CIK"], [list(x) for x in listed])
        elif listed:
            cands = [company(str(listed[0][2]))]
            if len(listed) > 1:
                others = "\n\n**Other listed companies that match, largest first**\n\n" + md_table(["Ticker", "Name", "CIK"], [list(x) for x in listed[1:]])
            names = edgar_names(q)
            extra = [[n_, k] for k, n_ in names if k != listed[0][2]]
            if extra:
                former = ("\n\n**Other EDGAR filers with a matching name (subsidiaries, former companies, people; a CIK works "
                          "in place of a ticker)**\n\n" + md_table(["Name", "CIK"], extra))
    if not cands:
        res = find_company(q, top_n=8)
        names = edgar_names(q)
        if names:
            former = ("\n\n**Every EDGAR filer with a matching name (current or not; use the CIK in place of a ticker "
                      "in any command)**\n\n" + md_table(["Name", "CIK"], [[n, k] for k, n in names]))
        if res is None or res.empty:
            if names:
                cands = [company(str(names[0][0]))]
                res = None
            else:
                near = close_names(q)
                if near:
                    raise UserError(f'Nothing on EDGAR is named "{q}". Close names: ' + "; ".join(f"{n} ({t})" for t, n, _ in near)
                                    + ". If one is the company you mean, use its ticker.")
                raise UserError(f'Nothing on EDGAR matches "{q}". If it was a listed company, it may have been taken over or '
                                "delisted (its ticker then leaves the SEC list): search for the company's full name or its "
                                "buyer, or fulltext for the name to see who reported the deal.")
    if not cands:
        ciks = list(res.ciks)[:8]
        cands = [company(str(ciks[0]))]
        qw = {w for w in re.findall(r"[a-z]{3,}", q.lower()) if w not in ("inc", "corp", "group", "company", "the", "holdings")}
        nw = set(re.findall(r"[a-z]{3,}", cands[0].name.lower()))
        full = [k for k, n in names if qw and qw <= set(re.findall(r"[a-z]{3,}", n.lower()))]
        if qw and not qw <= nw and full:      # ("select medical" had returned Outset Medical, "allied motion" Garrett Motion)
            # "Shyft Group" returned Sony from the ticker list; EDGAR's name lookup has SHYFT GROUP, INC. itself
            cands = [company(str(full[0]))]
            ciks = []
        elif qw and not qw <= nw:      # the best match lacks a word that was asked for
            # "REV Group" returned REA Group and "Shyft Group" Sony: a company taken over drops off the list
            warn = ("**No filer's name has every word of your query: the company below is only the closest name, and may not "
                    "be the one you mean.** If the company was renamed, taken over or delisted, run fulltext with its old name "
                    "in quotes to see who files under it now.\n\n")
        if len(ciks) > 1:
            rows = []
            for t, n, k in zip(list(res.tickers)[:8], list(res.results["company"])[:8] if "company" in res.results else [""] * 8, ciks):
                rows.append([t or "", n, k])
            others = "\n\n**Other matches**\n\n" + md_table(["Ticker", "Name", "CIK"], rows[1:])
    c = cands[0]
    fye = str(getattr(c, "fiscal_year_end", "") or "")
    fye_txt = date(2000, int(fye[:2]), int(fye[2:])).strftime("%B %d").replace(" 0", " ") if len(fye) == 4 and fye.isdigit() else fye
    exch = ", ".join(getattr(c, "get_exchanges", lambda: [])() or [])
    rows = [["Name", c.name], ["CIK", c.cik], ["Ticker(s)", ", ".join(c.tickers or []) or "n/a"],
            ["Exchange(s)", exch or "n/a"], ["SIC code", c.sic or "n/a"], ["Industry (SIC description)", c.industry or "n/a"],
            ["Fiscal year end", fye_txt or "n/a"], ["Filer category", getattr(c, "filer_category", "") or "n/a"]]
    out = ([warn] if warn else []) + [f"## {c.name}", "", md_table(["Field", "Value"], rows), "", "**Recent filings**", ""]
    frows = []
    ann = (annual_forms(c) or ["10-K"])[0]
    for form in (ann, "10-Q", "8-K") if ann == "10-K" else (ann, "6-K"):
        fl = c.get_filings(form=form)
        if fl is None or not len(fl):
            frows.append([form, "none on EDGAR", "", ""])
            continue
        for f in list(fl.head(3)):
            frows.append([form, str(f.filing_date), f.accession_no, f.homepage_url])
    out.append(md_table(["Form", "Filed", "Accession number", "URL"], frows))
    if not (c.tickers or []):
        near = [x for x in close_names(q) if x[2] != int(c.cik)] if not looks_like_id else []
        if near:      # "john deer" is Deere & Co, not the John Deere Capital Corp that EDGAR's name lookup leads with
            former += ("\n\n**Listed companies with a close name (use the ticker if one is the company meant)**\n\n"
                       + md_table(["Ticker", "Name", "CIK"], [list(x) for x in near]))
        out.insert(0, f"**{c.name} has no current ticker (taken over, delisted or never listed): use CIK {c.cik} in place "
                      "of a ticker; for figures as they stood then, add --as-of with the valuation date.**\n")
    return "\n".join(out) + others + former + source(c)


def get_gpc_business_profile(ticker: str, max_chars: int = 15000, risk_offset: int = 0) -> str:
    c = company(ticker)
    f = latest_filing(c, "10-K")
    tk = parsed(f)
    half = max(2000, max_chars // 2)
    kind = kind_of(f)
    bkey, rkey = ITEM_KEYS["business"][kind], ITEM_KEYS["risk"][kind]
    business, bnote = window(item_text(f, bkey, tk), 0, half)
    risks, rnote = window(item_text(f, rkey, tk), risk_offset, half)
    # window() says "call again with offset=N"; this tool pages the two sections differently
    bnote = bnote.replace("call again with offset=", f"read {ticker_of(c) or ticker} --section {bkey.split()[-1]} --offset ")
    rnote = rnote.replace("call again with offset=", "call again with risk_offset=")
    names = {"Item 1": "Item 1. Business", "Item 1A": "Item 1A. Risk Factors", "Item 4": "Item 4. Information on the Company",
             "Item 3": "Item 3. Key Information (3.D is Risk Factors)"}
    out = [f"## {c.name}: business profile from the {f.form} filed {f.filing_date}", "",
           "Read for: products and services, end markets, customers and concentration, geography, competition.", "",
           f"### {names.get(bkey, bkey)}", "", business or f"_{bkey} could not be found in this filing._", "", bnote, "",
           f"### {names.get(rkey, rkey)}", "", risks or f"_{rkey} could not be found in this filing._", "", rnote]
    if kind == "40-F" and not (business or risks):
        out += ["", "_A 40-F usually carries the Annual Information Form as an exhibit (EX-99.1): read it with "
                "read --form 40-F --section EX-99.1._"]
    return "\n".join(out) + source(c, f)


PERIOD_COL = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _as_reported(statements: list, years: int, currency: str = "USD") -> str:
    """One statement as the company presented it in its latest 10-K, older years filled from earlier 10-Ks.

    The latest filing sets the lines, their order, labels and indents. A year
    the latest filing does not show is taken from an older filing, matched by
    XBRL concept; where a year appears in more than one filing, the newest
    filing's (possibly restated) figure is kept. Segment and other breakdown
    rows are left out (get_segment_and_mda has them).

    This replaced SEC "company facts" as the source: that pooled data mapped
    Caterpillar's cost of revenue to $49M (a 99.9% gross margin) in testing.
    """
    frames = []
    for st in statements:
        df = st.to_dataframe()
        if "dimension" in df.columns:
            df = df[~df["dimension"].astype(bool)]
        frames.append(df)
    base = frames[0]
    cols: list[str] = []
    values: dict[str, dict[str, float]] = {}
    for df in frames:
        new = [col for col in df.columns if PERIOD_COL.match(str(col)) and col not in cols]
        cols += new
        for _, r in df.iterrows():
            d = values.setdefault(r["concept"], {})
            for col in new:
                if col not in d and is_num(r.get(col)):
                    d[col] = r[col]
    cols = sorted(cols, key=str, reverse=True)[:years]
    rows, seen = [], set()
    for _, r in base.iterrows():
        if r.get("abstract"):
            rows.append([f"**{r.get('label', r['concept'])}**"] + [""] * len(cols))
            continue
        if r["concept"] in seen:
            continue
        seen.add(r["concept"])
        vals = [values.get(r["concept"], {}).get(col) for col in cols]
        if not any(is_num(v) for v in vals):
            continue
        ps = bool(PER_SHARE.search(str(r["concept"])))
        shares = bool(SHARE_COUNT.search(str(r["concept"]))) and not ps
        indent = "\u2003" * max(0, int(r.get("level") or 0) - 1)
        label = indent + str(r.get("label", r["concept"])) + (" (millions of shares)" if shares else "")
        rows.append([label] + [money(v, per_share=ps) for v in vals])
    # drop headings with nothing under them
    rows = [r for i, r in enumerate(rows) if not r[0].startswith("**") or (i + 1 < len(rows) and not rows[i + 1][0].startswith("**"))]
    return md_table([f"{currency} millions"] + [str(col)[:10] for col in cols], rows)


def _ytd(c: Company, years_note: list[str], as_of: str | None = None) -> str:
    """Year-to-date from the latest 10-Q, plus LTM where the same line is in the 10-K."""
    try:
        if as_of:
            qs = c.get_filings(form="10-Q", amendments=False).filter(filing_date=f":{as_of}")
            ks = c.get_filings(form="10-K", amendments=False).filter(filing_date=f":{as_of}")
            q, k = qs[0], ks[0]
        else:
            q = latest_filing(c, "10-Q")
            k = latest_filing(c, "10-K")
    except Exception:
        return ""
    if str(q.filing_date) <= str(k.filing_date):
        return f"\n\n_The latest 10-K ({k.filing_date}) is newer than the latest 10-Q, so the latest fiscal year is the LTM period._"
    tq, tk = parsed(q), parsed(k)
    out = [f"\n\n### Year to date: {q.form} for the period ended {period(q)} (filed {q.filing_date})", ""]
    for name, getter in (("Income statement", "income_statement"), ("Cash flow statement", "cash_flow_statement")):
        try:
            qd = getattr(tq.financials, getter)().to_dataframe()
            kd = getattr(tk.financials, getter)().to_dataframe()
        except Exception:
            continue
        qd, kd = qd[~qd["dimension"].astype(bool)], kd[~kd["dimension"].astype(bool)]
        ytd = [col for col in qd.columns if str(col).endswith("(YTD)")]
        fy = [col for col in kd.columns if str(col).endswith("(FY)")]
        if len(ytd) < 2 or not fy:
            # Q1 10-Qs have no YTD column: the quarter is the YTD.
            ytd = [col for col in qd.columns if re.search(r"\(Q\d\)$", str(col))][:2]
        if len(ytd) < 2 and fy:
            # a 16-week first quarter has bare dates for column names (see analysis.snapshot)
            try:
                first_q = 60 <= (date.fromisoformat(period(q)) - date.fromisoformat(period(k))).days <= 130
            except Exception:
                first_q = False
            if first_q:
                ytd = [col for col in qd.columns if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(col))][:2]
        if len(ytd) < 2 or not fy:
            continue
        cur, prior, fy0 = ytd[0], ytd[1], fy[0]
        kmap = {r["concept"]: r[fy0] for _, r in kd.iterrows()}
        # The same line can be printed with opposite signs in the two filings: Watsco's 10-Q shows "Interest
        # income, net" as 14.6 and its 10-K the same element as (17.3), so the LTM came out as an expense of
        # 14.3 where it is income of about 20. The 10-K figure is turned to the 10-Q's way of printing first.
        ksign = {r["concept"]: r.get("preferred_sign") for _, r in kd.iterrows()} if "preferred_sign" in kd.columns else {}
        rows, seen = [], set()
        for _, r in qd.iterrows():
            if r.get("abstract") or r["concept"] in seen:
                continue
            seen.add(r["concept"])
            a, b = r.get(cur), r.get(prior)
            if not (is_num(a) or is_num(b)):
                continue
            ps = bool(PER_SHARE.search(str(r["concept"])))
            f_ = kmap.get(r["concept"])
            if is_num(f_) and ksign.get(r["concept"]) in (1, -1) and r.get("preferred_sign") in (1, -1)                     and ksign[r["concept"]] != r.get("preferred_sign"):
                f_ = -f_
            # balances and share counts are not summed ("Cash at beginning of period" had been)
            flowish = not ps and not SHARE_COUNT.search(str(r["concept"])) and not re.search(
                r"(?i)beginning of|end of (the )?(period|year)|outstanding", str(r.get("label")))
            ltm = f_ + a - b if flowish and all(is_num(x) for x in (f_, a, b)) else None
            rows.append([str(r.get("label")), money(a, ps), money(b, ps), money(f_, ps) if is_num(f_) else "", money(ltm) if ltm is not None else ""])
        out += [f"**{name}**", "", md_table(["USD millions", cur, prior, f"10-K {fy0}", "LTM"], rows), ""]
    out.append(f"_LTM = latest fiscal year ({k.form} filed {k.filing_date}, accession {k.accession_no}) + current YTD - prior-year YTD, "
               "computed here only where the same XBRL concept appears in both filings; blank where it does not. Per-share figures are not "
               "summed. Check against the filings before relying on it._")
    out.append(source(c, q, ""))
    return "\n".join(out)


def get_financial_statements(ticker: str, years: int = 3, as_of: str | None = None) -> str:
    c = company(ticker)
    years = max(1, min(int(years or 3), 10))
    forms = annual_forms(c)
    if not forms:
        raise UserError(f"{c.name} has no 10-K, 20-F or 40-F on EDGAR.")
    fl = c.get_filings(form=forms[0], amendments=False)
    if as_of:      # a valuation date: only what was public then (a simulated analyst could not date a full statement)
        fl = fl.filter(filing_date=f":{as_of}")
        if fl is None or not len(fl):
            raise UserError(f"{c.name} has no {forms[0]} filed by {as_of}.")
    # A 10-K shows three years of income and cash flow, two of balance sheet.
    need = min(len(fl), max(1, math.ceil(years / 2)), 5)
    filings = list(fl.head(need))
    docs = [parsed(f) for f in filings]
    try:
        cur = currency_of(docs[0].financials.xb)
    except Exception:
        cur = "USD"
    out = [f"## {c.name}: financial statements, last {years} fiscal years as reported" + (f" (filings made public by {as_of})" if as_of else ""), "",
           f"From the company's own XBRL statements in its {forms[0]}s: the latest filing's lines and labels, earlier years from "
           f"earlier filings where needed (the newest figure wins if a year was restated). **{cur} millions** except per-share "
           "figures. Columns are fiscal years, labelled by the date they end.", ""]
    for name, getter in (("Income statement", "income_statement"), ("Balance sheet", "balance_sheet"),
                         ("Cash flow statement", "cash_flow_statement")):
        try:
            if any(d.financials is None for d in docs):
                raise UserError("the annual report has no tagged financial statements (a new registrant's first report, "
                                "or a filer exempt from tagging): read it with read --form 10-K --section 8")
            sts = [getattr(d.financials, getter)() for d in docs]
            sts = [x for x in sts if x is not None]
            table = _as_reported(sts, years, cur) if sts else "_Not available._"
        except Exception as e:   # one statement failing should not lose the other two
            table = f"_Could not build the {name.lower()}: {e}_"
        out += [f"### {name}", "", table, ""]
    used = "; ".join(f"{f.form} filed {f.filing_date} (accession {f.accession_no})" for f in filings[1:])
    note = f"Earlier years also from: {used}." if used else ""
    if forms[0] != "10-K":
        return "\n".join(out) + source(c, filings[0], note) + (
            f"\n\n_{c.name} files {forms[0]} annual reports. Its interim reports (6-K) are usually not XBRL-tagged, so there is "
            "no YTD or LTM here: the latest fiscal year is the latest tagged period._")
    return "\n".join(out) + source(c, filings[0], note) + _ytd(c, [], as_of)


def _segment_rows(xb, concepts: list[str]) -> tuple[list[list[str]], list[str]]:
    axes = {"StatementBusinessSegmentsAxis": "Segment", "StatementGeographicalAxis": "Geography",
            "ProductOrServiceAxis": "Product / service"}
    facts = []
    for concept in concepts:
        try:
            facts += xb.facts.query().by_concept(concept).execute()
        except Exception:
            continue
    annual = [f for f in facts if f.get("period_type") == "duration" and f.get("period_start") and f.get("period_end")
              and 330 <= (pd.Timestamp(f["period_end"]) - pd.Timestamp(f["period_start"])).days <= 380 and is_num(f.get("numeric_value"))]
    if not annual:
        return [], []
    ends = sorted({f["period_end"] for f in annual}, reverse=True)[:2]
    table: dict[tuple, dict] = {}
    for f in annual:
        if f["period_end"] not in ends:
            continue
        dims = {k[4:]: v for k, v in f.items() if k.startswith("dim_")}
        kinds = [axes[a] for a in axes if any(k.endswith(a) for k in dims)]
        other = [k for k in dims if not any(k.endswith(a) for a in axes) and not k.endswith("ConsolidationItemsAxis")]
        if len(kinds) != 1 or other:
            continue
        cons = next((v for k, v in dims.items() if k.endswith("ConsolidationItemsAxis")), "")
        if cons and "OperatingSegments" not in cons:
            continue
        member = next(v for k, v in dims.items() if any(k.endswith(a) for a in axes))
        label = member
        for part in str(f.get("full_dimension_label") or "").split(", "):
            head, _, tail = part.partition(": ")
            if tail and head.lower().startswith(("segment", "geograph", "product")):
                label = tail
        if label == member:
            label = re.sub(r"(?<!^)(?=[A-Z])", " ", member.split(":")[-1].removesuffix("Member"))
        metric = "Revenue" if "Revenue" in f["concept"] or "Sales" in f["concept"] else "Operating income"
        key = (kinds[0], label, metric)
        table.setdefault(key, {})[f["period_end"]] = f["numeric_value"]
    rows = []
    for (kind, label, metric), v in sorted(table.items(), key=lambda kv: (kv[0][0], kv[0][2], -(kv[1].get(ends[0]) or 0))):
        cur, prev = v.get(ends[0]), v.get(ends[1]) if len(ends) > 1 else None
        if all(not is_num(x) or abs(x) < 5e5 for x in (cur, prev)):      # members tagged at zero (Deere's "Argentina")
            continue
        g = (cur / prev - 1) if is_num(cur) and is_num(prev) and prev else None
        rows.append([kind, label, metric, money(cur), money(prev), pct(g)])
    return rows, ends


def get_segment_and_mda(ticker: str, max_chars: int = 15000, offset: int = 0) -> str:
    c = company(ticker)
    f = latest_filing(c, "10-K")
    tk = parsed(f)
    out = [f"## {c.name}: segments and MD&A, {f.form} filed {f.filing_date}", ""]
    try:
        res = _segment_rows(tk.financials.xb, ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                                               "SalesRevenueNet", "OperatingIncomeLoss", "ifrs-full:Revenue",
                                               "ifrs-full:ProfitLossFromOperatingActivities"])
    except Exception:
        res = ([], [])
    if res[0]:
        rows, ends = res
        out += ["### Revenue and operating income by segment, geography and product (XBRL)", "",
                md_table(["Breakdown", "Member", "Measure", f"FY ended {ends[0]}", f"FY ended {ends[1]}" if len(ends) > 1 else "Prior", "Growth"], rows),
                "", "_USD millions. Taken from facts tagged on one breakdown axis only; totals and eliminations are excluded, so rows "
                "need not add to the consolidated figure. Segment operating profit measures are company-defined; read the segment note._", ""]
    else:
        out += ["_No single-axis segment, geography or product facts were tagged in this filing's XBRL; see the MD&A text._", ""]
    kind = kind_of(f)
    raw = item_text(f, ITEM_KEYS["mdna"][kind], tk) if kind in ITEM_KEYS["mdna"] else ""
    text, note = window(raw, offset, max_chars)
    title = "Item 5. Operating and Financial Review" if kind == "20-F" else "Item 7. Management's Discussion and Analysis"
    out += [f"### {title}", "", text or "_The MD&A could not be found in this filing" + (
        " (a 40-F carries it as an exhibit, usually EX-99.2 or EX-99.3: use read --form 40-F)" if kind == "40-F" else "") + "._", "", note]
    return "\n".join(out) + source(c, f)


CORE_FORMS = ("10-K", "10-Q", "8-K", "20-F", "40-F", "6-K")


def primary_html_text(f) -> str:
    """The primary document's text, fetched alone. For a proxy statement edgartools downloads the whole
    submission (every image inside it) to find the document: Starbucks' DEF 14A took 2 min 40 s that way,
    and 1.3 s fetched directly. The filing list already names the primary document."""
    pd_ = getattr(f, "primary_document", None)
    if not pd_ or not str(pd_).lower().endswith((".htm", ".html")):
        return ""
    from edgar.httprequests import download_file
    import lxml.html
    raw = download_file(f"{f.base_dir}/{pd_}", as_text=False)
    raw = raw if isinstance(raw, bytes) else str(raw).encode("utf-8")
    raw = re.sub(rb"(?i)<(p|div|tr|br|li|h[1-6]|table)\b", lambda m: b"\n\n<" + m.group(1), raw)
    tree = lxml.html.fromstring(raw)
    for el in tree.xpath("//head|//title|//script|//style"):      # the page title is a print-job name
        el.drop_tree()
    text = tree.text_content()
    text = re.sub(r"[ \t\r\f\v\xa0]+", " ", text)
    return re.sub(r"\n\s*\n(\s*\n)+", "\n\n", text)


def _filing_text(f) -> str:
    if not str(f.form).upper().startswith(CORE_FORMS):
        try:
            t = primary_html_text(f)
            if len(t) > 2000:
                return t
        except Exception:
            pass
    text = f.text() or ""
    if f.form.startswith("8-K"):   # the substance of an 8-K (the press release) is usually in exhibit 99
        for a in f.attachments:
            dt = str(getattr(a, "document_type", "") or "")
            if dt.upper().startswith("EX-99") and not getattr(a, "is_binary", lambda: False)():
                try:
                    text += f"\n\n[{dt}]\n\n" + (a.text() or "")
                except Exception:
                    pass
    return text


def search_filing_footnotes(ticker: str, keyword: str, filing_type: str = "10-K", max_matches: int = 8, which: str | None = None) -> str:
    kw = (keyword or "").strip()
    if len(kw) < 3:
        raise UserError("Give a keyword of three characters or more.")
    c = company(ticker)
    if which:
        import research
        f = research.pick_filing(c, filing_type, which)
    else:
        f = latest_filing(c, filing_type)
    text = full_text(f)
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    pat = re.compile(re.escape(kw).replace(r"\ ", r"[\s-]+"), re.I)
    if kw.isupper() and kw.isalpha() and len(kw) <= 5:
        pat = re.compile(r"\b" + re.escape(kw) + r"\b")      # an acronym as a word: "FFO" had matched "affordable"
    # A table-of-contents line ("Executive Compensation ..... 45") is not a match worth showing
    toc = re.compile(r"^.{0,120}?(\.{4,}|\s{3,})\s*\d{1,3}\s*$", re.S)
    hits = [i for i, p in enumerate(paras) if pat.search(p) and not (len(p) < 160 and toc.match(p))]
    asked = int(max_matches or 8)
    max_matches = max(1, min(asked, 25))
    out = [f'## "{kw}" in {c.name}\'s {f.form} filed {f.filing_date}', "",
           f"{len(hits)} paragraph(s) mention it. Showing {min(len(hits), max_matches)}, each with the paragraph before and after."
           + (" (25 is the most one command shows: narrow the term to see the rest.)" if asked > 25 and len(hits) > 25 else ""), ""]
    try:
        import research
        if f.accession_no in research.PICK_NOTES:
            out += [research.PICK_NOTES[f.accession_no], ""]
    except Exception:
        pass
    shown = 0
    last_end = -1
    for i in hits:
        if shown >= max_matches:
            break
        lo, hi = max(0, i - 1, last_end + 1), min(len(paras), i + 2)
        if lo >= hi:
            continue
        shown += 1
        block = "\n\n".join(p if len(p) <= 1500 else p[:1500] + " [...]" for p in paras[lo:hi])
        out += [f"### Match {shown} (paragraph {i + 1} of {len(paras)})", "", pat.sub(lambda m: f"**{m.group(0)}**", block), ""]
        last_end = hi - 1
    if not hits:
        out.append("_No matches. Try a shorter or different term (for example \"impair\" rather than \"impairment charge\")._")
        if not which and str(f.form).upper().startswith("10-K"):
            # "Go-Private" was in Baldwin's latest 10-Q (23 paragraphs) and not in its 10-K, the default
            out.append("_This searched the latest 10-K. Something recent may be only in the latest 10-Q (--form 10-Q) or in an "
                       "earnings release or deal announcement (--form 8-K --which <accession from fulltext or filings>)._")
    return "\n".join(out) + source(c, f)


def _peer_row(t: str) -> tuple[list[str], str]:
    c = company(t)
    k = latest_filing(c, "10-K")
    fin = parsed(k).financials
    inc = fin.income_statement().to_dataframe()
    cf = fin.cash_flow_statement().to_dataframe()
    inc, cf = inc[~inc["dimension"].astype(bool)], cf[~cf["dimension"].astype(bool)]
    fy = [col for col in inc.columns if str(col).endswith("(FY)")]

    def pick(df, std=(), concepts=(), col=0):
        cols = [x for x in df.columns if str(x).endswith("(FY)")]
        if col >= len(cols):
            return None
        for _, r in df.iterrows():
            if (r.get("standard_concept") in std or any(str(r["concept"]).endswith(x) for x in concepts)) and is_num(r.get(cols[col])):
                return r[cols[col]]
        return None
    notes: list[str] = []
    rev0 = fin.get_revenue(0)
    rev1 = fin.get_revenue(1)
    gp = pick(inc, concepts=("GrossProfit",))
    if gp is None:
        cogs = pick(inc, std=("CostOfGoodsAndServicesSold",))
        gp = rev0 - abs(cogs) if is_num(rev0) and is_num(cogs) else None
        if gp is not None:
            notes.append("gross margin is total revenue less cost of revenue (no gross profit line is reported)")
    oi = fin.get_operating_income(0)
    if not is_num(oi):
        notes.append("no operating income line in the income statement, so no operating margin")
    # One D&A rule for every tool (analysis.da_line): a combined line, else depreciation + amortization
    # of intangibles. Taking depreciation alone understated AGCO's D&A.
    import analysis
    cols = [x for x in cf.columns if str(x).endswith("(FY)")]
    da, da_lab = analysis.da_line(cf, cols[0]) if cols else (None, "")
    if da_lab and not re.fullmatch(r"(?i)depreciation,? (depletion )?and amortization", da_lab.strip()):
        notes.append(f'D&A = "{da_lab}"')
    capex = fin.get_capital_expenditures(0)
    g = rev0 / rev1 - 1 if is_num(rev0) and is_num(rev1) and rev1 else None
    if g is not None and g > 1:      # QXO: 11,925% after buying Beacon
        notes.append(f"revenue more than doubled ({g:.0%}): an acquisition or a new business, not organic growth")
    fye = str(getattr(c, "fiscal_year_end", "") or "")
    row = [ticker_of(c) or t.upper(), c.name, str(c.sic or ""), fye[:2] + "/" + fye[2:] if len(fye) == 4 else fye,
           fy[0].replace(" (FY)", "") if fy else "", money(rev0), pct(g), pct(gp / rev0) if is_num(gp) and is_num(rev0) and rev0 else "",
           pct(oi / rev0) if is_num(oi) and is_num(rev0) and rev0 else "", money(abs(da)) if is_num(da) else "",
           money(abs(capex)) if is_num(capex) else ""]
    src = f"| {ticker_of(c) or t.upper()} | {c.cik} | {k.form} | {k.filing_date} | {k.accession_no} | {k.homepage_url} |"
    return row, src, (f"- {row[0]}: " + "; ".join(notes) + ".") if notes else ""


def compare_gpc_peers(tickers: list[str]) -> str:
    ts = [t.strip() for t in (tickers or []) if t and t.strip()]
    if not ts:
        raise UserError("Give at least one ticker.")
    ts = ts[:15]
    rows, srcs, errs, notes = [], [], [], []
    for t in ts:
        try:
            r, s, n = _peer_row(t)
            rows.append(r)
            srcs.append(s)
            if n:
                notes.append(n)
        except Exception as e:
            errs.append(f"- {t}: {e}")
    out = ["## Guideline public company comparison (latest fiscal year from each 10-K)", "",
           md_table(["Ticker", "Company", "SIC", "FYE (MM/DD)", "FY end", "Revenue ($M)", "Revenue growth", "Gross margin",
                     "Operating margin", "D&A ($M)", "CapEx ($M)"], rows), "",
           "_From each company's latest 10-K as reported, before any normalization. Fiscal years differ; check FY end before "
           "comparing. D&A is the cash-flow-statement add-back. Total revenue includes any financial-services revenue._"]
    if notes:
        out += ["", "**Lines used**", ""] + notes
    if errs:
        out += ["", "**Not included**", ""] + errs
    out += ["", "---", "**Sources (SEC EDGAR)**", "", "| Ticker | CIK | Form | Filed | Accession number | URL |", "|---|---|---|---|---|---|"] + srcs
    return "\n".join(out)


def list_filings(ticker: str, form: str = "10-K", limit: int = 10, before: str | None = None) -> str:
    c = company(ticker)
    fl = c.get_filings(form=form.upper().strip()) if form else c.get_filings()
    if (fl is None or not len(fl)) and (form or "").upper().strip() == "10-K":
        alt = annual_forms(c)       # Kubota filed 20-Fs until 2013: "has no 10-K filings" hid them
        if alt:
            form = alt[0]
            fl = c.get_filings(form=form)
    if fl is None or not len(fl):
        raise UserError(f"{c.name} has no {form} filings on EDGAR.")
    if before:      # older filings: the 8-K for a deal in 2025, asked for in late 2026
        fl = fl.filter(filing_date=f":{before}")
        if fl is None or not len(fl):
            raise UserError(f"{c.name} has no {form} filed by {before}.")
    limit = max(1, min(int(limit or 10), 50))
    heads = list(fl.head(limit))
    eightk = any(str(f.form).startswith("8-K") for f in heads)
    rows = []
    for f in heads:
        row = [f.form, str(f.filing_date), str(period(f) or ""), f.accession_no, f.homepage_url]
        if eightk:      # an 8-K's item numbers say what it is about, from the filing list (no download)
            its = [i.strip() for i in str(getattr(f, "items", "") or "").split(",") if i.strip()]
            row.insert(3, "; ".join(f"{i} {EIGHT_K_ITEMS.get(i, '')}".strip() for i in its))
        rows.append(row)
    cols = ["Form", "Filed", "Period"] + (["Items"] if eightk else []) + ["Accession number", "URL"]
    note = ("\n\n_Item 2.02 is an earnings release (read it: read --form 8-K --which <filed date> --section EX-99.1)._"
            if eightk else "")
    stale = ""
    if not before and str(heads[0].filing_date) < str(date.today().replace(year=date.today().year - 2)):
        stale = (f"\n\n**The newest is from {heads[0].filing_date}: {c.name} no longer files this form** (deregistered, taken "
                 "over, or reporting elsewhere). Figures after that date are not on EDGAR.")
    return (f"## {c.name}: {form or 'all'} filings, newest first" + (f" (filed by {before})" if before else "") + "\n\n"
            + md_table(cols, rows) + note + stale + source(c))


EIGHT_K_ITEMS = {"1.01": "material agreement", "1.02": "agreement ended", "1.03": "bankruptcy", "1.05": "cybersecurity incident",
                 "2.01": "acquisition or disposal", "2.02": "results (earnings)", "2.03": "new debt", "2.04": "debt accelerated",
                 "2.05": "exit or restructuring", "2.06": "impairment", "3.01": "delisting notice", "3.02": "unregistered equity sale",
                 "3.03": "rights modified", "4.01": "auditor change", "4.02": "NON-RELIANCE (restatement)", "5.01": "change in control",
                 "5.02": "officers or directors", "5.03": "bylaws or fiscal year", "5.07": "shareholder vote", "7.01": "Reg FD",
                 "8.01": "other events", "9.01": "exhibits"}


def get_filing_section(ticker: str, item: str, form: str = "10-K", offset: int = 0, max_chars: int = 15000) -> str:
    c = company(ticker)
    f = latest_filing(c, form)
    doc = parsed(f)
    want = item.strip()
    if not want.lower().startswith("item"):
        want = "Item " + want
    text = item_text(f, want, doc)
    if not text:
        items = getattr(doc, "items", []) or []
        raise UserError(f"{want} was not found in {c.name}'s {f.form} filed {f.filing_date}. Items found: {', '.join(items) or 'none'}.")
    part, note = window(str(text), offset, max_chars)
    return f"## {c.name}: {want}, {f.form} filed {f.filing_date}\n\n{part}\n\n{note}" + source(c, f)
