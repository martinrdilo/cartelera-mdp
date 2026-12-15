"""S3: CI carries the pipeline data in a cache and only publishes a good run.

The snapshots left git, so both workflows restore the previous run's data
before the pipeline and save their own after it. These checks read the YAML as
text (the project has no PyYAML dependency) and pin the contract: the same five
paths on both sides of the pipeline, one restore and one save per workflow, and
a build/deploy that only runs when the pipeline itself succeeded *and* left a
non-empty snapshot. The file test alone is not enough: the restore step already
put the previous run's snapshot there, so a failed run on a warm cache would
publish that stale file.
"""

import re
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
DEPLOY = WORKFLOWS / "deploy.yml"
SOCIAL = WORKFLOWS / "social-verdicts.yml"

# What the pipeline writes and the cache carries: raw dumps for a down source,
# the Dogma index, the snapshot that feeds the site and the run counters.
CACHE_PATHS = (
    "data/raw",
    "data/dogma_index.json",
    "data/events_normalized.json",
    "data/events_deduped.json",
    "data/last_run.json",
)

STEP = re.compile(r"^ {6}- name: (.+)$", re.MULTILINE)
JOB = re.compile(r"^ {2}(\w+):$", re.MULTILINE)
CACHE_PATH_BLOCK = re.compile(r"^ +path: \|\n((?: +data/\S+\n)+)", re.MULTILINE)


def _steps(text):
    """Every step in the file as (name, block); a block ends at the next step."""
    starts = list(STEP.finditer(text))
    return [
        (
            match.group(1).strip(),
            text[match.start() : (starts[i + 1].start() if i + 1 < len(starts) else len(text))],
        )
        for i, match in enumerate(starts)
    ]


def _step(text, name):
    blocks = [block for step_name, block in _steps(text) if step_name == name]
    assert len(blocks) == 1, f"expected one step named {name!r}, found {len(blocks)}"
    return blocks[0]


def _job(text, name):
    starts = list(JOB.finditer(text))
    for i, match in enumerate(starts):
        if match.group(1) == name:
            end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
            return text[match.start() : end]
    raise AssertionError(f"no job named {name!r}")


def _cache_paths(step):
    block = CACHE_PATH_BLOCK.search(step)
    assert block, f"cache step has no path block:\n{step}"
    return tuple(line.strip() for line in block.group(1).splitlines())


@pytest.mark.parametrize("workflow", [DEPLOY, SOCIAL], ids=lambda path: path.name)
def test_both_workflows_restore_and_save_the_same_pipeline_data(workflow):
    text = workflow.read_text(encoding="utf-8")
    restore = _step(text, "Restore the previous pipeline data")
    save = _step(text, "Save the pipeline data")
    assert "actions/cache/restore@v4" in restore
    assert "actions/cache/save@v4" in save
    # One of each: two restore steps would fight over the same files and two
    # saves would write two entries per run.
    assert text.count("actions/cache/restore@") == 1
    assert text.count("actions/cache/save@") == 1
    assert _cache_paths(restore) == CACHE_PATHS
    assert _cache_paths(save) == CACHE_PATHS
    # Entries are immutable per key, so the restore reads the newest one under
    # the shared prefix (the deploy and the social check use the same cache).
    assert "restore-keys: pipeline-data-" in restore
    key = "key: pipeline-data-${{ github.run_id }}-${{ github.run_attempt }}"
    assert key in restore
    assert key in save


@pytest.mark.parametrize("workflow", [DEPLOY, SOCIAL], ids=lambda path: path.name)
def test_the_data_guard_requires_a_successful_pipeline(workflow):
    text = workflow.read_text(encoding="utf-8")
    pipeline = _step(text, "Run pipeline")
    # Stay best effort: a down source is an outage, not a failure to publish.
    assert "continue-on-error: true" in pipeline
    # The guard reads this step's outcome.
    assert "id: pipeline" in pipeline
    guard = _step(text, "Did the pipeline produce data?")
    assert "PIPELINE_OUTCOME: ${{ steps.pipeline.outcome }}" in guard
    assert '[ "$PIPELINE_OUTCOME" = "success" ]' in guard
    assert "[ -s data/events_normalized.json ]" in guard
    # A shell test, not hashFiles: the snapshot is gitignored now.
    assert "hashFiles" not in guard
    # Consumers keep reading the guard's output.
    assert "steps.pipeline-data.outputs.has_data" in text


def test_the_deploy_job_waits_for_the_build_job_output():
    text = DEPLOY.read_text(encoding="utf-8")
    build = _job(text, "build")
    assert "has_data: ${{ steps.pipeline-data.outputs.has_data }}" in build
    # Build, upload and save all follow the guard; only a published run is
    # worth keeping and uploading.
    for step_name in ("Save the pipeline data", "Build site", "Upload artifact"):
        assert "steps.pipeline-data.outputs.has_data == 'true'" in _step(text, step_name)
    deploy = _job(text, "deploy")
    assert "needs: build" in deploy
    assert "if: needs.build.outputs.has_data == 'true'" in deploy


def test_the_record_job_still_commits_the_verdict_file():
    text = SOCIAL.read_text(encoding="utf-8")
    record = _job(text, "record")
    # The verdict file stays versioned: the record job is the only writer and
    # it pushes with GITHUB_TOKEN, which starts no other workflow.
    assert "git add data/social_post_checks.json" in record
    assert "permissions:\n      contents: write" in record


@pytest.mark.parametrize("workflow", ["deploy.yml", "social-verdicts.yml"])
def test_saving_the_cache_never_blocks_publishing(workflow):
    """A failed cache write must not skip the build, the deploy or the check."""
    step = _step((WORKFLOWS / workflow).read_text(encoding="utf-8"), "Save the pipeline data")
    assert "continue-on-error: true" in step
