import json,random
random.seed(1)
base=json.loads(open('/workspace/paper-desk/exit-logger/trades_learn.jsonl').readline())
rows=[]
def mk(i,setup,flags,reason,r,mfe,expl=False,ver='v1',day='2026-12-15'):
    d=dict(base); d.update(trade_id='S%d'%i,setup_type=setup,skeptic_flags=flags,exit_reason=reason,result_r=r,realized_pnl_jpy=r*100000,mfe_r=mfe,mae_r=1.0,tp1_hit=(reason!='stop_loss'),
      config_version=ver,exploration=expl,raw_pnl_jpy=r*100000+8000,raw_result_r=r+0.08,cost_jpy=8000,cost_pct_notional=5.5,tp1_r=0.77,closed_at_jst=day+' 12:00 JST')
    return d
i=0
# 10 high_volatility normal losers (near tp1), 12 other normal: mix
for k in range(10): rows.append(mk(i,'new_pair_momentum',['high_volatility'],'stop_loss',-1.0,0.7)); i+=1
for k in range(6): rows.append(mk(i,'trend_continuation',[],'breakeven_stop',0.38,1.5)); i+=1
for k in range(3): rows.append(mk(i,'dip_rebound',[],'stop_loss',-1.0,0.1)); i+=1
# exploration counter_trend_bounce 8 trades: 6 win
for k in range(8): rows.append(mk(i,'counter_trend_bounce',['falling_24h'],'tp2' if k<6 else 'stop_loss',0.9 if k<6 else -1.0,2.0,expl=True)); i+=1
open('/tmp/ptest3/trades_learn.jsonl','a').write(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows))
print(len(rows))
