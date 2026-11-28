import sys
from common import setup
tools = setup()
import analysis
from tools import is_num
for t in sys.argv[1:]:
    c = tools.company(t)
    f = analysis._forms(c, forms=("10-K", "20-F", "40-F"))[0]
    st = analysis.statements(f)
    icols = analysis._col(st["inc"], "FY")
    bcol = [x for x in st["bs"].columns if tools.PERIOD_COL.match(str(x))][0]
    L = analysis.income_lines(st["inc"], icols[0])
    a = analysis._std(st["bs"], bcol, "Assets")
    rev, i = L.get("revenue"), L.get("interest")
    print(t, c.sic, "rev", rev, "assets", a, "interest", i, "A/R", round(a / rev, 1) if is_num(a) and is_num(rev) and rev else None,
          "I/R", round(abs(i) / rev, 3) if is_num(i) and is_num(rev) and rev else None)
