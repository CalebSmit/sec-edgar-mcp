"""Show the statement rows behind a snapshot's debt, D&A or net income:  python lab/lines.py bs|cf|inc TICKER [regex]"""
import re
import sys

from common import setup

tools = setup()
import analysis

kind, t = sys.argv[1], sys.argv[2]
pat = sys.argv[3] if len(sys.argv) > 3 else "."
c = tools.company(t)
import os
AS_OF = os.environ.get("AS_OF")
f = analysis._forms(c, as_of=AS_OF)[0]
st = analysis.statements(f)
df = st[kind]
cols = [x for x in df.columns if tools.PERIOD_COL.match(str(x))][:2]
print(f.form, f.filing_date, cols)
for _, r in df.iterrows():
    if re.search(pat, f"{r.get('label')} {r.get('concept')} {r.get('standard_concept')}", re.I):
        print(f"{str(r.get('label'))[:60]:60} | {str(r.get('concept'))[:55]:55} | {str(r.get('standard_concept'))[:28]:28} | " + " | ".join(str(r.get(x)) for x in cols))
c2, now, prev = analysis.pair(t, allow_financials=True, as_of=AS_OF)
print("debt", now["bs"]["debt"], now["bs"]["lines"]["Debt"], "| da", now["lines"].get("da"), "| ni", now["lines"].get("net_income"), "| notes", now["notes"])
