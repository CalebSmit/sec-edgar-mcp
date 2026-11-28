import re, sys
from common import setup
tools = setup()
import analysis
for t in sys.argv[1:]:
    c = tools.company(t)
    f = analysis._forms(c)[0]
    xb = f.xbrl()
    seen = set()
    print("==", t, f.form, f.filing_date)
    for x in xb.facts.query().execute():
        name = str(x.get("concept", "")).split(":")[-1]
        if x.get("is_dimensioned") or not x.get("period_start"):
            continue
        if re.search(r"Depreciat|Amorti[sz]", name) and not re.search(r"Accumulated|Deferred|Debt|Financing|Tax|Premium|Discount", name):
            k = (name, x.get("period_start"), x.get("period_end"))
            if k in seen: continue
            seen.add(k)
            print(f"   {name[:80]:80} {x.get('period_start')} {x.get('period_end')} {x.get('numeric_value')}")
