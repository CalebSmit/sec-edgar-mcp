"""Package the Claude.ai Skill: dist/sec-edgar.zip, ready to upload.

    python build_skill.py --user-agent "Your Name you@yourfirm.com"

The zip holds skill/sec-edgar/ (SKILL.md and scripts/sec.py), copies of
tools.py, analysis.py and research.py, and user_agent.txt with the contact line the SEC requires. The
contact line goes only into the zip: dist/ is git-ignored.
"""
import argparse
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SKILL = ROOT / "skill" / "sec-edgar"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user-agent", required=True, help='"Name or firm contact@domain.com" (the SEC requires it)')
    ap.add_argument("-o", "--out", type=Path, default=ROOT / "dist" / "sec-edgar.zip")
    a = ap.parse_args()
    if "@" not in a.user_agent:
        sys.exit("The user agent must include a contact email, e.g. \"Jane Doe jane@firm.com\".")
    md = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    fm = re.match(r"---\n(.*?)\n---\n", md, re.S)
    meta = dict(line.split(": ", 1) for line in fm.group(1).splitlines()) if fm else {}
    if len(meta.get("name", "")) > 64 or not 0 < len(meta.get("description", "")) <= 200:
        sys.exit(f"SKILL.md frontmatter: name must be 1-64 characters and description 1-200 (description is {len(meta.get('description', ''))}).")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(a.out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(SKILL / "SKILL.md", "sec-edgar/SKILL.md")
        z.write(SKILL / "scripts" / "sec.py", "sec-edgar/scripts/sec.py")
        z.write(ROOT / "tools.py", "sec-edgar/scripts/tools.py")
        z.write(ROOT / "analysis.py", "sec-edgar/scripts/analysis.py")
        for mod in ("research.py", "screen.py", "ratios.py", "owners.py", "changes.py", "workbook.py", "pack.py", "multiples.py", "quarters.py", "ask.py"):
            z.write(ROOT / mod, f"sec-edgar/scripts/{mod}")
        z.writestr("sec-edgar/scripts/user_agent.txt", a.user_agent.strip() + "\n")
    print(f"{a.out}  ({a.out.stat().st_size / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
