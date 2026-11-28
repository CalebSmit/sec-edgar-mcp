"""E1: companies nobody chose.

    python lab/random_sample.py [--per 60] [--seed 1] [--out e1.jsonl]

Draws filers at random from the SEC's ticker file (which is ordered by market value), the same number
from each size band, and runs the margin bridge, the ratios and the companyfacts cross-check on each.
One JSON line per company: what failed, what was blank, what differed. Nothing here is pass or fail;
`lab/classify.py` groups the lines into kinds of fault.
"""
import argparse
import json
import random
import time
import traceback

from common import OUT, setup

BANDS = [(0, 500), (500, 1500), (1500, 3000), (3000, 5000), (5000, 8000)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per", type=int, default=60)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default="e1.jsonl")
    ap.add_argument("--as-of")
    ap.add_argument("--tickers", help="a fixed list instead of a random draw")
    a = ap.parse_args()
    tools = setup()
    import analysis
    import crosscheck
    import ratios
    import screen
    rows = list(screen._get_json("https://www.sec.gov/files/company_tickers.json").values())
    rng = random.Random(a.seed)
    seen, picks = set(), []
    for bi, (lo, hi) in enumerate(BANDS):
        band = [r for r in rows[lo:hi] if r["cik_str"] not in seen and "-" not in r["ticker"]]
        for r in rng.sample(band, min(a.per, len(band))):
            if r["cik_str"] not in seen:
                seen.add(r["cik_str"])
                picks.append((bi, r["ticker"], r["title"]))
    if a.tickers:
        picks = [(0, t, "") for t in a.tickers.split(",")]
    rng.shuffle(picks)   # sizes interleaved, so a run stopped early is still a fair sample
    done = set()
    path = OUT / a.out
    if path.exists():
        done = {json.loads(l)["ticker"] for l in path.read_text(encoding="utf-8").splitlines() if l.strip()}
    with path.open("a", encoding="utf-8") as fh:
        for n, (bi, t, title) in enumerate(picks):
            if t in done:
                continue
            rec = {"ticker": t, "title": title, "band": bi}
            t0 = time.time()
            try:
                md, data = analysis.ebitda_margin_bridge([t], include_mdna=False, as_of=a.as_of)
                rec["margins"] = data[0] if data else None
                if not data:
                    rec["margins_left_out"] = [l[2:300] for l in md.splitlines() if l.startswith(f"- {t}:")] or md[-400:]
            except Exception as e:
                rec["margins_error"] = f"{type(e).__name__}: {e}"[:400]
                rec["margins_tb"] = traceback.format_exc()[-900:]
            try:
                rmd, rdata = ratios.ratios([t], 2, a.as_of)
                rec["ratios"] = rdata[0] if rdata else None
                if not rdata:
                    rec["ratios_left_out"] = [l[2:300] for l in rmd.splitlines() if l.startswith(f"- {t}:")] or rmd[-400:]
            except Exception as e:
                rec["ratios_error"] = f"{type(e).__name__}: {e}"[:400]
                rec["ratios_tb"] = traceback.format_exc()[-900:]
            if rec.get("margins"):
                try:
                    rec["check"] = [list(r) for r in crosscheck.check(t, a.as_of)]
                    dr = None if a.as_of else crosscheck.check_debt(t)
                    rec["debt_check"] = list(dr) if dr else None
                except Exception as e:
                    rec["check_error"] = f"{type(e).__name__}: {e}"[:300]
            rec["seconds"] = round(time.time() - t0, 1)
            fh.write(json.dumps(rec, default=str) + "\n")
            fh.flush()
            print(f"{n + 1}/{len(picks)} {t} {rec['seconds']}s", flush=True)


if __name__ == "__main__":
    main()
