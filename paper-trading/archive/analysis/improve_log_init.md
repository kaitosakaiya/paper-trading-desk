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
