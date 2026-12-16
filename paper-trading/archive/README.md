# Archive

Historical files from the Linux box snapshot (2026-12-16 13:24 JST). Nothing here is executed by GitHub Actions.

- `analysis/` — one-off what-if scripts, candle cache, and earlier copies of the cycle and daily improver.
- `backups/` — dated copies of the cycle, daily improver, and the 10,000 JPY ledger from before the 100,000,000 JPY learning mode.
- `box-scheduler/` — `loop_runner.sh`, `loop_watchdog.sh`, and `ensure_loop.sh`. These were the 20-minute on-box scheduler. Actions replaces them. The scripts still contain `/workspace/paper-trading` paths and are not started by CI.
- `docs/` — early dashboard notes, the news-shock design, the old report template, and the Phase 0 `status.json` (not the live `STATUS.md`).
- `tickets/` — Phase 0 paper tickets. Not part of the learning loop.

`paper-desk/exit-logger/trades_learn.jsonl` is not archived. It is the live append-only trade log. Do not delete or rewrite its rows.
