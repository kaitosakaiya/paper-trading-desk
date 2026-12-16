
import json,sys
src,dst=sys.argv[1],sys.argv[2]
c=json.load(open(src))
ch=[]
def setp(path,new,reason):
    cur=c
    ks=path.split('.')
    for k in ks[:-1]: cur=cur.setdefault(k,{})
    before=cur.get(ks[-1]); cur[ks[-1]]=new
    ch.append({'kind':'entry','param':path,'before':before,'after':new,'reason':reason})
R='data-first (user pt59u 2026-12-15): maximise number of paper trades first, analyse winners/losers afterwards'
setp('entry.min_liq',15000.0,R+'; scan rejected ~35/80 pairs on liquidity')
setp('entry.min_vol_h1',1000.0,R)
setp('entry.min_risk_ratio',0.03,R+'; allows smaller pools (1% pool cap) to open')
setp('entry.max_per_setup',3,R)
setp('entry.cooldown_hours',4,R)
setp('exploration.max_share',0.5,R+'; blocked patterns (still 0.5R, exploration=true) get up to 50% of last 40 entries')
setp('exploration.max_per_run',4,R)
setp('limits',{'max_new_per_run':8,'max_open_positions':40},R+' (was ledger 5 / 20)')
setp('sanity.max_checks_per_run',20,R)
setp('scan',{'extra_queries':['raydium','pumpswap','meteora','bonk','ai agent','meme','dog','cat','pepe','trump','sol meme','pump fun'],'extra_per_run':3},R+'; rotating extra DexScreener searches widen the candidate pool (run every 20 min)')
c['_doc']['data_first']='v1.1: data-first. Safety unchanged (RugCheck, price sanity, SL/TP, 15m OHLC sim, cost model impact_v1, daily loss guard). Blocked patterns still blocked for the normal flow but get <=50% exploration share at 0.5R.'
old=c['config_version']; c['config_version']='v1.1'
c['history'].append({'date':'2026-12-15','from':old,'to':'v1.1','kind':'manual_data_first','changes':ch})
json.dump(c,open(dst,'w'),ensure_ascii=False,indent=2)
print('ok',c['config_version'])
