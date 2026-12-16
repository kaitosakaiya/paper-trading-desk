
## 日次改善ループ導入・config v1（2026-12-14 JST、ユーザー指示: 勝率85%超えを最終目標、コスト込み基準）
- 調整可能なルールを `/workspace/paper-trading/learn_config.json` に分離（run_learn_cycle.py が毎回読込。version付き・historyに変更前後/理由を記録）。安全装置（RugCheck/honeypot除外、SL/TP必須、15分足OHLC決済・記録、価格サニティ、日次損失上限、ペーパー専用assert）はコード内固定で設定変更不可。
- コストモデル impact_v1: 手数料0.25%/片道 + tx 0.5USD/約定 + スリッページ＝基本(入口0.4%/TP0.4%/損切1.5%/建値0.8%/時間切れ0.6%) + 2×約定額/プール流動性（定積AMMの平均インパクト）。サイズはプール流動性の1%まで(旧2%)。生損益(コスト前)もトレードに記録し、生勝率とコスト込み勝率を併記。
- config v1: ブロック setup=counter_trend_bounce,volume_breakout / flag=falling_24h,rugcheck_unverified（探索枠: 直近40件の20%以内・1回1件・リスク0.5R・exploration=true で継続収集）。出口 TP1=1.0×stop幅で80%利確→残り建値、TP2=2.0×、stop幅×1.25(上限20%)。
- 新規: 価格サニティ（DexScreener価格とGeckoTerminal 15分足終値の乖離40%超 / OHLC無し / 6h以上古い → 見送り）。
- 毎日 `daily_improve.py`（AI呼び出し0）: 本日・累計・現世代の勝率(生/コスト込)・平均R・タグ別/決済理由別を集計し、サンプルガード付き(n>=8)でブロック/解除、(n>=15・2日クールダウン)でTP1/TP2/stop幅を上下限付きで自動調整。変更は improve_log.md と learn_config.json history に記録、config_version を以降の取引に付与。
- 23時ルーティンのコマンド: `cd /workspace/paper-trading && python3 run_learn_cycle.py && python3 daily_improve.py`
- バックアップ: run_learn_cycle_backup_20261214.py（v0）。分析スクリプト・15分足キャッシュ: /workspace/paper-trading/analysis/
