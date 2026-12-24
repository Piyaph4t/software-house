"""Pass records: what has been checked for one git tree.

One JSON file per tree, shared by all worktrees. Anything that is not a well
formed record counts as no record, so a damaged file can never pass.
"""
import fcntl
import json
import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path

from . import repo as repos

REQUIRED = {"full": ("reviewer", "qa", "security"), "light": ("reviewer",)}
VERDICTS = ("pass", "blockers", "bench")

_TREE_NAME = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _well_formed(record) -> bool:
    if not isinstance(record, dict):
        return False
    if not {"tree", "mode", "tests", "verdicts", "accepted"} <= record.keys():
        return False
    mode, verdicts, accepted = record["mode"], record["verdicts"], record["accepted"]
    return (isinstance(record["tree"], str)
            and isinstance(mode, str) and mode in REQUIRED
            and isinstance(record["tests"], bool)
            and isinstance(verdicts, dict)
            and all(isinstance(v, str) and v in VERDICTS for v in verdicts.values())
            and (accepted is None or isinstance(accepted, str)))


def _records(repo: repos.Repo) -> Path:
    return repo.common_dir / "house" / "records"


def load(repo: repos.Repo, tree: str) -> dict | None:
    try:
        record = json.loads((_records(repo) / f"{tree}.json").read_bytes())
    except (OSError, ValueError, RecursionError):
        return None
    if not _well_formed(record) or record["tree"] != tree:
        return None
    return record


def update(repo: repos.Repo, tree: str, change: Callable[[dict], None]) -> dict:
    """Apply `change` to the record of `tree`, creating it if there is none."""
    folder = _records(repo)
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        record = load(repo, tree) or {
            "tree": tree, "mode": "full", "tests": False,
            "verdicts": {}, "accepted": None,
        }
        change(record)
        _write(folder / f"{tree}.json", record)
    return record


def _write(path: Path, record: dict) -> None:
    """Replace the file in one step, so a reader never sees half a record."""
    handle, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(record, file)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def missing(record: dict) -> list[str]:
    """Why this record is not a pass, in plain words. Empty means passed."""
    if not _well_formed(record):
        return ["the record is damaged; run house check"]
    reasons = []
    if not record["tests"]:
        reasons.append("the project's checks (.house/check) did not pass")
    accepted = (record["accepted"] or "").strip()
    required = REQUIRED[record["mode"]]
    # A bad verdict counts whether or not the mode asked for that agent.
    others = [a for a in record["verdicts"] if a not in required]
    for agent in (*required, *others):
        verdict = record["verdicts"].get(agent)
        if verdict is None:
            reasons.append(f"no verdict from {agent}")
        elif verdict == "bench":
            reasons.append(f"{agent} is waiting for a test on real hardware")
        elif verdict == "blockers" and not accepted:
            reasons.append(f"{agent} reported blockers")
    return reasons


def _reports_failure(record: dict) -> bool:
    """True if something was found wrong, as opposed to not yet looked at."""
    found = set(record["verdicts"].values())
    return (not record["tests"] or "bench" in found
            or ("blockers" in found and not (record["accepted"] or "").strip()))


def passing(repo: repos.Repo) -> dict | None:
    """The record that passes HEAD's tree. Uncommitted changes are not judged.

    A pass for a tree that differs only in documentation carries over, unless
    any such tree, HEAD's included, has a failure on record. Of several such
    passes, the most recently written one is returned.
    """
    return _look_up(repo)[0]


def why_not(repo: repos.Repo) -> list[str]:
    """Why HEAD's tree has no passing record, in plain words."""
    return _look_up(repo)[1]


def _look_up(repo: repos.Repo) -> tuple[dict | None, list[str]]:
    """The record that passes HEAD's tree, or None and the reasons."""
    unchecked = ["no check is recorded for this code; run house check"]
    head = repos.head_tree(repo)
    if head is None:
        return None, unchecked
    own = load(repo, head)
    reasons = missing(own) if own else unchecked
    if not reasons:
        return own, []
    if own and _reports_failure(own):
        return None, reasons
    carried = None
    newest_first = sorted(_records(repo).glob("*.json"),
                          key=lambda path: path.stat().st_mtime_ns, reverse=True)
    for path in newest_first:
        if not _TREE_NAME.fullmatch(path.stem):
            continue
        record = load(repo, path.stem)
        if record is None:
            continue
        passed, failed = not missing(record), _reports_failure(record)
        if (passed or failed) and repos.docs_only(repo, path.stem, head):
            if failed:
                return None, ["this code did not pass earlier, when only its documentation "
                              "was different; run house check to check it again",
                              *missing(record)]
            carried = carried or record
    return (carried, []) if carried else (None, reasons)
