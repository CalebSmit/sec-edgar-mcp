"""Shared set-up for lab scripts: the repo on the path and the SEC contact line from dist/ (never committed)."""
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "eval"))
OUT = ROOT / "eval" / "out"
OUT.mkdir(parents=True, exist_ok=True)


def setup():
    if not os.environ.get("SEC_EDGAR_USER_AGENT"):
        z = ROOT / "dist" / "sec-edgar.zip"
        if z.exists():
            os.environ["SEC_EDGAR_USER_AGENT"] = zipfile.ZipFile(z).read("sec-edgar/scripts/user_agent.txt").decode().strip()
    os.environ.setdefault("SEC_RATE_LIMIT_PER_SEC", "5")
    import tools
    tools.configure()
    return tools
