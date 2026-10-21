---
name: logplot
description: Drive the running LogPlot desktop log viewer (CSV / CSV.ZST machine logs) over its localhost MCP endpoint — load logs, list signals, screen which signals changed, read time windows and snapshots. Use when the user names a logplot instance or a `*.csv.zst` / machine-controller log (`mpc_ctrl_mode`, `alarm_data`, `servo_alarm_*`, `t_play`, `st_*`), or asks which signal changed when / what happened at a timestamp. 當使用者要看 logplot、要載入或查詢某份機器 log 的訊號、找異常時點或某瞬間的值時使用。
---

# Driving LogPlot from the command line

`logplot.py` in `<log_tools>` provides a stdlib-only command-line client for the MCP
endpoint of a **running LogPlot GUI**. Client commands run before GUI dependencies are
imported. Every call acts on the window the human is looking at, so **the user sees
every change** (files loaded, series plotted) immediately.

Nothing is started, connected, or loaded until you run a command — the client half of
MCP lives in `logplot.py`, not in the agent's session.

## Setup — locating `<log_tools>`

`<log_tools>` is the deployment directory that holds `logplot.py` and its embedded
interpreter `runtime\python.exe`. This skill may be installed anywhere — a project
`.agents/skills`, a user-level skills directory, a copy handed to a colleague — so
**never derive `<log_tools>` from this file's own location**. Resolve it in this order:

1. `$LOGPLOT_DIR` — the client's own convention (`start`'s `--logplot-dir` defaults to it).
2. A `log_tools` directory on this machine. Check each candidate and keep the first that
   holds **both** `logplot.py` and `runtime/python.exe`:

   ```bash
   for d in "$LOGPLOT_DIR" /c/log_tools /d/log_tools "$HOME/log_tools" "$PWD/log_tools"; do
     if [ -f "$d/logplot.py" ] && [ -f "$d/runtime/python.exe" ]; then echo "$d"; break; fi
   done
   ```

   Windows equivalents: `C:\log_tools`, `D:\log_tools`, `%USERPROFILE%\log_tools`, and
   the directory the logs themselves live in (`log_tools` is often a checkout sitting
   next to the log files).
3. Ask the user for the absolute path and reuse it for the rest of the session; write it
   into this file only if this copy is the user's own — a shared or project copy stays
   machine-agnostic.

Never substitute a different interpreter just because `<log_tools>\runtime\python.exe` is
missing — a wrong Python may import a different `logplot.py` or none of the deployed
dependencies.

In the examples below `<log_tools>` is that absolute directory; the client runs from any
working directory because every path passed to it is absolute.

## Prerequisites

### Windows: run the deployed interpreter, never PATH `python`

Windows ships a `python.exe` App-Execution-Alias stub in `%LOCALAPPDATA%\Microsoft\
WindowsApps`. It is first on PATH, prints nothing and exits **9009** when the Store app
is not installed, so a call looks like it silently did nothing. Always name the deployed
interpreter explicitly:

| Shell | Invocation |
|---|---|
| cmd.exe | `"<log_tools>\runtime\python.exe" "<log_tools>\logplot.py" status` |
| PowerShell | `& "<log_tools>\runtime\python.exe" "<log_tools>\logplot.py" status` |
| bash / git-bash | `"<log_tools>/runtime/python.exe" "<log_tools>/logplot.py" status` |

PowerShell needs the `&` call operator in front of a quoted path; backslashes and
forward slashes both work, but keep the quotes in every shell. The examples below use
the bash form — for cmd.exe swap the slashes, for PowerShell add `&`.

- The interpreter is the deployment's embedded CPython 3.13.3 (`runtime\python.exe`).
  Python 3.9+ is all the client needs, but this is the one the GUI itself runs.
- **Do not use `<log_tools>\logplot.exe` or `logcsv.exe` as the client.** They are PyStand
  launchers for the GUI: before running `logplot.py` they re-bind the child's
  stdout/stderr to `CONOUT$`, so piping, redirection and capture see **0 bytes** (the
  text exists only on an interactive console screen), and when no console can be
  attached the output goes to NUL while exceptions surface as a MessageBox instead of a
  traceback. Use the runtime interpreter above; the exes are how the user launches the
  GUI.
- If `<log_tools>\runtime\python.exe` is missing, stop and ask the user for their `log_tools`
  directory. Diagnose before falling back: `py -3 -c "import sys; print(sys.executable)"`
  and `where python` tell you whether PATH has a real interpreter or only the stub — report
  what they resolved to rather than retrying the same command.
- Set `LOGPLOT_MCP_TOKEN` if the instance requires a Bearer token.
- Endpoint resolution order: `--url` / `$LOGPLOT_MCP_URL` → the GUI's own discovery file
  — `status` reports its path as `discovery_file`, normally `%TEMP%\logplot-mcp.json` —
  → `http://127.0.0.1:8790/mcp`. Treat `discovery_file` / `discovery_stale` as the truth
  and never point a second client at a stale file.
- If the GUI is not running there is **no** logplot tool in the agent's tool list: this
  skill is the entry point, and step 1 below is what brings the instance up.

## Step 1 — is an instance answering?

```bash
"<log_tools>/runtime/python.exe" "<log_tools>/logplot.py" status
```

- `"reachable": true` → use it (report `url` / `pid` to the user if useful).
- `"reachable": false` with `"discovery_stale": true` → the GUI was killed, not closed;
  its discovery file is left behind. Start a new one.
- Not reachable → start it, optionally with the log already loaded:

```powershell
& "<log_tools>\runtime\python.exe" "<log_tools>\logplot.py" start --load "C:\path\to\log-20260101.log_mpc_ctrl_105.csv.zst"
```

`start` is lazy and idempotent: it returns immediately if the endpoint already answers,
otherwise it launches `logplot.py`, waits up to 60 s for the handshake, and logs failures
to the file it names in `launch_log` (normally `%TEMP%\logplot-mcp-launch.log`). Ask the
user before starting a second instance if a window is already open on another port — two
GUIs are two different states.

`start` launches the GUI with `--python` / `$LOGPLOT_PYTHON` if given, else the
interpreter path hardcoded in `logplot.py` (`D:\log_tools\runtime\python.exe`) when that
file exists, else the interpreter running the client; `--logplot-dir` / `$LOGPLOT_DIR`
picks the directory holding `logplot.py` (default: the client's own directory). The
`command` array it prints is ground truth for which `<log_tools>` — and which
interpreter — that GUI came from: when it disagrees with the `<log_tools>` you resolved
in Setup, adopt the directory from `command[1]` (the `logplot.py` it actually ran), and
pass `--python` to pin the interpreter you intend to use.

If the user is driving their own instance, do not start anything; use `call load_files`
to add files to the one they have open.

## Step 2 — get the contract from the server, never from memory

```bash
"<log_tools>/runtime/python.exe" "<log_tools>/logplot.py" tools            # names + short descriptions
"<log_tools>/runtime/python.exe" "<log_tools>/logplot.py" tools --full     # full inputSchema
"<log_tools>/runtime/python.exe" "<log_tools>/logplot.py" tools --name get_window --full
```

The schema on the server is the contract. Do **not** hardcode parameter lists, defaults,
or enum names from this document: they change with the version of `logplot.py` the user
is running.

## Step 3 — call tools

```bash
"<log_tools>/runtime/python.exe" "<log_tools>/logplot.py" call list_files
"<log_tools>/runtime/python.exe" "<log_tools>/logplot.py" call find_changes '{"t1": 1767224240, "t2": 1767224600}'
"<log_tools>/runtime/python.exe" "<log_tools>/logplot.py" call get_window @window.json
"<log_tools>/runtime/python.exe" "<log_tools>/logplot.py" --compact call get_window '{"column": "mpc_ctrl_mode", "t1": "...", "t2": "...", "time_format": "iso"}'
"<log_tools>/runtime/python.exe" "<log_tools>/logplot.py" call get_window @window.json --out C:\temp\window.json
echo '{"column": "mpc_ctrl_mode", "center": 1767224240, "span": 300}' | "<log_tools>/runtime/python.exe" "<log_tools>/logplot.py" call get_window -
```

- stdout is the tool's JSON payload; a tool error exits 1 with the message on stderr.
- **Large replies: use `--out FILE`.** The reply goes to `FILE` and stdout carries only a
  stub `{tool, ok, rows, file, bytes}` — a 334-row `transitions` reply is ~19 KB, and
  stdout truncates long before that. Then `read` the file (or `grep` it) instead of asking
  for a smaller window. `rows` is the length of the reply's longest top-level list, so the
  stub alone usually says what you need.
- Times are Unix seconds (float) or ISO 8601; `{"time_format": "iso"}` makes the reply
  ISO with the instance's offset. `t ≥ 1e11` is read as nanoseconds.
- `file` may be omitted in the read and view tools: with one loaded file you get the
  single-file reply; with several, the reply carries a per-file list (`get_window` entries
  are bit-for-bit the single-file reply, and a file missing the column carries an error
  entry instead of failing the call). A unique basename also works.
- To see what a text column holds, without guessing a pattern, list it:
  `call list_values '{"columns": ["alarm_data"]}'` answers with every distinct value in
  first-appearing order, each with `first_seen` and its count; a blank reading is a value
  like any other (reported as `null`). `distinct` is always the full count; when it
  exceeds `limit` the list is cut and `truncated` is set.
  `find_text '{"pattern": ".", "regex": true}'` still works as the matching variant when
  you do have a pattern to test against.

### Minimal calls and which parameters are required

An empty `{…}` is a valid argument object, so the shortest useful call is often the whole
tool:

| Tool | Required | Minimal call |
|---|---|---|
| `load_files` | `paths` | `call load_files '{"paths": ["…"]}'` |
| `find_changes` | nothing — `t1` / `t2` default to the file's own first / last sample (whole file); `kind` (`analog` / `enum` / `text`, as `list_series` reports it) and `prefix` narrow the screen and the unchanged count with it | `call find_changes` |
| `get_window` | nothing in the schema — the handler wants a window (`t1`/`t2` or `center`/`span`) and `column` or `columns`; `mode: "summary"` also needs `group_by`, `mode: "aggregate"` needs `every` | `call get_window '{"column": "mpc_ctrl_mode", "t1": …, "t2": …}'` |
| `find_text` | `pattern` (`t1` / `t2` optional) | `call find_text '{"pattern": "Halt"}'` |
| `list_values` | nothing — defaults to every string-valued signal of every loaded file, whole file | `call list_values` |
| `list_series` | nothing (`file` optional) | `call list_series` |
| `zoom_to`, `measure_delta` | a window (`t1`/`t2` or `center`/`span`) | `call zoom_to '{"t1": …, "t2": …}'` |
| `highlight_range` | `ranges` | `call highlight_range '{"ranges": [[t1, t2, "label"]]}'` |
| `set_timezone` | `offset` (`-12`…`+12`) | `call set_timezone '{"offset": 8}'` |
| `plot_series`, `unplot_series` | `column` or `columns` (checked at call time) | `call plot_series '{"column": "mpc_ctrl_mode"}'` |
| `compute_series` | `column`, `mode` (`1nd` / `2nd` / `abs`) | `call compute_series '{"column": "mpc_ctrl_t_play", "mode": "abs"}'` |
| `search_text` | `q` (a regex; needs a tracked text series) | `call search_text '{"q": "halt"}'` |

Confirm required parameters with `tools --name <tool> --full`; the handler checks what it
needs and answers with a named error (e.g. `'center' and 'span' go together`), but an
unknown parameter is ignored rather than rejected, so a typo can look like a silent default.

A window can be given two ways, in every tool that takes one: `t1`/`t2`, or the pair
`center`/`span` ("the ten minutes around this moment") — same thing said differently, never
mixed in one call.

Every tool that reports a time takes `time_format: "iso"` — `get_window`, `find_changes`,
`find_text`, `list_values`, `search_text`, `zoom_to`, `highlight_range`, `measure_delta`,
`get_view_range`, and the file summaries from `list_files` / `load_files` — and then
answers with the instance's offset in `tz`; inputs accept ISO 8601 either way. Durations
(`sampling_median_s`, `largest_gap_s`, `delta_s`, `held_seconds`) stay numbers of seconds.

### PowerShell: pass JSON as a file, not inline

PowerShell re-parses the command line it hands to a native program, and the double
quotes inside an inline JSON argument are dropped — the client then sees
`{t1: 1767224240}` and fails with `arguments are not valid JSON`. Write the JSON to a
file and use `@file` (quote the whole token so PowerShell leaves it alone):

```powershell
'{"t1": 1767224240, "t2": 1767224600}' | Set-Content -Encoding utf8 C:\temp\find_changes.json
& "<log_tools>\runtime\python.exe" "<log_tools>\logplot.py" call find_changes "@C:\temp\find_changes.json"
```

cmd.exe and bash pass inline JSON unchanged; the Store-stub `python` failure above is
the other way a Windows call dies without a message. PowerShell's own pipe works too, and
never touches the command line at all:

```powershell
'{"column": "mpc_ctrl_mode", "center": 1767224240, "span": 300}' |
    & "<log_tools>\runtime\python.exe" "<log_tools>\logplot.py" call get_window -
```

## Step 4 — many calls: one process, `batch`

Each invocation pays an interpreter start (~0.15 s). For a set of queries, feed JSONL to
one process instead — one handshake, then one JSON line per call:

```bash
"<log_tools>/runtime/python.exe" "<log_tools>/logplot.py" batch <<'JSONL'
{"tool": "find_changes", "args": {"t1": 1767224200, "t2": 1767224500}}
{"tool": "get_window", "args": {"column": "mpc_ctrl_mode", "t1": 1767224200, "t2": 1767224500, "mode": "transitions"}}
JSONL
```

PowerShell has no heredoc redirection (`<` is reserved, error: `Missing file
specification after redirection operator`); use a here-string, which also keeps the JSON
off the command line:

```powershell
@'
{"tool": "find_changes", "args": {"t1": 1767224200, "t2": 1767224500}}
{"tool": "get_window", "args": {"column": "mpc_ctrl_mode", "t1": 1767224200, "t2": 1767224500, "mode": "transitions"}}
'@ | & "<log_tools>\runtime\python.exe" "<log_tools>\logplot.py" batch
```

cmd.exe: `"<log_tools>\runtime\python.exe" "<log_tools>\logplot.py" batch < calls.jsonl`.

Each output line is `{"tool": .., "ok": true, "result": ..}` or
`{"tool": .., "ok": false, "error": ".."}`. **When one line would be tens of KB, add
`--out-dir DIR`**: every reply is written to `DIR/NNNN-<tool>.json` (failed calls get a
`.error.json` suffix; `DIR` is created if missing) and stdout carries one stub per call —
`{tool, ok, rows, file, bytes}` — so nothing is truncated and each result can be read
separately:

```bash
"<log_tools>/runtime/python.exe" "<log_tools>/logplot.py" batch --out-dir C:\temp\batch <<'JSONL'
{"tool": "get_window", "args": {"column": "mpc_ctrl_mode", "t1": 1767224200, "t2": 1767224500, "mode": "transitions", "max_points": 5000}}
JSONL
```

Each spilled file holds exactly the line stdout would have carried (`{tool, ok, result}`),
so reading it needs no extra parsing. "The same signal across N loaded files" does
not need N calls: omit `file` in `get_window` to get one per-file entry each, or add
`"fleet": true` (one `column`, modes `segments`/`transitions`) to cluster that signal's
runs across the files by value and start time — each `fleet` row is
`{value, t_start, t_end, n_files, files}`, so "which nodes halted at the same time" is one
row per cluster (`tolerance_s` tightens/loosens the start-time grouping, default 1 s).

## Rules the server holds you to

- **Structure, not semantics.** The server reports facts about the data (values, distinct
  counts, change positions, sampling, ranges) and never claims what a value *means*.
  `12`, `AI_W1`, `95.5` or an `alarm_data` string stay uninterpreted: the meaning comes
  from the user, from correlating signals, or from the vendor's SignalList CSV the user
  may keep next to the logs — **no tool loads a SignalList**, so read it yourself (or ask
  which file it is) before mapping a code to a name.
- **Do not decode payload grammars yourself** into the reply as if the server said it.
  If you infer something (for example what an alarm string denotes), label it as your
  inference, not the tool's output.
- **Two things may be assumed**: CSV format, and that the first column is the timestamp.
- **Marking is visible state on the user's screen.** `highlight_range` draws bands that
  *replace* whatever an earlier call drew unless you pass `"append": true`; give every band
  a label (`[t1, t2, "E-STOP"]`) — the label is what tells the user which band is which,
  and it is drawn at the top of the band. Colours cycle through a palette per band, or pass
  a Qt colour name / `#rrggbb` as the fourth item. A band too short to see at the current
  zoom also gets a dashed marker line at its centre (`marker: true` in the reply) — say so
  in the reply text you write, because a 0.5 s band is still sub-pixel at some zooms.
- **Backpressure**: the GUI thread runs one tool call at a time, and a call that finds
  **8 others already waiting** is refused with `server busy: … send fewer at a time and
  retry`. The guard counts *waiting* calls, not calls per second: a burst of 40 quick
  reads all went through (measured, 2.5 s wall), while slow calls (a big `load_files`, a
  heavy window, a modal dialog holding the thread) queue up and start getting refused.
  Keep bursts to ≤8 and retry what comes back busy.
- **Destructive operations do not exist** (no delete, no save/load state, no script
  update). Do not promise them.

## Typical flow (state-machine forensics)

1. `list_files` — confirm files, row counts, time range, `sampling_median_s`,
   `constant_columns` (signals that never moved carry no information). To find where the
   machine went silent first, add `call list_files '{"gap_threshold_s": 5}'`: each file
   then carries `gaps: [{t_before, t_after, gap_s}]` for gaps strictly wider than the
   threshold, widest first, with `gap_count` always the full count — jump from a silence
   straight into `get_window` around it. Then
   `list_series`: with several files of one schema it lists the schema once with the rest
   named `same_as`, and names each enum's distinct values under `values`; a
   `kind_conflicts` block reports any name drawn differently in different files, and
   `kind_reason` says why each signal got its `kind` (the distinct count next to the
   threshold it was compared with).
2. `find_changes` with no arguments screens the whole file — each file reports its window
   (`t1` / `t2`) and the range it actually sampled (`sample_start` / `sample_end`), which
   is what you bisect with. Then again over a narrow window around the suspected moment —
   the second one lists exactly the signals that moved there. Narrow a whole-file screen
   with `"kind": "enum"` or a name `prefix` when the file has hundreds of signals.
3. `list_values` on a text column you have not seen before: every distinct value in
   first-appearing order, with `first_seen` and count — the moment a value first appears
   is usually the event to go look for.
4. `get_window` with `mode: "transitions"` (state machines) or `mode: "summary"` +
   `group_by` (counts and durations per state/transition), `min_duration` to drop jitter.
   For a signal that ramps — a counter, a position, a temperature — `mode: "turns"` keeps
   only the points where it turned around (`[t, value, seconds since the previous turn]`),
   so an hour of a counter is a handful of rows: the ramp ends and the resets, with the
   exact times. Read `turns` first to see the shape, then `segments` on the stretch that
   matters.
   For a text column that accumulates (`alarm_data` appends one `(…)` group per alarm),
   `mode: "diff"` answers with `[t, added, removed]` — only what came and what went, with
   the unchanged head and tail trimmed off — so the same text is not restated on every
   row. It is plain text trimming: the deltas can start mid-group, and reassembling the
   full value means appending `added` to the previous row's value.
   Across several loaded files, omit `file` (per-file entries) or add `"fleet": true` to
   get one row per (value, start-time cluster) with `n_files` — "all N nodes halted at the
   same instant" comes back as a single row.
5. `get_window` with `columns: [...]` and `t1 == t2` (snapshot) to read N signals at the
   instant of interest in one call.
6. Report the finding with timestamps in the user's timezone (`time_format: "iso"`), and
   say which calls produced the numbers. When you mark more than one finding, label every
   band and `"append": true` so the earlier ones stay on screen.

## Troubleshooting

| Symptom | Cause / action |
|---|---|
| `python` exits **9009**, no message at all | PATH hits the Store stub → call `"<log_tools>\runtime\python.exe"` explicitly |
| The command ran, exit code is sane, but stdout **and** stderr are empty (0 bytes), or a redirect produced an empty file | You used `logplot.exe` / `logcsv.exe` — the PyStand GUI build rebinds output to `CONOUT$`, so pipes and redirects never see it → use the runtime interpreter |
| `arguments are not valid JSON` | PowerShell ate the quotes of an inline JSON argument → write the JSON to a file and pass `@file.json` |
| `Missing file specification after redirection operator` | PowerShell has no `< file` / heredoc → here-string piped into `batch`, or `cmd.exe` with `< file` |
| `logplot.py not found at ...` from `start` | `--logplot-dir` / `$LOGPLOT_DIR` does not hold `logplot.py` → point it at `<log_tools>` |
| `cannot reach http://127.0.0.1:8790/mcp` | GUI not running → `start`, or the user's instance uses another port → `status` / `--url` |
| `401 unauthorized` | Instance requires a token: set `LOGPLOT_MCP_TOKEN` (ask the user; never read the discovery file for it — the token is deliberately not in there) |
| A reply or a `batch` line came back cut off / `read` shows it ending mid-JSON | The reply outgrew the transport → `call … --out FILE` or `batch --out-dir DIR`, then read the file |
| `server busy: ... waiting for the GUI thread` | 8 calls are already queued behind the GUI thread (slow calls queue; quick ones rarely do) → send fewer, retry the rest |
| A call hangs, then fails after ~60 s | The server waits 60 s for the GUI thread and then answers with its own error (`is a modal dialog open?` is the tell): close the dialog, or wait for a big `.zst` to finish loading. The client's own `--timeout` already sits above the server's, so raising it only helps when a *single* call legitimately runs longer |
| `discovery_stale: true` | The GUI was force-killed; the stale file is harmless, `start` will overwrite it |
| `logplot-mcp.json` / `logplot-mcp-launch.log` appear in `<log_tools>` instead of `%TEMP%` | Python's `tempfile.gettempdir()` found no usable temp directory and fell back to the process's current directory (the GUI that `start` launches runs with cwd `<log_tools>`). Harmless: the path in `discovery_file` is what both sides use — leave the file alone while a GUI is running |
