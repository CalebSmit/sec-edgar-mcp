"""Run the skill's command line with the contact line from dist/:  python lab/cli.py margins CAT DE"""
import os
import runpy
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not os.environ.get("SEC_EDGAR_USER_AGENT"):
    os.environ["SEC_EDGAR_USER_AGENT"] = zipfile.ZipFile(ROOT / "dist" / "sec-edgar.zip").read("sec-edgar/scripts/user_agent.txt").decode().strip()
script = ROOT / "skill" / "sec-edgar" / "scripts" / "sec.py"
sys.argv = [str(script)] + sys.argv[1:]
runpy.run_path(str(script), run_name="__main__")
