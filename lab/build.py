"""Rebuild dist/sec-edgar.zip with the contact line already in it, and unpack a copy to try:
    python lab/build.py [unpack_dir]"""
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
z = ROOT / "dist" / "sec-edgar.zip"
ua = zipfile.ZipFile(z).read("sec-edgar/scripts/user_agent.txt").decode().strip()
subprocess.run([sys.executable, str(ROOT / "build_skill.py"), "--user-agent", ua], check=True)
if len(sys.argv) > 1:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    zipfile.ZipFile(z).extractall(out)
    print("unpacked to", out / "sec-edgar")
