
## データ優先モード config v1.1（2026-12-15 15:03 JST、ユーザー指示: まず試行回数を増やしてデータを集め、勝ち/負けの理由から改善）
- 実行はボックス内ゼロAIループ（`/workspace/paper-trading/loop_runner.sh`、20分毎に run_learn_cycle.py）。AIルーティンは「ensure_loop.sh の死活確認」と「23時の日次レポート」のみ。
- 起動/復旧: `bash /workspace/paper-trading/ensure_loop.sh --quiet`（冪等・正常時は無言）。
- 1回新規最大8・同時保有最大40・探索枠最大50%（ブロック対象パターンも0.5Rで継続収集）・流動性1.5万USD/1h出来高1千USD以上・uncategorized(対照群)追加。安全装置は不変。
- 23時レポート: `cd /workspace/paper-trading && python3 daily_improve.py`（取引数、負けの理由分類、勝ちの共通点、自動調整、85%進捗）。
