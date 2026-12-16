#!/usr/bin/env python3
"""RiskExecutor サイズ計算（ペーパー専用・Solana専用）。発注は一切しない。計算のみ。
使い方: python3 size_calc.py --entry 100 --stop 95 --qty 50 [--cost 0.2] [--fx 1] [--chain solana]
価格がUSD建てなら --fx に USD/JPY を渡す（リスクは円で判定）。"""
import argparse, json, math, datetime, os
AUTO_LIMIT=300; DAILY_LIMIT=1000
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_LEDGER = os.environ.get("PAPER_LEDGER") or os.path.join(_SCRIPT_DIR, "ledger.json")
p=argparse.ArgumentParser()
p.add_argument('--entry',type=float,required=True); p.add_argument('--stop',type=float,required=True)
p.add_argument('--qty',type=float,required=True,help='チケット記載数量（上限）')
p.add_argument('--cost',type=float,default=0.0,help='1単位あたり手数料+スリッページ（価格と同じ通貨）')
p.add_argument('--fx',type=float,default=1.0); p.add_argument('--chain',default='solana')
p.add_argument('--ledger',default=_DEFAULT_LEDGER)
a=p.parse_args()
L=json.load(open(a.ledger)); today=datetime.date.today().isoformat()
out={'chain':a.chain}
if a.chain.lower()!='solana':
    out.update(decision='REJECT',reason='Solana以外は対象外'); print(json.dumps(out,ensure_ascii=False,indent=1)); raise SystemExit
d=L.get('daily_pnl',{}).get(today,{})
realized_loss=max(0,-d.get('realized',0)); unreal_loss=max(0,-d.get('unrealized',0))
open_risk=sum(pos.get('risk_jpy',0) for pos in L.get('positions',[]))
used=realized_loss+unreal_loss+open_risk; remaining=max(0,DAILY_LIMIT-used)
unit=(abs(a.entry-a.stop)+a.cost)*a.fx
if unit<=0: out.update(decision='REJECT',reason='ストップ距離が0'); print(json.dumps(out,ensure_ascii=False,indent=1)); raise SystemExit
q_by_risk=remaining/unit; q_by_cash=L['cash_jpy']/(a.entry*a.fx)
qty=min(a.qty,q_by_risk,q_by_cash)
qty=math.floor(qty*1e6)/1e6  # 縮小方向に丸め
risk=round(qty*unit,2)
out.update(unit_risk_jpy=round(unit,4),daily_used_jpy=used,daily_remaining_jpy=remaining,
 ticket_qty=a.qty,sized_qty=qty,shrunk=qty<a.qty,risk_jpy=risk,notional_jpy=round(qty*a.entry*a.fx,2))
if remaining<=0: out.update(decision='HALT',reason='1日損失上限1000円に到達')
elif qty<=0: out.update(decision='REJECT',reason='枠内で数量0')
elif risk<=AUTO_LIMIT: out.update(decision='AUTO_OK',reason='リスク300円以下')
else: out.update(decision='NEEDS_APPROVAL',reason='リスク300円超')
out['note']='計算のみ。実注文は出さない。'
print(json.dumps(out,ensure_ascii=False,indent=1))
