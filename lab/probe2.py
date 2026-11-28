import json, sys
from common import setup
tools = setup()
import screen
for q in sys.argv[1:]:
    try:
        j = screen._get_json(f"https://efts.sec.gov/LATEST/search-index?keysTyped={q.replace(' ', '%20')}")
        hits = j.get("hits", {}).get("hits", [])
        print(q, "->", [(h["_id"], h["_source"].get("entity"), h["_source"].get("tickers")) for h in hits[:6]])
    except Exception as e:
        print(q, "ERR", type(e).__name__, str(e)[:200])
