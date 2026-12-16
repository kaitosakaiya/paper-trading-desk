# Paper trading desk

A **paper-only** Solana trading simulation. It scans public market data, filters out honeypots and rug signals, opens simulated positions, and records exits from 15-minute OHLC candles. There are no wallets, no exchange API keys, and no order endpoints. Nothing in this repository can move real funds.

The learning loop runs on GitHub Actions with no AI in the loop. Each cycle commits its state back to `main`, which also keeps the repository active so GitHub does not disable scheduled workflows after 60 days without a commit on the default branch. A commit resets that timer. If a workflow has already been turned off for inactivity, re-enable it on the Actions tab; a later commit does not switch a disabled workflow back on by itself.

## Layout

| Path | Role |
| --- | --- |
| `paper-trading/run_learn_cycle.py` | One cycle: exit check, scan, paper entry, summary. |
| `paper-trading/daily_improve.py` | Once per JST day: report, sample-gated config tuning, downtime. |
| `paper-trading/learn_config.json` | Tunable rules and `config_version`. Safety checks are not in here. |
| `paper-trading/ledger.json` | Paper cash and positions. |
| `paper-trading/learn_runs.jsonl` | One JSON object per cycle. Downtime is measured from these timestamps. |
| `paper-trading/learn_summary.json` | Cumulative stats rewritten each cycle. |
| `paper-trading/fx_cache.json` | USD/JPY for the JST day. |
| `paper-trading/ohlc_cache.json` | Closed 15-minute bars reused across cycles. Created by the first cycle. |
| `paper-trading/improve_log.md` | Append-only log of config changes. |
| `paper-desk/exit-logger/trades_learn.jsonl` | Append-only trade log, including losses. Never delete or rewrite a row. |
| `STATUS.md` | Short status rewritten every cycle. One file fetch is enough to read it. |
| `reports/YYYY-MM-DD.md` | Dated copy of that day's `daily_improve.py` report. |
| `paper-trading/archive/` | Box history, including the old 20-minute shell scheduler. Not run by Actions. |

Paths default to the repository layout. Override them with `PAPER_BASE`, `PAPER_REPO`, `PAPER_TRADES`, `PAPER_STATUS`, `PAPER_REPORTS`, or `PAPER_LEDGER` (for `size_calc.py` only).

## Schedules

Both workflows request `contents: write` and no other permissions. They share the concurrency group `paper-trading-state` with `cancel-in-progress: false`, so a running job is not cancelled. GitHub keeps the running job and at most one job waiting behind it.

| Workflow | Cron (UTC) | What it does |
| --- | --- | --- |
| `.github/workflows/learn-cycle.yml` | `*/15 * * * *` | One learn cycle, then commit state to `main`. |
| `.github/workflows/daily-improve.yml` | `0 14 * * *` | `daily_improve.py` at 23:00 JST, then commit the report and any config change. |

`workflow_dispatch` is enabled on both, for a manual run from the Actions tab.

The 15-minute schedule matches the 15-minute OHLC exit recording already in the cycle. Exit checks walk closed 15-minute candles and remember `last_checked_ts`, so a late runner still records candles that closed while it was waiting. GitHub may start a cron a few minutes after the clock time. Extra DexScreener search terms still rotate on a 20-minute bucket (`now // 1200`), which is how the box loop spaced them.

A single cycle stops opening new exit checks after about 10 minutes and leaves the rest for the next run. With the open-position cap at 150, a busy book can take most of that budget because each GeckoTerminal candle read waits 2.3 seconds for the public rate limit.

## Safety that stays in code

These are not config knobs:

- RugCheck exclusion of honeypot, mint authority, freeze authority, and rugged tokens
- Price sanity check against GeckoTerminal 15-minute OHLC (40% deviation, missing, or older than 6 hours)
- Mandatory stop and take-profit on every paper position
- 15-minute OHLC exit simulation and logging
- Cost model `impact_v1` (fee, tx cost, liquidity impact)
- Daily loss guard
- Asserts that the ledger is paper mode

Public, keyless endpoints used: DexScreener, GeckoTerminal, RugCheck summary, and `open.er-api.com` for USD/JPY. A failed call is counted and skipped. One bad response does not abort the cycle or rewrite history.

GeckoTerminal is paced at about one call every 2.3 seconds. HTTP 429 waits for `Retry-After` (or an exponential backoff, capped at 20 seconds) and retries that call. There is no run-wide strike count that cancels later calls. Entry price-sanity runs before the exit OHLC sweep, and every candidate that reaches sanity gets its own OHLC request. If that request still cannot be completed, the name is skipped and not opened. Exit checks that then exhaust a 429 stop calling GeckoTerminal for the rest of the open book, use a DexScreener spot for that cycle, and leave `last_checked_ts` where it was so the 15-minute bars are simulated on a later cycle. Closed bars are cached in `paper-trading/ohlc_cache.json` (committed with the other cycle state) and reused when they already cover the watermark. A position with no newly closed bar does not trigger a fetch.

## Config version

`config_version` is stored on every new position and closed trade.

- A **major** bump (`v1` to `v2`) is an exit or cost change. It starts a new epoch. Exit-tuning sample counts use the major (`v2` and `v2.1` are both epoch `v2`).
- A **minor** bump (`v2` to `v2.1`) is an entry-gate or capacity change. It does not reset those counters. The history entry must not use kind `exit`.

On 2026-12-16 the open-position cap went from 40 to 150 as **v2.1** (`kind: limits`). Max 8 new names per run, exploration cap 50% and 4 per run at 0.5R, and every other setting stayed put. The in-code ceiling was raised from 60 to 150 so the new cap is actually applied. The reason is in `improve_log.md`: moved to 15-min GitHub Actions; 40-position cap was the binding limit on data collection.

`daily_improve.py` will change config only when its sample guards pass (n≥8 to block or unblock a tag, n≥15 and a 2-day cooldown for one exit-parameter step). It runs at most once per JST date.

## Downtime

The daily report counts gaps between consecutive `at` timestamps in `learn_runs.jsonl`. A gap longer than 60 minutes is stopped time. The report lists those gaps from 00:00 JST the previous day through now, and the total stopped time for today and for that window. The old box heartbeat and `loop.log` are not used.

## Run a cycle locally

Python 3.9+ from the standard library. No packages and no environment variables are required when you run it from a checkout of this repo:

```bash
python3 paper-trading/run_learn_cycle.py
python3 paper-trading/daily_improve.py
```

`daily_improve.py` prints the report, writes `reports/YYYY-MM-DD.md`, and on the first run of that JST date may update `learn_config.json` and append `improve_log.md`. `--dry` prints the would-be changes without writing config. `--date YYYY-MM-DD` selects the report date.

`STATUS.md` is updated at the end of a successful cycle. A second cycle exits immediately if the lock file `paper-trading/.learn.lock` is already held.

## State commits

The workflow commits only the files that cycle or the daily job actually change, as `github-actions[bot]`. The push retries with `git fetch` and `git rebase` when `main` moved. A rebase conflict fails the job instead of being auto-resolved, so two writers cannot silently drop or duplicate trade rows. `trades_learn.jsonl` is append-only; the job never rewrites existing lines.

Do not put API keys, wallet files, or `.env` secrets in this repo. It is public.
