
import sys
src=open('/workspace/paper-trading/analysis/run_learn_cycle.v11.py',encoding='utf-8').read()
def rep(old,new,count=1):
    global src
    assert src.count(old)==count,(old[:70],src.count(old))
    src=src.replace(old,new)
# catch-all setup => control group (blocked by default => exploration only at 0.5R)
rep('''    else: setup = None
    pen = CFG''','''    elif CFG.get("scan", {}).get("uncategorized_setup", False): setup = "uncategorized"
    else: setup = None
    pen = CFG''')
# gecko new/trending pools as extra candidate sources
rep('''    pairs_extra = []''','''    if CFG.get("scan", {}).get("gecko_lists", False) and not rate_limited():
        for lst in ("new_pools", "trending_pools"):
            try:
                d = http_json("https://api.geckoterminal.com/api/v2/networks/solana/%s?page=1" % lst, retries=0)
                for it in d.get("data", []):
                    bid = (((it.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id", "")
                    if bid.startswith("solana_"):
                        add(bid[len("solana_"):], "gecko_" + lst)
            except Exception:
                pass
            time.sleep(2.3)
    pairs_extra = []''')
open('/workspace/paper-trading/analysis/run_learn_cycle.v12.py','w',encoding='utf-8').write(src)
print('ok')
