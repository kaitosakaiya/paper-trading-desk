import json, math, itertools, collections
L=json.load(open('/workspace/paper-trading/ledger.json'))
C=json.load(open('/workspace/paper-trading/analysis/candles_cache.json'))
FX=161.32
LEG=dict(fee=0.0025,tx=0.0,imp=0.0,entry=0.01,tp=0.005,stop=0.03,be=0.01,to=0.01,cap=0.02)
NEW=dict(fee=0.0025,tx=0.5,imp=2.0,entry=0.004,tp=0.004,stop=0.015,be=0.008,to=0.006,cap=0.01)
def sim(p, cd, prm, cost, end_extra=True):
    spot=p['spot_price_at_fill_usd']; liq=p['pool_liquidity_usd']; s=p['stop_pct']/100*prm.get('stop_scale',1.0)
    s=max(0.03,min(0.25,s))
    def slip(base,N): return min(0.25, base+cost['imp']*N/liq)
    # size by target risk 100k JPY (iterate for impact)
    tr=100000/FX
    N=500.0
    for _ in range(4):
        fe=spot*(1+slip(cost['entry'],N)); st=spot*(1-s)
        loss=fe*(1+cost['fee'])-st*(1-slip(cost['stop'],N))*(1-cost['fee'])
        q=tr/loss; N=q*fe*(1+cost['fee'])
    capN=cost['cap']*liq
    if N>capN:
        N=capN
        fe=spot*(1+slip(cost['entry'],N)); q=N/(fe*(1+cost['fee']))
    fe=spot*(1+slip(cost['entry'],N)); st=spot*(1-s)
    risk=q*(fe*(1+cost['fee'])-st*(1-slip(cost['stop'],N))*(1-cost['fee']))+2*cost['tx']
    if risk<tr*cost.get('minrisk',0.05): return None
    tp1=spot*(1+prm['tp1']*s); tp2=spot*(1+prm['tp2']*s)
    stop=st; tp1hit=False; rem=q; proceeds=-q*fe*(1+cost['fee'])-cost['tx']; raw=-q*spot
    be_level=fe if prm.get('be',True) else st
    t0=math.ceil(p['opened_at_ts']/900)*900; reason=None; lastc=None
    cs=[c for c in cd if c[0]>=t0]
    for (ts,o,h,l,c) in cs:
        lastc=c
        if not tp1hit:
            if l<=stop:
                sp=min(stop,o); proceeds+=rem*sp*(1-slip(cost['stop'],N))*(1-cost['fee'])-cost['tx']; raw+=rem*sp; rem=0; reason='sl'; break
            if h>=tp1:
                qq=q*prm['frac']; proceeds+=qq*tp1*(1-slip(cost['tp'],N))*(1-cost['fee'])-cost['tx']; raw+=qq*tp1; rem-=qq; tp1hit=True
                if prm.get('be',True): stop=be_level
                if rem<=1e-12: reason='tp1_full'; break
        if tp1hit:
            if l<=stop:
                sp=min(stop,o); b=cost['be'] if prm.get('be',True) else cost['stop']
                proceeds+=rem*sp*(1-slip(b,N))*(1-cost['fee'])-cost['tx']; raw+=rem*sp; rem=0; reason='be' if prm.get('be',True) else 'sl2'; break
            if h>=tp2:
                proceeds+=rem*tp2*(1-slip(cost['tp'],N))*(1-cost['fee'])-cost['tx']; raw+=rem*tp2; rem=0; reason='tp2'; break
        if ts+900-p['opened_at_ts']>=prm.get('timeout_h',48)*3600:
            proceeds+=rem*c*(1-slip(cost['to'],N))*(1-cost['fee'])-cost['tx']; raw+=rem*c; rem=0; reason='timeout'; break
    if reason is None:
        if lastc is None: return None
        proceeds+=rem*lastc*(1-slip(cost['to'],N))*(1-cost['fee'])-cost['tx']; raw+=rem*lastc; reason='open_end'
    pnl=proceeds
    return dict(r=pnl/risk, win=pnl>0, rawwin=raw>0, reason=reason, N=N)
def good_trades():
    out=[]
    for p in L['positions']:
        if p['status']!='CLOSED': continue
        cd=C.get(p['trade_id'])
        if not cd: continue
        t0=math.ceil(p['opened_at_ts']/900)*900
        first=[c for c in cd if c[0]>=t0-900]
        if not first: continue
        ratio=first[0][1]/p['spot_price_at_fill_usd']
        if ratio>1.5 or ratio<0.67: continue
        out.append(p)
    return out
def run(prm,cost,sel=None):
    rs=[]
    for p in (sel or good_trades()):
        x=sim(p,C[p['trade_id']],prm,cost)
        if x: rs.append(x)
    n=len(rs)
    if not n: return None
    return dict(n=n,win=sum(x['win'] for x in rs)/n,rawwin=sum(x['rawwin'] for x in rs)/n,avgR=sum(x['r'] for x in rs)/n,
                reasons=dict(collections.Counter(x['reason'] for x in rs)))
if __name__=='__main__':
    G=good_trades(); print('good trades',len(G),'of',sum(1 for p in L['positions'] if p['status']=='CLOSED'))
    base=dict(tp1=1.5,tp2=2.5,frac=0.5)
    print('legacy params, legacy costs',run(base,LEG,G))
    print('legacy params, NEW costs   ',run(base,NEW,G))
    zero=dict(fee=0,tx=0,imp=0,entry=0,tp=0,stop=0,be=0,to=0,cap=0.02)
    print('legacy params, RAW(zero cost)',run(base,zero,G))
    print('--- grid under NEW costs (stop_scale=1)')
    res=[]
    for tp1,frac,tp2,be,ss in itertools.product([0.3,0.5,0.75,1.0,1.5],[0.5,0.7,0.9],[1.5,2.5],[True],[0.7,1.0,1.4]):
        if tp2<=tp1: continue
        r=run(dict(tp1=tp1,tp2=tp2,frac=frac,be=be,stop_scale=ss),NEW,G)
        res.append((tp1,frac,tp2,be,ss,r))
    for x in sorted(res,key=lambda z:-z[5]['win'])[:15]:
        print('tp1=%.2f frac=%.1f tp2=%.1f be=%s ss=%.1f -> win %.0f%% raw %.0f%% avgR %.2f %s'%(x[0],x[1],x[2],x[3],x[4],x[5]['win']*100,x[5]['rawwin']*100,x[5]['avgR'],x[5]['reasons']))
    print('best by avgR')
    for x in sorted(res,key=lambda z:-z[5]['avgR'])[:8]:
        print('tp1=%.2f frac=%.1f tp2=%.1f be=%s ss=%.1f -> win %.0f%% raw %.0f%% avgR %.2f %s'%(x[0],x[1],x[2],x[3],x[4],x[5]['win']*100,x[5]['rawwin']*100,x[5]['avgR'],x[5]['reasons']))
