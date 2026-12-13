"""The frozen corpus the site tests build from, and the day they build at.

`data/` is pipeline output and is not versioned (S1), so a test that read it
would change with every run and go red the moment a fixed date fell out of the
corpus. `tests/fixtures/snapshot/` holds a byte-identical copy of one run
(2026-12-13): the normalized events, the dedupe clusters and `last_run.json`.
The two registries the build still needs (`venues.json`, curated, and
`social_post_checks.json`, committed by CI) stay in `data/` because they are
tracked; `snapshot_data()` assembles one data dir with all five files so a
snapshot test never reads the unversioned ones.
"""

from __future__ import annotations

import shutil
import tempfile
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_DIR = Path(__file__).resolve().parent / "fixtures" / "snapshot"
REAL_DATA_DIR = REPO_ROOT / "data"

# The day the frozen run finished (`last_run.json` finished_at, 2026-12-13).
# Every assertion that pins a build date builds at this anchor: it sits inside
# the corpus and it is a real night of the corpus (11 rows and 12 featured
# shows), so "Esta noche", the weekend view and the hero all have data. The
# day after the run (2026-12-14) has only two rows, below RAIL_MIN_EVENTS, and
# would leave the rails without their "Esta noche" strip.
ANCHOR = date(2026, 12, 13)

# Pipeline output: frozen in the fixture, never read from `data/` by a test.
SNAPSHOT_FILES = ("events_normalized.json", "events_deduped.json", "last_run.json")
# The tracked registries `build_site` reads from the same data dir.
TRACKED_FILES = ("venues.json", "social_post_checks.json")

_data_dir: Path | None = None


def snapshot_data() -> Path:
    """A data dir with the frozen corpus and the two tracked registries.

    Built once per session under the system temp dir, so the files that the
    pipeline regenerates are the fixture's copies and the tests keep reading
    the same stable bytes whatever `data/` holds today. `tests/conftest.py`
    removes it when the session ends.
    """
    global _data_dir
    if _data_dir is None:
        target = Path(tempfile.mkdtemp(prefix="cartelera-snapshot-"))
        for name in SNAPSHOT_FILES:
            shutil.copyfile(SNAPSHOT_DIR / name, target / name)
        for name in TRACKED_FILES:
            shutil.copyfile(REAL_DATA_DIR / name, target / name)
        _data_dir = target
    return _data_dir


def remove_snapshot_data() -> None:
    """Drop the session data dir; no-op when no test asked for it."""
    global _data_dir
    if _data_dir is not None:
        shutil.rmtree(_data_dir, ignore_errors=True)
        _data_dir = None
