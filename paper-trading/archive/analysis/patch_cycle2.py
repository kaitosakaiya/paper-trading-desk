
import sys
src=open('/workspace/paper-trading/run_learn_cycle_backup_20261215.py',encoding='utf-8').read()
def rep(old,new,count=1):
    global src
    assert src.count(old)==count,(old[:70],src.count(old))
    src=src.replace(old,new)
def between(a,b,new):
    global src
    i=src.index(a); j=src.index(b,i)
    src=src[:i]+new+src[j:]

# ---- globals: start time + run budget
rep('STATS = {"http": 0, "http_err": 0}','STATS = {"http": 0, "http_err": 0, "http_429": 0}\nT_START = time.time()\nRUN_BUDGET_SEC = 600   # a single run never exceeds ~10 min of exit checks (rest is picked up next run)')

# ---- http_json with 429 backoff
between('def http_json(url, timeout=12, retries=1):','def fnum(x, d=0.0):','''def http_json(url, timeout=12, retries=1):
    """GET json. HTTP 429: exponential backoff (Retry-After honoured, max 2 waits) before giving up."""
    last, attempt, backoffs = None, 0, 0
    while attempt <= retries:
        try:
            STATS["http"] += 1
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = e
            STATS["http_err"] += 1
            if e.code == 429:
                STATS["http_429"] += 1
                if backoffs < 2:
                    ra = (e.headers.get("Retry-After") or "") if e.headers else ""
                    wait = min(30.0, float(ra)) if ra.replace(".", "", 1).isdigit() else 6.0 * (2 ** backoffs)
                    backoffs += 1
                    time.sleep(wait)
                    continue
                raise
            attempt += 1
            time.sleep(1.0)
        except Exception as e:
            last = e
            STATS["http_err"] += 1
            attempt += 1
            time.sleep(1.0)
    raise last

def rate_limited():
    return STATS["http_429"] >= 4   # stop optional calls for the rest of this run

''')
rep('''    need = int((now_ts() - since_ts) / 900) + 3''','''    if rate_limited():
        raise RuntimeError("rate limited: skipping candle fetch")
    need = int((now_ts() - since_ts) / 900) + 3''')

# ---- apply_sale: cost breakdown tracking
rep('''    pos["raw_proceeds_usd"] = pos.get("raw_proceeds_usd", 0.0) + qty * spot
    return fill, net''','''    pos["raw_proceeds_usd"] = pos.get("raw_proceeds_usd", 0.0) + qty * spot
    pos["exit_fee_jpy"] = pos.get("exit_fee_jpy", 0.0) + fee
    pos["exit_slip_jpy"] = pos.get("exit_slip_jpy", 0.0) + qty * (spot - fill) * fx
    pos["n_sales"] = pos.get("n_sales", 0) + 1
    return fill, net''')

# ---- close_position: richer record
rep('''    rec = {
        "config_version": pos.get("config_version", "v0"),''','''    cb = None
    if "raw_cost_usd" in pos:
        efx = pos.get("usdjpy_at_entry", fx)
        e_slip = (pos["entry_fill_price_usd"] - pos["spot_price_at_fill_usd"]) * pos["qty"] * efx
        e_fee = pos["qty"] * pos["entry_fill_price_usd"] * pos.get("fee_rate", FEE) * efx
        tx_j = pos.get("tx_cost_usd", 0.0) * (1 + pos.get("n_sales", 0)) * efx
        cb = {"entry_slip_jpy": round(e_slip, 1), "entry_fee_jpy": round(e_fee, 1), "exit_slip_jpy": round(pos.get("exit_slip_jpy", 0.0), 1),
              "exit_fee_jpy": round(pos.get("exit_fee_jpy", 0.0), 1), "tx_jpy": round(tx_j, 1)}
    t_tp1 = round((pos["tp1_hit_ts"] - pos["opened_at_ts"]) / 60.0, 1) if pos.get("tp1_hit_ts") else None
    t_mfe = round((pos["mfe_ts"] - pos["opened_at_ts"]) / 60.0, 1) if pos.get("mfe_ts") else None
    rec = {
        "config_version": pos.get("config_version", "v0"),
        "features": pos.get("features"), "time_to_tp1_min": t_tp1, "time_to_mfe_min": t_mfe,
        "time_to_exit_min": round((ts - pos["opened_at_ts"]) / 60.0, 1), "cost_breakdown": cb,
        "data_anomaly": bool(result_r < -3.0),''')

# ---- run_exits: budget, fair order, mfe/tp1 timestamps
rep('''    for pos in ledger["positions"]:
        if pos.get("status") != "OPEN":
            continue
        checked += 1''','''    for pos in sorted(ledger["positions"], key=lambda p: p.get("last_checked_ts") or 0):
        if pos.get("status") != "OPEN":
            continue
        if time.time() - T_START > RUN_BUDGET_SEC:
            break   # remaining positions keep last_checked_ts and are simulated from there next run
        checked += 1''')
rep('''                pos["mfe_r"] = max(pos.get("mfe_r", 0), (h - pos["entry_fill_price_usd"]) / R)''','''                _m = (h - pos["entry_fill_price_usd"]) / R
                if _m > pos.get("mfe_r", 0):
                    pos["mfe_r"] = _m; pos["mfe_ts"] = cts''')
rep('''                    pos["tp1_hit_at_jst"] = jst_str(cts)''','''                    pos["tp1_hit_at_jst"] = jst_str(cts)
                    pos["tp1_hit_ts"] = cts''')

# ---- price_sanity: respect rate limit
rep('''    p = c["pair"]
    spot = fnum(p.get("priceUsd"))
    url = ("https://api.geckoterminal.com/api/v2/networks/solana/pools/%s/ohlcv/minute?aggregate=15&limit=8&currency=usd&token=%s"''','''    p = c["pair"]
    spot = fnum(p.get("priceUsd"))
    if rate_limited():
        return False, "rate_limited"
    url = ("https://api.geckoterminal.com/api/v2/networks/solana/pools/%s/ohlcv/minute?aggregate=15&limit=8&currency=usd&token=%s"''')
rep('"no_ohlcv": 0, "stale_ohlcv": 0, "blocked_to_explore": 0}','"no_ohlcv": 0, "stale_ohlcv": 0, "rate_limited": 0, "blocked_to_explore": 0}')

# ---- candidate collection: rotating extra search queries for variety
rep('''    for q in ("SOL USDC", "pump SOL", "solana"):''','''    extra = CFG.get("scan", {}).get("extra_queries") or []
    k = int(CFG.get("scan", {}).get("extra_per_run", 0))
    rot = [extra[(int(now_ts() // 1200) * k + i) % len(extra)] for i in range(k)] if extra and k else []
    for q in ("SOL USDC", "pump SOL", "solana", *rot):''')

# ---- entry features
rep('''        "usdjpy_at_entry": fx, "mfe_r": 0.0, "mae_r": 0.0,''','''        "usdjpy_at_entry": fx, "mfe_r": 0.0, "mae_r": 0.0, "features": entry_features(c, p, ts, stop_pct, capped, is_exp, N, fill, spot, tp1_r),''')
rep('def open_position(ledger, c, fx, seq):','''def entry_features(c, p, ts, stop_pct, capped, is_exp, notional, fill, spot, tp1_r):
    pc, vol, tx = p.get("priceChange") or {}, p.get("volume") or {}, p.get("txns") or {}
    t5, t1, t24 = tx.get("m5") or {}, tx.get("h1") or {}, tx.get("h24") or {}
    liq = c["liq"]; v1 = fnum(vol.get("h1")); b1, s1 = fnum(t1.get("buys")), fnum(t1.get("sells"))
    mcap, fdv = fnum(p.get("marketCap")), fnum(p.get("fdv"))
    d = datetime.fromtimestamp(ts, JST)
    return {
        "liq_usd": round(liq, 1), "fdv_usd": fdv or None, "mcap_usd": mcap or None,
        "fdv_liq_ratio": round(fdv / liq, 2) if (fdv and liq) else None,
        "age_h": round(c["age_h"], 2) if c["age_h"] < 9000 else None,
        "pc_m5": c["m5"], "pc_h1": c["h1"], "pc_h6": c["h6"], "pc_h24": c["h24"],
        "vol_m5": fnum(vol.get("m5")), "vol_h1": v1, "vol_h6": fnum(vol.get("h6")), "vol_h24": fnum(vol.get("h24")),
        "buys_m5": fnum(t5.get("buys")), "sells_m5": fnum(t5.get("sells")), "buys_h1": b1, "sells_h1": s1,
        "buys_h24": fnum(t24.get("buys")), "sells_h24": fnum(t24.get("sells")),
        "buy_ratio_h1": round(b1 / (b1 + s1), 3) if (b1 + s1) else None,
        "vol_liq_h1": round(v1 / liq, 3) if liq else None, "vol_ratio_1h": round(c["vol_ratio"], 2),
        "score": round(c["score"], 2), "setup_type": c["setup"], "flags": sorted(set(c["flags"])),
        "hour_jst": d.hour, "weekday_jst": d.weekday(), "stop_pct": round(stop_pct * 100, 2), "tp1_r": round(tp1_r, 3) if tp1_r else None,
        "size_capped_by_pool": bool(capped), "exploration": bool(is_exp), "config_version": CONFIG_VERSION,
        "dex": p.get("dexId"), "quote": (p.get("quoteToken") or {}).get("symbol"), "notional_usd": round(notional, 2),
        "entry_slip_pct": round((fill / spot - 1) * 100, 3),
    }

def open_position(ledger, c, fx, seq):''')

# ---- limits from config
rep('''    slots = min(ledger["max_new_per_run"], ledger["max_open_positions"] - open_n)''','''    lim = CFG.get("limits", {})
    slots = min(int(lim.get("max_new_per_run", ledger["max_new_per_run"])), int(lim.get("max_open_positions", ledger["max_open_positions"])) - open_n)''')
# ---- default cfg additions + bounds
rep('''    "sanity": {"max_price_dev": 0.4, "max_candle_age_h": 6, "max_checks_per_run": 12},''','''    "sanity": {"max_price_dev": 0.4, "max_candle_age_h": 6, "max_checks_per_run": 12},
    "limits": {"max_new_per_run": 5, "max_open_positions": 20},
    "scan": {"extra_queries": [], "extra_per_run": 0},''')
rep('cfg["exploration"]["max_share"] = min(0.3, float(cfg["exploration"]["max_share"]))','cfg["exploration"]["max_share"] = min(0.6, float(cfg["exploration"]["max_share"]))\n    cfg["limits"]["max_open_positions"] = min(60, int(cfg["limits"]["max_open_positions"]))\n    cfg["limits"]["max_new_per_run"] = min(12, int(cfg["limits"]["max_new_per_run"]))')
# ---- run_info: 429 count
rep('"http_calls": STATS["http"], "http_errors": STATS["http_err"],','"http_calls": STATS["http"], "http_errors": STATS["http_err"], "http_429": STATS["http_429"], "open_after": sum(1 for p in ledger["positions"] if p.get("status") == "OPEN"),')
open(sys.argv[1],'w',encoding='utf-8').write(src)
print('patched ok')
