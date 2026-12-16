#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Solana paper-trading learning cycle. STRICTLY PAPER ONLY.
No wallets, no keys, no order APIs: only public read-only market data + local JSON files.
Zero AI calls. Steps: A exit sim (15m OHLC) / B scan+tag / C paper fill+size / D summary.
"""
import json, os, sys, time, math, fcntl, urllib.request, urllib.error, urllib.parse
from datetime import datetime, timezone, timedelta

# Paths are repo-relative (this file lives in paper-trading/). Override with env vars
# when the checkout root is not the parent of this directory.
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.abspath(os.environ.get("PAPER_BASE") or _SCRIPT_DIR)
_REPO_ROOT = os.path.abspath(os.environ.get("PAPER_REPO") or os.path.dirname(BASE))
LEDGER = f"{BASE}/ledger.json"
FX_CACHE = f"{BASE}/fx_cache.json"
SUMMARY = f"{BASE}/learn_summary.json"
RUNLOG = f"{BASE}/learn_runs.jsonl"
LOCK = f"{BASE}/.learn.lock"
CONFIG_PATH = f"{BASE}/learn_config.json"
TRADES_LEARN = os.path.abspath(os.environ.get("PAPER_TRADES") or os.path.join(_REPO_ROOT, "paper-desk", "exit-logger", "trades_learn.jsonl"))
STATUS_MD = os.path.abspath(os.environ.get("PAPER_STATUS") or os.path.join(_REPO_ROOT, "STATUS.md"))
OHLC_CACHE_PATH = f"{BASE}/ohlc_cache.json"

JST = timezone(timedelta(hours=9))
# ---- legacy (v0) cost constants: kept ONLY for positions opened before learn_config.json existed
FEE = 0.0025
STOP_SLIP = 0.03
BE_STOP_SLIP = 0.01
TP_SLIP = 0.005
UA = {"User-Agent": "Mozilla/5.0 (paper-trading-learn/1.1)", "Accept": "application/json"}
STATS = {"http": 0, "http_err": 0, "http_429": 0, "ohlc_cache_hits": 0, "ohlc_not_due": 0, "exit_gecko_paused": 0}
T_START = time.time()
RUN_BUDGET_SEC = 600   # a single run never exceeds ~10 min of exit checks (rest is picked up next run)
GECKO_MIN_INTERVAL = 2.3   # GeckoTerminal free tier ~30 req/min
_LAST_GECKO = 0.0
_OHLC = None
_OHLC_DIRTY = False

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
    "limits": {"max_new_per_run": 5, "max_open_positions": 20},
    "scan": {"extra_queries": [], "extra_per_run": 0},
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
    cfg["exploration"]["max_share"] = min(0.6, float(cfg["exploration"]["max_share"]))
    # Capacity ceiling, not a safety check (RugCheck / SL / TP / price sanity are unaffected).
    # Raised 60 -> 150 on 2026-12-16 so config v2.1 (max_open_positions=150) is not silently clamped.
    cfg["limits"]["max_open_positions"] = min(150, int(cfg["limits"]["max_open_positions"]))
    cfg["limits"]["max_new_per_run"] = min(12, int(cfg["limits"]["max_new_per_run"]))
    return cfg
CFG = load_cfg()
CONFIG_VERSION = CFG["config_version"]
MIN_LIQ = float(CFG["entry"]["min_liq"])
MIN_VOL_H1 = float(CFG["entry"]["min_vol_h1"])
COOLDOWN_SEC = float(CFG["entry"]["cooldown_hours"]) * 3600
MAX_PER_SETUP = int(CFG["entry"]["max_per_setup"])
EXCLUDED_SYMBOLS = {"MIM", "SOL", "WSOL", "USDC", "USDT", "USDS", "PYUSD", "JITOSOL", "MSOL", "BSOL", "WBTC", "WETH", "JUPSOL"}
EXCLUDED_MINTS = set()


def now_ts():
    return time.time()

def jst_str(ts=None):
    d = datetime.fromtimestamp(ts if ts is not None else now_ts(), JST)
    return d.strftime("%Y-%m-%d %H:%M JST")

def jst_date(ts=None):
    return datetime.fromtimestamp(ts if ts is not None else now_ts(), JST).strftime("%Y-%m-%d")

def http_json(url, timeout=12, retries=1, max_429_backoffs=2, max_429_wait=20.0):
    """GET json. HTTP 429 waits Retry-After (else exponential backoff) and retries.
    There is no run-wide strike counter: a 429 on one call does not cancel later calls.
    Each wait is capped so one Retry-After cannot stall the whole cycle."""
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
                if backoffs < max_429_backoffs:
                    ra = (e.headers.get("Retry-After") or "") if e.headers else ""
                    ra = ra.strip()
                    if ra.replace(".", "", 1).isdigit():
                        wait = float(ra)
                    else:
                        wait = 4.0 * (2 ** backoffs)
                    wait = min(max_429_wait, max(1.0, wait))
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

def gecko_pace():
    """Space GeckoTerminal calls. DexScreener and RugCheck are not paced here."""
    global _LAST_GECKO
    if _LAST_GECKO:
        wait = GECKO_MIN_INTERVAL - (time.time() - _LAST_GECKO)
        if wait > 0:
            time.sleep(wait)
    _LAST_GECKO = time.time()

def is_429(err):
    return isinstance(err, urllib.error.HTTPError) and getattr(err, "code", None) == 429

def fnum(x, d=0.0):
    try:
        if x is None:
            return d
        return float(x)
    except Exception:
        return d

def load_ledger():
    with open(LEDGER, encoding="utf-8") as f:
        return json.load(f)

def save_json_atomic(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)

def get_fx():
    today = jst_date()
    try:
        with open(FX_CACHE, encoding="utf-8") as f:
            c = json.load(f)
        if c.get("date") == today and c.get("usdjpy"):
            return float(c["usdjpy"])
    except Exception:
        pass
    try:
        d = http_json("https://open.er-api.com/v6/latest/USD")
        v = float(d["rates"]["JPY"])
        save_json_atomic(FX_CACHE, {"date": today, "usdjpy": v, "source": "open.er-api.com", "fetched_at": jst_str()})
        return v
    except Exception:
        try:
            with open(FX_CACHE, encoding="utf-8") as f:
                c = json.load(f)
            if c.get("usdjpy"):
                return float(c["usdjpy"])
        except Exception:
            pass
        return 161.0

# ---------------------------------------------------------------- OHLC cache (closed 15m bars only; the in-progress bar is never stored)
def load_ohlc_cache():
    global _OHLC
    if _OHLC is not None:
        return _OHLC
    _OHLC = {}
    try:
        with open(OHLC_CACHE_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        for pool, rows in (raw.get("pools") or {}).items():
            _OHLC[pool] = [tuple(r) for r in rows]
    except Exception:
        _OHLC = {}
    return _OHLC

def remember_candles(pool, candles):
    """Merge already-closed bars. A later fetch replaces the same timestamp."""
    global _OHLC_DIRTY
    if not candles:
        return
    cache = load_ohlc_cache()
    by = {c[0]: c for c in cache.get(pool, [])}
    for c in candles:
        by[int(c[0])] = (int(c[0]), float(c[1]), float(c[2]), float(c[3]), float(c[4]))
    cache[pool] = sorted(by.values(), key=lambda r: r[0])[-96:]
    _OHLC_DIRTY = True

def save_ohlc_cache():
    if not _OHLC_DIRTY or _OHLC is None:
        return
    pools = {pool: [list(r) for r in rows] for pool, rows in _OHLC.items()}
    save_json_atomic(OHLC_CACHE_PATH, {"updated_at_jst": jst_str(), "pools": pools})

def latest_closed_bar(now=None):
    now = now_ts() if now is None else now
    return int(now // 900) * 900 - 900

def cached_ohlc(pool, since_ts):
    """Closed bars with start >= since_ts, or [] when no new bar has closed since the watermark.
    None means the cache does not cover the range and a fetch is required."""
    now = now_ts()
    latest = latest_closed_bar(now)
    if latest < since_ts:
        return []
    rows = (load_ohlc_cache().get(pool) or [])
    have = [c for c in rows if c[0] >= since_ts and c[0] + 900 <= now]
    if not have or have[-1][0] < latest or have[0][0] > since_ts:
        return None
    return have

def parse_ohlcv_bars(lst):
    out = []
    for c in lst or []:
        out.append((int(c[0]), float(c[1]), float(c[2]), float(c[3]), float(c[4])))
    out.sort()
    return out

def closed_bars(bars, now=None):
    now = now_ts() if now is None else now
    return [c for c in bars if c[0] + 900 <= now]

# ---------------------------------------------------------------- Step A
def fetch_candles(pool, mint, since_ts):
    """Closed 15m candles with start ts >= since_ts, oldest first.
    Uses the on-disk cache when it already holds every closed bar since the watermark.
    After one exit fetch gives up on HTTP 429 (retries included), later exit fetches
    raise immediately so the caller can use a DexScreener spot and backfill OHLC next cycle.
    The watermark is not moved on that path."""
    cached = cached_ohlc(pool, since_ts)
    if cached is not None:
        if cached:
            STATS["ohlc_cache_hits"] += 1
        else:
            STATS["ohlc_not_due"] += 1
        return cached
    if STATS.get("exit_gecko_paused"):
        raise RuntimeError("exit gecko paused after 429")
    need = int((now_ts() - since_ts) / 900) + 3
    limit = min(1000, max(40, need))
    url = ("https://api.geckoterminal.com/api/v2/networks/solana/pools/%s/ohlcv/minute"
           "?aggregate=15&limit=%d&currency=usd&token=%s" % (pool, limit, mint))
    gecko_pace()
    try:
        d = http_json(url, retries=0)
    except Exception as e:
        if is_429(e):
            STATS["exit_gecko_paused"] = 1
        raise
    closed = closed_bars(parse_ohlcv_bars(d["data"]["attributes"]["ohlcv_list"]))
    remember_candles(pool, closed)
    return [c for c in closed if c[0] >= since_ts]

def dex_pair_price(pool):
    d = http_json("https://api.dexscreener.com/latest/dex/pairs/solana/%s" % pool)
    p = (d.get("pairs") or [None])[0]
    return fnum(p.get("priceUsd")) if p else 0.0

def sell_fill(spot, slip):
    return spot * (1 - slip)

def apply_sale(pos, qty, spot, slip, fx):
    fill = sell_fill(spot, slip)
    gross = qty * fill * fx
    fee = gross * pos.get("fee_rate", FEE)
    net = gross - fee - pos.get("tx_cost_usd", 0.0) * fx
    pos["remaining_qty"] = round(pos["remaining_qty"] - qty, 8)
    pos["proceeds_jpy"] = round(pos.get("proceeds_jpy", 0.0) + net, 2)
    pos["raw_proceeds_usd"] = pos.get("raw_proceeds_usd", 0.0) + qty * spot
    pos["exit_fee_jpy"] = pos.get("exit_fee_jpy", 0.0) + fee
    pos["exit_slip_jpy"] = pos.get("exit_slip_jpy", 0.0) + qty * (spot - fill) * fx
    pos["n_sales"] = pos.get("n_sales", 0) + 1
    return fill, net

def pos_params(pos):
    s = pos.get("slips") or {}
    return {"tp": s.get("tp", TP_SLIP), "stop": s.get("stop", STOP_SLIP), "be": s.get("be", BE_STOP_SLIP),
            "to": s.get("to", BE_STOP_SLIP), "frac": pos.get("tp1_fraction", 0.5),
            "timeout": pos.get("timeout_sec", 48 * 3600)}

def lesson_for(pos, reason, result_r):
    mfe, mae = pos.get("mfe_r", 0), pos.get("mae_r", 0)
    tp1 = pos.get("tp1_hit")
    if reason == "tp2":
        return "TP2到達の勝ち。%s型でMFE %.1fR、最大逆行%.1fR。再現性を次回以降の同タグで検証。" % (pos.get("setup_type"), mfe, mae)
    if reason == "breakeven_stop" and tp1:
        return "TP1後に建値へ戻り。半利確で +%.2fR確保。TP2まで伸びず(MFE %.1fR)、伸びない型の可能性。" % (result_r, mfe)
    if reason == "stop_loss":
        if mfe < 0.5:
            return "ほぼ即逆行(MFE %.1fR)。エントリー直後から売り優勢の可能性。タグ(%s)の勝率を要確認。" % (mfe, ",".join(pos.get("skeptic_flags", [])) or "なし")
        return "一度+%.1fRまで伸びたがTP1前に反転して損切り。TP1を近づける/部分利確を早める余地。" % mfe
    if reason == "timeout_48h":
        return "48h決着せず時間切れ(%+.2fR)。モメンタム不足の型。MFE %.1fR/MAE %.1fR。" % (result_r, mfe, mae)
    return "決済: %s (%+.2fR)" % (reason, result_r)

def close_position(pos, reason, ts, ledger, fx):
    pos["status"] = "CLOSED"
    pos["closed_at_ts"] = ts
    pos["closed_at_jst"] = jst_str(ts)
    pos["exit_reason"] = reason
    pnl = round(pos.get("proceeds_jpy", 0.0) - pos["cost_basis_jpy"], 2)
    pos["realized_pnl_jpy"] = pnl
    risk = pos["risk_jpy"]
    result_r = round(pnl / risk, 3) if risk else 0.0
    pos["result_r"] = result_r
    # cash is credited at each sale via credit()
    day = jst_date(ts)
    ledger.setdefault("daily_pnl", {})
    ledger["daily_pnl"][day] = round(ledger["daily_pnl"].get(day, 0.0) + pnl, 2)
    raw_pnl = None
    if "raw_cost_usd" in pos:
        raw_pnl = round((pos.get("raw_proceeds_usd", 0.0) - pos["raw_cost_usd"]) * fx, 2)
    raw_r = round(raw_pnl / risk, 3) if (raw_pnl is not None and risk) else None
    notional_jpy = pos.get("notional_usd", 0.0) * pos.get("usdjpy_at_entry", fx)
    cb = None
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
        "data_anomaly": bool(result_r < -3.0), "exploration": bool(pos.get("exploration")),
        "explore_reason": pos.get("explore_reason"),
        "raw_pnl_jpy": raw_pnl, "raw_result_r": raw_r,
        "cost_jpy": round(raw_pnl - pnl, 2) if raw_pnl is not None else None,
        "cost_pct_notional": round((raw_pnl - pnl) / notional_jpy * 100, 2) if (raw_pnl is not None and notional_jpy) else None,
        "tp1_r": pos.get("tp1_r"), "stop_pct": pos.get("stop_pct"), "pool_liquidity_usd": pos.get("pool_liquidity_usd"),
        "trade_id": pos["trade_id"], "position_id": pos["position_id"],
        "opened_at_jst": pos["opened_at_jst"], "closed_at_jst": pos["closed_at_jst"],
        "token": pos["token"], "pair": pos["pair"], "mint": pos["mint"], "pool": pos["pool"],
        "setup_type": pos["setup_type"], "skeptic_flags": pos["skeptic_flags"],
        "entry_fill_usd": pos["entry_fill_price_usd"], "exit_usd": pos.get("last_exit_fill_usd"),
        "exit_reason": reason, "realized_pnl_jpy": pnl, "risk_jpy": risk, "result_r": result_r,
        "mfe_r": round(pos.get("mfe_r", 0), 3), "mae_r": round(pos.get("mae_r", 0), 3),
        "tp1_hit": bool(pos.get("tp1_hit")), "hold_hours": round((ts - pos["opened_at_ts"]) / 3600, 2),
        "lesson_auto": lesson_for(pos, reason, result_r),
    }
    os.makedirs(os.path.dirname(TRADES_LEARN), exist_ok=True)
    with open(TRADES_LEARN, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    ledger.setdefault("trades", []).append({"type": "CLOSE", "trade_id": pos["trade_id"], "at": pos["closed_at_jst"],
                                            "reason": reason, "pnl_jpy": pnl, "result_r": result_r})
    return rec

def credit(ledger, net):
    ledger["cash_jpy"] = round(ledger["cash_jpy"] + net, 2)

def run_exits(ledger, fx):
    closed, checked, fallbacks = [], 0, 0
    for pos in sorted(ledger["positions"], key=lambda p: p.get("last_checked_ts") or 0):
        if pos.get("status") != "OPEN":
            continue
        if time.time() - T_START > RUN_BUDGET_SEC:
            break   # remaining positions keep last_checked_ts and are simulated from there next run
        checked += 1
        since = pos.get("last_checked_ts") or (math.ceil(pos["opened_at_ts"] / 900) * 900)
        samples, used_fallback = [], False
        try:
            samples = fetch_candles(pos["pool"], pos["mint"], since)
        except Exception:
            used_fallback = True
            fallbacks += 1
            try:
                px = dex_pair_price(pos["pool"])
                if px > 0:
                    samples = [("fb", px, px, px, px)]
            except Exception:
                samples = []
        R = pos["entry_fill_price_usd"] - pos["initial_stop_usd"]
        pp = pos_params(pos)
        done = False
        for (ts, o, h, l, c) in samples:
            cts = now_ts() if ts == "fb" else ts + 900
            pos["max_high_usd"] = max(pos.get("max_high_usd", 0), h)
            pos["min_low_usd"] = min(pos.get("min_low_usd", 1e18), l)
            if R > 0:
                _m = (h - pos["entry_fill_price_usd"]) / R
                if _m > pos.get("mfe_r", 0):
                    pos["mfe_r"] = _m; pos["mfe_ts"] = cts
                pos["mae_r"] = max(pos.get("mae_r", 0), (pos["entry_fill_price_usd"] - l) / R)
            pos["last_close_usd"] = c
            # --- phase 1: before TP1 (conservative: SL wins a tie)
            if not pos["tp1_hit"]:
                if l <= pos["stop_usd"]:
                    spot = min(pos["stop_usd"], o)  # gap-down fills at open
                    fill, net = apply_sale(pos, pos["remaining_qty"], spot, pp["stop"], fx)
                    credit(ledger, net); pos["last_exit_fill_usd"] = fill
                    closed.append(close_position(pos, "stop_loss", cts, ledger, fx)); done = True; break
                if h >= pos["tp1_usd"]:
                    q = round(pos["qty"] * pp["frac"], 8)
                    fill, net = apply_sale(pos, q, pos["tp1_usd"], pp["tp"], fx)
                    credit(ledger, net)
                    pos["tp1_hit"] = True
                    pos["stop_usd"] = pos["entry_fill_price_usd"]
                    pos["stop_is_breakeven"] = True
                    pos["tp1_hit_at_jst"] = jst_str(cts)
                    pos["tp1_hit_ts"] = cts
                    pos["last_exit_fill_usd"] = fill
            # --- phase 2: after TP1 (incl. same candle -> assume BE stop touched first)
            if pos["tp1_hit"]:
                if l <= pos["stop_usd"]:
                    spot = min(pos["stop_usd"], o)
                    fill, net = apply_sale(pos, pos["remaining_qty"], spot, pp["be"], fx)
                    credit(ledger, net); pos["last_exit_fill_usd"] = fill
                    closed.append(close_position(pos, "breakeven_stop", cts, ledger, fx)); done = True; break
                if h >= pos["tp2_usd"]:
                    fill, net = apply_sale(pos, pos["remaining_qty"], pos["tp2_usd"], pp["tp"], fx)
                    credit(ledger, net); pos["last_exit_fill_usd"] = fill
                    closed.append(close_position(pos, "tp2", cts, ledger, fx)); done = True; break
            if cts - pos["opened_at_ts"] >= pp["timeout"]:
                fill, net = apply_sale(pos, pos["remaining_qty"], c, pp["to"], fx)
                credit(ledger, net); pos["last_exit_fill_usd"] = fill
                closed.append(close_position(pos, "timeout_48h", cts, ledger, fx)); done = True; break
            if ts != "fb":
                pos["last_checked_ts"] = ts + 900
        if not done:
            if not samples and now_ts() - pos["opened_at_ts"] >= pp["timeout"]:
                pass  # no data at all; try again next run
            pos["last_checked_at"] = jst_str()
            if pos.get("last_close_usd"):
                pos["unrealized_jpy"] = round(pos["remaining_qty"] * pos["last_close_usd"] * fx * (1 - pos.get("fee_rate", FEE)) + pos.get("proceeds_jpy", 0) - pos["cost_basis_jpy"], 2)
            if pos.get("last_checked_ts") is None and not used_fallback:
                pos["last_checked_ts"] = since
    return closed, checked, fallbacks

# ---------------------------------------------------------------- Step B
def collect_candidates():
    mints, srcs = {}, {}
    def add(m, s):
        if m and m not in mints:
            mints[m] = s
    for name, url in (("profiles", "https://api.dexscreener.com/token-profiles/latest/v1"),
                      ("boosts_latest", "https://api.dexscreener.com/token-boosts/latest/v1"),
                      ("boosts_top", "https://api.dexscreener.com/token-boosts/top/v1")):
        try:
            for it in http_json(url):
                if it.get("chainId") == "solana":
                    add(it.get("tokenAddress"), name)
        except Exception:
            pass
    if CFG.get("scan", {}).get("gecko_lists", False):
        for lst in ("new_pools", "trending_pools"):
            try:
                gecko_pace()
                d = http_json("https://api.geckoterminal.com/api/v2/networks/solana/%s?page=1" % lst, retries=0)
                for it in d.get("data", []):
                    bid = (((it.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id", "")
                    if bid.startswith("solana_"):
                        add(bid[len("solana_"):], "gecko_" + lst)
            except Exception:
                pass
    pairs_extra = []
    extra = CFG.get("scan", {}).get("extra_queries") or []
    k = int(CFG.get("scan", {}).get("extra_per_run", 0))
    rot = [extra[(int(now_ts() // 1200) * k + i) % len(extra)] for i in range(k)] if extra and k else []
    for q in ("SOL USDC", "pump SOL", "solana", *rot):
        try:
            d = http_json("https://api.dexscreener.com/latest/dex/search?q=" + urllib.parse.quote(q))
            for p in d.get("pairs", []):
                if p.get("chainId") == "solana":
                    add((p.get("baseToken") or {}).get("address"), "search")
        except Exception:
            pass
    return list(mints.keys())

def fetch_pairs(mints):
    best = {}
    for i in range(0, len(mints), 30):
        chunk = mints[i:i + 30]
        try:
            d = http_json("https://api.dexscreener.com/latest/dex/tokens/" + ",".join(chunk))
        except Exception:
            continue
        for p in d.get("pairs") or []:
            if p.get("chainId") != "solana":
                continue
            m = (p.get("baseToken") or {}).get("address")
            if m not in chunk:
                continue
            liq = fnum((p.get("liquidity") or {}).get("usd"))
            if m not in best or liq > fnum((best[m].get("liquidity") or {}).get("usd")):
                best[m] = p
        time.sleep(0.3)
    return best

def classify(p):
    pc = p.get("priceChange") or {}
    m5, h1, h6, h24 = (fnum(pc.get(k)) for k in ("m5", "h1", "h6", "h24"))
    vol = p.get("volume") or {}
    v1, v24 = fnum(vol.get("h1")), fnum(vol.get("h24"))
    vol_ratio = v1 / (v24 / 24.0) if v24 > 0 else 0.0
    created = fnum(p.get("pairCreatedAt")) / 1000.0
    age_h = (now_ts() - created) / 3600 if created else 9999
    tx = (p.get("txns") or {}).get("h1") or {}
    buys, sells = fnum(tx.get("buys")), fnum(tx.get("sells"))
    liq = fnum((p.get("liquidity") or {}).get("usd"))
    quote = ((p.get("quoteToken") or {}).get("symbol") or "").upper()
    flags = []
    if h24 <= -10: flags.append("falling_24h")
    if abs(h1) > 15 or abs(h6) > 40: flags.append("high_volatility")
    if v1 < 5000: flags.append("low_1h_vol")
    if buys + sells > 0 and min(buys, sells) / max(buys, sells) < 0.4: flags.append("buy_sell_skew")
    if age_h < 24: flags.append("age_under_24h")
    if quote not in ("SOL", "WSOL"): flags.append("non_sol_quote")
    if liq < 75000: flags.append("thin_liquidity")
    if age_h < 24 and h1 > 2: setup = "new_pair_momentum"
    elif vol_ratio >= 2 and h1 >= 3: setup = "volume_breakout"
    elif h6 <= -8 and h1 >= 1: setup = "dip_rebound"
    elif h1 > 0 and h6 > 0 and h24 > 0: setup = "trend_continuation"
    elif h24 <= -10 and h1 > 0: setup = "counter_trend_bounce"
    elif CFG.get("scan", {}).get("uncategorized_setup", False): setup = "uncategorized"
    else: setup = None
    pen = CFG["entry"]["flag_penalties"]
    score = (min(vol_ratio, 5) * 2 + max(-5, min(h1, 15)) * 0.3 + math.log10(max(liq, 1) / MIN_LIQ) * 2
             + (1 if buys > sells else -0.5) - sum(float(pen.get(f, 0.0)) for f in flags)
             + float(CFG["entry"]["setup_bonus"].get(setup or "", 0.0)))
    return {"setup": setup, "flags": flags, "score": score, "h1": h1, "h6": h6, "h24": h24, "m5": m5,
            "vol_ratio": vol_ratio, "age_h": age_h, "v1": v1, "liq": liq}

def rugcheck(mint):
    """returns ('ok'|'scam'|'unverified', reasons)"""
    try:
        d = http_json("https://api.rugcheck.xyz/v1/tokens/%s/report/summary" % mint, timeout=8, retries=0)
    except Exception:
        return "unverified", []
    bad = []
    for r in d.get("risks") or []:
        n = (r.get("name") or "").lower()
        lvl = (r.get("level") or "").lower()
        if "honeypot" in n or "mint authority" in n or "freeze authority" in n or "rugged" in n or (lvl == "danger" and "rug" in n):
            bad.append(r.get("name"))
    return ("scam", bad) if bad else ("ok", [])

def price_sanity(c):
    """Safety: DexScreener spot must agree with GeckoTerminal 15m OHLC (data-glitch guard) and OHLC must exist
    (15m OHLC is required for TP/SL simulation). Returns (ok, reason).
    Always attempts the OHLC read. A 429 during exit monitoring must not skip this check.
    If this call itself cannot be completed, the candidate is skipped."""
    p = c["pair"]
    spot = fnum(p.get("priceUsd"))
    pool = p.get("pairAddress")
    url = ("https://api.geckoterminal.com/api/v2/networks/solana/pools/%s/ohlcv/minute?aggregate=15&limit=8&currency=usd&token=%s"
           % (pool, c["mint"]))
    gecko_pace()
    try:
        d = http_json(url, retries=0)
        bars = parse_ohlcv_bars(d["data"]["attributes"]["ohlcv_list"])
    except urllib.error.HTTPError as e:
        return False, "rate_limited" if e.code == 429 else "no_ohlcv"
    except Exception:
        return False, "no_ohlcv"
    remember_candles(pool, closed_bars(bars))
    if not bars:
        return False, "no_ohlcv"
    last = bars[-1]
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
           "no_ohlcv": 0, "stale_ohlcv": 0, "rate_limited": 0, "blocked_to_explore": 0}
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

# ---------------------------------------------------------------- Step C
def slip_for(base, notional_usd, liq):
    C = CFG["costs"]
    return min(float(C["max_slip"]), float(base) + float(C["impact_mult"]) * notional_usd / max(liq, 1.0))

def entry_features(c, p, ts, stop_pct, capped, is_exp, notional, fill, spot, tp1_r):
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
    target_risk = ledger["unit_risk_jpy"] * (0.5 if "rugcheck_unverified" in c["flags"] else 1.0) \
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
        "usdjpy_at_entry": fx, "mfe_r": 0.0, "mae_r": 0.0, "features": entry_features(c, p, ts, stop_pct, capped, is_exp, N, fill, spot, tp1_r),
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

# ---------------------------------------------------------------- Step D
def read_trades():
    out = []
    if os.path.exists(TRADES_LEARN):
        with open(TRADES_LEARN, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try: out.append(json.loads(line))
                    except Exception: pass
    return out

def agg(rows):
    n = len(rows)
    w = sum(1 for r in rows if r["realized_pnl_jpy"] > 0)
    rw = [r for r in rows if r.get("raw_pnl_jpy") is not None]
    return {"n": n, "wins": w, "losses": n - w, "win_rate": round(w / n, 3) if n else 0.0,
            "raw_win_rate": round(sum(1 for r in rw if r["raw_pnl_jpy"] > 0) / len(rw), 3) if rw else None,
            "avg_r": round(sum(r["result_r"] for r in rows) / n, 3) if n else 0.0,
            "total_pnl_jpy": round(sum(r["realized_pnl_jpy"] for r in rows), 2)}

def build_summary(ledger, run_info):
    rows = read_trades()
    by_setup, by_flag, by_ver = {}, {}, {}
    for r in rows:
        by_ver.setdefault(r.get("config_version", "v0"), []).append(r)
        by_setup.setdefault(r["setup_type"], []).append(r)
        for f in r.get("skeptic_flags", []):
            by_flag.setdefault(f, []).append(r)
    open_pos = [p for p in ledger["positions"] if p.get("status") == "OPEN"]
    s = {"generated_at_jst": jst_str(), "mode": "paper", "learning_mode": ledger.get("learning_mode"),
         "overall": agg(rows),
         "by_setup_type": {k: agg(v) for k, v in by_setup.items()},
         "by_skeptic_flag": {k: agg(v) for k, v in by_flag.items()},
         "by_config_version": {k: agg(v) for k, v in by_ver.items()}, "config_version_in_effect": CONFIG_VERSION,
         "open_positions": len(open_pos), "cash_jpy": ledger["cash_jpy"],
         "open_risk_jpy": round(sum(p["risk_jpy"] for p in open_pos), 2),
         "unrealized_jpy_est": round(sum(p.get("unrealized_jpy", 0) for p in open_pos), 2),
         "daily_pnl": ledger.get("daily_pnl", {}), "last_run": run_info}
    save_json_atomic(SUMMARY, s)
    write_status(ledger, s, run_info)
    return s

def write_status(ledger, summary, run_info):
    """Single-file snapshot so status can be read with one HTTP fetch (STATUS.md)."""
    o = summary["overall"]
    open_pos = [p for p in ledger["positions"] if p.get("status") == "OPEN"]
    cap = int(CFG["limits"]["max_open_positions"])
    lines = [
        "# Paper trading status",
        "",
        "Paper only. Simulated fills against public market data. No wallets, no exchange keys, no real orders.",
        "",
        "- Last run: %s" % run_info.get("at"),
        "- Config: %s" % CONFIG_VERSION,
        "- Open positions: %d / %d" % (len(open_pos), cap),
        "- Cumulative closes: %d" % o["n"],
        "- Win rate (cost-inclusive): %.1f%%" % (o["win_rate"] * 100),
        "- Avg R: %+.3f" % o["avg_r"],
        "- Total PnL: %+.0f JPY" % o["total_pnl_jpy"],
        "- Cash: %s JPY" % format(ledger["cash_jpy"], ",.0f"),
        "- This run: closed %s, opened %s, exit fallbacks %s, HTTP errors %s, HTTP 429 %s, elapsed %ss" % (
            run_info.get("closed"), run_info.get("opened"), run_info.get("exit_fallbacks"),
            run_info.get("http_errors"), run_info.get("http_429"), run_info.get("elapsed_sec")),
        "",
        "## Open positions",
        "",
        "| Token | Setup | Opened (JST) | Risk JPY | Unrealized JPY | Exploration |",
        "| --- | --- | --- | ---: | ---: | --- |",
    ]
    def cell(v):
        return str(v if v is not None else "").replace("|", "/")
    for p in sorted(open_pos, key=lambda p: p.get("opened_at_jst") or ""):
        lines.append("| %s | %s | %s | %.0f | %+.0f | %s |" % (
            cell(p.get("token")), cell(p.get("setup_type")), cell(p.get("opened_at_jst")),
            p.get("risk_jpy") or 0, p.get("unrealized_jpy") or 0,
            "yes" if p.get("exploration") else "no"))
    lines.append("")
    os.makedirs(os.path.dirname(STATUS_MD), exist_ok=True)
    tmp = STATUS_MD + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, STATUS_MD)

def entry_slots(ledger):
    open_n = sum(1 for p in ledger["positions"] if p.get("status") == "OPEN")
    lim = CFG.get("limits", {})
    slots = min(int(lim.get("max_new_per_run", ledger["max_new_per_run"])),
                int(lim.get("max_open_positions", ledger["max_open_positions"])) - open_n)
    return slots

def take_entries(ledger, fx):
    """Scan, RugCheck, price-sanity, paper fill. Sanity is attempted for each candidate
    that reaches it; a failure of that call skips the name and does not open it."""
    slots = entry_slots(ledger)
    if slots <= 0:
        return [], {"scanned_mints": 0, "pairs_found": 0, "passed_filters": 0, "rejected": {},
                    "rugcheck_scam": 0, "rugcheck_unverified": 0}, []
    picked, scan = scan_and_pick(ledger, slots)
    opened, skipped = [], []
    for i, c in enumerate(picked, 1):
        pos, why = open_position(ledger, c, fx, i)
        if pos:
            opened.append(pos)
        else:
            skipped.append((c["pair"]["baseToken"]["symbol"], why))
    return opened, scan, skipped

def main():
    lock = open(LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("別のサイクルが実行中のため終了"); return 0
    t0 = now_ts()
    ledger = load_ledger()
    assert ledger.get("mode") == "paper", "paper mode only"
    assert ledger.get("learning_mode") == "100m_high_volume", "learning ledger not initialised"
    fx = get_fx()
    # Price sanity spends the GeckoTerminal budget first. Exit OHLC runs after,
    # so a 429 while walking open positions cannot skip an entry check.
    # When the book is already full, exits run first only to free a slot; sanity
    # is still a real request afterwards. Spot fallbacks do not move last_checked_ts,
    # so the missed 15m bars are simulated on a later cycle.
    pre_closed, pre_checked, pre_fb = [], 0, 0
    if entry_slots(ledger) <= 0:
        pre_closed, pre_checked, pre_fb = run_exits(ledger, fx)
    opened, scan, skipped = take_entries(ledger, fx)                          # Steps B+C
    closed, checked, fallbacks = run_exits(ledger, fx)                         # Step A
    closed = pre_closed + closed
    checked += pre_checked
    fallbacks += pre_fb
    ledger["last_run_at"] = jst_str()
    save_json_atomic(LEDGER, ledger)
    save_ohlc_cache()
    run_info = {"at": jst_str(), "usdjpy": fx, "exits_checked": checked, "exit_fallbacks": fallbacks,
                "closed": len(closed), "scan": scan, "opened": len(opened), "skipped": skipped,
                "http_calls": STATS["http"], "http_errors": STATS["http_err"], "http_429": STATS["http_429"],
                "ohlc_cache_hits": STATS["ohlc_cache_hits"], "ohlc_not_due": STATS["ohlc_not_due"],
                "exit_gecko_paused": STATS["exit_gecko_paused"],
                "open_after": sum(1 for p in ledger["positions"] if p.get("status") == "OPEN"), "elapsed_sec": round(now_ts() - t0, 1)}
    s = build_summary(ledger, run_info)                                      # Step D
    with open(RUNLOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(run_info, ensure_ascii=False) + "\n")
    o = s["overall"]
    print("=== ペーパー学習サイクル %s (USD/JPY %.2f / config %s / ペーパー専用・実発注なし) ===" % (run_info["at"], fx, CONFIG_VERSION))
    print("[A 決済判定] OPEN確認 %d件 / 決済 %d件 / DexScreener代替 %d件" % (checked, len(closed), fallbacks))
    for r in closed:
        print("  - 決済 %s %s %+.2fR (%+.0f円) %s" % (r["token"], r["exit_reason"], r["result_r"], r["realized_pnl_jpy"], r["lesson_auto"]))
    print("[B スキャン] 候補mint %s / ペア取得 %s / フィルタ通過 %s / RugCheck除外 %s / 未検証 %s" % (
        scan.get("scanned_mints"), scan.get("pairs_found"), scan.get("passed_filters"), scan.get("rugcheck_scam"), scan.get("rugcheck_unverified")))
    print("[C 新規約定] %d件" % len(opened))
    for p in opened:
        print("  - %s [%s]%s flags=%s リスク%.0f円 投入%.0f円 stop-%.1f%%%s" % (
            p["pair"], p["setup_type"], " 【探索枠:%s】" % p.get("explore_reason") if p.get("exploration") else "",
            ",".join(p["skeptic_flags"]) or "なし", p["risk_jpy"], p["cost_basis_jpy"], p["stop_pct"],
            " (プール上限で縮小)" if p["size_capped_by_pool"] else ""))
    for sym, why in skipped:
        print("  - 見送り %s: %s" % (sym, why))
    print("[D 集計] 決済累計 %d件 勝率 %.0f%% 平均 %.2fR 損益 %+.0f円 / 保有 %d件 現金 %s円 (推定含み損益 %+.0f円)" % (
        o["n"], o["win_rate"] * 100, o["avg_r"], o["total_pnl_jpy"], s["open_positions"], format(ledger["cash_jpy"], ",.0f"), s["unrealized_jpy_est"]))
    if s["by_setup_type"]:
        for k, v in s["by_setup_type"].items():
            print("   %s: %d件 勝率%.0f%% 平均%.2fR" % (k, v["n"], v["win_rate"] * 100, v["avg_r"]))
    print("(HTTP %d回 / エラー %d / 429 %d / OHLCキャッシュ %d / 足待ち %d / exit休止 %d / %.1f秒 / AI呼び出し0)" % (
        STATS["http"], STATS["http_err"], STATS["http_429"], STATS["ohlc_cache_hits"], STATS["ohlc_not_due"],
        STATS["exit_gecko_paused"], run_info["elapsed_sec"]))
    return 0

if __name__ == "__main__":
    sys.exit(main())
