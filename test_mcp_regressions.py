"""Small regression checks for fleet semantics and the HTTP request boundary."""

import http.client
import io
import json
import os
import sys
import tempfile
import types
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandas as pd

from logplot import (CSVPlotViewer, ClientError, McpBridge, McpHttpServer,
                      MCP_MAX_GAPS, MCP_MAX_HIGHLIGHT_BANDS,
                     MCP_MAX_REQUEST_BYTES, SeriesState, _diff_cells, _fleet_rows,
                     _result_name, _result_rows, _spill_result, _step_direction, _turn_rows,
                     parse_arguments)


class _WindowReader:
    _to_ns = staticmethod(McpBridge._to_ns)
    _window_slice = McpBridge._window_slice


class _EmptyBridge:
    tools = {}

    def list_tools(self):
        return []


class _FleetWindowReader:
    """Just enough of McpBridge to run get_window's argument checks without a viewer.

    Two files are loaded, and their runs start 0.4 s apart: one cluster at the default
    1 s tolerance, two clusters at 0.2 s.
    """
    _column_names = McpBridge._column_names
    _window_args = McpBridge._window_args
    _window_time = McpBridge._window_time
    _time_formatter = McpBridge._time_formatter
    _window_options = McpBridge._window_options
    _resolve_file = McpBridge._resolve_file
    _positive_int = staticmethod(McpBridge._positive_int)

    def __init__(self):
        self._a = pd.DataFrame({"v": [1]})
        self._b = pd.DataFrame({"v": [1]})
        self._runs = {id(self._a): [(1.0, 2.0, 1)], id(self._b): [(1.4, 2.4, 1)]}
        self.viewer = types.SimpleNamespace(
            dataframes={"a.csv": self._a, "b.csv": self._b},
            x_axis=types.SimpleNamespace(utcOffset=0))

    def _window_one(self, path, df, name, t1, t2, fmt, opts):
        return {"segments": []}

    def _fleet_runs(self, df, column, t1, t2, min_duration=0):
        return self._runs[id(df)]


class _ChangesReader:
    """Just enough of McpBridge to run find_changes without a viewer.

    Two files of four samples 1 s apart from 0: 'a.csv' (counter 0..3, state ready→halt,
    flag x→y) and 'b.csv' (counter all zero, i.e. constant).
    """
    _to_ns = staticmethod(McpBridge._to_ns)
    _window_args = McpBridge._window_args
    _window_time = McpBridge._window_time
    _window_slice = McpBridge._window_slice
    _time_formatter = McpBridge._time_formatter
    _resolve_file = McpBridge._resolve_file
    _positive_int = staticmethod(McpBridge._positive_int)
    _series_kind = McpBridge._series_kind
    _passes_filters = McpBridge._passes_filters

    def __init__(self):
        index = pd.Index([0, 1, 2, 3], dtype="int64") * 1_000_000_000
        self._a = pd.DataFrame({"counter": [0, 1, 2, 3], "flag": ["x", "x", "y", "y"],
                                "state": ["ready", "ready", "halt", "halt"]}, index=index)
        self._b = pd.DataFrame({"counter": [0, 0, 0, 0]}, index=index)

        def kind(name):
            return types.SimpleNamespace(kind=name)

        self.viewer = types.SimpleNamespace(
            dataframes={"a.csv": self._a, "b.csv": self._b},
            series={("a.csv", "counter"): kind("analog"), ("a.csv", "flag"): kind("enum"),
                    ("a.csv", "state"): kind("enum"), ("b.csv", "counter"): kind("analog")},
            x_axis=types.SimpleNamespace(utcOffset=0))


class ClientSpill(unittest.TestCase):
    def test_result_rows_counts_the_longest_list(self):
        self.assertEqual(_result_rows({"files": [1, 2, 3], "segments": [[1, 2]]}), 3)
        self.assertEqual(_result_rows({"samples": 328746}), None)
        self.assertEqual(_result_rows([]), 0)
        self.assertEqual(_result_rows("halt"), None)

    def test_result_name_is_stable_and_marks_errors(self):
        self.assertEqual(_result_name(1, {"tool": "get_window", "ok": True}),
                         "0001-get_window.json")
        self.assertEqual(_result_name(1200, {"tool": "get_window", "ok": False}),
                         "1200-get_window.error.json")
        self.assertEqual(_result_name(2, {"tool": "a/b c", "ok": True}), "0002-a_b_c.json")
        self.assertEqual(_result_name(3, {"tool": None, "ok": False}), "0003-line.error.json")

    def test_spill_writes_the_payload_and_reports_its_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            nested = os.path.join(tmp, "deep", "dir", "reply.json")
            stub = _spill_result(nested, {"segments": [[1, "halt"]]}, compact=False)
            self.assertTrue(os.path.isabs(stub["file"]))
            # Same file: the checkout may be reached through a junction, so the reported
            # path is the resolved one, not the literal string passed in.
            self.assertTrue(os.path.samefile(stub["file"], nested))
            with open(nested, encoding="utf-8") as handle:
                text = handle.read()
            self.assertEqual(json.loads(text), {"segments": [[1, "halt"]]})
            self.assertEqual(stub["bytes"], len(text.encode("utf-8")))
            self.assertIn("\n  ", text)                      # pretty by default

            compact = _spill_result(os.path.join(tmp, "c.json"), {"a": [1]}, compact=True)
            with open(os.path.join(tmp, "c.json"), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), '{"a": [1]}')
            self.assertEqual(compact["bytes"], len(b'{"a": [1]}'))


class _GuiBridge:
    """Just enough of McpBridge to run the view tools' argument and time handling.

    The viewer is faked down to the two view boxes: `set_highlight_regions` records the
    bands instead of drawing them (drawing is verified on screen, not here).
    """
    _window_args = McpBridge._window_args
    _window_time = McpBridge._window_time
    _time_formatter = McpBridge._time_formatter
    _highlight_bands = McpBridge._highlight_bands
    _visible_y_range = McpBridge._visible_y_range

    class _ViewBox:
        def __init__(self):
            self.x_range = (0.0, 10.0)
            self.y_range = (0.0, 1.0)

        def viewRange(self):
            return (self.x_range, self.y_range)

        def setXRange(self, lo, hi, padding=None):
            self.x_range = (float(lo), float(hi))

        def setYRange(self, lo, hi, padding=None):
            self.y_range = (float(lo), float(hi))

    class _Line:
        def __init__(self):
            self.value = None

        def setValue(self, value):
            self.value = float(value)

    class _Viewer:
        def __init__(self, main_vb, second_vb):
            self.main_vb = main_vb
            self.second_vb = second_vb
            self.series = {}
            # utcOffset is seconds, negative east of UTC (see _viewer_tz).
            self.x_axis = types.SimpleNamespace(utcOffset=-8 * 3600)
            self.drawn = []
            self.measure_mode = False
            self.measure_line1 = _GuiBridge._Line()
            self.measure_line2 = _GuiBridge._Line()
            self.label_updates = 0

        def set_highlight_regions(self, bands, append=False):
            self.drawn.append((bands, append))
            return [{"t1": a, "t2": b, "label": label, "color": color or "#ffa500",
                     "marker": False} for a, b, label, color in bands]

        def toggle_measure_mode(self, checked=None):
            self.measure_mode = True if checked is None else bool(checked)

        def update_measure_label(self):
            self.label_updates += 1

    def __init__(self):
        self.main_vb = self._ViewBox()
        self.second_vb = self._ViewBox()
        self.viewer = self._Viewer(self.main_vb, self.second_vb)


class GuiToolReplies(unittest.TestCase):
    def test_view_tools_report_times_in_the_requested_format(self):
        bridge = _GuiBridge()
        window = {"t1": "2026-01-01T00:00:00+08:00", "t2": "2026-01-01T00:00:10+08:00"}
        unix = McpBridge._tool_zoom_to(bridge, window)
        self.assertEqual(unix["x"], [1767196800.0, 1767196810.0])
        self.assertEqual(unix["tz"], "+08:00")

        iso = McpBridge._tool_zoom_to(bridge, dict(window, time_format="iso"))
        self.assertEqual(iso["x"], ["2026-01-01T00:00:00.000+08:00",
                                    "2026-01-01T00:00:10.000+08:00"])
        # get_view_range reads the live range, so it sees whatever zoom_to just set.
        self.assertEqual(McpBridge._tool_get_view_range(bridge, {"time_format": "iso"})["main"]["x"],
                         ["2026-01-01T00:00:00.000+08:00", "2026-01-01T00:00:10.000+08:00"])
        bridge.main_vb.x_range = (0.0, 10.0)
        self.assertEqual(McpBridge._tool_get_view_range(bridge, {"time_format": "iso"})["main"]["x"],
                         ["1970-01-01T08:00:00.000+08:00", "1970-01-01T08:00:10.000+08:00"])
        delta = McpBridge._tool_measure_delta(bridge, dict(window, time_format="iso"))
        self.assertEqual((delta["t1"], delta["t2"], delta["delta_s"]),
                         ("2026-01-01T00:00:00.000+08:00", "2026-01-01T00:00:10.000+08:00", 10.0))
        self.assertEqual((delta["measure_mode"], delta["was_enabled"]), (True, False))
        self.assertEqual((bridge.viewer.measure_line1.value, bridge.viewer.measure_line2.value),
                         (1767196800.0, 1767196810.0))
        self.assertEqual(bridge.viewer.label_updates, 1)
        with self.assertRaises(ValueError):
            McpBridge._tool_zoom_to(bridge, dict(window, time_format="utc"))
        self.assertEqual(bridge.main_vb.x_range, (0.0, 10.0))   # the rejected call changed nothing
        McpBridge._tool_zoom_to(bridge, window)
        self.assertEqual(bridge.main_vb.x_range, (1767196800.0, 1767196810.0))

    def test_highlight_bands_accept_labels_and_colours(self):
        bridge = _GuiBridge()
        bands = McpBridge._highlight_bands(bridge, {"ranges": [
            [10, 20],
            [30, 40, "E-STOP"],
            [50, 60, "GWD", "#d62728"],
        ]})
        self.assertEqual(bands, [(10.0, 20.0, None, None), (30.0, 40.0, "E-STOP", None),
                                 (50.0, 60.0, "GWD", "#d62728")])
        for bad in ({"ranges": []},
                    {"ranges": [[1, 2, 3, 4, 5]]},
                    {"ranges": [[2, 1]]},
                    {"ranges": [[1, 2, ""]]},
                    {"ranges": [[1, 2, 5]]},
                    {"ranges": [[1, 2, "x", "not-a-colour"]]},
                    {"ranges": [[1, 2]] * (MCP_MAX_HIGHLIGHT_BANDS + 1)}):
            with self.assertRaises(ValueError):
                McpBridge._highlight_bands(bridge, bad)

    def test_highlight_range_passes_labels_colours_and_append_through(self):
        bridge = _GuiBridge()
        reply = McpBridge._tool_highlight_range(bridge, {
            "ranges": [[10, 20, "halt"], [30, 31, "short", "#1f77b4"]], "append": True})
        self.assertTrue(reply["appended"])
        self.assertEqual(reply["count"], 2)
        self.assertEqual([(row["label"], row["color"]) for row in reply["ranges"]],
                         [("halt", "#ffa500"), ("short", "#1f77b4")])
        self.assertEqual(bridge.viewer.drawn[-1][1], True)          # append reached the viewer
        self.assertEqual([b[:2] for b in bridge.viewer.drawn[-1][0]],
                         [(10.0, 20.0), (30.0, 31.0)])
        self.assertFalse(McpBridge._tool_highlight_range(
            bridge, {"ranges": [[10, 20]]})["appended"])


class TurnRows(unittest.TestCase):
    def rows(self, values):
        return _turn_rows(list(range(len(values))), values)

    def test_step_direction_is_none_for_uncomparable_values(self):
        self.assertEqual([_step_direction(a, b) for a, b in
                          [(1, 2), (2, 1), (2, 2), (1, None), (None, 1), ("a", "b"), (5, "x")]],
                         [1, -1, 0, None, None, None, None])
        self.assertIsNone(_step_direction(float("nan"), 1.0))
        self.assertIsNone(_step_direction(1.0, float("nan")))

    def test_ramps_keep_their_turning_points(self):
        self.assertEqual(self.rows([0, 1, 2, 3, 2, 1, 0]),
                         [(0, 0), (3, 3), (6, 0)])
        self.assertEqual(self.rows([0, 1, 2, 3]), [(0, 0), (3, 3)])          # monotone
        self.assertEqual(self.rows([5, 5, 5, 5]), [(0, 5), (3, 5)])          # a plateau
        self.assertEqual(self.rows([1, 2, 2, 1]), [(0, 1), (2, 2), (3, 1)])  # plateau peak: the
                                                                            # last sample before the fall

    def test_counter_shape_comes_back_as_a_handful_of_rows(self):
        ramp_up = list(range(0, 1000))
        values = [50] + ramp_up + [0] * 500 + ramp_up + [0] * 500
        rows = self.rows(values)
        self.assertEqual([v for _t, v in rows], [50, 0, 999, 0, 999, 0])
        self.assertEqual(len(rows), 6)

    def test_blanks_are_boundaries_and_do_not_invent_turns(self):
        self.assertEqual(self.rows([0, 1, None, 2, 3]),
                         [(0, 0), (1, 1), (2, None), (4, 3)])
        self.assertEqual(self.rows([0, None, 0]), [(0, 0), (1, None), (2, 0)])
        self.assertEqual(self.rows([None, None]), [(0, None), (1, None)])
        self.assertEqual(self.rows([7]), [(0, 7)])
        self.assertEqual(self.rows([1, 2, 3, "x"]), [(0, 1), (2, 3), (3, "x")])


class _Column:
    """The parts of SeriesState._classify needs, without the Qt objects."""

    def __init__(self, df, name, is_string):
        self.df, self.column_name, self.is_string_type = df, name, is_string


class ArgumentsAndWindows(unittest.TestCase):
    def test_call_reads_arguments_from_stdin(self):
        with unittest.mock.patch("sys.stdin", io.StringIO('{"column": "mpc_ctrl_mode"}')):
            self.assertEqual(parse_arguments("-"), {"column": "mpc_ctrl_mode"})
        self.assertEqual(parse_arguments(None), {})
        self.assertEqual(parse_arguments('{"a": 1}'), {"a": 1})
        self.assertEqual(parse_arguments("null"), {})

    def test_bad_json_says_what_powershell_does(self):
        for raw in ('{a: 1}', '{"a": 1', ""):
            with self.assertRaises(ClientError) as ctx:
                parse_arguments(raw)
            message = str(ctx.exception)
            self.assertIn("not valid JSON", message)
            self.assertIn("PowerShell", message)
            self.assertIn("@file.json", message)

    def test_window_can_be_asked_as_center_and_span(self):
        bridge = _GuiBridge()
        self.assertEqual(McpBridge._window_args(bridge, {"center": 100, "span": 10}),
                         (95.0, 105.0))
        self.assertEqual(
            McpBridge._window_args(bridge, {"center": "2026-01-01T00:00:00+08:00", "span": 60}),
            (1767196770.0, 1767196830.0))
        # find_changes' optional window accepts the same pair
        self.assertEqual(McpBridge._window_args(bridge, {"center": 100, "span": 4}, optional=True),
                         (98.0, 102.0))
        for bad in ({"center": 100}, {"span": 10}, {"center": 100, "span": 10, "t1": 1},
                    {"center": 100, "span": -5}, {"center": 100, "span": 0},
                    {"center": 100, "span": True}, {"span": 10, "t2": 1}):
            with self.assertRaises(ValueError):
                McpBridge._window_args(bridge, bad)
        with self.assertRaises(ValueError) as ctx:
            McpBridge._window_args(bridge, {})
        self.assertIn("'center' and 'span'", str(ctx.exception))

    def test_kind_reason_names_the_count_and_threshold(self):
        strings = pd.DataFrame({"state": ["ready", "halt"] * 8})
        self.assertEqual(
            SeriesState._classify(_Column(strings, "state", True)),
            ("enum", 2, "2 distinct strings < STRING_TEXT_THRESHOLD 15"))
        many = pd.DataFrame({"msg": [f"line {i}" for i in range(20)]})
        self.assertEqual(
            SeriesState._classify(_Column(many, "msg", True)),
            ("text", 20, "20 distinct strings >= STRING_TEXT_THRESHOLD 15"))
        numeric = pd.DataFrame({"flag": [0, 1, 0, 1]})
        self.assertEqual(
            SeriesState._classify(_Column(numeric, "flag", False)),
            ("enum", 2, "2 distinct values < NUMERIC_ENUM_THRESHOLD 3"))
        analog = pd.DataFrame({"pos": [1.0, 2.0, 3.0]})
        self.assertEqual(
            SeriesState._classify(_Column(analog, "pos", False)),
            ("analog", 3, "3 distinct values >= NUMERIC_ENUM_THRESHOLD 3"))
        blank = pd.DataFrame({"unused": [float("nan")] * 4})
        self.assertEqual(
            SeriesState._classify(_Column(blank, "unused", False)),
            ("enum", 0, "0 distinct values < NUMERIC_ENUM_THRESHOLD 3"))


class _TextWindowReader:
    """Just enough of McpBridge to run _window_one on a text column without a viewer."""

    _positive_int = staticmethod(McpBridge._positive_int)
    _to_ns = staticmethod(McpBridge._to_ns)
    _window_args = McpBridge._window_args
    _window_time = McpBridge._window_time
    _window_slice = McpBridge._window_slice
    _time_formatter = McpBridge._time_formatter
    _window_options = McpBridge._window_options
    _dense_window = McpBridge._dense_window

    def __init__(self, values):
        index = pd.Index(range(len(values)), dtype="int64") * 1_000_000_000
        self.df = pd.DataFrame({"msg": values}, index=index)
        self.viewer = types.SimpleNamespace(
            series={}, x_axis=types.SimpleNamespace(utcOffset=0))

    def window(self, column="msg", **args):
        opts = self._window_options(args, 0.0, float(len(self.df)))
        fmt, _tz = self._time_formatter(args)
        return McpBridge._window_one(self, "f.csv", self.df, column, 0.0,
                                     float(len(self.df) - 1), fmt, opts)


class DiffRows(unittest.TestCase):
    def test_diff_cells_trim_the_shared_head_and_tail(self):
        self.assertEqual(_diff_cells(None, "abc"), ("abc", None))
        self.assertEqual(_diff_cells("abc", None), (None, "abc"))
        self.assertEqual(_diff_cells(None, None), (None, None))
        self.assertEqual(_diff_cells("", "x"), ("x", ""))
        self.assertEqual(_diff_cells("a", "ab"), ("b", ""))
        self.assertEqual(_diff_cells("ab", "a"), ("", "b"))
        self.assertEqual(_diff_cells("AAB", "AAC"), ("C", "B"))
        self.assertEqual(_diff_cells("same", "same"), ("", ""))
        self.assertEqual(_diff_cells("ready", "playing"), ("playing", "ready"))
        old = "(i:0 o:1 s:0.1 m:Halt command received)"
        self.assertEqual(_diff_cells(old, old + "(i:8 o:3 m:PLC has alarm)"),
                         ("(i:8 o:3 m:PLC has alarm)", ""))

    def test_diff_mode_reports_only_the_change(self):
        first = "(i:0 o:1 s:0.1 m:Halt command received)"
        additions = ["(i:8 o:3 s:8.3 m:PLC has alarm)", "(i:12 o:5 s:12.5 m:E-STOP)"]
        growth = [first]
        for part in additions:
            growth.append(growth[-1] + part)            # how alarm_data accumulates
        reader = _TextWindowReader(growth)
        window = reader.window(mode="diff")
        self.assertEqual(window["mode"], "diff")
        self.assertEqual([row[1:] for row in window["diff"]],
                         [[first, None]] + [[part, ""] for part in additions])
        self.assertEqual([row[0] for row in window["diff"]], [0.0, 1.0, 2.0])

        segments = reader.window(mode="segments")["segments"]
        self.assertEqual([row[1] for row in segments], growth)   # the same values, restated
        self.assertLess(len(json.dumps(window["diff"])), len(json.dumps(segments)))

    def test_diff_needs_text(self):
        numeric = _TextWindowReader([1.0, 2.0, 3.0])
        with self.assertRaises(ValueError) as ctx:
            numeric.window(column="msg", mode="diff")
        self.assertIn("compares text values", str(ctx.exception))
        self.assertIn("'segments' or 'turns'", str(ctx.exception))


class TransitionsRows(unittest.TestCase):
    """N16: a transition row carries the moment the run stops."""

    def test_transitions_carry_the_run_end(self):
        reader = _TextWindowReader(["x", "x", "y", "z"])
        rows = reader.window(mode="transitions")["transitions"]
        self.assertEqual(
            rows,
            [[0.0, None, "x", 2.0, 2.0],
             [2.0, "x", "y", 1.0, 3.0],
             [3.0, "y", "z", 0.0, 3.0]])
        for time, _from, to, held, t_end in rows:
            self.assertAlmostEqual(t_end - time, held)

    def test_last_run_stops_at_the_data_not_beyond_the_window(self):
        reader = _TextWindowReader(["x", "y"])
        opts = reader._window_options({"mode": "transitions"}, 0.0, 5.0)
        window = McpBridge._window_one(reader, "f.csv", reader.df, "msg", 0.0, 5.0,
                                       lambda t: t, opts)
        self.assertTrue(window["held_truncated"])
        self.assertEqual(window["transitions"],
                         [[0.0, None, "x", 1.0, 1.0], [1.0, "x", "y", 0.0, 1.0]])


class _ValuesReader:
    """Just enough of McpBridge to run list_values without a viewer.

    One file of six 1 s samples: 'alarm' is blank for three samples and then acquires
    two values (the shape this tool exists for), 'msg' alternates, 'level' is numeric.
    """

    _positive_int = staticmethod(McpBridge._positive_int)
    _to_ns = staticmethod(McpBridge._to_ns)
    _window_args = McpBridge._window_args
    _window_time = McpBridge._window_time
    _time_formatter = McpBridge._time_formatter
    _resolve_file = McpBridge._resolve_file

    def __init__(self):
        index = pd.Index(range(6), dtype="int64") * 1_000_000_000
        self.df = pd.DataFrame(
            {"alarm": [float("nan"), float("nan"), float("nan"), "e-stop", "e-stop", "power"],
             "msg": ["a", "b", "a", "b", "a", "b"],
             "level": [1, 2, 1, 2, 1, 2]},
            index=index)
        self.viewer = types.SimpleNamespace(
            dataframes={"a.csv": self.df},
            x_axis=types.SimpleNamespace(utcOffset=0))

    def call(self, **args):
        return McpBridge._tool_list_values(self, args)


class ListValues(unittest.TestCase):
    def test_defaults_list_string_columns_in_first_appearing_order(self):
        out = _ValuesReader().call()
        self.assertEqual(out["files"][0]["samples"], 6)
        self.assertEqual(out["files"][0]["listed_columns"], 2)
        by_column = {row["column"]: row for row in out["series"]}
        self.assertEqual(set(by_column), {"alarm", "msg"})   # 'level' is numeric
        self.assertEqual(by_column["alarm"]["distinct"], 3)
        self.assertEqual(by_column["alarm"]["values"],
                         [{"value": None, "first_seen": 0.0, "count": 3},
                          {"value": "e-stop", "first_seen": 3.0, "count": 2},
                          {"value": "power", "first_seen": 5.0, "count": 1}])
        self.assertEqual(by_column["msg"]["values"],
                         [{"value": "a", "first_seen": 0.0, "count": 3},
                          {"value": "b", "first_seen": 1.0, "count": 3}])

    def test_limit_cuts_the_list_but_keeps_the_full_count(self):
        row = _ValuesReader().call(columns=["alarm"], limit=2)["series"][0]
        self.assertEqual(row["distinct"], 3)
        self.assertEqual(len(row["values"]), 2)
        self.assertTrue(row["truncated"])

    def test_window_restricts_the_listing(self):
        out = _ValuesReader().call(columns=["msg"], t1=1, t2=2)
        self.assertEqual(out["files"][0]["samples"], 2)
        self.assertEqual(out["series"][0]["values"],
                         [{"value": "b", "first_seen": 1.0, "count": 1},
                          {"value": "a", "first_seen": 2.0, "count": 1}])

    def test_numeric_column_is_listable_by_name(self):
        row = _ValuesReader().call(columns=["level"])["series"][0]
        self.assertEqual(row["distinct"], 2)
        self.assertEqual(row["values"][0], {"value": 1, "first_seen": 0.0, "count": 3})

    def test_unknown_column_is_an_error(self):
        with self.assertRaises(ValueError) as ctx:
            _ValuesReader().call(columns=["nope"])
        self.assertIn("unknown column", str(ctx.exception))
        self.assertIn("list_series", str(ctx.exception))

    def test_first_seen_follows_time_format(self):
        out = _ValuesReader().call(columns=["alarm"], time_format="iso")
        self.assertEqual(out["series"][0]["values"][1]["first_seen"],
                         "1970-01-01T00:00:03.000+00:00")


class _FilesReader:
    """Just enough of McpBridge to summarise loaded files without a viewer."""

    _describe_file = McpBridge._describe_file
    _time_formatter = McpBridge._time_formatter

    def __init__(self):
        index = pd.Index([0, 60], dtype="int64") * 1_000_000_000
        self.loaded_calls = []
        self.viewer = types.SimpleNamespace(
            dataframes={"a.csv": pd.DataFrame({"msg": ["a", "b"]}, index=index)},
            load_info={},
            x_axis=types.SimpleNamespace(utcOffset=-8 * 3600),
            file_summary_stats=lambda path: {"sampling_median_s": 60.0, "largest_gap_s": 60.0,
                                             "constant_count": 0, "constant_columns": []},
            load_csv_files=lambda paths: self.loaded_calls.append(list(paths)))


class FileSummaries(unittest.TestCase):
    """load_files / list_files report their times the way every other tool does."""

    def test_times_follow_time_format_and_durations_do_not(self):
        reader = _FilesReader()
        unix = McpBridge._tool_list_files(reader, {})
        entry = unix["files"][0]
        self.assertEqual((entry["start"], entry["end"]), (0.0, 60.0))
        self.assertEqual(unix["tz"], "+08:00")
        self.assertEqual(entry["sampling_median_s"], 60.0)

        iso = McpBridge._tool_list_files(reader, {"time_format": "iso"})
        self.assertEqual((iso["files"][0]["start"], iso["files"][0]["end"]),
                         ("1970-01-01T08:00:00.000+08:00", "1970-01-01T08:01:00.000+08:00"))
        self.assertEqual(iso["files"][0]["sampling_median_s"], 60.0)   # a duration, untouched
        with self.assertRaises(ValueError):
            McpBridge._tool_list_files(reader, {"time_format": "utc"})

    def test_load_files_reports_the_same_range_and_the_failures(self):
        reader = _FilesReader()
        viewed = McpBridge._tool_load_files(reader, {"paths": ["a.csv"], "time_format": "iso"})
        self.assertEqual(viewed["loaded"][0]["start"], "1970-01-01T08:00:00.000+08:00")
        self.assertTrue(viewed["loaded"][0]["already_loaded"])
        self.assertEqual(viewed["tz"], "+08:00")
        self.assertEqual(reader.loaded_calls, [])                  # nothing was re-read
        self.assertEqual(viewed["failed"], [])

        missing = McpBridge._tool_load_files(reader, {"paths": ["nope.csv"]})
        self.assertEqual(reader.loaded_calls, [["nope.csv"]])
        self.assertEqual([f["file"] for f in missing["failed"]], ["nope.csv"])
        self.assertEqual(missing["failed"][0]["reason"], "not loaded")
        with self.assertRaises(ValueError):
            McpBridge._tool_load_files(reader, {"paths": []})


class _GapReader:
    """Just enough of McpBridge to run list_files' gap reporting without a viewer.

    One file of one column, sampled at the given Unix seconds; the real scan and gap
    methods are bound onto the fake viewer so the production code is what runs.
    """

    _describe_file = McpBridge._describe_file
    _gap_fields = McpBridge._gap_fields
    _time_formatter = McpBridge._time_formatter

    def __init__(self, sample_times):
        gaps_s = [b - a for a, b in zip(sample_times, sample_times[1:])]
        median = sorted(gaps_s)[len(gaps_s) // 2] if gaps_s else None
        largest = max(gaps_s) if gaps_s else None
        index = pd.Index([int(t * 1_000_000_000) for t in sample_times], dtype="int64")
        self.viewer = types.SimpleNamespace(
            dataframes={"a.csv": pd.DataFrame({"msg": ["x"] * len(index)}, index=index)},
            load_info={},
            x_axis=types.SimpleNamespace(utcOffset=0),
            file_summary_stats=lambda path: {"sampling_median_s": median,
                                             "largest_gap_s": largest,
                                             "constant_count": 0, "constant_columns": []},
            file_stats_cache={})
        self.viewer.file_scan = CSVPlotViewer.file_scan.__get__(self.viewer)
        self.viewer.file_gaps = CSVPlotViewer.file_gaps.__get__(self.viewer)


class FileGaps(unittest.TestCase):
    """list_files' gap_threshold_s reports where the gaps are, not only how wide."""

    SAMPLES = [0, 1, 2, 3, 14, 15, 16, 22, 23, 28, 29, 30]  # gaps of 11, 6 and 5 s

    def test_no_threshold_means_no_gap_fields(self):
        reader = _GapReader(self.SAMPLES)
        entry = McpBridge._tool_list_files(reader, {})["files"][0]
        self.assertNotIn("gaps", entry)
        self.assertNotIn("gap_count", entry)

    def test_gaps_strictly_wider_than_the_threshold_are_listed_widest_first(self):
        reader = _GapReader(self.SAMPLES)
        entry = McpBridge._tool_list_files(reader, {"gap_threshold_s": 5})["files"][0]
        self.assertEqual(entry["gap_count"], 2)
        self.assertNotIn("gaps_truncated", entry)
        self.assertEqual([(g["t_before"], g["t_after"], g["gap_s"]) for g in entry["gaps"]],
                         [(3.0, 14.0, 11.0), (16.0, 22.0, 6.0)])
        self.assertEqual(entry["gaps"][0]["gap_s"], entry["largest_gap_s"])  # the same float

    def test_a_threshold_equal_to_the_largest_gap_finds_nothing(self):
        reader = _GapReader(self.SAMPLES)
        for threshold in (11, 11.0, 12):
            entry = McpBridge._tool_list_files(reader, {"gap_threshold_s": threshold})["files"][0]
            self.assertEqual(entry["gap_count"], 0, threshold)
            self.assertNotIn("gaps", entry)

    def test_gap_times_follow_time_format_but_the_width_does_not(self):
        reader = _GapReader(self.SAMPLES)
        entry = McpBridge._tool_list_files(reader, {"gap_threshold_s": 5,
                                                    "time_format": "iso"})["files"][0]
        self.assertEqual(entry["gaps"][0]["t_before"], "1970-01-01T00:00:03.000+00:00")
        self.assertEqual(entry["gaps"][0]["t_after"], "1970-01-01T00:00:14.000+00:00")
        self.assertEqual(entry["gaps"][0]["gap_s"], 11.0)     # a duration, untouched

    def test_more_than_the_cap_are_truncated_with_the_full_count(self):
        samples = [0.0] + [10.0 + 2.0 * i for i in range(1, MCP_MAX_GAPS + 51)]
        reader = _GapReader(samples)
        entry = McpBridge._tool_list_files(reader, {"gap_threshold_s": 1})["files"][0]
        self.assertEqual(entry["gap_count"], MCP_MAX_GAPS + 50)
        self.assertEqual(len(entry["gaps"]), MCP_MAX_GAPS)
        self.assertTrue(entry["gaps_truncated"])
        self.assertEqual(entry["gaps"][0]["gap_s"], 12.0)     # the widest is kept first
        self.assertEqual(entry["gaps"][0]["gap_s"], entry["largest_gap_s"])

    def test_gap_threshold_must_be_a_positive_number(self):
        reader = _GapReader(self.SAMPLES)
        for bad in (0, -1, True, "5", float("nan"), float("inf")):
            with self.assertRaises(ValueError) as ctx:
                McpBridge._tool_list_files(reader, {"gap_threshold_s": bad})
            self.assertIn("gap_threshold_s", str(ctx.exception))


class McpRegressions(unittest.TestCase):
    def test_fleet_debounce_matches_per_file_runs(self):
        times = pd.Index([0, 1, 2, 3, 4], dtype="int64") * 1_000_000_000
        df = pd.DataFrame({"state": ["ready", "playing", "halt", "playing", "halt"]},
                          index=times)
        reader = _WindowReader()
        raw = McpBridge._fleet_runs(reader, df, "state", 0, 4)
        debounced = McpBridge._fleet_runs(reader, df, "state", 0, 4, 1.5)
        self.assertEqual(len(raw), 5)
        self.assertEqual([(start, value) for start, _end, value in debounced],
                         [(0.0, "ready")])

    def test_fleet_keeps_numeric_and_text_values_separate(self):
        rows = _fleet_rows({"numeric": [(0, 2, 1)], "text": [(0, 2, "1")]}, 1)
        self.assertEqual(len(rows), 2)
        self.assertEqual(sorted(len(files) for _value, _start, _end, files in rows), [1, 1])

    def test_get_window_accepts_fleet_tolerance_and_applies_it(self):
        reader = _FleetWindowReader()
        args = {"column": "v", "t1": 0, "t2": 10, "mode": "segments", "fleet": True}
        out = McpBridge._tool_get_window(reader, dict(args, tolerance_s=0.2))
        self.assertEqual(len(out["fleet"]), 2)     # 0.4 s apart exceeds 0.2 s
        out = McpBridge._tool_get_window(reader, args)
        self.assertEqual(len(out["fleet"]), 1)     # within the default 1 s
        self.assertEqual(out["fleet"][0]["n_files"], 2)

    def test_get_window_rejects_bad_or_out_of_scope_tolerance(self):
        reader = _FleetWindowReader()
        plain = {"file": "a.csv", "column": "v", "t1": 0, "t2": 10, "mode": "segments"}
        fleet = {"column": "v", "t1": 0, "t2": 10, "mode": "segments", "fleet": True}
        self.assertEqual(McpBridge._tool_get_window(reader, plain)["file"], "a.csv")
        for bad in (-1, True, "1", float("nan")):
            with self.assertRaises(ValueError) as ctx:
                McpBridge._tool_get_window(reader, dict(fleet, tolerance_s=bad))
            self.assertIn("must be a non-negative number", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            McpBridge._tool_get_window(reader, dict(plain, tolerance_s=5))
        self.assertIn("only applies with fleet=true", str(ctx.exception))

    def test_find_changes_defaults_to_the_whole_file(self):
        reader = _ChangesReader()
        both = McpBridge._tool_find_changes(reader, {})
        self.assertEqual((both["t1"], both["t2"]), (0.0, 3.0))
        self.assertEqual([f["samples"] for f in both["files"]], [4, 4])
        self.assertEqual([(f["file"], f["t1"], f["t2"]) for f in both["files"]],
                         [("a.csv", 0.0, 3.0), ("b.csv", 0.0, 3.0)])
        self.assertEqual(both["changed_series"], 3)
        self.assertEqual(both["unchanged_series"], 1)          # b.csv counter never moved
        self.assertEqual([row["column"] for row in both["series"]], ["counter", "flag", "state"])

        one = McpBridge._tool_find_changes(reader, {"file": "a.csv", "t1": 2, "t2": 3})
        self.assertEqual((one["t1"], one["t2"]), (2.0, 3.0))
        self.assertEqual([f["samples"] for f in one["files"]], [2])
        self.assertEqual((one["files"][0]["sample_start"], one["files"][0]["sample_end"]),
                         (2.0, 3.0))                                      # the sampled range
        empty = McpBridge._tool_find_changes(reader, {"file": "a.csv", "t1": 10, "t2": 20})
        self.assertEqual(empty["files"][0]["samples"], 0)
        self.assertNotIn("sample_start", empty["files"][0])
        ragged = McpBridge._tool_find_changes(reader, {"file": "a.csv", "t1": 0.5, "t2": 2.5})
        self.assertEqual((ragged["files"][0]["t1"], ragged["files"][0]["t2"]), (0.5, 2.5))
        self.assertEqual((ragged["files"][0]["sample_start"], ragged["files"][0]["sample_end"]),
                         (1.0, 2.0))                                      # inside the window
        self.assertEqual([(row["column"], row["changed"]) for row in one["series"]],
                         [("counter", 1)])
        self.assertEqual(one["unchanged_series"], 2)

    def test_find_changes_filters_by_kind_and_prefix(self):
        reader = _ChangesReader()
        enums = McpBridge._tool_find_changes(reader, {"file": "a.csv", "kind": "enum"})
        self.assertEqual([row["column"] for row in enums["series"]], ["flag", "state"])
        self.assertEqual(enums["unchanged_series"], 0)          # counted inside the filter
        self.assertEqual(McpBridge._tool_find_changes(reader, {"file": "a.csv", "kind": "text"}),
                         dict(enums, series=[], changed_series=0, unchanged_series=0))

        prefixed = McpBridge._tool_find_changes(reader, {"file": "a.csv", "prefix": "coun"})
        self.assertEqual([(row["column"], row["kind"]) for row in prefixed["series"]],
                         [("counter", "analog")])
        self.assertEqual(prefixed["unchanged_series"], 0)
        asked = McpBridge._tool_find_changes(reader, {"file": "a.csv", "prefix": "coun",
                                                      "include_unchanged": True})
        self.assertEqual((asked["series"], asked["unchanged_columns"]),
                         (prefixed["series"], []))
        for bad in ({"kind": "bogus"}, {"prefix": ""}, {"prefix": 5}):
            with self.assertRaises(ValueError):
                McpBridge._tool_find_changes(reader, dict({"file": "a.csv"}, **bad))

    def test_find_changes_without_loaded_files(self):
        reader = _ChangesReader()
        reader.viewer.dataframes = {}
        with self.assertRaises(ValueError) as ctx:
            McpBridge._tool_find_changes(reader, {})
        self.assertIn("no files are loaded", str(ctx.exception))
        explicit = McpBridge._tool_find_changes(reader, {"t1": 0, "t2": 4})
        self.assertEqual((explicit["files"], explicit["changed_series"], explicit["t2"]),
                         ([], 0, 4.0))

    def test_http_rejects_oversized_and_bad_lengths_then_stays_usable(self):
        server = McpHttpServer(_EmptyBridge(), 0)
        server.start()
        try:
            def post(body, headers=None):
                connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=3)
                connection.request("POST", "/mcp", body=body, headers=headers or {})
                response = connection.getresponse()
                status, payload = response.status, response.read()
                connection.close()
                return status, payload

            status, _ = post(b"x", {"Content-Length": str(MCP_MAX_REQUEST_BYTES + 1)})
            self.assertEqual(status, 413)
            status, _ = post(b"x", {"Content-Length": "invalid"})
            self.assertEqual(status, 400)
            status, payload = post(json.dumps({"jsonrpc": "2.0", "id": 1,
                                               "method": "ping"}).encode())
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(payload)["result"], {})
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()
