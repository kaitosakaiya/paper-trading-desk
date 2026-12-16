
import sys
p='/workspace/paper-trading/daily_improve.py'
s=open(p,encoding='utf-8').read()
def rep(old,new,count=1):
    global s
    assert s.count(old)==count,(old[:60],s.count(old))
    s=s.replace(old,new)

helpers = '''
# ------------------------------------------------------------------ win/loss analysis (report only; never changes config)
NUM_FEATS = [("liq_usd", "流動性USD"), ("age_h", "ペア年齢h"), ("pc_m5", "5分変化%"), ("pc_h1", "1h変化%"), ("pc_h6", "6h変化%"),
             ("pc_h24", "24h変化%"), ("vol_h1", "1h出来高USD"), ("vol_liq_h1", "1h出来高/流動性"), ("vol_ratio_1h", "出来高比(1h/24h平均)"),
             ("buy_ratio_h1", "1h買い比率"), ("buys_m5", "5分買い数"), ("fdv_liq_ratio", "FDV/流動性"), ("score", "score"),
             ("stop_pct", "stop幅%"), ("hour_jst", "約定時刻(JST)"), ("entry_slip_pct", "入口slip%"), ("notional_usd", "約定額USD")]
MIN_FEAT_N, MIN_BUCKET_N = 20, 6

def get_feat(r, pos, k):
    F = (pos or {}).get("features") or r.get("features") or {}
    if F.get(k) is not None:
        return F[k]
    ec = (pos or {}).get("entry_context") or {}
    fb = {"liq_usd": (pos or {}).get("pool_liquidity_usd"), "age_h": ec.get("age_h"), "pc_h1": ec.get("h1"), "pc_h6": ec.get("h6"),
          "pc_h24": ec.get("h24"), "vol_ratio_1h": ec.get("vol_ratio_1h"), "score": ec.get("score"), "stop_pct": (pos or {}).get("stop_pct"),
          "notional_usd": (pos or {}).get("notional_usd")}
    if k == "hour_jst" and pos and pos.get("opened_at_jst"):
        try: return int(pos["opened_at_jst"][11:13])
        except Exception: return None
    return fb.get(k)

def median(xs):
    xs = sorted(xs); n = len(xs)
    return None if not n else (xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2)

def fmtn(x):
    if x is None: return "-"
    ax = abs(x)
    return "%.0f" % x if ax >= 100 else ("%.1f" % x if ax >= 10 else "%.2f" % x)

def discriminators(rows, posmap, top=4):
    out = []
    for k, label in NUM_FEATS:
        vals = [(get_feat(r, posmap.get(r["trade_id"]), k), r["net_win"]) for r in rows]
        vals = sorted([(v, w) for v, w in vals if isinstance(v, (int, float))], key=lambda t: t[0])
        n = len(vals); nw = sum(1 for _, w in vals if w)
        if n < MIN_FEAT_N or nw < 5 or n - nw < 5:
            continue
        q1, q2 = vals[n // 3][0], vals[2 * n // 3][0]
        if q1 == q2:
            continue
        bk = {"低": [w for v, w in vals if v < q1], "中": [w for v, w in vals if q1 <= v < q2], "高": [w for v, w in vals if v >= q2]}
        rates = {b: (sum(ws) / len(ws), len(ws)) for b, ws in bk.items() if len(ws) >= MIN_BUCKET_N}
        if len(rates) < 2:
            continue
        eff = max(r_[0] for r_ in rates.values()) - min(r_[0] for r_ in rates.values())
        wm = median([v for v, w in vals if w]); lm = median([v for v, w in vals if not w])
        txt = "%s: 勝ち中央値%s / 負け中央値%s | 低(<%s) %s | 中 %s | 高(>=%s) %s" % (
            label, fmtn(wm), fmtn(lm), fmtn(q1), ("%s(n=%d)" % (pct(rates["低"][0]), rates["低"][1])) if "低" in rates else "-",
            ("%s(n=%d)" % (pct(rates["中"][0]), rates["中"][1])) if "中" in rates else "-", fmtn(q2),
            ("%s(n=%d)" % (pct(rates["高"][0]), rates["高"][1])) if "高" in rates else "-")
        out.append((eff, txt + ("" if n >= 40 else " ※参考値")))
    out.sort(key=lambda t: -t[0])
    return [t for _, t in out[:top]], len(out)

def cat_tags(r, pos):
    t = tags_of(r)
    h = get_feat(r, pos, "hour_jst")
    if isinstance(h, (int, float)): t.append("時間帯:%02d-%02d時" % (int(h) // 6 * 6, int(h) // 6 * 6 + 6))
    if pos:
        t.append("プール上限で縮小:" + ("あり" if pos.get("size_capped_by_pool") else "なし"))
        t.append("dex:" + str(pos.get("dex")))
    t.append("探索枠:" + ("はい" if r.get("exploration") else "いいえ"))
    return t

def cat_report(rows, posmap, base_win):
    g = {}
    for r in rows:
        for t in cat_tags(r, posmap.get(r["trade_id"])):
            g.setdefault(t, []).append(r)
    items = [(t, st(rs)) for t, rs in g.items() if len(rs) >= 8]
    best = sorted(items, key=lambda kv: -kv[1]["win"])[:3]
    worst = sorted(items, key=lambda kv: kv[1]["win"])[:3]
    f = lambda kv: "%s n=%d 勝率%s 平均%+.2fR" % (kv[0], kv[1]["n"], pct(kv[1]["win"]), kv[1]["avg_r"])
    return [f(x) for x in best], [f(x) for x in worst]

LOSS2_JA = {"data_anomaly": "データ異常(価格不一致・-3R超)", "timeout": "時間切れ(48h決着せず)", "cost_flip": "TP1後に建値止まり→コストで赤字",
            "gap_slip": "ギャップ/スリッページ(-1.15R超)", "near_tp1": "TP1手前まで届いて反転", "immediate": "即逆行(2h未満・MFE<0.3R)",
            "slow_bleed": "じわ下げ(6h以上保有で損切り)", "other_sl": "その他の損切り"}

def loss_reason2(r):
    if r["result_r"] < -3.0 or r.get("data_anomaly"): return "data_anomaly"
    if r["exit_reason"] == "timeout_48h": return "timeout"
    if r["exit_reason"] in ("breakeven_stop", "tp2"): return "cost_flip"
    if r["result_r"] < -1.15: return "gap_slip"
    tp1r = r.get("tp1_r")
    if r["mfe_r"] >= (0.8 * tp1r if tp1r else 1.0): return "near_tp1"
    if r["mfe_r"] < 0.3 and r.get("hold_hours", 0) < 2: return "immediate"
    if r.get("hold_hours", 0) >= 6: return "slow_bleed"
    return "other_sl"

def loss_breakdown(rows):
    losers = [r for r in rows if not r["net_win"]]
    g = {}
    for r in losers: g.setdefault(loss_reason2(r), []).append(r)
    parts = []
    for k, rs in sorted(g.items(), key=lambda kv: -len(kv[1])):
        parts.append("%s %d件(%.0f%%, %+d円)" % (LOSS2_JA[k], len(rs), 100.0 * len(rs) / max(1, len(losers)), round(sum(r["realized_pnl_jpy"] for r in rs))))
    return len(losers), parts

def day_counts(led, rows, today):
    y = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    opened = lambda d: sum(1 for p in led.get("positions", []) if (p.get("opened_at_jst") or "")[:10] == d)
    return opened(today), opened(y), sum(1 for r in rows if r["cd"] == today), sum(1 for r in rows if r["cd"] == y), y

def run_stats(today):
    n = o = e = r429 = 0
    try:
        with open(os.path.join(BASE, "learn_runs.jsonl"), encoding="utf-8") as f:
            for line in f:
                try: d = json.loads(line)
                except Exception: continue
                if (d.get("at") or "")[:10] == today:
                    n += 1; o += d.get("opened", 0); e += d.get("http_errors", 0); r429 += d.get("http_429", 0)
    except Exception:
        pass
    return n, o, e, r429
'''
rep('\ndef main():', helpers + '\ndef main():')

rep('''    P("[成績] " + line("本日", sd));''','''    ot, oy, ct, cy, ylab = day_counts(led, rows, today)
    nr, no_, ne, n429 = run_stats(today)
    P("[取引数] 新規約定: 本日 %d件 / 前日(%s) %d件 ・ 決済: 本日 %d件 / 前日 %d件 ・ 本日のサイクル実行 %d回(新規計%d件, HTTPエラー%d, 429=%d)" % (ot, ylab, oy, ct, cy, nr, no_, ne, n429))
    P("[成績] " + line("本日", sd));''')

new_sections = '''    # ---- loss-reason classification + winner commonalities (report only)
    posmap = {p["trade_id"]: p for p in led.get("positions", [])}
    an_rows = [r for r in rows if r["ver"] != "v0"]
    an_label = "v1以降の取引"
    if len(an_rows) < 40:
        an_rows, an_label = rows, "全取引(v0含む; 出口ルールが異なるため参考)"
    P("\\n【負けの理由分類】")
    if day:
        nl, parts = loss_breakdown(day)
        P("- 本日(負け%d件): " % nl + (" / ".join(parts) if parts else "負けなし"))
    nl, parts = loss_breakdown(an_rows)
    P("- 累計[%s](負け%d件): " % (an_label, nl) + (" / ".join(parts) if parts else "負けなし"))
    P("\\n【勝ちトレードの共通点】(%s n=%d, 勝ち=コスト込みプラス)" % (an_label, len(an_rows)))
    if len(an_rows) < MIN_FEAT_N:
        P("- サンプル不足(n<%d): 特徴量比較は蓄積待ち" % MIN_FEAT_N)
    else:
        sa = st(an_rows)
        tops, nfe = discriminators(an_rows, posmap)
        for t in tops: P("- " + t)
        if not tops: P("- 勝ち負けを分ける特徴量はまだ検出できず(各バケットn<%d または勝ち/負け<5件)" % MIN_BUCKET_N)
        best, worst = cat_report(an_rows, posmap, sa["win"])
        P("- 勝率が高いタグ(n>=8): " + (" / ".join(best) or "該当なし"))
        P("- 勝率が低いタグ(n>=8): " + (" / ".join(worst) or "該当なし"))
        P("- ※特徴量の差は相関であり因果ではない。n<40は参考値、自動ルール化はしない(自動調整はn>=8のタグ単位のみ)")
'''
rep('    # ---- improvements' + chr(10) + '    P("' + chr(92) + 'n【改善できる点】")', new_sections + '    # ---- improvements' + chr(10) + '    P("' + chr(92) + 'n【改善できる点】")')
open(p+'.new','w',encoding='utf-8').write(s)
print('ok')
