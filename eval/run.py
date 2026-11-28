"""Run every question in questions.py through the Skill's CLI and write report.md.

    SEC_EDGAR_USER_AGENT="Name you@example.com" python eval/run.py [--only margins] [--workers 3] [--cli path/to/sec.py]

Each output is saved in eval/out/<id>.md (gitignored) to read by eye: a pass here
means the command ran and said the expected things, not that every figure is right.
That is what the cross-check (eval/crosscheck.py) is for.
"""
import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from questions import Q  # noqa: E402

FAIL_WORDS = [r"^Error:", r"Traceback", r"^Not found:", r"Could not reach sec\.gov"]


def blanks(md: str) -> int:
    """Empty cells in Markdown table rows (not header separators)."""
    n = 0
    for line in md.splitlines():
        if line.startswith("|") and not set(line) <= set("|-: "):
            cells = line.strip().strip("|").split("|")
            n += sum(1 for c in cells if not c.strip())
    return n


def run_one(q, cli, timeout):
    qid, question, args, must = q[:4]
    t0 = time.time()
    try:
        p = subprocess.run([sys.executable, cli] + args, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        out, code = p.stdout + (("\n[stderr]\n" + p.stderr[-3000:]) if p.returncode else ""), p.returncode
    except subprocess.TimeoutExpired:
        out, code = f"TIMEOUT after {timeout}s", -1
    secs = time.time() - t0
    (HERE / "out").mkdir(exist_ok=True)
    (HERE / "out" / f"{qid}.md").write_text(f"<!-- {question} | sec.py {' '.join(args)} -->\n\n{out}", encoding="utf-8")
    problems = []
    if code != 0:
        problems.append(f"exit {code}")
    for w in FAIL_WORDS:
        if re.search(w, out, re.M):
            problems.append(w.strip("^\\").split(":")[0])
    for m in must:
        if not re.search(m, out, re.I):
            problems.append(f"missing /{m}/")
    for m in (q[4] if len(q) > 4 else []):
        if re.search(m, out, re.I):
            problems.append(f"must not contain /{m}/")
    if len(out) > 40000:
        problems.append(f"too long ({len(out):,} chars)")
    return {"id": qid, "q": question, "secs": secs, "chars": len(out), "blanks": blanks(out),
            "ok": not problems, "problems": problems}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--cli", default=str(HERE.parent / "skill" / "sec-edgar" / "scripts" / "sec.py"))
    ap.add_argument("--report", default=str(HERE / "report.md"))
    a = ap.parse_args()
    qs = [q for q in Q if a.only in q[0]]
    # three processes at 3 requests a second stay under the SEC's 10 a second
    os.environ.setdefault("SEC_RATE_LIMIT_PER_SEC", "3")
    t0 = time.time()
    with ThreadPoolExecutor(a.workers) as ex:
        res = list(ex.map(lambda q: run_one(q, a.cli, a.timeout), qs))
    passed = sum(r["ok"] for r in res)
    lines = [f"# Evaluation: {passed} of {len(res)} pass", "",
             f"Run {time.strftime('%Y-%m-%d %H:%M')}, {time.time() - t0:.0f} s wall clock, {a.workers} workers.", "",
             "| Question | Pass | Seconds | Chars | Blank cells | Problems |", "|---|---|---|---|---|---|"]
    for r in res:
        lines.append(f"| {r['id']}: {r['q']} | {'yes' if r['ok'] else '**no**'} | {r['secs']:.0f} | {r['chars']:,} | "
                     f"{r['blanks']} | {'; '.join(r['problems'])} |")
    Path(a.report).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
