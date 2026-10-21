"""Build the tiny deterministic log the end-to-end smoke test loads.

The file is generated on demand instead of being committed: the expected values
live here next to the rows that produce them, so the test and its fixture cannot
drift apart, and no binary enters the repository. Writing the ``.zst`` needs
``zstandard``, which the deployed runtime ships (the viewer reads ``.csv.zst``).

The recording is 40 samples at 0.5 s, with one wide gap after row 19 so the gap
report has an answer with an exact width. The four signals cover all three
viewer kinds: a ramp (analog), a two-value numeric flag (enum), a three-state
string (enum), and one distinct line per row (text).
"""

import csv
import datetime
import io
import os

ROWS = 40
STEP_S = 0.5
GAP_AFTER = 19           # rows 0..19 keep the cadence ...
GAP_S = 12.0             # ... then row 20 arrives this much later than it would have
START = datetime.datetime(2026, 1, 1, 0, 0, 0, 0)

STATES = ("idle", "run", "halt")
STATE_BOUNDARIES = (0, 10, 30)   # first row of each state

COLUMNS = ("timestamp", "counter", "flag", "state", "msg")


def _state(row):
    if row < STATE_BOUNDARIES[1]:
        return STATES[0]
    if row < STATE_BOUNDARIES[2]:
        return STATES[1]
    return STATES[2]


def rows():
    """One tuple per sample: (moment, counter, flag, state, msg)."""
    out = []
    for row in range(ROWS):
        extra = GAP_S if row > GAP_AFTER else 0.0
        moment = START + datetime.timedelta(seconds=STEP_S * row + extra)
        out.append((moment, row, row % 2, _state(row), f"LOG line {row}"))
    return out


def build(directory):
    """Write <directory>/mini.csv.zst and return the facts the test asserts on."""
    import zstandard

    samples = rows()
    offsets = [(moment - START).total_seconds() for moment, *_ in samples]

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(COLUMNS)
    for moment, counter, flag, state, msg in samples:
        writer.writerow([moment.strftime("%Y-%m-%d %H:%M:%S.%f"),
                         counter, flag, state, msg])

    path = os.path.join(directory, "mini.csv.zst")
    with open(path, "wb") as handle:
        handle.write(zstandard.ZstdCompressor(level=3).compress(buffer.getvalue().encode("utf-8")))

    return {
        "path": path,
        "bytes": os.path.getsize(path),
        "rows": ROWS,
        "step_s": STEP_S,
        "columns": len(COLUMNS) - 1,
        "offsets": offsets,
        # The gap report measures sample-to-sample distance, so the cadence before the
        # missing rows is part of it.
        "gap_s": offsets[GAP_AFTER + 1] - offsets[GAP_AFTER],
        "state_first_row": dict(zip(STATES, STATE_BOUNDARIES)),
        "state_first_seen": {state: offsets[row]
                             for state, row in zip(STATES, STATE_BOUNDARIES)},
    }


if __name__ == "__main__":
    import json
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
    print(json.dumps(build(target), indent=2))
