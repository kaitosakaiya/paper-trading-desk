import json,time,urllib.request
L=json.load(open('/workspace/paper-trading/ledger.json'))
out={}
try: out=json.load(open('/workspace/paper-trading/analysis/candles_cache.json'))
except Exception: pass
UA={"User-Agent":"Mozilla/5.0 (paper-trading-analysis/1.0)","Accept":"application/json"}
for p in L['positions']:
    if p['status']!='CLOSED' or p['trade_id'] in out: continue
    url="https://api.geckoterminal.com/api/v2/networks/solana/pools/%s/ohlcv/minute?aggregate=15&limit=400&currency=usd&token=%s"%(p['pool'],p['mint'])
    for attempt in range(3):
        try:
            d=json.loads(urllib.request.urlopen(urllib.request.Request(url,headers=UA),timeout=15).read())
            out[p['trade_id']]=sorted([[int(c[0]),*map(float,c[1:5])] for c in d['data']['attributes']['ohlcv_list']])
            break
        except Exception as e:
            time.sleep(8 if '429' in str(e) else 2)
    time.sleep(2.4)
    json.dump(out,open('/workspace/paper-trading/analysis/candles_cache.json','w'))
print('done',len(out))
