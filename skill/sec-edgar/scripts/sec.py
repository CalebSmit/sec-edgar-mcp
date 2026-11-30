"""Command line over tools.py, for running inside Claude.ai's code sandbox as a Skill.

    python sec.py search "caterpillar"
    python sec.py profile CAT [--max-chars 15000] [--risk-offset 0]
    python sec.py financials CAT [--years 5]
    python sec.py segments CAT [--offset 0]
    python sec.py footnotes CAT "restructuring" [--form 10-K] [--max 8]
    python sec.py peers CAT DE CNH AGCO
    python sec.py filings CAT [--form 8-K] [--limit 10]
    python sec.py section CAT 7A [--form 10-K] [--offset 0]
    python sec.py margins CAT DE CNH AGCO [--no-mdna] [--xlsx comps.xlsx]
    python sec.py ev CAT DE AGCO [--prices CAT=561.31:573.73,DE=...] [--as-of 2026-11-27] [--xlsx comps.xlsx]
    python sec.py ratios CAT DE AGCO [--years 3] [--xlsx ratios.xlsx]
    python sec.py multiples CAT DE AGCO [--prices CAT=561.31,DE=471.20] [--xlsx multiples.xlsx]
    python sec.py pack CAT DE AGCO [--prices CAT=561.31:573.73,...] [--xlsx comp_set.xlsx]
    python sec.py screen --like CAT [--sic 3523,3531] [--min-revenue 500] [--max-revenue 20000]
    python sec.py owners OSK [--days 365]
    python sec.py quarters OSK [--n 8]
    python sec.py changes OSK 1A [--form 10-K] [--which 2025]
    python sec.py ask "what is driving margins" OSK [CAT DE] [--years 5] [--forms 8-K] [--as-of 2025-12-31]
    python sec.py whoami you@yourfirm.com     # your own address to the SEC for this conversation (else the firm's)
    python sec.py setup             # once per conversation: installs the packages from the skill's own files
    python sec.py doctor            # what is wrong when nothing works: packages, contact line, proxy, each domain

Prints Markdown. The SEC contact line comes from SEC_EDGAR_USER_AGENT, or
else from user_agent.txt next to this file (written when the Skill zip is
built, so it never sits in the public repository).
"""
import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parents[2]))   # in the repository, tools.py and analysis.py sit at the root
# The sandbox is fresh each conversation: keep edgartools' cache in a writable temp folder.
os.environ.setdefault("EDGAR_LOCAL_DATA_DIR", str(Path(os.environ.get("TMPDIR", "/tmp")) / "edgar"))
# Who is asking, for the SEC. The zip carries the firm's contact line (user_agent.txt). A person may put their own
# work address in its place for the conversation (`sec.py whoami jane.doe@firm.com`): it is kept in the temp
# folder, never in the skill, and must be at the firm's own domain.
FIRM_LINE = (HERE / "user_agent.txt").read_text(encoding="utf-8").strip() if (HERE / "user_agent.txt").exists() else ""
OWN_LINE = Path(os.environ["EDGAR_LOCAL_DATA_DIR"]) / "contact.txt"
if not os.environ.get("SEC_EDGAR_USER_AGENT"):
    own = OWN_LINE.read_text(encoding="utf-8").strip() if OWN_LINE.exists() else ""
    if own or FIRM_LINE:
        os.environ["SEC_EDGAR_USER_AGENT"] = own or FIRM_LINE


def whoami(args: list[str]) -> int:
    """Set or show whose contact line goes to the SEC. Never prints an address: this output lands in chats."""
    import re
    email = next((a for a in args if "@" in a), "")
    name = " ".join(a for a in args if "@" not in a and not a.startswith("-")).strip()
    if not email:
        using = "your own address, set in this conversation" if OWN_LINE.exists() else (
            "the firm's shared contact line built into the skill" if FIRM_LINE else "none: the skill zip has no contact line")
        print(f"Requests to the SEC are identified by {using}. To use your own work address: "
              "python scripts/sec.py whoami you@yourfirm.com")
        return 0
    if not re.fullmatch(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", email):
        print("That is not an email address. Example: python scripts/sec.py whoami jane.doe@yourfirm.com")
        return 2
    firm = re.search(r"@([\w.-]+)", FIRM_LINE)
    if firm and email.split("@")[1].lower() != firm.group(1).lower():
        print("Use your work address at the firm's own domain: the SEC is told which organization is asking, and a "
              "personal address would misstate it. Nothing was changed; the firm's shared contact line is in use.")
        return 2
    org = re.sub(r"\s*[\w.+-]+@\S+\s*$", "", FIRM_LINE).strip()
    line = " ".join(x for x in (org, name, email) if x)
    OWN_LINE.parent.mkdir(parents=True, exist_ok=True)
    OWN_LINE.write_text(line, encoding="utf-8")
    print("Done: for the rest of this conversation, requests to the SEC carry your own address"
          + (f" ({org})" if org else "") + ". Nothing is stored after the conversation ends.")
    return 0


if sys.argv[1:2] == ["whoami"]:
    sys.exit(whoami(sys.argv[2:]))

PINS = "edgartools==6.4.0 openpyxl"   # the versions tested; on Python 3.10 or older: pip install -q edgartools openpyxl
WHEELS = HERE / "wheels"      # edgartools and its small dependencies, put in the zip by build_skill.py
LARGE = ("pandas", "numpy", "pyarrow", "lxml")      # not in the zip (86 MB): a data sandbox has them


def _ready() -> str:
    """Empty when the packages import, else what failed. In a new process: this one may have a stale view."""
    import subprocess
    r = subprocess.run([sys.executable, "-c", "import edgar, openpyxl, pandas, lxml, pyarrow"], capture_output=True, text=True)
    return "" if r.returncode == 0 else (r.stderr.strip().splitlines() or ["import failed"])[-1]


def _pip(*args: str) -> tuple[bool, str]:
    import subprocess
    base = [sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "--no-warn-script-location"]
    err = ""
    for extra in ([], ["--break-system-packages"]):      # the second only where pip asks for it: an old pip rejects the flag
        r = subprocess.run(base + extra + list(args), capture_output=True, text=True)
        if r.returncode == 0:
            return True, ""
        err = r.stderr.strip()
        if "externally-managed" not in err:
            break
    return False, err[-600:]


def setup(quiet: bool = False) -> int:
    """Install what the skill needs, from the zip's own wheels where it can. A sandbox is new each conversation,
    and from PyPI this took up to two minutes of every chat's first answer: forty packages, each a request."""
    import re
    import time
    t0 = time.time()
    say = (lambda *a: None) if quiet else print
    if not _ready():
        say("Ready: the packages were already installed.")
        return 0
    how, fetched = "", []
    w = str(WHEELS)
    if WHEELS.is_dir() and any(WHEELS.glob("edgartools-*.whl")):
        ok, _ = _pip("--no-index", "--find-links", w, *PINS.split())
        if not ok:
            # The sandbox's own pandas, pyarrow or lxml may be older than edgartools asks for, or missing. Install
            # edgartools without its requirements, then each bundled package the sandbox lacks, and fetch only
            # the large ones that are not there at all.
            names = sorted({re.sub(r"[-_.]+", "-", f.name.split("-")[0]).lower() for f in WHEELS.glob("*.whl")} - {"edgartools"})
            ok, _ = _pip("--no-index", "--find-links", w, "--no-deps", PINS.split()[0])
            if ok:      # the large ones first: a bundled package (rank-bm25) needs numpy to be there
                import importlib.util
                fetched = [m for m in LARGE if importlib.util.find_spec(m) is None]
                if fetched:
                    ok = _pip(*fetched)[0]
            ok = ok and _pip("--no-index", "--find-links", w, *names)[0]
        if ok and not _ready():
            how = "from the skill's own files" + (f"; downloaded {', '.join(fetched)}" if fetched else ", nothing downloaded")
    if not how:
        err = ""
        for args in ([*(["--find-links", w] if WHEELS.is_dir() else []), *PINS.split()], ["edgartools", "openpyxl"]):
            ok, err = _pip(*args)
            if ok and not _ready():
                how = "downloaded from PyPI"
                break
        if not how:
            print("Setup failed: the packages could not be installed.\n  " + (err or _ready()).replace("\n", "\n  ")
                  + "\nRun  python scripts/sec.py doctor  and show the user its output.")
            return 1
    say(f"Ready in {time.time() - t0:.0f} s ({how}).")
    return 0


if sys.argv[1:2] == ["setup"]:
    sys.exit(setup())


def doctor() -> int:
    """What a colleague pastes when "it doesn't work": everything needed to tell a blocked domain from a
    missing package from an SEC throttle, without importing anything that might be the broken part."""
    import importlib.metadata as md
    import re
    import ssl
    import tempfile
    import time
    import urllib.error
    import urllib.request
    ok = True
    src = HERE / "tools.py" if (HERE / "tools.py").exists() else HERE.parents[2] / "tools.py"
    ver = re.search(r'__version__ = "([^"]+)"', src.read_text(encoding="utf-8")) if src.exists() else None
    print(f"sec-edgar skill {ver.group(1) if ver else 'version unknown'}; Python {sys.version.split()[0]} on {sys.platform}")
    for pkg, want in (("edgartools", "6.4.0"), ("pandas", None), ("numpy", None), ("pyarrow", None), ("lxml", None),
                      ("openpyxl", None), ("pydantic", None)):
        try:
            v = md.version(pkg)
            print(f"  {pkg} {v}" + (f"  (tested with {want}: run  python scripts/sec.py setup)" if want and v != want else ""))
        except md.PackageNotFoundError:
            ok = False
            print(f"  {pkg} MISSING: run  python scripts/sec.py setup")
    n = len(list(WHEELS.glob("*.whl"))) if WHEELS.is_dir() else 0
    tag = f"cp{sys.version_info[0]}{sys.version_info[1]}"
    mine = any(tag in f.name for f in WHEELS.glob("*.whl")) if n else False
    print(f"  packages carried in the skill: {n or 'none'}"
          + ("" if not n or mine else f"  (none built for this Python: rebuild with --pythons {sys.version_info[0]}.{sys.version_info[1]})"))
    ua = os.environ.get("SEC_EDGAR_USER_AGENT", "")
    if "@" in ua:
        print("  SEC contact line: set")   # never printed: this output gets pasted into chats and tickets
    else:
        ok = False
        print("  SEC contact line: MISSING. The skill zip should hold scripts/user_agent.txt; ask whoever built it.")
    proxy = any(os.environ.get(k) for k in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"))
    ca = next((os.environ[k] for k in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE") if os.environ.get(k)), "")
    print(f"  proxy: {'yes' if proxy else 'none'}; custom CA: {ca or 'none'}")
    try:
        d = os.environ["EDGAR_LOCAL_DATA_DIR"]
        os.makedirs(d, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=d):
            pass
        print("  cache folder: writable")
    except OSError as e:
        ok = False
        print(f"  cache folder: NOT writable ({e})")
    ctx = ssl.create_default_context(cafile=ca if ca and os.path.isfile(ca) else None)
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx))
    blocked = []
    # The contact line goes to the SEC only: PyPI gets a generic client name.
    for host, url, agent in (("www.sec.gov", "https://www.sec.gov/files/company_tickers.json", ua),
                             ("data.sec.gov", "https://data.sec.gov/submissions/CIK0000018230.json", ua),
                             ("efts.sec.gov", "https://efts.sec.gov/LATEST/search-index?q=%22goodwill%22&forms=10-K", ua),
                             ("pypi.org", "https://pypi.org/simple/openpyxl/", "sec-edgar-skill-doctor")):
        t0 = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": agent or "sec-edgar-skill-doctor", "Accept-Encoding": "identity"})
            with opener.open(req, timeout=8) as r:
                head = r.read(2000).decode("utf-8", "replace")
                if "sec.gov" in host and ("Undeclared Automated Tool" in head or "Request Rate Threshold" in head):
                    ok = False      # the SEC's block page arrives with status 200 on some paths
                    blocked.append(host)
                    print(f"  {host}: answered with the SEC's block page, not data: it is throttling this address or does "
                          "not accept the contact line; wait ten minutes")
                else:
                    print(f"  {host}: reachable (HTTP {r.status}, {time.time() - t0:.1f} s)")
        except urllib.error.HTTPError as e:
            ok = False
            body = e.read(1500).decode("utf-8", "replace")
            sec_block = "Request Rate Threshold" in body or "Undeclared Automated Tool" in body or "SEC.gov" in body
            why = ("the SEC refuses requests with no contact line" if not ua and "sec.gov" in host
                   else "the SEC is limiting requests from this address; wait a minute" if e.code == 429
                   else "the SEC is throttling this address or contact line; wait ten minutes" if e.code in (403, 429) and sec_block
                   else "refused before reaching the site: the organization's network egress list does not allow this domain" if e.code in (403, 407)
                   else "the server answered with an error; try again in a few minutes")
            blocked.append(host)
            print(f"  {host}: HTTP {e.code} after {time.time() - t0:.1f} s: {why}")
        except Exception as e:
            ok = False
            blocked.append(host)
            print(f"  {host}: NOT reachable ({type(e).__name__}: {str(e)[:160]})")
    if blocked:
        print("\nIf a domain above is refused or unreachable: a Claude.ai Owner must allow www.sec.gov, data.sec.gov, "
              "efts.sec.gov and package managers (PyPI) under Organization settings > Capabilities > Code execution > "
              "network egress. Send them this output.")
    print("\nAll checks passed." if ok else "\nSomething above needs fixing before the skill will work.")
    return 0 if ok else 1


if sys.argv[1:2] == ["doctor"]:
    sys.exit(doctor())

try:
    import tools
except ModuleNotFoundError as e:
    # Not set up yet in this conversation: do it now, so any command works as the first one.
    print(f"(setting up: {e.name} is not installed yet)", file=sys.stderr)
    if setup(quiet=True):
        sys.exit(1)
    import importlib
    import site
    importlib.invalidate_caches()
    if site.ENABLE_USER_SITE and site.getusersitepackages() not in sys.path:      # pip fell back to the user's folder
        sys.path.append(site.getusersitepackages())
    try:
        import tools
    except ModuleNotFoundError as e2:
        sys.exit(f"Missing package ({e2.name}) after setup. Run: python scripts/sec.py doctor")


def _tickers(args: list[str]) -> list[str]:
    """Tickers from the command line; a .txt or .csv file among them is read as a saved comp set
    (tickers separated by commas, spaces or new lines; # starts a comment)."""
    import re
    out = []
    for x in args:
        p = Path(x)
        if p.suffix.lower() in (".txt", ".csv") and p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.split("#")[0]
                out += [t for t in re.split(r"[,\s;]+", line) if t and not t.lower() in ("ticker", "tickers", "symbol")]
        else:
            out.append(x)
    labels, mapping = tools.idents(list(dict.fromkeys(out)))      # a CIK or a full name gets a readable label
    _IDMAP.update(mapping)
    return labels


_IDMAP: dict = {}


# The tools' messages name the MCP server's tools; a Skill user runs these commands instead.
CLI_NAMES = [("search_filing_footnotes", "footnotes"), ("search_company", "search"), ("get_notes", "notes"),
             ("read_filing", "read"), ("find_facts", "facts"), ("fact_history", "history"), ("get_filing_section", "section"),
             ("get_segment_and_mda", "segments"), ("call again with offset=", "run again with --offset "),
             ("call again with risk_offset=", "run again with --risk-offset "), ("which=<accession number>", "--which <accession number>")]


def _cli(text: str) -> str:
    for a, b in CLI_NAMES:
        text = text.replace(a, b)
    return text


def _writable(path: str) -> str:
    """Where a spreadsheet can actually be written. In Claude.ai the skill's own folder is read-only, and a
    command run from it with --xlsx comp_set.xlsx would end in a permission error after two minutes of work.
    A path that cannot be written moves to the sandbox's outputs folder if there is one, else the temp folder;
    the command's last line always names the file's real place."""
    import tempfile
    p = Path(path).expanduser()
    target = p if p.is_absolute() else Path.cwd() / p
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        probe = target.parent / f".sec_edgar_write_test_{os.getpid()}"
        probe.write_text("x")
        probe.unlink()
        return str(target)
    except OSError:
        for d in (os.environ.get("SEC_EDGAR_OUTPUT_DIR"), "/mnt/user-data/outputs", tempfile.gettempdir()):
            if d and os.path.isdir(d) and os.access(d, os.W_OK):
                return str(Path(d) / p.name)
        return str(target)


def _prices(spec: str) -> dict:
    """"CAT=561.31:573.73,DE=471.2:410.15" -> {"CAT": [561.31, 573.73], ...}"""
    prices = {}
    for part in filter(None, (spec or "").split(",")):
        t, _, v = part.partition("=")
        now_, _, then_ = v.partition(":")
        try:
            key = t.strip().upper()
            prices[_IDMAP.get(key, key)] = [float(now_), float(then_)] if then_ else [float(now_)]
        except ValueError:
            raise SystemExit(f'Prices must be numbers, TICKER=now:year_ago (got "{part}").')
    return prices


def main() -> int:
    ap = argparse.ArgumentParser(prog="sec.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("search"); p.add_argument("query")
    p = sub.add_parser("profile"); p.add_argument("ticker"); p.add_argument("--max-chars", type=int, default=15000); p.add_argument("--risk-offset", type=int, default=0)
    p = sub.add_parser("financials"); p.add_argument("ticker"); p.add_argument("--years", type=int, default=3); p.add_argument("--as-of")
    p = sub.add_parser("segments"); p.add_argument("ticker"); p.add_argument("--max-chars", type=int, default=15000); p.add_argument("--offset", type=int, default=0)
    p = sub.add_parser("footnotes"); p.add_argument("ticker"); p.add_argument("keyword"); p.add_argument("--form", default="10-K"); p.add_argument("--max", type=int, default=8); p.add_argument("--which")
    p = sub.add_parser("peers"); p.add_argument("tickers", nargs="+")
    p = sub.add_parser("filings"); p.add_argument("ticker"); p.add_argument("--form", default=""); p.add_argument("--limit", type=int, default=10); p.add_argument("--before")
    p = sub.add_parser("section"); p.add_argument("ticker"); p.add_argument("item"); p.add_argument("--form", default="10-K"); p.add_argument("--offset", type=int, default=0); p.add_argument("--max-chars", type=int, default=15000)
    p = sub.add_parser("read"); p.add_argument("ticker"); p.add_argument("--form", default="10-K"); p.add_argument("--which"); p.add_argument("--section"); p.add_argument("--offset", type=int, default=0); p.add_argument("--max-chars", type=int, default=15000)
    p = sub.add_parser("notes"); p.add_argument("ticker"); p.add_argument("note", nargs="?"); p.add_argument("--form"); p.add_argument("--which"); p.add_argument("--offset", type=int, default=0)
    p = sub.add_parser("facts"); p.add_argument("ticker"); p.add_argument("keyword"); p.add_argument("--form"); p.add_argument("--which"); p.add_argument("--limit", type=int, default=40)
    p = sub.add_parser("history"); p.add_argument("ticker"); p.add_argument("concept"); p.add_argument("--quarterly", action="store_true"); p.add_argument("--limit", type=int, default=12); p.add_argument("--as-of")
    p = sub.add_parser("ask"); p.add_argument("question"); p.add_argument("tickers", nargs="+"); p.add_argument("--years", type=int, default=1); p.add_argument("--forms", default=""); p.add_argument("--limit", type=int, default=8); p.add_argument("--as-of")
    p = sub.add_parser("fulltext"); p.add_argument("query"); p.add_argument("--tickers", default=""); p.add_argument("--forms", default=""); p.add_argument("--start"); p.add_argument("--end"); p.add_argument("--limit", type=int, default=20)
    p = sub.add_parser("screen"); p.add_argument("--sic"); p.add_argument("--like"); p.add_argument("--min-revenue", type=float); p.add_argument("--max-revenue", type=float); p.add_argument("--year", type=int); p.add_argument("--limit", type=int, default=40); p.add_argument("--min-assets", type=float); p.add_argument("--max-assets", type=float); p.add_argument("--state", default="")
    p = sub.add_parser("ratios"); p.add_argument("tickers", nargs="+"); p.add_argument("--years", type=int, default=3); p.add_argument("--xlsx"); p.add_argument("--as-of")
    p = sub.add_parser("owners"); p.add_argument("ticker"); p.add_argument("--days", type=int, default=365); p.add_argument("--max-filings", type=int, default=80)
    p = sub.add_parser("changes"); p.add_argument("ticker"); p.add_argument("section", nargs="?", default="1A"); p.add_argument("--form", default="10-K"); p.add_argument("--which"); p.add_argument("--max", type=int, default=12)
    p = sub.add_parser("pack"); p.add_argument("tickers", nargs="+"); p.add_argument("--xlsx", default="comp_set.xlsx"); p.add_argument("--prices", default=""); p.add_argument("--as-of"); p.add_argument("--years", type=int, default=3)
    p = sub.add_parser("multiples"); p.add_argument("tickers", nargs="+"); p.add_argument("--prices", default=""); p.add_argument("--as-of"); p.add_argument("--xlsx")
    p = sub.add_parser("quarters"); p.add_argument("tickers", nargs="+"); p.add_argument("--n", type=int, default=8); p.add_argument("--as-of")
    p = sub.add_parser("margins"); p.add_argument("tickers", nargs="+"); p.add_argument("--no-mdna", action="store_true"); p.add_argument("--xlsx"); p.add_argument("--as-of")
    p = sub.add_parser("ev"); p.add_argument("tickers", nargs="+"); p.add_argument("--prices", default=""); p.add_argument("--as-of"); p.add_argument("--xlsx")
    a = ap.parse_args()
    try:
        tools.configure()
        if isinstance(getattr(a, "tickers", None), list):      # fulltext's --tickers is a comma-separated string
            a.tickers = _tickers(a.tickers)
        if getattr(a, "xlsx", None):
            a.xlsx = _writable(a.xlsx)
        if a.cmd == "pack":
            import pack
            sys.stdout.reconfigure(encoding="utf-8")
            print(_cli(pack.pack(a.tickers, a.xlsx, _prices(a.prices), a.as_of, a.years)))
            return 0
        if a.cmd in ("margins", "ev", "ratios", "multiples"):
            import analysis
            if a.cmd == "multiples":
                import multiples
                out, data = multiples.multiples(a.tickers, _prices(a.prices), a.as_of)
            elif a.cmd == "ratios":
                import ratios
                out, data = ratios.ratios(a.tickers, a.years, a.as_of)
            elif a.cmd == "margins":
                out, data = analysis.ebitda_margin_bridge(a.tickers, not a.no_mdna, a.as_of)
            else:
                out, data = analysis.ev_bridge(a.tickers, _prices(a.prices), a.as_of)
            if a.xlsx and a.cmd == "multiples":
                import workbook
                workbook.write_multiples(a.xlsx, data, workbook.sources_from_md(out))
                out += f"\n\nSpreadsheet written: {a.xlsx} (live formulas: change a price and the multiples recalculate)"
            elif a.xlsx:
                analysis.to_xlsx(a.xlsx, {{"margins": "EBITDA margin bridge", "ev": "EV bridge", "ratios": "Ratios", "multiples": "Trading multiples"}[a.cmd]: data}, out)
                out += f"\n\nSpreadsheet written: {a.xlsx}"
            sys.stdout.reconfigure(encoding="utf-8")
            print(_cli(out))
            return 0
        out = tools.patiently({
            "search": lambda: tools.search_company(a.query),
            "profile": lambda: tools.get_gpc_business_profile(a.ticker, a.max_chars, a.risk_offset),
            "financials": lambda: tools.get_financial_statements(a.ticker, a.years, a.as_of),
            "segments": lambda: tools.get_segment_and_mda(a.ticker, a.max_chars, a.offset),
            "footnotes": lambda: tools.search_filing_footnotes(a.ticker, a.keyword, a.form, a.max, a.which),
            "read": lambda: __import__("research").read_filing(a.ticker, a.form, a.which, a.section, a.offset, a.max_chars),
            "notes": lambda: __import__("research").get_notes(a.ticker, a.note, a.form, a.which, a.offset),
            "facts": lambda: __import__("research").find_facts(a.ticker, a.keyword, a.form, a.which, a.limit),
            "history": lambda: __import__("research").fact_history(a.ticker, a.concept, "quarterly" if a.quarterly else "annual", a.limit, a.as_of),
            "ask": lambda: __import__("ask").ask_many(a.tickers, a.question, a.years, [x for x in a.forms.split(",") if x] or None,
                                                      a.limit, a.as_of),
            "fulltext": lambda: __import__("research").search_edgar(a.query, [t for t in a.tickers.split(",") if t] or None,
                                                                    [x for x in a.forms.split(",") if x] or None, a.start, a.end, a.limit),
            "peers": lambda: tools.compare_gpc_peers(a.tickers),
            "screen": lambda: __import__("screen").find_peers(a.sic, a.like, a.min_revenue, a.max_revenue, a.year, True, a.limit, a.min_assets, a.max_assets, a.state),
            "owners": lambda: __import__("owners").ownership(a.ticker, a.days, a.max_filings),
            "quarters": lambda: __import__("quarters").many(a.tickers, a.n, a.as_of),
            "changes": lambda: __import__("changes").compare(a.ticker, a.section, a.form, a.which, a.max),
            "filings": lambda: tools.list_filings(a.ticker, a.form, a.limit, a.before),
            "section": lambda: tools.get_filing_section(a.ticker, a.item, a.form, a.offset, a.max_chars),
        }[a.cmd])
    except tools.UserError as e:
        print(_cli(f"Not found: {e}"))
        return 2
    except Exception as e:
        text = tools.explain_error(e)
        known = text.startswith(("The SEC", "sec.gov", "Could not reach"))
        print(text if known else "Error: " + text)
        return 1
    sys.stdout.reconfigure(encoding="utf-8")
    print(_cli(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
