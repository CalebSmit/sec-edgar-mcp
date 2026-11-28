"""Group the lines of a random-sample run into kinds of fault:  python lab/classify.py e1.jsonl [-v]"""
import json
import re
import sys
from collections import Counter, defaultdict

from common import OUT


def main():
    rows = [json.loads(l) for l in (OUT / sys.argv[1]).read_text(encoding="utf-8").splitlines() if l.strip()]
    verbose = "-v" in sys.argv
    kinds = defaultdict(list)
    n_ok = 0
    cmp = Counter()
    for r in rows:
        t = r["ticker"]
        bad = False
        for k in ("margins_error", "ratios_error", "check_error"):
            if r.get(k):
                bad = True
                kinds[f"{k}: " + re.sub(r"\d+", "N", r[k])[:90]].append(t)
        for k in ("margins_left_out", "ratios_left_out"):
            if r.get(k):
                bad = True
                msg = r[k][0] if isinstance(r[k], list) else r[k]
                msg = msg.split(":", 1)[-1]
                kinds[f"{k}: " + re.sub(r"\d[\d,./-]*", "N", msg)[:90].strip()].append(t)
        m = r.get("margins") or {}
        if m:
            for key in ("ebitda_latest", "revenue_latest"):
                if m.get(key) is None:
                    kinds[f"blank {key}"].append(t)
            note = m.get("notes") or ""
            for pat in ("D&A is only", "no debt line", "amortization only", "EBIT built", "not pro forma", "53", "recast"):
                if pat in note:
                    kinds[f"note: {pat}"].append(t)
        for c in r.get("check") or []:
            if c[4] is None or c[3] is None:      # one side has no figure: not a comparison
                cmp[(c[2], "no ref" if c[4] is None else "blank here")] += 1
                if c[3] is None:
                    kinds[f"blank here, companyfacts has {c[2]}"].append(f"{t} {c[1]} ref {c[4] / 1e6:,.1f}")
                continue
            cmp[(c[2], c[5])] += 1
            if c[5] != "ok":
                kinds[f"check DIFF {c[2]}"].append(f"{t} {c[1]} mine {c[3] / 1e6:,.1f} ref {c[4] / 1e6:,.1f} ({c[3] / c[4] - 1:+.1%})" if c[4] else t)
        d = r.get("debt_check")
        if d:
            if d[2] is None or d[3] is None:
                cmp[("debt", "no ref" if d[3] is None else "blank here")] += 1
                if d[2] is None:
                    kinds["blank here, companyfacts has debt"].append(f"{t} ref {d[3] / 1e6:,.1f}")
            else:
                cmp[("debt", d[4])] += 1
                if d[4] != "ok":
                    kinds["check DIFF debt"].append(f"{t} mine {d[2] / 1e6:,.1f} ref {d[3] / 1e6:,.1f} | {d[5]}")
        n_ok += not bad
    print(f"{len(rows)} companies; {n_ok} ran clean; median {sorted(r['seconds'] for r in rows)[len(rows) // 2]} s")
    print("cross-check:", {f"{k[0]} {k[1]}": v for k, v in sorted(cmp.items())})
    for k, v in sorted(kinds.items(), key=lambda kv: -len(kv[1])):
        print(f"\n{len(v):3}  {k}")
        print("     " + ("\n     ".join(map(str, v)) if verbose else ", ".join(map(str, v[:8]))))


if __name__ == "__main__":
    main()
