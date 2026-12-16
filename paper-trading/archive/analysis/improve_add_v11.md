
## 2026-12-15 15:03  (config v1 → v1.1 "data-first", ユーザー指示 pt59u)
- 方針: まず取引数(サンプル)を最大化 → 後から「勝ちの共通点/負けの理由」を分析してアルゴリズム改善。安全装置(RugCheck/honeypot除外・価格サニティ・SL/TP必須・15分足OHLC決済・コストモデル・日次損失上限)は不変。
- スケジューラ: クォータ消費ゼロのボックス内ループ loop_runner.sh(20分毎に run_learn_cycle.py)。ensure_loop.sh で起動/復旧(冪等)。ログ logs/loop.log(1MB超で .1 にローテ)。
- 変更: max_new_per_run 5→8 / max_open 20→40 / 探索枠 上限20%→50%・1回1→4件(0.5R, exploration=true) / min_liq 30k→15k / min_vol_h1 2k→1k / min_risk_ratio 0.05→0.03 / max_per_setup 2→3 / cooldown 6h→4h
  / 新setup「uncategorized」(どのsetupにも当てはまらない銘柄。ブロック扱い=探索枠のみ。勝ち負け比較の対照群) / 候補ソース追加: GeckoTerminal new_pools+trending_pools・DexScreener追加検索(12語から3語ずつ回転)
  / HTTP 429: Retry-After尊重の指数バックオフ(最大2回)・429が4回で当回の任意API呼び出しを停止 / 1回の実行は最大約10分で打ち切り(未確認ポジは次回に持越し)
- ログ拡充: 約定時に特徴量スナップショット(流動性/FDV/mcap/ペア年齢/5m・1h・6h・24h変化/5m・1h・6h・24h出来高/買い売り数/出来高÷流動性/score/setup/flags/時刻JST/stop幅/プール上限/探索/dex/約定額/入口slip)、決済時に MFE/MAE R・TP1到達までの分・MFE到達までの分・保有分・コスト内訳(入口slip/手数料/出口slip/tx)・data_anomaly。config_version は常に記録(過去47件の欠落は v0 でバックフィル。バックアップ: analysis/trades_learn.backup_20261215.jsonl)。
- daily_improve.py 拡張: 取引数(本日/前日)、負けの理由分類(データ異常/時間切れ/建値止まりコスト負け/ギャップ/TP1手前/即逆行/じわ下げ/その他)、勝ちの共通点(勝ち負け中央値・三分位バケット勝率・タグ別勝率、n<20は非表示、n<40は参考値)。
