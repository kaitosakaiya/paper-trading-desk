
import re,sys
src=open('/workspace/paper-trading/run_learn_cycle_backup_20261214.py',encoding='utf-8').read()
def rep(old,new,count=1):
    global src
    assert src.count(old)==count,(old[:60],src.count(old))
    src=src.replace(old,new)
def between(a,b,new):
    global src
    i=src.index(a); j=src.index(b,i)
    src=src[:i]+new+src[j:]

# ---- header / constants / config
between('BASE = "/workspace/paper-trading"','def now_ts():','''BASE = os.environ.get("PAPER_BASE", "/workspace/paper-trading")
LEDGER = f"{BASE}/ledger.json"
FX_CACHE = f"{BASE}/fx_cache.json"
SUMMARY = f"{BASE}/learn_summary.json"
RUNLOG = f"{BASE}/learn_runs.jsonl"
LOCK = f"{BASE}/.learn.lock"
CONFIG_PATH = f"{BASE}/learn_config.json"
TRADES_LEARN = os.environ.get("PAPER_TRADES", "/workspace/paper-desk/exit-logger/trades_learn.jsonl")

JST = timezone(timedelta(hours=9))
# ---- legacy (v0) cost constants: kept ONLY for positions opened before learn_config.json existed
FEE = 0.0025
STOP_SLIP = 0.03
BE_STOP_SLIP = 0.01
TP_SLIP = 0.005
UA = {"User-Agent": "Mozilla/5.0 (paper-trading-learn/1.1)", "Accept": "application/json"}
STATS = {"http": 0, "http_err": 0}

# ---- tunable rules live in learn_config.json (edited by daily_improve.py). Safety checks stay in code.
DEFAULT_CFG = {
    "config_version": "v1",
    "entry": {"min_liq": 30000.0, "min_vol_h1": 2000.0, "max_abs_h1_pct": 1000.0,
              "blocked_setup_types": ["counter_trend_bounce", "volume_breakout"],
              "blocked_flags": ["falling_24h", "rugcheck_unverified"],
              "flag_penalties": {"falling_24h": 0.8, "high_volatility": 0.8, "buy_sell_skew": 0.8, "low_1h_vol": 0.8},
              "setup_bonus": {}, "cooldown_hours": 6, "max_per_setup": 2,
              "pool_cap_pct": 0.01, "min_risk_ratio": 0.05},
    "exploration": {"enabled": True, "max_share": 0.20, "share_window": 40, "max_per_run": 1, "risk_mult": 0.5},
    "exit": {"tp1_mult": 1.0, "tp1_fraction": 0.8, "tp2_mult": 2.0, "stop_scale": 1.25,
             "stop_pct_min": 6.0, "stop_pct_max": 20.0, "timeout_hours": 48},
    "costs": {"fee_per_side": 0.0025, "tx_cost_usd": 0.5, "impact_mult": 2.0, "entry_base_slip": 0.004,
              "tp_base_slip": 0.004, "stop_base_slip": 0.015, "be_base_slip": 0.008, "timeout_base_slip": 0.006,
              "max_slip": 0.25},
    "sanity": {"max_price_dev": 0.4, "max_candle_age_h": 6, "max_checks_per_run": 12},
    "history": [],
}
def _merge(d, o):
    for k, v in (o or {}).items():
        if isinstance(v, dict) and isinstance(d.get(k), dict): _merge(d[k], v)
        else: d[k] = v
    return d
def load_cfg():
    import copy
    cfg = copy.deepcopy(DEFAULT_CFG)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            _merge(cfg, json.load(f))
    except Exception:
        cfg["_config_fallback"] = True
    # hard bounds so a bad edit can never weaken safety
    x = cfg["exit"]
    x["tp1_fraction"] = min(0.9, max(0.3, float(x["tp1_fraction"])))
    x["stop_pct_max"] = min(30.0, float(x["stop_pct_max"]))
    x["tp1_mult"] = max(0.2, float(x["tp1_mult"]))
    x["tp2_mult"] = max(x["tp1_mult"] + 0.25, float(x["tp2_mult"]))
    cfg["exploration"]["max_share"] = min(0.3, float(cfg["exploration"]["max_share"]))
    return cfg
CFG = load_cfg()
CONFIG_VERSION = CFG["config_version"]
MIN_LIQ = float(CFG["entry"]["min_liq"])
MIN_VOL_H1 = float(CFG["entry"]["min_vol_h1"])
COOLDOWN_SEC = float(CFG["entry"]["cooldown_hours"]) * 3600
MAX_PER_SETUP = int(CFG["entry"]["max_per_setup"])
EXCLUDED_SYMBOLS = {"MIM", "SOL", "WSOL", "USDC", "USDT", "USDS", "PYUSD", "JITOSOL", "MSOL", "BSOL", "WBTC", "WETH", "JUPSOL"}
EXCLUDED_MINTS = set()


''')

# ---- apply_sale: per-position fee/tx + raw tracking
between('def sell_fill(spot, slip):','def lesson_for','''def sell_fill(spot, slip):
    return spot * (1 - slip)

def apply_sale(pos, qty, spot, slip, fx):
    fill = sell_fill(spot, slip)
    gross = qty * fill * fx
    fee = gross * pos.get("fee_rate", FEE)
    net = gross - fee - pos.get("tx_cost_usd", 0.0) * fx
    pos["remaining_qty"] = round(pos["remaining_qty"] - qty, 8)
    pos["proceeds_jpy"] = round(pos.get("proceeds_jpy", 0.0) + net, 2)
    pos["raw_proceeds_usd"] = pos.get("raw_proceeds_usd", 0.0) + qty * spot
    return fill, net

def pos_params(pos):
    s = pos.get("slips") or {}
    return {"tp": s.get("tp", TP_SLIP), "stop": s.get("stop", STOP_SLIP), "be": s.get("be", BE_STOP_SLIP),
            "to": s.get("to", BE_STOP_SLIP), "frac": pos.get("tp1_fraction", 0.5),
            "timeout": pos.get("timeout_sec", 48 * 3600)}

''')

# ---- close_position record extensions
rep('''    rec = {
        "trade_id": pos["trade_id"],''','''    raw_pnl = None
    if "raw_cost_usd" in pos:
        raw_pnl = round((pos.get("raw_proceeds_usd", 0.0) - pos["raw_cost_usd"]) * fx, 2)
    raw_r = round(raw_pnl / risk, 3) if (raw_pnl is not None and risk) else None
    notional_jpy = pos.get("notional_usd", 0.0) * pos.get("usdjpy_at_entry", fx)
    rec = {
        "config_version": pos.get("config_version", "v0"), "exploration": bool(pos.get("exploration")),
        "explore_reason": pos.get("explore_reason"),
        "raw_pnl_jpy": raw_pnl, "raw_result_r": raw_r,
        "cost_jpy": round(raw_pnl - pnl, 2) if raw_pnl is not None else None,
        "cost_pct_notional": round((raw_pnl - pnl) / notional_jpy * 100, 2) if (raw_pnl is not None and notional_jpy) else None,
        "tp1_r": pos.get("tp1_r"), "stop_pct": pos.get("stop_pct"), "pool_liquidity_usd": pos.get("pool_liquidity_usd"),
        "trade_id": pos["trade_id"],''')

# ---- run_exits: per-position params
rep('''        R = pos["entry_fill_price_usd"] - pos["initial_stop_usd"]
        done = False''','''        R = pos["entry_fill_price_usd"] - pos["initial_stop_usd"]
        pp = pos_params(pos)
        done = False''')
rep('apply_sale(pos, pos["remaining_qty"], spot, STOP_SLIP, fx)','apply_sale(pos, pos["remaining_qty"], spot, pp["stop"], fx)')
rep('q = round(pos["qty"] * 0.5, 8)','q = round(pos["qty"] * pp["frac"], 8)')
rep('apply_sale(pos, q, pos["tp1_usd"], TP_SLIP, fx)','apply_sale(pos, q, pos["tp1_usd"], pp["tp"], fx)')
rep('apply_sale(pos, pos["remaining_qty"], spot, BE_STOP_SLIP, fx)','apply_sale(pos, pos["remaining_qty"], spot, pp["be"], fx)')
rep('apply_sale(pos, pos["remaining_qty"], pos["tp2_usd"], TP_SLIP, fx)','apply_sale(pos, pos["remaining_qty"], pos["tp2_usd"], pp["tp"], fx)')
rep('if cts - pos["opened_at_ts"] >= TIMEOUT_SEC:','if cts - pos["opened_at_ts"] >= pp["timeout"]:')
rep('apply_sale(pos, pos["remaining_qty"], c, BE_STOP_SLIP, fx)','apply_sale(pos, pos["remaining_qty"], c, pp["to"], fx)')
rep('if not samples and now_ts() - pos["opened_at_ts"] >= TIMEOUT_SEC:','if not samples and now_ts() - pos["opened_at_ts"] >= pp["timeout"]:')
rep('pos["remaining_qty"] * pos["last_close_usd"] * fx * (1 - FEE)','pos["remaining_qty"] * pos["last_close_usd"] * fx * (1 - pos.get("fee_rate", FEE))')

# ---- classify: config penalties
rep('''    score = (min(vol_ratio, 5) * 2 + max(-5, min(h1, 15)) * 0.3 + math.log10(max(liq, 1) / MIN_LIQ) * 2
             + (1 if buys > sells else -0.5) - 0.8 * len([f for f in flags if f in ("falling_24h", "high_volatility", "buy_sell_skew", "low_1h_vol")]))''','''    pen = CFG["entry"]["flag_penalties"]
    score = (min(vol_ratio, 5) * 2 + max(-5, min(h1, 15)) * 0.3 + math.log10(max(liq, 1) / MIN_LIQ) * 2
             + (1 if buys > sells else -0.5) - sum(float(pen.get(f, 0.0)) for f in flags)
             + float(CFG["entry"]["setup_bonus"].get(setup or "", 0.0)))''')

# ---- scan_and_pick (replace)
between('def scan_and_pick(ledger, slots):','# ---------------------------------------------------------------- Step C','''def price_sanity(c):
    """Safety: DexScreener spot must agree with GeckoTerminal 15m OHLC (data-glitch guard) and OHLC must exist
    (15m OHLC is required for TP/SL simulation). Returns (ok, reason)."""
    p = c["pair"]
    spot = fnum(p.get("priceUsd"))
    url = ("https://api.geckoterminal.com/api/v2/networks/solana/pools/%s/ohlcv/minute?aggregate=15&limit=8&currency=usd&token=%s"
           % (p.get("pairAddress"), c["mint"]))
    try:
        d = http_json(url, retries=0)
        lst = sorted(d["data"]["attributes"]["ohlcv_list"], key=lambda x: x[0])
    except Exception:
        return False, "no_ohlcv"
    finally:
        time.sleep(2.3)
    if not lst:
        return False, "no_ohlcv"
    last = lst[-1]
    if now_ts() - int(last[0]) > CFG["sanity"]["max_candle_age_h"] * 3600:
        return False, "stale_ohlcv"
    cl = float(last[4])
    if cl <= 0 or spot <= 0:
        return False, "no_ohlcv"
    dev = max(spot / cl, cl / spot)
    if dev > 1 + float(CFG["sanity"]["max_price_dev"]):
        return False, "price_mismatch"
    return True, None

def blocked_reason(c):
    e = CFG["entry"]
    if c["setup"] in e["blocked_setup_types"]:
        return "setup:" + c["setup"]
    for f in c["flags"]:
        if f in e["blocked_flags"]:
            return "flag:" + f
    return None

def explore_allowance(ledger):
    ex = CFG["exploration"]
    if not ex.get("enabled"):
        return 0
    recent = sorted(ledger["positions"], key=lambda p: p.get("opened_at_ts", 0))[-int(ex["share_window"]):]
    t = len(recent); e = sum(1 for p in recent if p.get("exploration"))
    n = 0
    while n < int(ex["max_per_run"]) and (e + n + 1) / (t + n + 1) <= float(ex["max_share"]):
        n += 1
    return n

def scan_and_pick(ledger, slots):
    open_mints = {p["mint"] for p in ledger["positions"] if p.get("status") == "OPEN"}
    recent = {p["mint"] for p in ledger["positions"] if p.get("status") == "CLOSED" and now_ts() - p.get("closed_at_ts", 0) < COOLDOWN_SEC}
    mints = [m for m in collect_candidates() if m not in open_mints and m not in recent and m not in EXCLUDED_MINTS]
    pairs = fetch_pairs(mints)
    cands = []
    rej = {"liq": 0, "vol": 0, "symbol": 0, "no_setup": 0, "no_price": 0, "max_h1": 0, "price_mismatch": 0,
           "no_ohlcv": 0, "stale_ohlcv": 0, "blocked_to_explore": 0}
    for m, p in pairs.items():
        sym = ((p.get("baseToken") or {}).get("symbol") or "").upper()
        if sym in EXCLUDED_SYMBOLS: rej["symbol"] += 1; continue
        if fnum(p.get("priceUsd")) <= 0: rej["no_price"] += 1; continue
        c = classify(p)
        if c["liq"] < MIN_LIQ: rej["liq"] += 1; continue
        if c["v1"] < MIN_VOL_H1: rej["vol"] += 1; continue
        if not c["setup"]: rej["no_setup"] += 1; continue
        if abs(c["h1"]) > CFG["entry"]["max_abs_h1_pct"]: rej["max_h1"] += 1; continue
        c.update(mint=m, pair=p)
        c["block"] = blocked_reason(c)
        cands.append(c)
    cands.sort(key=lambda x: -x["score"])
    explo = [c for c in cands if c["block"]]
    normal = [c for c in cands if not c["block"]]
    rej["blocked_to_explore"] = len(explo)
    picked, per_setup = [], {}
    st = {"rug_scam": 0, "rug_unv": 0, "checks": 0}
    max_checks = int(CFG["sanity"]["max_checks_per_run"])
    def try_add(c, is_explore):
        status, why = rugcheck(c["mint"])        # SAFETY (unchanged): honeypot / mint / freeze / rugged
        time.sleep(0.4)
        if status == "scam":
            st["rug_scam"] += 1; return False
        if status == "unverified":
            c["flags"].append("rugcheck_unverified"); st["rug_unv"] += 1
            if "rugcheck_unverified" in CFG["entry"]["blocked_flags"] and not is_explore:
                return False                      # becomes an exploration-only pattern
        if st["checks"] >= max_checks:
            return False
        st["checks"] += 1
        ok, why = price_sanity(c)                # SAFETY (new): price glitch / OHLC availability
        if not ok:
            rej[why] += 1; return False
        c["exploration"] = is_explore
        c["explore_reason"] = c.get("block") or ("flag:rugcheck_unverified" if is_explore and "rugcheck_unverified" in c["flags"] and "rugcheck_unverified" in CFG["entry"]["blocked_flags"] else None)
        picked.append(c)
        per_setup[c["setup"]] = per_setup.get(c["setup"], 0) + 1
        return True
    allow = explore_allowance(ledger)
    n_exp = 0
    for c in explo:                              # phase 1: capped exploration share of blocked patterns
        if n_exp >= allow or len(picked) >= slots:
            break
        if try_add(c, True): n_exp += 1
    for c in normal:                             # phase 2: normal entries
        if len(picked) >= slots:
            break
        if per_setup.get(c["setup"], 0) >= MAX_PER_SETUP:
            continue
        try_add(c, False)
    return picked, {"scanned_mints": len(mints), "pairs_found": len(pairs), "passed_filters": len(cands),
                    "rejected": rej, "rugcheck_scam": st["rug_scam"], "rugcheck_unverified": st["rug_unv"],
                    "explore_allowed": allow, "explore_picked": n_exp, "config_version": CONFIG_VERSION}

''')

# ---- open_position (replace)
between('def open_position(ledger, c, fx, seq):','# ---------------------------------------------------------------- Step D','''def slip_for(base, notional_usd, liq):
    C = CFG["costs"]
    return min(float(C["max_slip"]), float(base) + float(C["impact_mult"]) * notional_usd / max(liq, 1.0))

def open_position(ledger, c, fx, seq):
    p = c["pair"]; C = CFG["costs"]; X = CFG["exit"]
    spot = fnum(p.get("priceUsd"))
    sym = (p.get("baseToken") or {}).get("symbol") or "?"
    quote = (p.get("quoteToken") or {}).get("symbol") or "?"
    pool = p.get("pairAddress")
    stop_pct = max(6.0, min(15.0, max(abs(c["h1"]) * 0.8, abs(c["h6"]) * 0.4, abs(c["h24"]) * 0.2)))   # legacy base distance
    stop_pct = max(float(X["stop_pct_min"]), min(float(X["stop_pct_max"]), stop_pct * float(X["stop_scale"]))) / 100.0
    stop = spot * (1 - stop_pct)
    tp1 = spot * (1 + float(X["tp1_mult"]) * stop_pct)
    tp2 = spot * (1 + float(X["tp2_mult"]) * stop_pct)
    fee, tx = float(C["fee_per_side"]), float(C["tx_cost_usd"])
    is_exp = bool(c.get("exploration"))
    target_risk = ledger["unit_risk_jpy"] * (0.5 if "rugcheck_unverified" in c["flags"] else 1.0) \\
        * (float(CFG["exploration"]["risk_mult"]) if is_exp else 1.0)
    cap_notional = float(CFG["entry"]["pool_cap_pct"]) * c["liq"]
    N = min(500.0, cap_notional)
    for _ in range(6):   # size so that a full stop-out costs ~target risk INCLUDING impact-scaled slippage
        fill = spot * (1 + slip_for(C["entry_base_slip"], N, c["liq"]))
        s_stop = slip_for(C["stop_base_slip"], N, c["liq"])
        loss_tok = fill * (1 + fee) - stop * (1 - s_stop) * (1 - fee)
        qty = max(0.0, (target_risk / fx - 2 * tx)) / loss_tok
        N = qty * fill * (1 + fee)
    capped = False
    if N > cap_notional:
        capped = True; N = cap_notional
        for _ in range(4):
            fill = spot * (1 + slip_for(C["entry_base_slip"], N, c["liq"]))
            qty = N / (fill * (1 + fee))
        s_stop = slip_for(C["stop_base_slip"], N, c["liq"])
        loss_tok = fill * (1 + fee) - stop * (1 - s_stop) * (1 - fee)
    risk_jpy = (qty * loss_tok + 2 * tx) * fx
    if risk_jpy < target_risk * float(CFG["entry"]["min_risk_ratio"]):
        return None, "risk_too_small_after_pool_cap"
    cost_jpy = (qty * fill * (1 + fee) + tx) * fx
    if cost_jpy > ledger["cash_jpy"]:
        return None, "insufficient_cash"
    day = jst_date()
    if ledger["daily_pnl"].get(day, 0.0) <= -ledger["daily_loss_limit_jpy"]:
        return None, "daily_loss_limit"
    ts = now_ts()
    tid = "L%s-%s-%02d" % (datetime.fromtimestamp(ts, JST).strftime("%Y%m%d%H%M"), "".join(ch for ch in sym if ch.isalnum())[:8].upper(), seq)
    tp1_r = (tp1 - fill) / (fill - stop) if fill > stop else None
    pos = {
        "position_id": "POS-" + tid, "trade_id": tid, "status": "OPEN", "mode": "paper",
        "config_version": CONFIG_VERSION, "exploration": is_exp, "explore_reason": c.get("explore_reason") if is_exp else None,
        "cost_model": "impact_v1", "fee_rate": fee, "tx_cost_usd": tx,
        "slips": {"entry": round(fill / spot - 1, 5), "tp": round(slip_for(C["tp_base_slip"], N, c["liq"]), 5),
                  "stop": round(s_stop, 5), "be": round(slip_for(C["be_base_slip"], N, c["liq"]), 5),
                  "to": round(slip_for(C["timeout_base_slip"], N, c["liq"]), 5)},
        "tp1_fraction": float(X["tp1_fraction"]), "timeout_sec": float(X["timeout_hours"]) * 3600,
        "tp1_r": round(tp1_r, 3) if tp1_r else None, "raw_cost_usd": qty * spot, "raw_proceeds_usd": 0.0,
        "opened_at_ts": ts, "opened_at_jst": jst_str(ts), "chain": "solana",
        "pair": "%s/%s" % (sym, quote), "token": sym, "mint": c["mint"], "pool": pool,
        "dex": p.get("dexId"), "side": "long",
        "setup_type": c["setup"], "skeptic_flags": sorted(set(c["flags"])),
        "qty": round(qty, 6), "remaining_qty": round(qty, 6),
        "spot_price_at_fill_usd": spot, "entry_fill_price_usd": fill,
        "stop_usd": stop, "initial_stop_usd": stop, "stop_is_breakeven": False,
        "tp1_usd": tp1, "tp2_usd": tp2, "tp1_hit": False,
        "stop_pct": round(stop_pct * 100, 2),
        "cost_basis_jpy": round(cost_jpy, 2), "proceeds_jpy": 0.0,
        "risk_jpy": round(risk_jpy, 2), "target_risk_jpy": target_risk, "size_capped_by_pool": capped,
        "notional_usd": round(qty * fill * (1 + fee), 2), "pool_liquidity_usd": c["liq"],
        "usdjpy_at_entry": fx, "mfe_r": 0.0, "mae_r": 0.0,
        "entry_context": {"h1": c["h1"], "h6": c["h6"], "h24": c["h24"], "vol_ratio_1h": round(c["vol_ratio"], 2),
                          "age_h": round(c["age_h"], 1), "score": round(c["score"], 2)},
        "last_checked_ts": math.ceil(ts / 900) * 900, "last_checked_at": jst_str(ts),
    }
    ledger["positions"].append(pos)
    ledger["cash_jpy"] = round(ledger["cash_jpy"] - cost_jpy, 2)
    ledger.setdefault("trades", []).append({"type": "OPEN", "trade_id": tid, "at": pos["opened_at_jst"],
                                            "token": sym, "setup_type": c["setup"], "risk_jpy": pos["risk_jpy"],
                                            "config_version": CONFIG_VERSION, "exploration": is_exp})
    return pos, None

''')

# ---- summary: raw win + by version
rep('''    return {"n": n, "wins": w, "losses": n - w, "win_rate": round(w / n, 3) if n else 0.0,''','''    rw = [r for r in rows if r.get("raw_pnl_jpy") is not None]
    return {"n": n, "wins": w, "losses": n - w, "win_rate": round(w / n, 3) if n else 0.0,
            "raw_win_rate": round(sum(1 for r in rw if r["raw_pnl_jpy"] > 0) / len(rw), 3) if rw else None,''')
rep('''    by_setup, by_flag = {}, {}
    for r in rows:''','''    by_setup, by_flag, by_ver = {}, {}, {}
    for r in rows:
        by_ver.setdefault(r.get("config_version", "v0"), []).append(r)''')
rep('''         "by_skeptic_flag": {k: agg(v) for k, v in by_flag.items()},''','''         "by_skeptic_flag": {k: agg(v) for k, v in by_flag.items()},
         "by_config_version": {k: agg(v) for k, v in by_ver.items()}, "config_version_in_effect": CONFIG_VERSION,''')
# main print
rep('''    print("=== ペーパー学習サイクル %s (USD/JPY %.2f / ペーパー専用・実発注なし) ===" % (run_info["at"], fx))''','''    print("=== ペーパー学習サイクル %s (USD/JPY %.2f / config %s / ペーパー専用・実発注なし) ===" % (run_info["at"], fx, CONFIG_VERSION))''')
rep('''        print("  - %s [%s] flags=%s リスク%.0f円 投入%.0f円 stop-%.1f%%%s" % (
            p["pair"], p["setup_type"], ",".join(p["skeptic_flags"]) or "なし", p["risk_jpy"], p["cost_basis_jpy"], p["stop_pct"],
            " (プール2%上限で縮小)" if p["size_capped_by_pool"] else ""))''','''        print("  - %s [%s]%s flags=%s リスク%.0f円 投入%.0f円 stop-%.1f%%%s" % (
            p["pair"], p["setup_type"], " 【探索枠:%s】" % p.get("explore_reason") if p.get("exploration") else "",
            ",".join(p["skeptic_flags"]) or "なし", p["risk_jpy"], p["cost_basis_jpy"], p["stop_pct"],
            " (プール上限で縮小)" if p["size_capped_by_pool"] else ""))''')
open(sys.argv[1],'w',encoding='utf-8').write(src)
print('patched ok')
