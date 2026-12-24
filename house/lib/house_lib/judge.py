"""Decides whether a shell command may run: allow, ask the owner, or deny."""
import signal
import subprocess
from contextlib import contextmanager
from pathlib import Path

from . import record as records
from . import repo as repos
from .gate import TOP_ONLY, Hit, Kind, Unanswered, classify
from .repo import Repo

TIME_LIMIT = 8  # seconds; a hook that Claude Code has to stop blocks nothing
_SHOWN = 300  # characters of a command, an error or a list of files


class OutOfTime(Exception):
    pass


def decide(command: str, cwd: Path, mode: str) -> tuple[str, str] | None:
    """("deny" or "ask", reason), or None when the command is not our business."""
    try:
        with _time_limit(TIME_LIMIT):
            # Path() again, because a hook may be handed something else.
            return _strictest(classify(command, Path(cwd)), mode)
    except Exception as error:
        if ".house/ship" in command or ".house/rollback" in command:
            return "deny", _gate_failed(error)
        return None


@contextmanager
def _time_limit(seconds: float):
    def stop(*_):
        raise OutOfTime(f"no answer within {seconds} seconds")

    before = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


def _strictest(hits: list[Hit], mode: str) -> tuple[str, str] | None:
    questions = []
    for hit in hits:
        try:
            decision, reason = _judge(hit)
        except Exception as error:  # the alarm too, so nothing may run after this
            return "deny", _gate_failed(error)
        if decision == "deny":
            return decision, reason
        questions.append(reason)
    if not questions:
        return None
    reason = "\n".join(dict.fromkeys(questions))
    if mode == "bypassPermissions":
        return "deny", (f"{reason}\nThis needs the owner's approval, and this session does not "
                        "ask for any: switch permission mode or run it yourself.")
    # Claude may read this too, and must not take it for a report.
    return "ask", f"This needs your approval and has not run yet.\n{reason}"


def _judge(hit: Hit) -> tuple[str, str]:
    text, name = _one_line(hit.text), _one_line(hit.repo.root.name)
    match hit.kind:
        case Kind.SHIP if not hit.alone:
            return "deny", (f"{name} was not released: other commands on the same line could "
                            "change the code after it was checked, so run the release on its own.")
        case Kind.SHIP:
            return _judge_ship(hit.repo, name)
        case Kind.NESTED_SHIP:
            return "deny", (f"{name} was not released: {TOP_ONLY}, and this one is below it: "
                            f"{text}\nKeep one .house/ at the top, with one release per repo.")
        case Kind.NESTED_ROLLBACK:
            return "ask", (f"Approving will run a rollback that was not set up as the one for "
                           f"{name}, because {TOP_ONLY}: {text}")
        case Kind.UNREADABLE_RELEASE:
            return "deny", (f"This command could not be read, but it seems to release {name}. "
                            f"Correct it and run the release on its own: {text}")
        case Kind.UNREADABLE_ROLLBACK:
            return "ask", ("This command could not be read. "
                           f"Approving will probably roll back {name}: {text}")
        case Kind.GUARDED:
            return "deny", (f"This would release {name} without its checks: {text}\n"
                            "Use .house/ship instead. The owner can still run it themselves.")
        case Kind.ROLLBACK:
            return "ask", f"Approving will run the rollback of {name}: {text}"
        case Kind.REMOTE:
            return "ask", f"Approving will reach another machine or service: {text}"
        case Kind.OWNER_ONLY:
            return "ask", f"Approving will change a check result by hand: {text}"


def _judge_ship(repo: Repo | Unanswered, name: str) -> tuple[str, str]:
    if isinstance(repo, Unanswered):
        return "deny", (f"{name} was not released: git gives no answer about {_one_line(str(repo.root))}, so "
                        "nobody can tell if this code was checked. Run git status there to see why.")
    dirty = repos.dirty_files(repo)
    if dirty:
        return "deny", (f"{name} was not released: there are uncommitted changes "
                        f"({_one_line(', '.join(dirty))}). Commit them and run house check.")
    commit = repos.head_commit(repo)
    record = records.passing(repo)
    if record is None:
        return "deny", "\n".join([f"{name} was not released, because this code has not passed:",
                                  *records.why_not(repo)])
    lines = [f"Approving will release {name} at commit {commit[:7]}.",
             f"It passed a {record['mode']} check."]
    blocked = [agent for agent, result in record["verdicts"].items() if result == "blockers"]
    if blocked:
        accepted = _one_line(record["accepted"], limit=None)
        lines.append(f"You accepted blockers from {', '.join(blocked)}. Your reason: {accepted}")
    return "ask", "\n".join(lines)


def _gate_failed(error: Exception) -> str:
    if isinstance(error, subprocess.CalledProcessError):
        why = repos.explain(error)
    else:
        why = str(error) or type(error).__name__
    return (f"The release gate failed ({_one_line(why)}), so it could not judge this command. "
            "The owner can run it themselves.")


def _one_line(text: str, limit: int | None = _SHOWN) -> str:
    """Text from elsewhere, so that it cannot pass for a line of the gate's own."""
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return text if limit is None or len(text) <= limit else text[:limit] + "..."
