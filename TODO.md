# TODO — logplot MCP server（外部 agent 控制介面）

狀態（2026-10-20 整理）：**Phase 1–2.5、M1–M5 全部完成並上線**；N12（gap 偵測）已落地——`list_files` 加 `gap_threshold_s`；N7 殘差（首現時間＋免 pattern 清單入口）已落地——新工具 `list_values`；N16 已落地——`transitions` 行帶 `t_end`。agent 端接入＝workspace skill `.agents/skills/logplot/SKILL.md` + `logplot.py` 內建 client（`status` / `tools` / `call` / `batch` / `start`）。**V1（端到端 smoke）已落地**——`test_mcp_e2e.py` + `testdata/make_mini.py`（13 項，需桌面 session、`LOGPLOT_E2E=1`）。**待辦已收斂**：V2 可直接做（★），N15 可選，D1 已完成，R2 凍結；`test_mcp_regressions.py` 41 項全綠。

- 本檔只保留**決策、硬限制、介面契約、待辦、風險**。完成紀錄（Phase 1/2、Phase 2.5 的 W1–W11、M1–M5 里程碑、方案 1 落地與驗證）已移除，細節查 git 歷史（2026-10-16 之前的版本）。
- 待辦編號沿用已併入本檔的 `suggest.md` 的 `N#` / `R#`（該檔已刪除，編號仍是雙方共同語彙）。★ ＝ 建議先做。
- 目標：讓外部 agent（omp）透過 MCP 直接驅動**執行中**的 logplot GUI —— 載入 log、查值、繪圖、跳時間點。不在 UI 內養對話框、不管 LLM key。

## 已定案的決策

| 項目 | 決定 | 理由 |
|---|---|---|
| 傳輸 | **MCP Streamable HTTP**，只 bind `127.0.0.1:8790` | 要驅動使用者眼前那個 GUI 實例；stdio 由 client 另啟子行程，會變成第二個無 GUI 的 logplot |
| 依賴 | **零新依賴**（stdlib `http.server` / `json` / `threading`） | PEP 723 inline block 與 PyStand runtime 是兩套世界，加 `mcp` SDK 要同步兩處，且 pydantic-core/httpx/anyio/uvicorn 都得進 `build.py` 的打包分流 |
| 程式碼位置 | **全部留在 `logplot.py` 內**（含 per-call client） | `update_script()` 只替換 `sys.argv[0]`，另開模組不會被更新機制帶到 |
| 執行緒 | HTTP 跑 daemon thread；工具呼叫 marshal 回 GUI thread | `self.series` / `self.model` / ViewBox 只能在 GUI thread 觸碰 |
| 埠預設 | **啟動即開 8790**，`--mcp-port PORT` 換埠、`--mcp-port 0` 關閉 | 使用者慣用的啟動方式即可用，不必每次記旗標 |
| 認證 | 可選 Bearer token：`--mcp-token` 或 `$LOGPLOT_MCP_TOKEN`；**不寫進任何檔案** | repo 公開；探索檔是世界可讀的 |
| 破壞性工具 | **永久不開放** | `remove_all_files` / `remove_file` / `save_state` / `load_state` / `update_script` |
| 唯一契約 | **只假設 CSV 與第一欄是 timestamp**；不得內建任何 payload 文法或值語意 | 實務上格式與形態繁多；依「看過的 log 內容」寫死的解析，下一批 log 就失效 |
| 語意來源 | 使用者載入的 SignalList（`display_name`）或呼叫端參數；伺服器只回結構事實 | 同上（⚠ 目前無載入入口 → N15） |
| `kind` 的角色 | **僅描述 viewer 怎麼畫**，不作為輸出策略的依據；不以基數自動重判 enum / code | `AI_W1`=〔0,1,16,17,256,272,273〕、`SVOHR1`=〔0,18615…18623〕與 `mpc_ctrl_state`=〔1,2,7,8,9,10,12〕結構上不可分 |
| headless / stdio 模式 | **不做**（2026-10-08 決定，2026-10-15 覆核維持） | 需求是驅動 GUI，不是無頭批次；是否翻盤見 R2 |
| agent 端接入 | **workspace skill + `logplot.py` client**（取代舊的用戶層 `~/.omp/agent/mcp.json` 連線與獨立 `logplot_mcp.py` proxy） | omp 的 MCP 連線只在 session 啟動且沒有 lazy 模式，未連上過的 HTTP server 不再被探測（GUI 沒開時工具不存在）；client 是 per-call、零依賴、跨 agent，server 端零改動 |
| client 執行方式 | **一律用 `<log_tools>\runtime\python.exe`**，不用 PATH `python`，不用 `logplot.exe` | Windows 的 PATH `python` 常是 Store 空殼（exit 9009 無訊息）；`logplot.exe` / `logcsv.exe` 是 PyStand **GUI** 版 launcher，會把 stdout/stderr 綁到 `CONOUT$`，pipe／重導向一律 0 bytes（見「風險」） |
| 大結果的傳遞 | client 端落檔：`call --out FILE`、`batch --out-dir DIR`，stdout 只回 stub `{tool, ok, rows, file, bytes}`；**不做 server 端 `max_items` / `offset` 分頁** | 截斷發生在 agent 的 stdout 傳輸，不是回應本身；落檔一次解決 `call` 與 `batch`。server 端分頁要為每個工具定義「哪個鍵、怎麼續傳」的語意，成本高且無實證需求（N6 的另一條路） |
| 已放棄路線 | UI 內建對話 agent（openai SDK + `QDockWidget` + 本機 llama.cpp） | 需在 UI 養對話框、管 key、加依賴；MCP 路線同樣能達到目的且零依賴 |

## 既有程式碼的硬限制

1. **單檔 + 自動更新**：新功能必須寫進 `logplot.py`。
2. **依賴有兩套世界**：PEP 723 inline block（`uv run` 用）與 `build.py` 打包的 `runtime\Lib\site-packages`（PyStand 用）必須同步。目前兩邊都只有 PySide6 / numpy / pandas / zstandard（runtime 無 pyarrow，`load_csv_files` 會自動退回 C engine）。
3. **Qt 物件只能在 GUI thread 觸碰**：`self.series`、`self.model`、`main_vb` 皆為主執行緒狀態。
4. **不要掛進高頻路徑**：`mouse_moved` → `update_crosshair` 每次滑鼠移動都跑，agent 狀態更新不得插入此路徑。

## 架構

```mermaid
flowchart LR
  OMP["omp<br/>skill → logplot.py client"] -->|"POST /mcp (HTTP)"| SRV["McpHttpServer<br/>daemon thread"]
  SRV -->|"bridge.call_requested<br/>Signal(object), queued"| BR["McpBridge<br/>GUI thread slot"]
  BR --> TOOLS["tools dict<br/>(name → fn)"]
  TOOLS --> APP["CSVPlotViewer<br/>series / model / ViewBox / dataframes"]
  BR -.->|"job.event.set()"| SRV
```

關鍵符號（行號會漂，以方法名為準）：`McpBridge` / `McpHttpServer`（協定與 job 排隊）、`CSVPlotViewer.start_mcp_server()`（生命週期，`window.show()` 後啟動）、`SeriesState.kind` / `distinct_count` / `enum_values`（分類與值清單快取）、`_json_value` / `_segment_starts` / `_changed_counts` / `_change_facts`（時間視窗與事實層）、`_window_one` / `_dense_window` / `_drop_short_runs` / `_merge_equal_runs`（視窗模式與去抖）、`_fleet_rows` / `_fleet_cluster` / `_fleet_runs`（跨檔聚類）、`_describe_file` / `file_stats_cache`（載入透明度與快取）、`_tool_find_text` / `_tool_list_values`（文字欄的匹配與列舉）、`_add_tool` 附近的 `_tool_*`（工具 schema 與實作）。

## 協定實作（現況）

手寫 JSON-RPC 2.0 的 MCP Streamable HTTP 子集：`initialize`（echo client 版號，支援 2024-11-05 / 2025-03-26 / 2025-06-18）、`notifications/initialized`（202 空 body）、`ping`、`tools/list`、`tools/call`；`GET /mcp` 回 405（讓 client 靜默停用背景 SSE listener）；不做 SSE 串流。工具回傳含 `content` 的 dict 時原樣透傳（`screenshot_plot` 的 image 走這條），其餘包成單一 text content。逾時 60 s 回 `isError`；待處理 > 8 筆回 `server busy`。

## 測試

`test_mcp_regressions.py`（`unittest`，不需 GUI，用假 bridge 直呼 `McpBridge` 的方法）：

```bash
"<log_tools>\runtime\python.exe" test_mcp_regressions.py
```

覆蓋 fleet 聚類與去抖、`find_changes` 的視窗預設／`kind`／`prefix` 過濾／`sample_start` 與 `sample_end`、`turns` 的折點規則（斜坡／平台／空白／不可比較值）、`diff` 的文字增刪（含 `null` 與 `""` 的分別、累積式成長的實際形狀、數值欄回錯）、兩種窗寫法（`t1`/`t2` 與 `center`/`span` 的解析與誤用）、`kind_reason` 的門檻字串、`call` 的 `-` 讀 stdin 與壞 JSON 提示、HTTP 請求邊界、client 落檔（`_result_name` / `_result_rows` / `_spill_result`）、`list_files` / `load_files` 的 `time_format`（時間轉 ISO、持續時間不受影響、失敗原因）、`list_files` 的 `gap_threshold_s`（嚴格門檻、最寬在前、`gap_count` / 上限截斷、時間跟 `time_format` 而寬度不跟、參數驗證）、`transitions` 行的 `t_end`（`t_end − t == held_seconds`、窗超出資料時夾限在末筆並標 `held_truncated`）、`list_values`（預設列全部文字欄、首現序、空白當值、`limit` 截斷但 `distinct` 完整、窗限制、數值欄可指名、`time_format`），以及 GUI 工具的參數與時間格式（`zoom_to` / `get_view_range` / `measure_delta` 的 `time_format`、`highlight_range` 的標籤／顏色／`append` 解析）。目前 41 項全綠（約 0.6 s）。

`test_mcp_e2e.py`（`unittest`，**真 GUI + 真 `.zst` + 真 HTTP**，13 項，約 0.8 s）——需桌面 session，且以環境變數開關；沒有 `LOGPLOT_E2E=1` 時整組 skip：

```bat
set LOGPLOT_E2E=1
"<log_tools>\runtime\python.exe" test_mcp_e2e.py
```

它在同一個 process 建 `QApplication` + `CSVPlotViewer`，`start_mcp_server(0)` 開真 HTTP、**不 `show()`**，`MCP_DISCOVERY_PATH` 指到 `TemporaryDirectory`。fixture 由 `testdata/make_mini.py` **即時產生**（40 筆、0.5 s、一段 12.5 s gap；analog／enum／text 各一欄），所以不進 repo；`LOGPLOT_E2E_LOG=<real .csv.zst>` 可改載真實大檔（此時只跑結構性斷言）。覆蓋 initialize／ping、`tools/list` 的 17 項、`GET /mcp` 405、`load_files` → `list_files(gap_threshold_s)` → `list_series` → `find_changes` → `list_values` → `get_window`（transitions / snapshot）、未知工具與未知欄位的 isError。**平台限制**：runtime 的 Qt 在 `QT_QPA_PLATFORM=offscreen` / `minimal` 會 fail-fast（0xC0000409，無 traceback、無輸出），所以這支不能進無桌面 CI。GUI 標示的實際外觀仍以真 GUI 截圖做像素分析驗證（見本輪 N8/N10/N11）。

## 工具清單（17 項，全部上線）

| 工具 | 接到哪裡 | 狀態 |
|---|---|---|
| `load_files(paths, time_format?)` | `load_csv_files`（idempotent，失敗列進 `failed[].reason`；`start`/`end` 受 `time_format` 影響） | ✅ |
| `list_files(time_format?, gap_threshold_s?)` | `dataframes` + 逐檔透明度欄位（`timestamp_column` / `timestamp_parse` / `monotonic` / `duplicate_timestamps` / `sampling_median_s` / `largest_gap_s` / `constant_count` / `constant_columns`），慢掃描走 `file_stats_cache`；`gap_threshold_s` 另附逐檔 `gaps: [{t_before, t_after, gap_s}]`（大於門檻的 gap、最寬在前、每檔上限 `MCP_MAX_GAPS`(200)，`gap_count` 永遠完整、超限標 `gaps_truncated`） | ✅ |
| `list_series(file?, detail?)` | `dataframes` + `series` + `active_text_series`；`kinds` / `plotted` / `labels` / `text_tracked`，`values`（enum 值清單）、**`kind_reason`**（每個 kind 的「N distinct vs 門檻」原字串）、多檔 `same_as` 去重、`kind_conflicts`；`detail=true` 另附 `facts`（`distinct` / `changes` / `constant` / `duplicate_of` / `same_timing_as` / `value_pairs`） | ✅ |
| `find_changes(file?, t1?, t2?, kind?, prefix?, limit?, include_unchanged?, time_format?)` | 逐欄 `shift()` 比較（`_changed_counts`），回有變化的訊號與次數（忙的在前）＋未變動計數；`t1` / `t2` 省略＝該檔自己的取樣範圍（全檔），每檔回報 `t1` / `t2` / `samples` / `sample_start` / `sample_end`（窗內實際樣本範圍，空窗時省略）；`kind` / `prefix` 過濾，未變動計數一併限定在過濾內 | ✅ |
| `get_window(file?, column?, columns?, t1, t2, center?, span?, max_points?, mode?, group_by?, every?, agg?, min_duration?, drop_dominant?, tolerance_s?, fleet?, time_format?)` | 七種可指定模式（`segments` / `transitions` / `turns` / `diff` / `summary` / `aggregate` / `snapshot`）與兩個降級形態（`deviations` / `dense`）；窗可用 `t1`/`t2` 或 `center`/`span`；多檔省略 `file` → `files: [{file, …}]`、`fleet=true` → 跨檔聚類 `[{value, t_start, t_end, n_files, files}]` | ✅ |
| `find_text(pattern, regex?, ignore_case?, file?, columns?, t1?, t2?, center?, span?, limit?, time_format?)` | 對窗內去重後的字串值比對；回每欄命中數 / 去重命中值 / 前 N 筆 `[t, file, column, value]` | ✅ |
| `list_values(file?, columns?, t1?, t2?, center?, span?, limit?, time_format?)` | 免 pattern 的列舉（異常總覽入口）：每欄 `factorize` 一次掃描，回相異值依**首現序**的 `values: [{value, first_seen, count}]`（空白以 `null` 列）；`distinct` 永遠完整，`limit`（預設 50）截斷標 `truncated` | ✅ |
| `search_text(q, limit?, time_format?)` | `search_input.setText` + `search_global_text()`（驅動 GUI 搜尋表，`q` 是 regex） | ✅ |
| `get_view_range(time_format?)` | `main_vb.viewRange()`（唯讀；`main` + `right` 的 x / y） | ✅ |
…
| `zoom_to(t1, t2, center?, span?, time_format?)` | `main_vb.setXRange` + 依已畫曲線算 y 範圍；回聲窗（`x` / `y` / `tz`） | ✅ |
| `highlight_range(ranges, append?, time_format?)` | 每段 `[t1, t2, label?, color?]`：`pg.LinearRegionItem` 加進 `mouse_vb` 覆蓋層（≤64 段、不可互動，色盤依段序循環）、極窄段補虛線標記線、標籤用 `pg.TextItem` 釘在視窗頂端；`append=true` 保留既有標示，否則取代。回應 `{appended, count, tz, ranges: [{t1, t2, label, color, marker}]}` | ✅ |
| `measure_delta(t1, t2, center?, span?, time_format?)` | `measure_line{1,2}` + 啟用 measure mode（回應明報） | ✅ |
| `plot_series` / `unplot_series` | `column_item.setCheckState()` → `on_item_changed` | ✅ |
| `compute_series(file?, column, mode)` | `create_computed_series`（`1nd` / `2nd` / `abs`；字串欄先回錯，避免 modal 卡死） | ✅ |
| `set_timezone(offset)` | `set_timezone_offset`（-12…+12，各窗回應的 `tz` 即回讀） | ✅ |
| `screenshot_plot` | `plot_widget.grab()` → PNG base64（MCP image content，僅 vision 模型有用） | ✅ |

## 工具參數慣例／輸出契約

- 檔案識別一律用 `file`（值為 `list_files` 回報的完整路徑），輸出也用 `file` 當鍵。`_resolve_file()` 依序：完全相符 → `normcase(abspath())` 正規化比對（大小寫 / 斜線差異可通過）→ 唯一 basename；都不中就報錯並列出已載入檔案。**`file` 可省略**：單檔時各讀取工具直接作用於該檔；多檔時省略＝全部已載入檔（`get_window` 回逐檔條目、`find_changes` / `find_text` 同慣例）。
- 訊號識別一律用 `column`，值取自 `list_series` 的 `numeric_series` / `string_series`。`columns=[...]` 可一次讀多欄（回覆把每欄結果放進 `columns` 清單；單一 `column` 維持扁平回覆）。
- `list_series` 每檔上限 `MCP_MAX_SERIES_PER_FILE`（400），超過時 `truncated: true` 並附 `series_count`；空欄位（`text_tracked` / `labels`）直接省略。
- 時間一律 Unix 秒（UTC, float）為預設；`t1` / `t2` 也接受 ISO 8601（naive 字串用 viewer 時區解讀）；`time_format: "iso"` 讓回應的時間變成帶偏移的 ISO 字串（毫秒先四捨五入再格式化）。回應一律附 `tz`。`t ≥ 1e11` 視為 ns。
- **gap 回報（`list_files` 的 `gap_threshold_s`）**：`gaps: [{t_before, t_after, gap_s}]` 列出 timestamp index 上**嚴格大於**門檻的 gap（門檻等於 `largest_gap_s` 時回 `gap_count: 0`，不需再掃一次）、最寬在前、每檔上限 `MCP_MAX_GAPS`(200)；`gap_count` 永遠是完整數目，超限附 `gaps_truncated`。`t_before` / `t_after` 跟隨 `time_format`，`gap_s` 一律數值秒，且與 `largest_gap_s` 同源同 float（最寬一條必然相等）。實作：`_index_gaps`（純 numpy，index 一次 diff）＋ `CSVPlotViewer.file_gaps`（`file_scan` 快取早退）；`gap_threshold_s` 未給時回應零差異（舊呼叫端無影響）。
- **兩種窗寫法**：任何吃時間窗的工具都接受 `t1`/`t2`，或 **`center`/`span`**（「某瞬間前後 N 秒」，兩者必須成對、且不得與 `t1`/`t2` 混用；`span` 必須為正數）。解析集中在 `_window_args`，所以 `get_window` / `find_changes` / `find_text` / `list_values` / `zoom_to` / `measure_delta` 行為一致。`get_window` / `zoom_to` / `measure_delta` 的 schema 不再把 `t1`/`t2` 列為 required（少了窗會回明確錯誤：`give 't1' and 't2', or 'center' and 'span'`）。
- `kinds` 是 viewer 自己的繪圖分類，由 `SeriesState.kind` 單一來源計算並記憶：`enum`（右軸車道，distinct 少）／`analog`（主軸）／`text`（自由文字，只追蹤不畫）。門檻為 `STRING_TEXT_THRESHOLD`(15) 與 `NUMERIC_ENUM_THRESHOLD`(3)。**`list_series` 同時回 `kind_reason`**（與 `kinds` 同鍵、同長度）：每個分類的原字串，如 `"7 distinct strings < STRING_TEXT_THRESHOLD 15"`、`"190611 distinct values >= NUMERIC_ENUM_THRESHOLD 3"`、`"0 distinct values < NUMERIC_ENUM_THRESHOLD 3"`（全空白欄）——「為什麼這欄是 analog」不必再猜，也不用另跑一次計數。實測 125 欄檔的 list_series 檔內條目 17.7 KB（多檔同 schema 時仍只回一份 + `same_as`）。
- **時間視窗表示法（`find_changes` / `get_window` 共用）**：變化清單 `segments: [[t, value], …]`，值的有效範圍**到下一段為止**（最後一段到 `t2`，`t2` 超過資料末筆時夾限到資料末筆並標 `held_truncated`）。區間雙端閉區間。
- **空白（NaN）對空白算「沒變」**：物件欄與數值欄都一樣；`_unchanged_mask()` 是唯一比較規則。輸出時 NaN 一律轉 `null`，payload 必為合法 JSON（不含 `NaN` 字面值）。
- **七種可指定的 `mode`**：`segments`（預設）／`transitions`（`[t, from, to, held_seconds, t_end]`，起始狀態 `from` 為 `null`，**每段一列**故列數＝段數；`held_seconds` 屬**新值**、`t_end` 是該段停止的瞬間，`t_end − t == held_seconds`，免再從下一列反推區間）／`turns`（只回變化方向反轉的點：`[t, value, 距上一個折點的秒數]`，第一列 `null`；單調斜坡只留兩端、平台不製造折點、空白樣本是邊界，字串欄回錯。**結構性、無語意**：計數器的 ramp 起訖與歸零就是它的折點）／`diff`（累積式文字的增刪：`[t, added, removed]`，只留共同頭尾以外的部分；`added`/`removed` 為 `null` 表示「那一側不存在」（首列沒有前值、或新值變空白），`""` 表示那一側有值但沒變動；**純文字修剪、不切 token、不讀 payload 文法**（與 R1 一致）。數值欄回錯）／`summary`（必須搭配 `group_by`：`transition` 或 `value`）／`aggregate`（必須搭配 `every` 秒與 `agg`，桶界線對齊 epoch，回 `buckets`）／`snapshot`（某一瞬間每欄最後一筆；`t1 == t2` 時的預設，明示的 `mode` 優先）。降級形態：`deviations`（`drop_dominant` 觸發，`[t_start, t_end, value]`）與 `dense`（超預算摘要，數值欄 distinct ≤ `MCP_MAX_DISTINCT_VALUES`(20) 時附 `values`）。
- **`diff` 的實測（105 檔 `alarm_data` 全檔，48 列）**：`transitions` 12 547 B → `diff` **6 218 B（−50%）**；對 `segments`（6 662 B）只小 7%——`transitions` 的浪費是結構性的（每個值同時當 `from` 與 `to` 寫兩次），`diff` 正好把它去掉，而 delta 本身仍可能很長（整段被換掉時兩側都要寫）。真正要再往下壓只剩「字典式 tokens」（相異組只寫一次、其後引用；本例 20 組 ≈ 995 B）——那需要一條切分規則（如 `)(` 邊界）並讓呼叫端解引用，屬於對 payload 結構的主張，暫不採用。delta 是**文字片段**，可能從某一組中間切開；要還原完整值就把 `added` 接在前一列的值後面。
- **預算規則**：任何形式裝不下 `max_points` 就轉 `dense`（預設 `MCP_MAX_WINDOW_POINTS`(500)、上限 `MCP_WINDOW_POINT_CAP`(5000)）。三個例外：`summary` 限制群組列數並標 `groups_truncated`（`group_count` 永遠完整）；`aggregate` 超預算回**參數錯誤並附最小可行的 `every`**（桶數由呼叫端決定，靜默截斷會藏掉該模式的意義）；`turns` 先算折點才看預算（實測 1 h 窗的 `mpc_ctrl_t_play`：11 964 樣本 / 8 071 次變化 → **18 列 / 950 B**，三次歸零時間與 pandas 獨立計算逐毫秒相符；若折點本身超過 `max_points` 才轉 `dense`）。
- **`min_duration`（去抖動）**：短於 N 秒的區段丟棄、由前一段延伸覆蓋，去抖後相鄰同值再合併，回報 `segments_before` 以示透明；**所有模式皆適用**。`drop_dominant` 只保留非最長值區間，僅 `segments` 適用。
- **`window_too_small`**：窗內樣本數 < 2（含空窗、單樣本、`t1 == t2` 落在樣本旁）時附旗標；單樣本仍回該值。
- **`find_changes` 的視窗與過濾**：`t1` / `t2` 省略＝該檔自己的 first / last sample（全檔）；`kind`（viewer 的分類，per file）與 `prefix`（欄名前綴）同時作用於 `series` 與 `unchanged_series`。`unchanged_series`（計數）永遠回；**名稱清單需 `include_unchanged: true`**（只在單一檔案時提供），並受 `limit` 上限。排序為變化次數遞減，同數時依 `file` / `column`。
- **`find_text` 只比對窗內去重後的值**：literal 為預設，`regex=true` 才編譯；防護為 pattern 長度上限 200、巢狀量詞啟發式拒絕、逐值 try/except、5 s 總時限。每欄最多取 `limit` 筆後全域排序，故 `matches` 是時間序樣本、完整命中數在 `series[].count`。
- **`list_values`（N7 殘差：首現時間＋免 pattern 的清單入口）**：免 pattern、免窗——`file` / `columns` / `t1` / `t2` 全可省略（預設＝全部已載入檔、全部文字欄、全檔；指名數值欄亦可）。每欄 `pd.factorize(use_na_sentinel=False)` 一次掃描＋`np.minimum.at` 一趟求首現位置：`values: [{value, first_seen, count}]` 依**首現序**排列；完整 `distinct` 數目永遠回，`limit`（預設 `MCP_MAX_LISTED_VALUES`(50)）超限截斷並標 `truncated`（與 `gap_count` 同慣例）。**空白（NaN）是一個值**，以 `null` 回報——「平時空白、偶爾有值」的 alarm 欄正是目標形狀；注意這與 `list_series` 的 distinct 計數是兩個視角（後者排除 NaN，全空白欄報 `0 distinct`），別混用。5 s 牆鐘 deadline 與 `timed_out` / `not_listed` 與 `find_text` 同慣例。實測 287 960 樣本、45 273 個相異值的 msg 檔：0.07 s，截斷後 payload 8 KB。
- **`fleet`**：僅多檔、單 `column`、`segments` / `transitions` 適用；各檔 run 依（值、起點落在 `tolerance_s` 內，預設 `MCP_FLEET_TOLERANCE_S` = 1.0 s）聚類，受 `max_points` 預算並標 `fleet_truncated`；`tolerance_s` 無 `fleet` 時回錯；不支援 `summary` / `aggregate` / `snapshot`（跨檔約化語義未定義，明確回錯而非隱性降級）。
- **`load_files` 的載入透明度**：每檔附上表列欄位，必要時附 `timestamp_ambiguous`（解析後範圍落在 1990–2100 之外）；`failed[].reason` 是真正的例外字串（單欄 CSV → `ValueError: no data columns…`）。`list_series` 第一次讀一檔會替每欄做一次全欄 distinct 計數（125 欄約 0.5 s，在 GUI thread），之後由 `SeriesState` / `file_stats_cache` 快取；失效點為 `load_csv_files` / `remove_file` / `remove_all_files` / `create_computed_series`。

## 重構時勿弄丟（實測好用的契約）

- `list_series detail` 的 `duplicate_of` / `same_timing_as` / `value_pairs`：一次呼叫把數十個動態訊號歸併成幾組（狀態機、位置類、溫控類），是快速建立事件軸的關鍵。
- `get_window` 的 `samples` / `sample_start` / `sample_end` / `held_truncated`：gap 與截斷判斷全靠它們。
- enum 先給 `values` code table；`time_format: iso` 的預設偏移正好是使用者時區（+08:00）。
- 「structure, not semantics」紀律：server 不解釋 `95.3` 的意義，逼得解讀必須明確標成推測。
- backpressure（≤8、串行）與 `batch` 逐行 `{tool, ok, …}` 契約。
- 跨檔聚類把「同一現場事件、多節點各自記錄」變成一行（九節點實測散布 ≈1.1 ms）。
- 多檔 `get_window` 的單檔條目與單檔呼叫**逐位元相同**（舊呼叫端零影響）。

## 維持不做（決議）

內建任何內容文法解析（alarm / LOG / msg / hex）；以基數自動重判 `kind` 或聲稱「碼表」；通用謂詞引擎 `find_events(prev(x)!=y)`；`kind` 覆寫參數（實測只影響 metadata，`dense` 分支依 `dtype` 判斷，會是沒有作用的多餘欄位）；headless / stdio；破壞性工具；`get_value` / `get_at` 單點查值（由 `t1 == t2` 的 snapshot 覆蓋）。

## 待辦

順序（★ 先做）：**V2 → N15（若使用者實際在用 SignalList）→ R2（凍結）**（D1 已完成）。

### A. 驗證缺口（不需決議）

**★ V2 — `find_text` / `list_values` 的 5 s 預算分支**

- 不改 production：patch `logplot.time.perf_counter` 成可控假時鐘，讓 deadline 在欄位層（第 2 次檢查）或 1024 個 distinct 之後（第 3 次）被跨過。
- 驗 `find_text` 的 `timed_out` / `not_searched`（且被切的欄位**沒有部分計數**）、`list_values` 的 `timed_out` / `not_listed`，以及兩者的 `files` 條目仍完整。
- 完成條件：2–3 個 regression 覆蓋目前唯一沒被走到的錯誤分支。

### B. 語意對映（需決議）

| # | 項目 | 說明 |
|---|---|---|
| N15 | `load_signal_list` tool（可選） | SKILL.md 原本寫「意義來自 loaded SignalList」但 17 個 tool 無載入入口——**文件已在 2026-10-16 改成「沒有工具會載入 SignalList，自己讀或問使用者是哪個檔」**，所以「文件承諾了、能力不存在」這條已經不成立。若要做，形狀是 `load_signal_list(paths, file?)`：重用 `load_signallist_files` 的既有解析（第一欄 key、第二欄 label，不引入新文法），套用到指定／全部已載入檔的 `display_name`，回每檔 `applied` / `unmatched`（附前 N 個未對到的 key）；`list_series.labels` 就是 join 結果。成本：一個 tool + 1–2 個 regression + SKILL.md 一句。**使用者若沒在用 SignalList，就不做**（低基數 **text** 欄的 distinct values 已由 `list_values` 回） |
| R1 | 語意相關的既有決議 | enum `labels` 碼表不內建（以 `values` + 使用者 / SignalList 補語意）；`alarm_data` 不解析內容文法（**已以 `mode="diff"` 落地**：只做文字增刪、不切 token、不解讀 `i:`/`o:`/`s:`/`m:`）；`kind` 單檔門檻誤標只報不統一；「呼叫端覆寫 `kind`」不採納 |

### C. 文件小改（不需決議）

**D1 — SKILL.md 補 `gap_threshold_s`** ✅（2026-10-21）

- N12 已上線，SKILL.md 的典型流程 step 1 已補：`call list_files '{"gap_threshold_s": 5}'` → 逐檔 `gaps: [{t_before, t_after, gap_s}]`（嚴格大於、最寬在前、`gap_count` 永遠完整），適合先定位「機器沉默了多久」再進 `get_window`。
- 文件一行；不需測試。

### D. 架構（凍結，需產品決議）

- **R2a 抽出 Qt-free `LogQueryEngine`**：把 `_tool_*` 抽離 Qt，讓契約測試變成純 pandas。只有 `load_files`（`viewer.load_csv_files`）與時區讀取（`viewer.x_axis.utcOffset`）真的綁 GUI；`viewer.series` 需確認只讀資料欄位。
- **R2b 若做 batch CLI，四條硬約束**：① 必須單 process 多查詢（stdin JSONL / `--script`），否則比 MCP 慢 40 倍以上；② 必須 lazy import Qt（否則每次多付約 1.9 s）；③ 必須與 MCP 共用同一份 `_tool_*` 與輸出契約；④ `sys.stdout.reconfigure(encoding="utf-8")`（cmd.exe 預設 cp950）。
- **凍結理由**：query 層的契約測試已用 partial bridge 在純 pandas 上跑（41 項），V1 已補上 GUI／HTTP 的 wiring（13 項 e2e）；抽 engine 的邊際收益主要是 R2b 的 CLI。**不要單獨啟動 R2a**；要動就是 R2a → R2b，且先承認「無人在場、跨檔批次分析」是第二目標（跨 20 份 `.zst` 掃同一套判準、可排程、可中斷長查詢）。

## 風險／已知限制

- **context 爆掉**：工廠 log 動輒百萬列，工具永遠不回傳原始 df，只回聚合摘要與下採樣點。
- **tool schema 精簡**：模型對巢狀 object 與 enum 耐受度低，schema 手寫成扁平 `string` / `number` / `boolean`。
- **GUI 阻塞**：GUI 開著 modal dialog 時工具會卡住，靠 `Event.wait` 逾時回錯（60 s）；HTTP 本身已在 worker thread。同一個 GUI 的 GUI thread 仍序列化（並行度 1），而 `server busy` 的守門檻只數「**排隊中**的呼叫」（`MCP_MAX_PENDING_CALLS` = 8）：實測 40 個快速的 `find_changes` 全檔併發**全部成功**（2.5 s 跑完，因為單次只有 ~0.06 s、佇列沒堆起來），要觸發得靠慢呼叫（大 `load_files`、重窗、modal dialog 佔住 GUI thread）。所以「≤8」是安全預設，不是硬牆。
- **`logplot.exe` / `logcsv.exe` 不能當 client**：兩者與 `_software/PyStand-v1.1.5-exe.zip` 的 `PyStand-x64-GUI/PyStand.exe` 位元組相同；PyStand GUI 版在跑 `logplot.py` 前 `AttachConsole` + `freopen("CONOUT$")`，並在 Python 端把 `sys.stdout` 設成 `CONOUT$`，所以 pipe／`> out.json`／agent 捕捉一律是 **0 bytes**（實測 `status` exit code 正確但 stdout+stderr 空、`--help` 空）；attach 不到 console 時輸出進 NUL、例外改跳 MessageBox。要單一 exe，得改用 zip 內的 `PyStand-x64-CLI/PyStand.exe`（已實測 pipe 正常），代價是雙擊 GUI 時多一個 console 視窗。另：部署的 `D:\log_tools\logplot.py` 已含 MCP（實測 `status` 可用）。
- **omp 會改寫字串參數**：送出前把字串值中「像內部 URL」的（含 `local://`、file-backed 內部 URL）換成實際檔案路徑，參數驗證要以改寫後的 payload 為準；另 `i` 欄位會被剝除。
- **埠衝突**：第二個實例 bind 失敗只印 `[mcp] could not listen on 127.0.0.1:8790`，程式照常運作，不影響正在跑的那個。
- **強制終止留探索檔**：非正常關閉會留下探索檔（只在 `closeEvent` 刪除）；客戶端以 `discovery_stale: true` 辨識，`start` 會覆蓋。探索檔與 launch log 的路徑由 client 的 `discovery_file` / `launch_log` 欄位為準（`tempfile.gettempdir()` 找不到可用 temp dir 時會回退到行程的 cwd，實測可能落在 `<log_tools>`）。
- **格式假設**：任何以「看過的 log 內容」為依據的解析（欄名語意、值文法、單位、碼表）都會在下一批 log 失效；伺服器不得內建語意。時間戳解析鏈亦同——已測的檔全命中同一 format 分支屬清單巧合，解析歧義只以 `timestamp_ambiguous` 回報。
- **Unix 秒是 float**：2026 年解析度約 240 ns，把 `list_files` 回的 `end` 原樣丟回去當 `t1 == t2` 可能落在樣本旁邊（回 `samples: 0`），已用 `window_too_small` 明示。
- **`find_text` 的 ReDoS 殘餘風險**：`re` 無可中斷的比對，**單一值的災難性回溯仍會卡到 client 逾時**；現有防護為 pattern 長度上限、巢狀量詞啟發式、5 s 牆鐘預算（在「多個值」層級檢查）、逐值 try/except。要根治需換有時限的 regex 引擎＝加依賴，與零新依賴衝突。**5 s 預算路徑本身未被測試涵蓋**（要觸發它得先有能繞過啟發式又會卡住的 pattern；待辦 V2 用假時鐘補上）。`search_text` 的 `q` 走 `str.contains`，沒有這四道防護（比對範圍僅已勾選的文字系列，規模小得多，但呼叫端仍應避免病態 pattern）。
- **端到端契約覆蓋**：原 286 項的 `mcp_test.py`（真 GUI + 真 `.zst` + 真 HTTP，基線是案例 C 九檔 `log-20260928_mpc_ctrl_101…109.csv.zst`，206 欄同 schema）已移除——那批 fixture 不在 repo 內，`C:\Users\viking\test-log` 也已不存在，套件無法重現；它的 ground-truth 產生器（`_tmp/measure_fleet.py`、`_tmp/fleet_ground_truth.json`）與執行時產生的 `_tmp` fixture 一併刪除。現在的自動化是 `test_mcp_regressions.py`（41 項單元）＋ `test_mcp_e2e.py`（13 項 e2e smoke，真 GUI／HTTP／`.zst`，開關見「測試」）。e2e 的 fixture 由 `testdata/make_mini.py` 即時產生（不進 repo），只覆蓋 protocol 與查詢主幹，不是舊 286 項的完整契約回歸；`QT_QPA_PLATFORM=windows` 是硬限制（`offscreen` / `minimal` 會 fail-fast 0xC0000409），所以它不能進無桌面 CI。
- **pyqtgraph 0.13.7 的 `TextItem` 兩個坑**（畫標示時踩到）：`fill=` 的填色多邊形會被畫在字形之上（標籤變成暗塊），而 `anchor=(0, 1)` 會把文字擺到 anchor 點**上方**（釘在視窗頂端時被裁掉）。現在的寫法是 `anchor=(0, 0)`、不給 `fill`、顏色用 `QColor(...).lighter(140)` 以確保在黑色背景上可讀；`LinearRegionItem` 沒有 `setOpts` / `setPen`，只能用 `setBrush` + `setMovable`。
- **skill 只在 session 邊界被重讀**：新 session 或 `/clear` 之後才會進系統提示的技能清單。
