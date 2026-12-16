# ExitLogger 台帳（Solana専用・ペーパーモード）
追記専用。負けトレードを含め、行の削除・上書きは禁止。訂正は新しい行（event=correction）で追加する。
時刻はすべてJST（+09:00）。金額は円。

## trades.jsonl（1トレード=ポジションのライフサイクル、状態変化ごとに1行追記）
{"trade_id":"SOL-20261208-001","ts":"2026-12-08T14:40:00+09:00","status":"open|closed|killed",
 "chain":"solana","token":"SYMBOL","mint":"<mint address>","pair":"SYMBOL/SOL","side":"long|short",
 "proposal_id":"<AnalystSkeptic提案ID>","entry_reason":"なぜ入ったか",
 "invalidation_price":0,"entry_price":0,"size":0,"risk_jpy":0,
 "stop_loss":0,"take_profit":0,"trail_pct":0,"trail_high":0,
 "exit_price":null,"exit_reason":"tp|sl|trail|invalidation|manual_kill|veto|null","exit_detail":"",
 "realized_pnl_jpy":null,"rule_followed":null,"lesson":""}

## events.jsonl（全決定の時系列）
{"ts":"...","trade_id":"...|null","from":"ScoutFilter|AnalystSkeptic|RiskExecutor|Head|ExitLogger",
 "event":"proposal|veto|kill|entry|stop_update|tp_update|trail_update|exit|alert_pm1000|correction",
 "detail":"理由・状況","price":null,"unrealized_pnl_jpy":null}

## 受け付ける報告フォーマット（各Botから）
- エントリー報告（RiskExecutor）: token, mint, side, entry_price, size, risk_jpy, stop_loss, invalidation_price, proposal_id, entry_reason
- 拒否・見送り（AnalystSkeptic/ScoutFilter）: token, mint, 理由 → events.jsonl に veto/kill で記録（トレードにならなくても残す）
- 価格更新: trade_id, price → トレール更新・TP/SL判定・含み損益±1000円チェック

## 通知ルール
含み損益が +1000円以上 または -1000円以下 → トレーディングデスクヘッド経由で人間に通知（event=alert_pm1000）。
