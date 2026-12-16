#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Daily improvement loop for the Solana PAPER-ONLY learning desk. Zero AI calls, stdlib only.
Reads trades_learn.jsonl + ledger.json + learn_config.json, prints a Japanese report, and (once per JST day)
applies BOUNDED automatic changes to learn_config.json (history + improve_log.md).
It never edits run_learn_cycle.py and never touches safety checks (RugCheck/honeypot, mandatory SL/TP, 15m OHLC,
price sanity, daily loss limit, paper-only). Usage: python3 daily_improve.py [--date YYYY-MM-DD] [--dry]
"""
import json, os, sys, math, copy, argparse
from datetime import datetime, timezone, timedelta

# Paths are repo-relative (this file lives in paper-trading/). Override with env vars.
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.environ.get("PAPER_BASE") or _SCRIPT_DIR)
_REPO_ROOT = os.path.abspath(os.environ.get("PAPER_REPO") or os.path.dirname(BASE))
CONFIG_PATH = f"{BASE}/learn_config.json"
LEDGER = f"{BASE}/ledger.json"
IMPROVE_LOG = f"{BASE}/improve_log.md"
TRADES = os.path.abspath(os.environ.get("PAPER_TRADES") or os.path.join(_REPO_ROOT, "paper-desk", "exit-logger", "trades_learn.jsonl"))
REPORTS_DIR = os.path.abspath(os.environ.get("PAPER_REPORTS") or os.path.join(_REPO_ROOT, "reports"))
JST = timezone(timedelta(hours=9))
TARGET_WIN = 0.85

# ---- bounded auto-adjustment limits (these are hard-coded on purpose; the loop cannot loosen its own guard rails)
MIN_N_ACT = 8              # sample guard for any automatic block/unblock
MIN_N_EXIT = 15            # sample guard for exit-parameter tuning (current epoch)
MIN_N_REPORT = 4           # minimum n to even mention a pattern as worst/best
BLOCK_WIN_MAX, BLOCK_AVGR_MAX, BLOCK_WILSON_UPPER = 0.35, -0.40, 0.55
UNBLOCK_WIN_MIN, UNBLOCK_AVGR_MIN = 0.50, 0.0
BLOCKABLE_FLAGS = ["falling_24h", "high_volatility", "buy_sell_skew", "low_1h_vol", "non_sol_quote", "rugcheck_unverified"]
MAX_BLOCK_FLAG_SHARE = 0.70
MIN_OPEN_SETUPS = 2
BOUNDS = {"tp1_mult": (0.6, 1.5, 0.1), "tp2_mult": (1.25, 2.5, 0.25), "stop_scale": (1.0, 1.6, 0.1)}
EXIT_COOLDOWN_DAYS = 2


def load_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

def save_json_atomic(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)

def wilson(k, n, z=1.64):
    if n == 0:
        return 0.0, 1.0
    p = k / n; d = 1 + z * z / n; c = p + z * z / (2 * n)
    a = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (c - a) / d, (c + a) / d

def read_trades():
    out = []
    if os.path.exists(TRADES):
        with open(TRADES, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                r["ver"] = r.get("config_version", "v0")
                r["epoch"] = r["ver"].split(".")[0]
                r["net_win"] = r["realized_pnl_jpy"] > 0
                rp = r.get("raw_pnl_jpy")
                # legacy v0 trades carry no raw pnl: they had no timeouts, so raw win == TP1 reached
                r["raw_win"] = (rp > 0) if rp is not None else bool(r.get("tp1_hit"))
                r["exploration"] = bool(r.get("exploration"))
                r["cd"] = (r.get("closed_at_jst") or "")[:10]
                out.append(r)
    return out

def st(rows):
    n = len(rows)
    if not n:
        return {"n": 0, "wins": 0, "win": 0.0, "raw_win": 0.0, "avg_r": 0.0, "pnl": 0.0, "cost": None, "avg_win_r": 0.0, "avg_loss_r": 0.0, "be_win": None, "exp_r_at_target": None}
    wins = [r for r in rows if r["net_win"]]; loss = [r for r in rows if not r["net_win"]]
    aw = sum(r["result_r"] for r in wins) / len(wins) if wins else 0.0
    al = sum(r["result_r"] for r in loss) / len(loss) if loss else 0.0
    be = (-al / (aw - al)) if (aw - al) > 0 and loss else None
    costs = [r["cost_jpy"] for r in rows if r.get("cost_jpy") is not None]
    return {"n": n, "wins": len(wins), "win": len(wins) / n, "raw_win": sum(1 for r in rows if r["raw_win"]) / n,
            "avg_r": sum(r["result_r"] for r in rows) / n, "pnl": sum(r["realized_pnl_jpy"] for r in rows),
            "cost": sum(costs) if costs else None, "n_cost": len(costs), "avg_win_r": aw, "avg_loss_r": al, "be_win": be,
            "exp_r_at_target": TARGET_WIN * aw + (1 - TARGET_WIN) * al if wins and loss else None}

def pct(x):
    return "%.0f%%" % (x * 100)

def tags_of(r):
    t = ["setup:" + r["setup_type"]]
    t += ["flag:" + f for f in r.get("skeptic_flags", [])]
    return t

def group_by_tag(rows):
    g = {}
    for r in rows:
        for t in tags_of(r):
            g.setdefault(t, []).append(r)
    return g

def classify_loss(r):
    if r["result_r"] < -1.15:
        return "gap_slip"
    tp1r = r.get("tp1_r")
    if r["mfe_r"] >= (0.8 * tp1r if tp1r else 1.0):
        return "near_tp1"
    if r["mfe_r"] < 0.3:
        return "instant"
    return "other"

LOSS_JA = {"gap_slip": "ギャップ/スリッページで-1.15R超の損失", "near_tp1": "TP1手前まで届いたが反転して損切り(TP1が遠い)",
           "instant": "エントリー直後に逆行(MFE<0.3R=入口の質)", "other": "その他の損切り"}

def bump(ver, major):
    s = ver.lstrip("v").split(".")
    ma = int(s[0]); mi = int(s[1]) if len(s) > 1 else 0
    return "v%d" % (ma + 1) if major else "v%d.%d" % (ma, mi + 1)

def decide_changes(cfg, rows_entry, rows_epoch, today):
    """returns (changes, notes). changes: list of dict(param,before,after,reason,evidence,kind)."""
    changes, notes = [], []
    entry, ex = cfg["entry"], cfg["exit"]
    blocked_s, blocked_f = entry["blocked_setup_types"], entry["blocked_flags"]
    grp = group_by_tag(rows_entry)   # entry rules use ALL post-v0 trades (exit-param drift is small); exit rules use the current major only
    # --- R2 graduation: exploration evidence for blocked patterns
    for t, rs in sorted(grp.items()):
        kind, name = t.split(":", 1)
        is_blocked = (kind == "setup" and name in blocked_s) or (kind == "flag" and name in blocked_f)
        if not is_blocked:
            continue
        ers = [r for r in rs if r["exploration"]]
        s = st(ers)
        if s["n"] >= MIN_N_ACT and s["avg_r"] > UNBLOCK_AVGR_MIN and s["win"] >= UNBLOCK_WIN_MIN:
            changes.append({"kind": "entry", "param": "entry.blocked_" + ("setup_types" if kind == "setup" else "flags"),
                            "op": "remove", "value": name, "before": list(blocked_s if kind == "setup" else blocked_f),
                            "reason": "探索枠で n=%d 勝率%s 平均%+.2fR と好成績のためブロック解除(卒業)" % (s["n"], pct(s["win"]), s["avg_r"]),
                            "evidence": {"n": s["n"], "win": round(s["win"], 3), "avg_r": round(s["avg_r"], 3)}})
            break
        elif s["n"] < MIN_N_ACT and ers:
            notes.append("ブロック中 %s の探索データ n=%d/%d (勝率%s 平均%+.2fR): 解除判断には不足" % (t, s["n"], MIN_N_ACT, pct(s["win"]), s["avg_r"]))
    # --- R1 block the worst pattern (sample guard + wilson upper bound)
    if not changes:
        total = max(1, len(rows_entry)); best = None
        for t, rs in grp.items():
            kind, name = t.split(":", 1)
            if kind == "setup" and name in blocked_s: continue
            if kind == "flag" and (name in blocked_f or name not in BLOCKABLE_FLAGS): continue
            nrs = [r for r in rs if not r["exploration"]] or rs
            s = st(nrs)
            if s["n"] < MIN_N_ACT:
                if s["n"] >= MIN_N_REPORT and s["avg_r"] <= BLOCK_AVGR_MAX:
                    notes.append("監視中 %s: n=%d/%d 勝率%s 平均%+.2fR (ブロック判断にはサンプル不足)" % (t, s["n"], MIN_N_ACT, pct(s["win"]), s["avg_r"]))
                continue
            _, up = wilson(s["wins"], s["n"])
            if s["win"] <= BLOCK_WIN_MAX and s["avg_r"] <= BLOCK_AVGR_MAX and up < BLOCK_WILSON_UPPER:
                if kind == "flag" and len(rs) / total > MAX_BLOCK_FLAG_SHARE:
                    notes.append("%s は不調だが全取引の%s に付くためブロックせず(ペナルティ対象)" % (t, pct(len(rs) / total))); continue
                if kind == "setup":
                    all_setups = {"new_pair_momentum", "counter_trend_bounce", "trend_continuation", "dip_rebound", "volume_breakout", "uncategorized"}
                    if len(all_setups - set(blocked_s) - {name}) < MIN_OPEN_SETUPS:
                        notes.append("%s は不調だが、許可するsetupが%d未満になるためブロックせず" % (t, MIN_OPEN_SETUPS)); continue
                if best is None or s["avg_r"] < best[0]:
                    best = (s["avg_r"], kind, name, s, up)
        if best:
            _, kind, name, s, up = best
            changes.append({"kind": "entry", "param": "entry.blocked_" + ("setup_types" if kind == "setup" else "flags"),
                            "op": "add", "value": name, "before": list(blocked_s if kind == "setup" else blocked_f),
                            "reason": "n=%d 勝率%s(上限%s) 平均%+.2fR でブロック基準(n>=%d, 勝率<=%s, 平均R<=%.1f)を満たす → 探索枠のみ許可" % (
                                s["n"], pct(s["win"]), pct(up), s["avg_r"], MIN_N_ACT, pct(BLOCK_WIN_MAX), BLOCK_AVGR_MAX),
                            "evidence": {"n": s["n"], "win": round(s["win"], 3), "avg_r": round(s["avg_r"], 3), "wilson_upper": round(up, 3)}})
    # --- R3 exit tuning (one change max, cooldown, sample guard, bounded)
    last_exit = None
    for h in cfg.get("history", []):
        if any(c.get("kind") == "exit" for c in h.get("changes", [])):
            last_exit = h.get("date")
    cool_ok = True
    if last_exit and last_exit != "2026-12-14":
        try:
            cool_ok = (datetime.strptime(today, "%Y-%m-%d") - datetime.strptime(last_exit, "%Y-%m-%d")).days >= EXIT_COOLDOWN_DAYS
        except Exception:
            pass
    normal = [r for r in rows_epoch if not r["exploration"]]
    if len(normal) < MIN_N_EXIT:
        notes.append("Exit調整: 現config世代の通常取引 n=%d/%d のため据え置き" % (len(normal), MIN_N_EXIT))
    elif not cool_ok:
        notes.append("Exit調整: 直近変更(%s)から%d日未満のため据え置き(効果測定中)" % (last_exit, EXIT_COOLDOWN_DAYS))
    else:
        sl = [r for r in normal if r["exit_reason"] == "stop_loss"]
        tp1 = [r for r in normal if r.get("tp1_hit")]
        near = sum(1 for r in sl if classify_loss(r) == "near_tp1") / len(sl) if sl else 0.0
        inst = sum(1 for r in sl if classify_loss(r) == "instant") / len(sl) if sl else 0.0
        be_share = sum(1 for r in tp1 if r["exit_reason"] == "breakeven_stop") / len(tp1) if tp1 else 0.0
        s = st(normal)
        def mk(param, delta, why):
            lo, hi, step = BOUNDS[param]; b = float(ex[param]); a = round(min(hi, max(lo, b + delta)), 3)
            if a == b: return None
            return {"kind": "exit", "param": "exit." + param, "before": b, "after": a, "reason": why,
                    "evidence": {"n": len(normal), "sl_near_tp1_share": round(near, 3), "sl_instant_share": round(inst, 3), "be_share_of_tp1": round(be_share, 3), "avg_r": round(s["avg_r"], 3)}}
        c = None
        if sl and near >= 0.30:
            c = mk("tp1_mult", -0.1, "損切りの%s がTP1手前(MFE>=0.8×TP1)まで届いてから反転 → TP1を0.1近づける" % pct(near))
        if c is None and sl and inst >= 0.60 and s["avg_r"] < 0:
            c = mk("stop_scale", +0.1, "損切りの%s が即逆行(MFE<0.3R)で平均%+.2fR → 損切り幅を+0.1(サイズは縮小)" % (pct(inst), s["avg_r"]))
        if c is None and tp1 and len(tp1) >= 5 and be_share >= 0.70:
            c = mk("tp2_mult", -0.25, "TP1到達後の%s が建値止まりでTP2に届かない → TP2を0.25近づける" % pct(be_share))
        if c:
            changes.append(c)
        else:
            notes.append("Exit調整: 発動条件(TP1手前反転>=30%% / 即逆行>=60%%&赤字 / TP1後建値止まり>=70%%)に該当なし (TP1手前%s 即逆行%s BE止まり%s)" % (pct(near), pct(inst), pct(be_share)))
    return changes, notes

def apply_changes(cfg, changes, today):
    old = cfg["config_version"]
    for c in changes:
        if c["param"].startswith("entry.blocked_"):
            key = c["param"].split(".", 1)[1]
            lst = cfg["entry"][key]
            if c["op"] == "add" and c["value"] not in lst: lst.append(c["value"])
            if c["op"] == "remove" and c["value"] in lst: lst.remove(c["value"])
            c["after"] = list(lst)
        else:
            sec, key = c["param"].split(".", 1)
            cfg[sec][key] = c["after"]
    new = bump(old, any(c["kind"] == "exit" for c in changes))
    cfg["config_version"] = new
    cfg.setdefault("history", []).append({"date": today, "from": old, "to": new, "kind": "auto_daily_improve", "changes": changes})
    return old, new

def log_markdown(today, old, new, changes, summary_line, notes):
    with open(IMPROVE_LOG, "a", encoding="utf-8") as f:
        f.write("\n## %s  (config %s → %s)\n- %s\n" % (today, old, new, summary_line))
        if changes:
            for c in changes:
                f.write("- 変更: %s  %s → %s  | 理由: %s | 根拠: %s\n" % (c["param"], json.dumps(c.get("before"), ensure_ascii=False), json.dumps(c.get("after"), ensure_ascii=False), c["reason"], json.dumps(c.get("evidence"), ensure_ascii=False)))
        else:
            f.write("- 変更なし\n")
        for n in notes:
            f.write("- メモ: %s\n" % n)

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

def cycle_timestamps():
    """Cycle times from learn_runs.jsonl only (the GitHub Actions schedule has no loop.log or heartbeat)."""
    pts = []
    path = os.path.join(BASE, "learn_runs.jsonl")
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                a = (d.get("at") or "").replace(" JST", "")
                try:
                    pts.append(int(datetime.strptime(a[:16], "%Y-%m-%d %H:%M").replace(tzinfo=JST).timestamp()))
                except Exception:
                    pass
    except Exception:
        pass
    pts.sort()
    out = []
    for t in pts:
        if not out or t != out[-1]:
            out.append(t)
    return out

def loop_gaps(today, gap_min=60):
    """Gaps between consecutive learn_runs.jsonl timestamps longer than gap_min minutes.
    Returns (gaps, last_cycle_epoch). gaps: list of (start_epoch, end_epoch, ongoing).
    An open gap runs from the last cycle to now when that wait already exceeds gap_min."""
    pts = cycle_timestamps()
    now = int(datetime.now(JST).timestamp())
    gaps = []
    for a, b in zip(pts, pts[1:]):
        if b - a > gap_min * 60:
            gaps.append((a, b, False))
    if pts and now - pts[-1] > gap_min * 60:
        gaps.append((pts[-1], now, True))
    return gaps, (pts[-1] if pts else None)

def gap_report(today):
    """Downtime lines: gaps >60 min between cycle timestamps, overlapping [today-1 00:00, now], plus total stopped time."""
    out = []
    try:
        gaps, last = loop_gaps(today)
    except Exception as e:
        return ["[ループ稼働] 停止検知の計算に失敗: %s" % e]
    day0 = int(datetime.strptime(today, "%Y-%m-%d").replace(tzinfo=JST).timestamp())
    win0 = day0 - 86400
    now = int(datetime.now(JST).timestamp())
    fmt = lambda t: datetime.fromtimestamp(t, JST).strftime("%m/%d %H:%M")
    hm = lambda s: "%d時間%02d分" % (s // 3600, (s % 3600) // 60)
    rel = [(a, b, o) for a, b, o in gaps if b >= win0 and a <= now]
    today_down = 0
    win_down = 0
    for a, b, o in rel:
        today_down += max(0, min(b, now) - max(a, day0))
        win_down += max(0, min(b, now) - max(a, win0))
    head = "[ループ稼働] 出典: learn_runs.jsonl の連続サイクル時刻（間隔60分超を停止）"
    if last:
        head += " / 最終サイクル %s（%s前）" % (fmt(last), hm(max(0, now - last)))
    else:
        head += " / サイクル記録なし"
    out.append(head)
    if not rel:
        out.append("  停止(60分超サイクルなし): なし（前日0時以降）")
        out.append("  停止時間合計: 本日 0時間00分 / 前日0時から 0時間00分")
    else:
        out.append("  停止(60分超サイクルなし) %d回: " % len(rel) + " / ".join(
            "%s〜%s %s%s" % (fmt(a), fmt(b), hm(b - a), "(継続中)" if o else "") for a, b, o in rel))
        out.append("  停止時間合計: 本日 %s / 前日0時から %s" % (hm(today_down), hm(win_down)))
    return out

def write_daily_report(today, text):
    """Dated markdown report with the same body daily_improve prints."""
    os.makedirs(REPORTS_DIR, exist_ok=True)
    path = os.path.join(REPORTS_DIR, today + ".md")
    body = "# 日次レポート %s\n\nペーパー専用（実資金ゼロ）。本文は `daily_improve.py` の標準出力と同一。\n\n%s\n" % (today, text)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(body)
    os.replace(tmp, path)
    return path

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--date"); ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    today = a.date or datetime.now(JST).strftime("%Y-%m-%d")
    cfg = load_json(CONFIG_PATH)
    if not cfg:
        print("learn_config.json が読めないため終了"); return 1
    rows = read_trades(); led = load_json(LEDGER, {}) or {}
    ver = cfg["config_version"]; epoch = ver.split(".")[0]
    day = [r for r in rows if r["cd"] == today]
    cum = rows
    ep = [r for r in rows if r["epoch"] == epoch]
    sd, sc, se = st(day), st(cum), st(ep)
    out = []
    P = out.append
    P("=== 日次改善レポート %s（ペーパー専用・実資金ゼロ / 適用中 config %s）===" % (today, ver))
    def line(label, s):
        if not s["n"]: return "%s: 決済なし" % label
        c = "" if s["cost"] is None else " / コスト合計 %s円(%d件分)" % (format(round(s["cost"]), ","), s["n_cost"])
        return "%s: %d件 勝率(コスト込) %s・生勝率 %s・平均 %+.2fR・損益 %+d円%s" % (label, s["n"], pct(s["win"]), pct(s["raw_win"]), s["avg_r"], round(s["pnl"]), c)
    ot, oy, ct, cy, ylab = day_counts(led, rows, today)
    nr, no_, ne, n429 = run_stats(today)
    for gl in gap_report(today): P(gl)
    P("[取引数] 新規約定: 本日 %d件 / 前日(%s) %d件 ・ 決済: 本日 %d件 / 前日 %d件 ・ 本日のサイクル実行 %d回(新規計%d件, HTTPエラー%d, 429=%d)" % (ot, ylab, oy, ct, cy, nr, no_, ne, n429))
    P("[成績] " + line("本日", sd)); P("       " + line("累計", sc)); P("       " + line("現世代(%s系)" % epoch, se))
    byv = {}
    for r in rows: byv.setdefault(r["ver"], []).append(r)
    P("[config別] " + " | ".join("%s: n=%d 勝率%s(生%s) 平均%+.2fR" % (v, st(rs)["n"], pct(st(rs)["win"]), pct(st(rs)["raw_win"]), st(rs)["avg_r"]) for v, rs in sorted(byv.items())))
    exp = [r for r in ep if r["exploration"]]; nor = [r for r in ep if not r["exploration"]]
    if exp:
        P("[探索枠 vs 通常(現世代)] 探索 n=%d 勝率%s 平均%+.2fR / 通常 n=%d 勝率%s 平均%+.2fR" % (len(exp), pct(st(exp)["win"]), st(exp)["avg_r"], len(nor), pct(st(nor)["win"]), st(nor)["avg_r"]))
    # ---- bad points
    P("\n【本日の悪かった点】")
    if not day:
        P("- 本日の決済なし（分析はデータ蓄積待ち）")
    else:
        sl = [r for r in day if r["exit_reason"] == "stop_loss"]
        reasons = {}
        for r in sl: reasons.setdefault(classify_loss(r), []).append(r)
        P("- 決済内訳: " + " / ".join("%s %d件" % (k, sum(1 for r in day if r["exit_reason"] == k)) for k in ("stop_loss", "breakeven_stop", "tp2", "timeout_48h")))
        worst = sorted(day, key=lambda r: r["result_r"])[:2]
        P("- 最大損失: " + ", ".join("%s %s %+.2fR(%+d円)" % (r["token"], r["setup_type"], r["result_r"], round(r["realized_pnl_jpy"])) for r in worst))
        if sd["cost"] is not None and sd["n_cost"]:
            P("- コスト負け: 生の損益に対しコストが %s円。生勝率%s→コスト込み%s の差分がコストによる反転" % (format(round(sd["cost"]), ","), pct(sd["raw_win"]), pct(sd["win"])))
        for t, rs in sorted(group_by_tag(day).items(), key=lambda kv: st(kv[1])["avg_r"])[:3]:
            s = st(rs)
            if s["n"] >= 3 and s["avg_r"] < 0: P("- 本日不調: %s n=%d 勝率%s 平均%+.2fR" % (t, s["n"], pct(s["win"]), s["avg_r"]))
    P("- 累計の悪いパターン(n>=%d): " % MIN_N_REPORT + (" / ".join("%s n=%d 勝率%s 平均%+.2fR%s" % (t, st(rs)["n"], pct(st(rs)["win"]), st(rs)["avg_r"], "" if st(rs)["n"] >= MIN_N_ACT else "(要n>=%d)" % MIN_N_ACT)
          for t, rs in sorted(((t, rs) for t, rs in group_by_tag(ep).items() if len(rs) >= MIN_N_REPORT), key=lambda kv: st(kv[1])["avg_r"])[:3]) or "該当なし"))
    # ---- loss-reason classification + winner commonalities (report only)
    posmap = {p["trade_id"]: p for p in led.get("positions", [])}
    an_rows = [r for r in rows if r["ver"] != "v0"]
    an_label = "v1以降の取引"
    if len(an_rows) < 40:
        an_rows, an_label = rows, "全取引(v0含む; 出口ルールが異なるため参考)"
    P("\n【負けの理由分類】")
    if day:
        nl, parts = loss_breakdown(day)
        P("- 本日(負け%d件): " % nl + (" / ".join(parts) if parts else "負けなし"))
    nl, parts = loss_breakdown(an_rows)
    P("- 累計[%s](負け%d件): " % (an_label, nl) + (" / ".join(parts) if parts else "負けなし"))
    P("\n【勝ちトレードの共通点】(%s n=%d, 勝ち=コスト込みプラス)" % (an_label, len(an_rows)))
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
    # ---- improvements
    P("\n【改善できる点】")
    good = sorted(((t, rs) for t, rs in group_by_tag(ep).items() if len(rs) >= MIN_N_REPORT), key=lambda kv: -st(kv[1])["avg_r"])[:3]
    P("- 現世代の良いパターン: " + (" / ".join("%s n=%d 勝率%s 平均%+.2fR" % (t, st(rs)["n"], pct(st(rs)["win"]), st(rs)["avg_r"]) for t, rs in good) or "サンプル不足"))
    sl_all = [r for r in ep if r["exit_reason"] == "stop_loss"]
    if sl_all:
        cnt = {}
        for r in sl_all: cnt[classify_loss(r)] = cnt.get(classify_loss(r), 0) + 1
        P("- 現世代の損切り内訳: " + " / ".join("%s %d" % (LOSS_JA[k].split("(")[0], v) for k, v in sorted(cnt.items(), key=lambda kv: -kv[1])) + "  → TP1距離・入口フィルタ・サイズ調整の優先度の根拠")
    if se["n"] and se["be_win"] is not None:
        P("- 損益分岐勝率(現世代の平均勝ちR %+.2f / 負けR %+.2f): %s。実際は %s" % (se["avg_win_r"], se["avg_loss_r"], pct(se["be_win"]), pct(se["win"])))
    # ---- decisions
    changes, notes = decide_changes(cfg, [r for r in rows if r["ver"] != "v0"], ep, today)
    applied = False
    already = cfg.get("last_improve_date") == today
    old = new = ver
    P("\n【翌日への反映内容】")
    if already:
        P("- 本日分の自動調整は適用済み(再実行のため変更なし)。直近の履歴: " + (", ".join("%s→%s" % (h["from"], h["to"]) for h in cfg.get("history", [])[-2:]) or "なし"))
    elif a.dry:
        P("- [DRY-RUN] 以下を適用予定(実際には書き込まない)")
    if not already:
        if changes:
            for c in changes:
                P("- 変更 %s: %s → %s ／ %s" % (c["param"], json.dumps(c.get("before"), ensure_ascii=False), json.dumps(c.get("after", c.get("value")), ensure_ascii=False) if c.get("op") is None else ("%s %s" % (c["op"], c["value"])), c["reason"]))
            if not a.dry:
                old, new = apply_changes(cfg, changes, today)
                cfg["last_improve_date"] = today
                save_json_atomic(CONFIG_PATH, cfg); applied = True
                P("- → config %s → %s を保存（次回サイクルから反映。以降の取引に config_version=%s が付与）" % (old, new, new))
        else:
            P("- 自動変更なし（サンプル/条件ガード未達）。config %s のまま継続" % ver)
            if not a.dry:
                cfg["last_improve_date"] = today; save_json_atomic(CONFIG_PATH, cfg)
        for n in notes: P("- 注: " + n)
    e = cfg["entry"]; x = cfg["exit"]
    lim = cfg.get("limits") or {}
    P("- 現在の設定: ブロックsetup=%s / ブロックflag=%s / 探索枠<=%s・1回%d件・%.1fR / TP1=%.1f×stop%%(%.0f%%売り) TP2=%.1f× stop_scale=%.2f / プール上限%.1f%% / 同時保有上限%d・1回新規%d" % (
        ",".join(e["blocked_setup_types"]) or "なし", ",".join(e["blocked_flags"]) or "なし", pct(cfg["exploration"]["max_share"]), cfg["exploration"]["max_per_run"],
        cfg["exploration"]["risk_mult"], x["tp1_mult"], x["tp1_fraction"] * 100, x["tp2_mult"], x["stop_scale"], e["pool_cap_pct"] * 100,
        int(lim.get("max_open_positions", 0)), int(lim.get("max_new_per_run", 0))))
    # ---- target progress
    P("\n【勝率85%目標までの進捗（コスト込み基準）】")
    last30 = st(sorted(rows, key=lambda r: r.get("closed_at_jst", ""))[-30:])
    P("- 勝率(コスト込): 本日 %s / 現世代 %s / 直近30件 %s / 累計 %s → 目標85%%まで 現世代で %.0fpt 不足" % (
        pct(sd["win"]) if sd["n"] else "-", pct(se["win"]) if se["n"] else "-", pct(last30["win"]) if last30["n"] else "-", pct(sc["win"]) if sc["n"] else "-", (TARGET_WIN - se["win"]) * 100 if se["n"] else 0))
    if not se["n"]:
        out[-1] = out[-1].replace("現世代で 0pt 不足", "現世代データなし")
    P("- 期待値(現世代): " + ("平均 %+.2fR/件" % se["avg_r"] if se["n"] else "データなし") + "。勝率だけ上げても平均Rが負なら意味がないため、勝率と平均Rを併記して追跡")
    if se["exp_r_at_target"] is not None:
        P("- 参考: 現世代の勝ちR/負けRの大きさのまま勝率85%%に到達した場合の期待値は %+.2fR/件（勝率を作るのは「価格が先にTP1へ届く確率」であり、設定だけでは作れない）" % se["exp_r_at_target"])
    cp = [r["cost_pct_notional"] for r in ep if r.get("cost_pct_notional") is not None]
    if cp:
        P("- 往復コスト(手数料+スリッページ+tx)は想定元本の平均 %.1f%%。TP1がこれより近いと「TP到達でも負け」になるため、TP1短縮による勝率向上には下限がある" % (sum(cp) / len(cp)))
    P("- 目安: 値動きがランダムなら TP1到達確率≈損切幅/(TP1幅+損切幅)。85%に必要な TP1幅/損切幅 ≈ 0.18。損切幅10%ならTP1は+1.8%で、コストより小さい → 85%にはエッジ(優位性)の発見が必須")
    P("(AI呼び出し0 / 実発注なし)")
    text = "\n".join(out)
    print(text)
    report_path = write_daily_report(today, text)
    print("[report] %s" % report_path)
    if applied:
        summary = "本日 n=%d 勝率%s(生%s) 平均%+.2fR / 現世代 n=%d 勝率%s 平均%+.2fR / 累計 n=%d 勝率%s" % (sd["n"], pct(sd["win"]), pct(sd["raw_win"]), sd["avg_r"], se["n"], pct(se["win"]), se["avg_r"], sc["n"], pct(sc["win"]))
        log_markdown(today, old, new, changes, summary, notes)
    elif not already and not a.dry:
        summary = "本日 n=%d 勝率%s(生%s) 平均%+.2fR / 現世代 n=%d 勝率%s 平均%+.2fR / 累計 n=%d 勝率%s" % (sd["n"], pct(sd["win"]), pct(sd["raw_win"]), sd["avg_r"], se["n"], pct(se["win"]), se["avg_r"], sc["n"], pct(sc["win"]))
        log_markdown(today, ver, ver, [], summary, notes)
    return 0

if __name__ == "__main__":
    sys.exit(main())
