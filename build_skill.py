"""Package the Claude.ai Skill: dist/sec-edgar.zip, ready to upload.

    python build_skill.py --user-agent "Your Name you@yourfirm.com"
    python build_skill.py --user-agent "..." --pythons 3.12        # a smaller zip, for one Python only
    python build_skill.py --user-agent "..." --no-wheels           # the 120 KB zip: every chat installs from PyPI

The zip holds skill/sec-edgar/ (SKILL.md and scripts/sec.py), copies of
tools.py, analysis.py and research.py, and user_agent.txt with the contact line the SEC requires. The
contact line goes only into the zip: dist/ is git-ignored.

It also holds scripts/wheels/: edgartools and the small packages it needs, as the files pip would otherwise
download in every chat. A sandbox is new each conversation, so without them the first answer waits on PyPI for
each of about forty packages. `sec.py setup` installs from that folder with no network. The four large packages
(pandas, numpy, pyarrow, lxml: 86 MB between them, against 12 for everything else) are left out: a data sandbox
has them already, and where one does not, setup fetches only those.
"""
import argparse
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SKILL = ROOT / "skill" / "sec-edgar"
PINS = ["edgartools==6.4.0", "openpyxl"]      # keep in step with PINS in skill/sec-edgar/scripts/sec.py
LARGE = {"pandas", "numpy", "pyarrow", "lxml"}      # expected in the sandbox; setup fetches any that are not
# pulled in only by the large four, so of no use without them
ONLY_FOR_LARGE = {"tzdata", "python-dateutil", "six", "pytz"}


def _name(wheel: str) -> str:
    return re.sub(r"[-_.]+", "-", wheel.split("-")[0]).lower()


def wheels(pythons: list[str], cache: Path) -> list[Path]:
    """The Linux wheels for each Python, by `pip download` (which resolves for a platform other than this one
    when told to take wheels only). A pure-Python wheel is the same file for every version and is kept once."""
    out: dict[str, Path] = {}
    for v in pythons:
        d = cache / f"cp{v.replace('.', '')}"
        d.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, "-m", "pip", "download", "-q", "--disable-pip-version-check", "--only-binary=:all:",
               "--implementation", "cp", "--python-version", v, "--abi", f"cp{v.replace('.', '')}", "--abi", "abi3", "--abi", "none",
               "--platform", "manylinux_2_28_x86_64", "--platform", "manylinux_2_17_x86_64", "--platform", "manylinux2014_x86_64",
               "-d", str(d), *PINS]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            sys.exit(f"pip download for Python {v} failed:\n{r.stderr[-1500:]}")
        for w in sorted(d.glob("*.whl")):
            if _name(w.name) not in LARGE | ONLY_FOR_LARGE:
                out.setdefault(w.name, w)
    return sorted(out.values(), key=lambda p: p.name.lower())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user-agent", required=True, help='"Name or firm contact@domain.com" (the SEC requires it)')
    ap.add_argument("-o", "--out", type=Path, default=ROOT / "dist" / "sec-edgar.zip")
    ap.add_argument("--pythons", default="3.11,3.12,3.13",
                    help="Python versions to carry compiled wheels for (the sandbox's is in `sec.py doctor`)")
    ap.add_argument("--no-wheels", action="store_true", help="carry no packages: each chat installs from PyPI")
    ap.add_argument("--fresh", action="store_true", help="download the wheels again instead of using dist/wheels-cache")
    a = ap.parse_args()
    if "@" not in a.user_agent:
        sys.exit("The user agent must include a contact email, e.g. \"Jane Doe jane@firm.com\".")
    md = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    fm = re.match(r"---\n(.*?)\n---\n", md, re.S)
    meta = dict(line.split(": ", 1) for line in fm.group(1).splitlines()) if fm else {}
    if len(meta.get("name", "")) > 64 or not 0 < len(meta.get("description", "")) <= 200:
        sys.exit(f"SKILL.md frontmatter: name must be 1-64 characters and description 1-200 (description is {len(meta.get('description', ''))}).")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    ws: list[Path] = []
    if not a.no_wheels:
        cache = ROOT / "dist" / "wheels-cache"
        if a.fresh and cache.exists():
            for w in cache.rglob("*.whl"):
                w.unlink()
        ws = wheels([v.strip() for v in a.pythons.split(",") if v.strip()], cache)
    with zipfile.ZipFile(a.out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(SKILL / "SKILL.md", "sec-edgar/SKILL.md")
        z.write(SKILL / "scripts" / "sec.py", "sec-edgar/scripts/sec.py")
        z.write(ROOT / "tools.py", "sec-edgar/scripts/tools.py")
        z.write(ROOT / "analysis.py", "sec-edgar/scripts/analysis.py")
        for mod in ("research.py", "screen.py", "ratios.py", "owners.py", "changes.py", "workbook.py", "pack.py", "multiples.py", "quarters.py", "ask.py"):
            z.write(ROOT / mod, f"sec-edgar/scripts/{mod}")
        z.writestr("sec-edgar/scripts/user_agent.txt", a.user_agent.strip() + "\n")
        for w in ws:      # a wheel is a zip already: stored, not compressed again
            z.write(w, f"sec-edgar/scripts/wheels/{w.name}", compress_type=zipfile.ZIP_STORED)
    size = a.out.stat().st_size
    print(f"{a.out}  ({size / 1024:.0f} KB" + (f", {len(ws)} packages for Python {a.pythons}" if ws else ", no packages") + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main())
