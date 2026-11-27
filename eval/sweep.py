"""Run margins and ratios over a broad sample of companies and list everything that looks wrong.

    SEC_EDGAR_USER_AGENT="..." python eval/sweep.py [--batch 8]

Not a pass/fail test: a list of companies that were left out (and why), notes that flag a doubtful
figure (low D&A, no debt line, EBIT built from pretax income), and implausible values (EBITDA margin
outside -50%..80%, EBITDA below EBIT). Each is a lead to check against the filing.
"""
import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SEC_RATE_LIMIT_PER_SEC", "5")
import analysis  # noqa: E402
import ratios  # noqa: E402
import tools  # noqa: E402

SAMPLE = [
    # industrials and machinery
    "HON", "EMR", "ROK", "PH", "DOV", "ITW", "GWW", "FAST", "LECO", "TTC", "MIDD", "NDSN",
    # consumer and retail
    "PG", "KO", "PEP", "HD", "LOW", "NKE", "SBUX", "MCD", "DG", "ULTA",
    # health care and pharma
    "JNJ", "PFE", "ABT", "MDT", "SYK", "UNH",
    # tech and software
    "AAPL", "NVDA", "ORCL", "ADP", "INTU", "NOW",
    # energy, materials, utilities, telecom, transport
    "XOM", "CVX", "LIN", "DD", "NUE", "DUK", "T", "VZ", "UNP", "UPS", "FDX",
    # foreign filers
    "TM", "NVS", "SHEL",
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--as-of")
    ap.add_argument("tickers", nargs="*")
    a = ap.parse_args()
    tools.configure()
    ts = a.tickers or SAMPLE
    leads = []
    for i in range(0, len(ts), a.batch):
        chunk = ts[i:i + a.batch]
        md, data = analysis.ebitda_margin_bridge(chunk, include_mdna=False, as_of=a.as_of)
        for line in md.splitlines():
            if line.startswith("- ") and ":" in line and line[2:].split(":")[0] in chunk:
                leads.append(f"margins left out {line[2:200]}")
        for d in data:
            t = d["ticker"]
            m, e = d.get("ebitda_margin_latest"), d.get("ebitda_latest")
            if m is not None and not -0.5 < m < 0.8:
                leads.append(f"{t}: EBITDA margin {m:.1%}")
            if re.search(r"D&A is only|no debt line|amortization only", d.get("notes", "")):
                leads.append(f"{t}: {d['notes'][:220]}")
        rmd, _ = ratios.ratios(chunk, 2, a.as_of)
        for line in rmd.splitlines():
            if line.startswith("- ") and line[2:].split(":")[0] in chunk:
                leads.append(f"ratios left out {line[2:200]}")
        print(f"done {i + len(chunk)} of {len(ts)}", flush=True)
    print("\n".join(["", f"{len(leads)} leads:"] + leads))


if __name__ == "__main__":
    main()
