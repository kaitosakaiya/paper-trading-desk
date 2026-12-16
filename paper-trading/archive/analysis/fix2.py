p='/workspace/paper-trading/daily_improve.py.new'
s=open(p,encoding='utf-8').read()
a='''        for k, rs in sorted(reasons.items(), key=lambda kv: -len(kv[1])):
            P("- 負け理由: %s … %d件 (%+d円)" % (LOSS_JA[k], len(rs), round(sum(r["realized_pnl_jpy"] for r in rs))))
'''
assert s.count(a)==1
s=s.replace(a,'')
b='"dip_rebound", "volume_breakout"}'
assert s.count(b)==1
s=s.replace(b,'"dip_rebound", "volume_breakout", "uncategorized"}')
open(p,'w',encoding='utf-8').write(s)
print('ok')
