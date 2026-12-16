from whatif import *
G=good_trades()
BL_S={'counter_trend_bounce','volume_breakout'}; BL_F={'falling_24h','rugcheck_unverified'}
def keep(p): return p['setup_type'] not in BL_S and not (set(p['skeptic_flags'])&BL_F)
K=[p for p in G if keep(p)]; X=[p for p in G if not keep(p)]
print('kept',len(K),'blocked',len(X))
def show(name,prm,sel):
    r=run(prm,NEW,sel); 
    if r: print('%-34s n=%d win %.0f%% raw %.0f%% avgR %.2f %s'%(name,r['n'],r['win']*100,r['rawwin']*100,r['avgR'],r['reasons']))
for name,prm in [('legacy 1.5/2.5 f.5 ss1',dict(tp1=1.5,tp2=2.5,frac=.5)),('tp1 1.0 f.8 tp2 2 ss1',dict(tp1=1.0,tp2=2.0,frac=.8)),
   ('tp1 1.0 f.8 tp2 2 ss1.25',dict(tp1=1.0,tp2=2.0,frac=.8,stop_scale=1.25)),('tp1 .75 f.8 tp2 2 ss1.25',dict(tp1=.75,tp2=2.0,frac=.8,stop_scale=1.25)),
   ('tp1 1.0 f.8 tp2 2 ss1.5',dict(tp1=1.0,tp2=2.0,frac=.8,stop_scale=1.5)),('tp1 1.0 f.8 tp2 2 ss0.8',dict(tp1=1.0,tp2=2.0,frac=.8,stop_scale=.8))]:
    show('KEPT  '+name,prm,K); show('BLOCK '+name,prm,X)
# per-day
for d in ('12-12','12-13','12-14'):
    S=[p for p in K if p['opened_at_jst'][5:10]==d or (d=='12-12' and p['opened_at_jst'][5:10]=='12-12')]
    show('KEPT day-open '+d+' tp1 1.0 f.8 ss1.25',dict(tp1=1.0,tp2=2.0,frac=.8,stop_scale=1.25),S)
# fraction of candidates by trade ranking: are there simple features? print win by hold
import collections
for key in ('setup_type',):
    for k in sorted({p[key] for p in K}):
        show('KEPT %s=%s'%(key,k),dict(tp1=1.0,tp2=2.0,frac=.8,stop_scale=1.25),[p for p in K if p[key]==k])
