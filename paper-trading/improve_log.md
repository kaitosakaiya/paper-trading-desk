# 日次改善ログ（ペーパー専用・実資金ゼロ）
自動生成: daily_improve.py が毎日 23時台に追記。設定の実体は learn_config.json（historyに変更前後・理由・根拠を保存）。

## 2026-12-14  (config v0 → v1)  ※初回は手動分析ベース
- 入力: 決済47件(12/13: 24件, 12/14: 23件) 勝率32%(15W/32L) 平均-0.62R 累計-1,439,213円。旧コストモデル(手数料0.25%/片道, 入口slip1%固定)で既にコスト込み。
- 発見1(データ異常): CATE(volume_breakout) は DexScreener価格90 vs 15分足OHLC価格0.018 の不一致 → 偽の-5.33R(-266,281円)。→ 価格サニティチェック(OHLCとの乖離40%超 or OHLC無し/6h超古いは見送り)を安全装置として追加。
- 発見2(出口): 損切り32件のうち20件は1h未満。MFE>=1.0Rに届いたのは47件中23件だが、TP1(1.5×stop)到達は15件。同一15分足で高値がTP1超え→安値がSLの足は保守的にSL扱い。
  損切りの中央値MFEは0.29R(半数はMFE<0.3R=入口の質の問題)。-1.15R超の損失5件(CATE -5.33R, TWENIGHT -1.87R, QSATOSHI -1.69R, BEPE -1.35R, ADELIE -1.25R)=ギャップ/スリッページ。
- 発見3(タグ): falling_24h 1/10勝(-450,676円), counter_trend_bounce 1/6, volume_breakout 0/2, rugcheck_unverified 0/3(-346,802円), buy_sell_skew 2/6(-1.30R), flagなし3/5(平均+0.03R)。フラグ数4つ以上は勝率14%。
  size_capped_by_pool=false(流動性大)の7件は全敗(-816,281円)。open時間帯・score・h1との明確な関係は小サンプルで判別不能。
- 発見4(what-if, 15分足再シミュ45件, 新コスト): 旧出口(1.5/2.5, 50%) 勝率29%/平均-0.58R → ブロック後(33件)で TP1=1.0×stop・80%利確・TP2=2.0・stop×1.25 なら 勝率58%/平均-0.24R(in-sample。過学習注意)。
  TP1を0.3×stopまで近づけると生の勝率は71%まで上がるが、コスト込みでは20%に落ちる(コストがTP幅を食う)。
- 適用: config v1 (ブロック: counter_trend_bounce, volume_breakout, falling_24h, rugcheck_unverified → 探索枠のみ(直近40件の20%以内, 1回1件, 0.5R)) / 出口 tp1=1.0×stop 80%利確 tp2=2.0× stop_scale=1.25 / コスト impact_v1 / プール上限2%→1% / 価格サニティ追加。

## 2026-12-14  (config v1 → v1)
- 本日 n=25 勝率40%(生40%) 平均-0.60R / 現世代 n=0 勝率0% 平均+0.00R / 累計 n=49 勝率35%
- 変更なし
- メモ: Exit調整: 現config世代の通常取引 n=0/15 のため据え置き

## 2026-12-15 15:03  (config v1 → v1.1 "data-first", ユーザー指示 pt59u)
- 方針: まず取引数(サンプル)を最大化 → 後から「勝ちの共通点/負けの理由」を分析してアルゴリズム改善。安全装置(RugCheck/honeypot除外・価格サニティ・SL/TP必須・15分足OHLC決済・コストモデル・日次損失上限)は不変。
- スケジューラ: クォータ消費ゼロのボックス内ループ loop_runner.sh(20分毎に run_learn_cycle.py)。ensure_loop.sh で起動/復旧(冪等)。ログ logs/loop.log(1MB超で .1 にローテ)。
- 変更: max_new_per_run 5→8 / max_open 20→40 / 探索枠 上限20%→50%・1回1→4件(0.5R, exploration=true) / min_liq 30k→15k / min_vol_h1 2k→1k / min_risk_ratio 0.05→0.03 / max_per_setup 2→3 / cooldown 6h→4h
  / 新setup「uncategorized」(どのsetupにも当てはまらない銘柄。ブロック扱い=探索枠のみ。勝ち負け比較の対照群) / 候補ソース追加: GeckoTerminal new_pools+trending_pools・DexScreener追加検索(12語から3語ずつ回転)
  / HTTP 429: Retry-After尊重の指数バックオフ(最大2回)・429が4回で当回の任意API呼び出しを停止 / 1回の実行は最大約10分で打ち切り(未確認ポジは次回に持越し)
- ログ拡充: 約定時に特徴量スナップショット(流動性/FDV/mcap/ペア年齢/5m・1h・6h・24h変化/5m・1h・6h・24h出来高/買い売り数/出来高÷流動性/score/setup/flags/時刻JST/stop幅/プール上限/探索/dex/約定額/入口slip)、決済時に MFE/MAE R・TP1到達までの分・MFE到達までの分・保有分・コスト内訳(入口slip/手数料/出口slip/tx)・data_anomaly。config_version は常に記録(過去47件の欠落は v0 でバックフィル。バックアップ: analysis/trades_learn.backup_20261215.jsonl)。
- daily_improve.py 拡張: 取引数(本日/前日)、負けの理由分類(データ異常/時間切れ/建値止まりコスト負け/ギャップ/TP1手前/即逆行/じわ下げ/その他)、勝ちの共通点(勝ち負け中央値・三分位バケット勝率・タグ別勝率、n<20は非表示、n<40は参考値)。

## 2026-12-15  (config v1.1 → v2)
- 本日 n=20 勝率30%(生30%) 平均-0.64R / 現世代 n=19 勝率37% 平均-0.55R / 累計 n=71 勝率34%
- 変更: exit.stop_scale  1.25 → 1.35  | 理由: 損切りの67% が即逆行(MFE<0.3R)で平均-0.47R → 損切り幅を+0.1(サイズは縮小) | 根拠: {"n": 16, "sl_near_tp1_share": 0.0, "sl_instant_share": 0.667, "be_share_of_tp1": 0.857, "avg_r": -0.469}
- メモ: ブロック中 flag:falling_24h の探索データ n=2/8 (勝率0% 平均-1.00R): 解除判断には不足
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=1/8 (勝率0% 平均-1.00R): 解除判断には不足
- メモ: ブロック中 setup:volume_breakout の探索データ n=1/8 (勝率0% 平均-1.00R): 解除判断には不足
- メモ: 監視中 flag:buy_sell_skew: n=4/8 勝率25% 平均-0.65R (ブロック判断にはサンプル不足)

## 2026-12-16  (config v2 → v2.1)  ※容量のみ・手動（出口ルール変更ではない）
- 変更: limits.max_open_positions  40 → 150  | 理由: moved to 15-min GitHub Actions; 40-position cap was the binding limit on data collection
- config_version は minor bump（v2 → v2.1）。history の kind は `manual_capacity`、変更の kind は `limits`（`exit` ではない）。exit 調整のサンプルカウンタは major（epoch = `config_version` のドット前）で数えるため v2 のままリセットしない。max_new_per_run=8、探索枠 50% / 1回4件 / 0.5R、出口・コスト・安全装置は不変。last_improve_date はボックスの 2026-12-15 のまま（この日の daily_improve は未実施）。
- コード側の上限クランプ `min(60, max_open_positions)` は、150 が黙って 60 に丸められないよう `min(150, ...)` に引き上げた。これは容量の上限であり、RugCheck / honeypot 除外・価格サニティ・SL/TP 必須・15分足OHLC・コストモデル・日次損失上限には触れていない。
- ledger.json のフォールバック `max_open_positions` / `max_new_per_run` はボックスの値（20 / 5）のまま。サイクルは learn_config.json の limits を先に読む。

## 2026-12-17  (config v2.1 → v3)
- 本日 n=14 勝率21%(生29%) 平均-1.07R / 現世代 n=31 勝率42% 平均-0.61R / 累計 n=124 勝率39%
- 変更: entry.blocked_flags  ["falling_24h", "rugcheck_unverified"] → ["falling_24h", "rugcheck_unverified", "buy_sell_skew"]  | 理由: n=14 勝率29%(上限50%) 平均-0.73R でブロック基準(n>=8, 勝率<=35%, 平均R<=-0.4)を満たす → 探索枠のみ許可 | 根拠: {"n": 14, "win": 0.286, "avg_r": -0.73, "wilson_upper": 0.505}
- 変更: exit.tp2_mult  2.0 → 1.75  | 理由: TP1到達後の70% が建値止まりでTP2に届かない → TP2を0.25近づける | 根拠: {"n": 21, "sl_near_tp1_share": 0.091, "sl_instant_share": 0.273, "be_share_of_tp1": 0.7, "avg_r": -0.57}
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=4/8 (勝率50% 平均-0.34R): 解除判断には不足
- メモ: ブロック中 setup:volume_breakout の探索データ n=2/8 (勝率50% 平均-0.17R): 解除判断には不足

## 2026-12-18  (config v3 → v3.1)
- 本日 n=4 勝率0%(生0%) 平均-2.53R / 現世代 n=6 勝率0% 平均-2.96R / 累計 n=142 勝率38%
- 変更: entry.blocked_flags  ["falling_24h", "rugcheck_unverified", "buy_sell_skew"] → ["falling_24h", "rugcheck_unverified"]  | 理由: 探索枠で n=8 勝率88% 平均+0.11R と好成績のためブロック解除(卒業) | 根拠: {"n": 8, "win": 0.875, "avg_r": 0.107}
- メモ: Exit調整: 現config世代の通常取引 n=5/15 のため据え置き

## 2026-12-19  (config v3.1 → v3.2)
- 本日 n=9 勝率22%(生22%) 平均-0.69R / 現世代 n=19 勝率11% 平均-2.06R / 累計 n=168 勝率38%
- 変更: entry.blocked_flags  ["falling_24h", "rugcheck_unverified"] → ["falling_24h", "rugcheck_unverified", "buy_sell_skew"]  | 理由: n=22 勝率27%(上限45%) 平均-1.10R でブロック基準(n>=8, 勝率<=35%, 平均R<=-0.4)を満たす → 探索枠のみ許可 | 根拠: {"n": 22, "win": 0.273, "avg_r": -1.098, "wilson_upper": 0.447}
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=6/8 (勝率67% 平均-0.08R): 解除判断には不足
- メモ: ブロック中 setup:volume_breakout の探索データ n=6/8 (勝率50% 平均-0.42R): 解除判断には不足
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行7% BE止まり0%)

## 2026-12-20  (config v3.2 → v3.3)
- 本日 n=3 勝率33%(生33%) 平均-1.08R / 現世代 n=34 勝率29% 平均-1.60R / 累計 n=186 勝率38%
- 変更: entry.blocked_flags  ["falling_24h", "rugcheck_unverified", "buy_sell_skew"] → ["falling_24h", "rugcheck_unverified", "buy_sell_skew", "high_volatility"]  | 理由: n=37 勝率32%(上限46%) 平均-1.31R でブロック基準(n>=8, 勝率<=35%, 平均R<=-0.4)を満たす → 探索枠のみ許可 | 根拠: {"n": 37, "win": 0.324, "avg_r": -1.306, "wilson_upper": 0.459}
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行6% BE止まり0%)

## 2026-12-21  (config v3.3 → v3.4)
- 本日 n=2 勝率0%(生0%) 平均-2.50R / 現世代 n=55 勝率36% 平均-1.25R / 累計 n=207 勝率39%
- 変更: entry.blocked_setup_types  ["counter_trend_bounce", "volume_breakout", "uncategorized"] → ["counter_trend_bounce", "volume_breakout", "uncategorized", "new_pair_momentum"]  | 理由: n=39 勝率31%(上限44%) 平均-1.29R でブロック基準(n>=8, 勝率<=35%, 平均R<=-0.4)を満たす → 探索枠のみ許可 | 根拠: {"n": 39, "win": 0.308, "avg_r": -1.288, "wilson_upper": 0.438}
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行14% BE止まり14%)

## 2026-12-22  (config v3.4 → v3.4)
- 本日 n=5 勝率0%(生0%) 平均-1.07R / 現世代 n=68 勝率32% 平均-1.26R / 累計 n=220 勝率38%
- 変更なし
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: setup:dip_rebound は不調だが、許可するsetupが2未満になるためブロックせず
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行14% BE止まり12%)

## 2026-12-23  (config v3.4 → v3.4)
- 本日 n=2 勝率0%(生0%) 平均-1.22R / 現世代 n=81 勝率35% 平均-1.19R / 累計 n=233 勝率38%
- 変更なし
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: setup:dip_rebound は不調だが、許可するsetupが2未満になるためブロックせず
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行15% BE止まり10%)

## 2026-12-24  (config v3.4 → v3.4)
- 本日 n=1 勝率0%(生0%) 平均-0.19R / 現世代 n=94 勝率33% 平均-1.15R / 累計 n=246 勝率37%
- 変更なし
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: setup:dip_rebound は不調だが、許可するsetupが2未満になるためブロックせず
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行17% BE止まり17%)

## 2026-12-25  (config v3.4 → v3.4)
- 本日 n=2 勝率100%(生100%) 平均+0.50R / 現世代 n=102 勝率32% 平均-1.16R / 累計 n=254 勝率37%
- 変更なし
- メモ: ブロック中 flag:rugcheck_unverified の探索データ n=1/8 (勝率0% 平均-3.77R): 解除判断には不足
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: setup:dip_rebound は不調だが、許可するsetupが2未満になるためブロックせず
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行15% BE止まり14%)

## 2026-12-26  (config v3.4 → v3.4)
- 本日 n=3 勝率33%(生33%) 平均-1.20R / 現世代 n=116 勝率31% 平均-1.16R / 累計 n=268 勝率36%
- 変更なし
- メモ: ブロック中 flag:rugcheck_unverified の探索データ n=1/8 (勝率0% 平均-3.77R): 解除判断には不足
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: setup:dip_rebound は不調だが、許可するsetupが2未満になるためブロックせず
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行15% BE止まり19%)

## 2026-12-27  (config v3.4 → v3.4)
- 本日 n=0 勝率0%(生0%) 平均+0.00R / 現世代 n=128 勝率31% 平均-1.11R / 累計 n=280 勝率36%
- 変更なし
- メモ: ブロック中 flag:rugcheck_unverified の探索データ n=2/8 (勝率0% 平均-1.95R): 解除判断には不足
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: setup:dip_rebound は不調だが、許可するsetupが2未満になるためブロックせず
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行17% BE止まり20%)

## 2026-12-28  (config v3.4 → v3.4)
- 本日 n=1 勝率100%(生100%) 平均+0.25R / 現世代 n=140 勝率33% 平均-1.08R / 累計 n=292 勝率37%
- 変更なし
- メモ: ブロック中 flag:rugcheck_unverified の探索データ n=2/8 (勝率0% 平均-1.95R): 解除判断には不足
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: setup:dip_rebound は不調だが、許可するsetupが2未満になるためブロックせず
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行18% BE止まり25%)

## 2026-12-29  (config v3.4 → v3.4)
- 本日 n=1 勝率0%(生0%) 平均-1.65R / 現世代 n=153 勝率31% 平均-1.04R / 累計 n=305 勝率35%
- 変更なし
- メモ: ブロック中 flag:rugcheck_unverified の探索データ n=2/8 (勝率0% 平均-1.95R): 解除判断には不足
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: setup:dip_rebound は不調だが、許可するsetupが2未満になるためブロックせず
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行18% BE止まり31%)

## 2026-12-30  (config v3.4 → v3.4)
- 本日 n=1 勝率0%(生0%) 平均-7.22R / 現世代 n=157 勝率30% 平均-1.11R / 累計 n=309 勝率35%
- 変更なし
- メモ: ブロック中 flag:rugcheck_unverified の探索データ n=2/8 (勝率0% 平均-1.95R): 解除判断には不足
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: setup:dip_rebound は不調だが、許可するsetupが2未満になるためブロックせず
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行18% BE止まり33%)

## 2026-12-31  (config v3.4 → v3.4)
- 本日 n=5 勝率0%(生0%) 平均-1.74R / 現世代 n=169 勝率31% 平均-1.11R / 累計 n=321 勝率35%
- 変更なし
- メモ: ブロック中 flag:rugcheck_unverified の探索データ n=2/8 (勝率0% 平均-1.95R): 解除判断には不足
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: setup:dip_rebound は不調だが、許可するsetupが2未満になるためブロックせず
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行18% BE止まり32%)

## 2027-01-01  (config v3.4 → v3.4)
- 本日 n=4 勝率0%(生0%) 平均-0.97R / 現世代 n=187 勝率30% 平均-1.10R / 累計 n=339 勝率35%
- 変更なし
- メモ: ブロック中 flag:rugcheck_unverified の探索データ n=2/8 (勝率0% 平均-1.95R): 解除判断には不足
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: setup:dip_rebound は不調だが、許可するsetupが2未満になるためブロックせず
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行17% BE止まり31%)

## 2027-01-02  (config v3.4 → v3.4)
- 本日 n=3 勝率67%(生67%) 平均-0.39R / 現世代 n=194 勝率30% 平均-1.07R / 累計 n=346 勝率35%
- 変更なし
- メモ: ブロック中 flag:rugcheck_unverified の探索データ n=2/8 (勝率0% 平均-1.95R): 解除判断には不足
- メモ: ブロック中 setup:counter_trend_bounce の探索データ n=7/8 (勝率57% 平均-0.33R): 解除判断には不足
- メモ: setup:dip_rebound は不調だが、許可するsetupが2未満になるためブロックせず
- メモ: Exit調整: 発動条件(TP1手前反転>=30% / 即逆行>=60%&赤字 / TP1後建値止まり>=70%)に該当なし (TP1手前0% 即逆行18% BE止まり30%)
