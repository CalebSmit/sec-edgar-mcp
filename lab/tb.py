"""Traceback of pair() and ratios for a ticker:  python lab/tb.py TICKER"""
import sys, traceback
from common import setup
tools = setup()
import analysis, ratios
for fn in (lambda t: analysis.pair(t), lambda t: ratios.company_ratios(t, 2)):
    try:
        fn(sys.argv[1]); print("ok")
    except Exception:
        print(traceback.format_exc()[-1200:])
