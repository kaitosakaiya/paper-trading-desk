# ダッシュボード構成（データ層と表示層の分離）

対象: ペーパートレーディングデスク ステータス Page ／ データ: `/workspace/paper-trading/status.json`

## 3層構成

1. **ソース（台帳）**
   - ペーパー: `ledger.json`（残高・ポジション・約定）、`/workspace/paper-desk/exit-logger/events.jsonl`（全決定の時系列）、`ticket_*.json`（仮想チケット）
   - ライブ（将来）: 未構築。取引所には接続していない。
2. **status.json（ダッシュボード用スナップショット）**
   - トップレベル `mode`: `"paper"` | `"live"`
   - `data_source.kind`: `"paper_ledger"`（現在）／ ライブ用の種別は将来追加
   - `mode_badges`: paper → `PAPER MODE・実資金なし`、live → `LIVE MODE・実資金`
3. **Page（表示層）**
   - 先頭に埋め込み定数 `STATUS`（status.json のコピー）
   - その直後の **データアダプタ `adaptStatus(raw)`** だけが生データを読み、表示用の `DashboardData`（KPI・ゲージ・パイプライン各段の件数と脱落理由・PnL曲線・チケット・ログ・Phase 3指標・モードバッジ）に変換する
   - 各パネルは `DashboardData` だけを受け取り、生データのキー名や mode を直接参照しない

## ペーパー → ライブの差し替えポイント（約1ヶ月後・ユーザーの明示承認後のみ）

| # | 場所 | 変更内容 |
|---|------|----------|
| 1 | ソース | ライブ台帳を用意（取引所接続は別途ユーザー承認が必要。このダッシュボードは発注しない） |
| 2 | status.json 生成 | ライブ台帳から同じスキーマで status.json を作る（キー名は変えない） |
| 3 | status.json `mode` | `"paper"` → `"live"`。バッジ・配色（ライブは警告色の枠）が自動で切り替わる |
| 4 | Page の `STATUS` 定数 | 新しい status.json の内容で置き換える（Page は外部ファイルを直接読めないため埋め込み） |
| 5 | アダプタ | ライブ固有の項目が増えた場合のみ `adaptStatus` に変換を追加。パネル側は変更しない |

## 更新手順（通常）
1. Bot の報告を status.json の該当箇所（`pipeline.bots.*.scans`、`reviews`、`virtual_tickets`、`trades`、`activity_log`、`phase3_metrics`）に追記
2. Page の `STATUS` 定数を同じ内容に更新（EditCanvas）
3. アクティビティログは ExitLogger の `events.jsonl` にある行だけを載せる（作らない）

## 補足: アニメーション方式（2026-12-08 15:20 JST 改訂）
- 以前の版はCSSキーフレーム（`<style>`）と、`prefers-reduced-motion: reduce` で全アニメ・カウントアップを無効化する実装だった。
  reduced-motion が有効な環境では完全に静止して見えたため（Chromium でエミュレートして再現: CSSアニメ0本・2枚のスクリーンショット差分0px）、方式を変更。
- 現行版は単一の requestAnimationFrame ループ（JS）が ref / SVG属性を直接更新する。`<style>` や CSSキーフレームには依存しない。
  reduced-motion のときは停止せず速度を 0.45 倍に落として継続（MOTION 定数）。rAFが動かない環境向けに約2.5秒のフォールバックで最終状態を表示する。
- 表示データ: GeckoTerminal(15分足OHLCV・プール統計)＋RugCheck＋GoPlus を 2026-12-08 14:59 JST に取得した値。売買・損益は一切生成していない。
