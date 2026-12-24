"""Subcommands of `house`.

To add one, write a function that takes the remaining arguments and returns the
exit code, and list it in COMMANDS. Raise Failure for an expected failure.
"""
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

from . import judge
from . import record as records
from . import repo as repos
from . import verdict as verdicts
from .gate import TOP_ONLY


class Failure(Exception):
    """An expected failure, reported to the user as one line."""


def current_repo() -> repos.Repo:
    repo = repos.find_repo(Path.cwd())
    if repo is None:
        raise Failure("not a git repository")
    return repo


def cmd_tree(args: list[str]) -> int:
    print(committed_tree(current_repo()))
    return 0


def cmd_where(args: list[str]) -> int:
    repo = current_repo()
    house = repos.is_house(repo)
    files = sorted(p.name for p in (repo.root / ".house").iterdir()) if house else []
    print(json.dumps({
        "root": str(repo.root),
        "house": house,
        "files": files,
        "tree": repos.head_tree(repo),
        "dirty": repos.is_dirty(repo),
        "last_shipped": repos.last_shipped(repo),
    }))
    return 0


def committed_tree(repo: repos.Repo) -> str:
    tree = repos.head_tree(repo)
    if tree is None:
        raise Failure("no commits yet in this repository")
    return tree


def require_clean(repo: repos.Repo) -> None:
    dirty = repos.dirty_files(repo)
    if dirty:
        raise Failure(f"uncommitted changes: {', '.join(dirty)}")


def run_script(repo: repos.Repo, name: str) -> int:
    """Run .house/<name> at the repo root, with its output passed straight on."""
    path = repo.root / ".house" / name
    if not (path.is_file() and os.access(path, os.X_OK)):
        raise Failure(f".house/{name} is missing or not executable")
    try:
        return subprocess.run([str(path)], cwd=repo.root).returncode
    except OSError as error:
        raise Failure(f".house/{name} could not start: {error.strerror}")


def refuse_nested(repo: repos.Repo) -> None:
    """Say why a .house/ here is not used, if the top of the repo has no check."""
    if (repo.root / ".house" / "check").is_file():
        return
    for folder in (Path.cwd(), *Path.cwd().parents):
        if repo.root not in folder.parents:
            return
        if (folder / ".house").is_dir():
            raise Failure(f"{TOP_ONLY}: move {folder / '.house'} to {repo.root}")


def cmd_check(args: list[str]) -> int:
    if args not in ([], ["--light"]):
        raise Failure("usage: house check [--light]")
    repo = current_repo()
    refuse_nested(repo)
    tree = committed_tree(repo)
    require_clean(repo)
    base = repos.last_shipped(repo)
    light = args == ["--light"]
    kept_full = False

    def mode_after(current):
        return "light" if light and base and current != "full" else "full"

    def begin(record):
        nonlocal kept_full
        previous = records.load(repo, tree)
        if previous is None:
            record["mode"] = mode_after(None)
        else:
            kept_full = previous["mode"] == "full"
        record["tests"] = False

    # Written before the script runs, so an interrupted check leaves no pass.
    records.update(repo, tree, begin)
    problem = check_problem(repo, tree, run_script(repo, "check"))

    def finish(record):
        record["mode"] = mode_after(record["mode"])
        record["tests"] = problem is None

    mode = records.update(repo, tree, finish)["mode"]
    if problem:
        raise Failure(problem)
    if light and mode == "full":
        why = ("this code is already set for a full check" if kept_full
               else "no earlier release to compare with")
        print(f"house: using a full check, because {why}", file=sys.stderr)
    print(f"tree={tree}")
    print(f"mode={mode}")
    print(f"base={base or 'none: review the whole project'}")
    print(f"agents={','.join(records.REQUIRED[mode])}")
    return 0


def check_problem(repo: repos.Repo, tree: str, code: int) -> str | None:
    """Why a finished run of .house/check does not count for `tree`."""
    if code != 0:
        return f".house/check failed with exit code {code}"
    if repos.head_tree(repo) != tree:
        return "the committed code changed while .house/check ran"
    left = repos.dirty_files(repo)
    if left:
        return (f".house/check left changes behind: {', '.join(left)} "
                "(add generated files to .gitignore)")
    return None


def cmd_status(args: list[str]) -> int:
    repo = current_repo()
    committed_tree(repo)
    if records.passing(repo):
        print("passed")
        return 0
    for reason in records.why_not(repo):
        print(f"house: {reason}", file=sys.stderr)
    return 1


def change_record(change, *, favourable: bool) -> int:
    """Apply an owner's or agent's decision to the record of HEAD's tree.

    A decision that helps the code pass needs a clean tree and an earlier check.
    A bad one is always recorded, so that it cannot be lost.
    """
    repo = current_repo()
    tree = committed_tree(repo)
    if favourable:
        require_clean(repo)
        if records.load(repo, tree) is None:
            raise Failure("no check is recorded for this code; run house check first")
    records.update(repo, tree, change)
    return 0


def cmd_verdict(args: list[str]) -> int:
    if len(args) != 2:
        raise Failure("usage: house verdict <agent> <pass|blockers|bench>")
    agent, result = args
    if agent not in records.REQUIRED["full"]:
        raise Failure(f"unknown agent '{agent}', expected one of: "
                      f"{', '.join(records.REQUIRED['full'])}")
    if result not in records.VERDICTS:
        raise Failure(f"unknown result '{result}', expected one of: "
                      f"{', '.join(records.VERDICTS)}")

    return change_record(lambda record: set_verdict(record, agent, result),
                         favourable=result == "pass")


def set_verdict(record: dict, agent: str, result: str) -> None:
    record["verdicts"][agent] = result
    if result == "blockers":
        # An earlier acceptance was not given for these.
        record["accepted"] = None


def cmd_accept(args: list[str]) -> int:
    if len(args) != 1:
        raise Failure('usage: house accept "<reason>"')
    reason = args[0].strip()
    if not reason:
        raise Failure("accept needs a reason")
    return change_record(lambda record: record.update(accepted=reason),
                         favourable=True)


def cmd_shipped(args: list[str]) -> int:
    repo = current_repo()
    committed_tree(repo)
    # Taken first, so the tag lands on the code that was judged.
    commit = repos.head_commit(repo)
    if records.passing(repo) is None:
        raise Failure("this code has no passing record; run house check")
    code = run_script(repo, "status")
    if code != 0:
        raise Failure(f".house/status reports unhealthy (exit code {code}); not tagged")
    prefix = f"shipped/{datetime.date.today().isoformat()}-"
    used = [name.removeprefix(prefix) for name in repos.tags(repo, f"{prefix}*")]
    number = max((int(n) for n in used if n.isdecimal()), default=0) + 1
    repos.add_tag(repo, f"{prefix}{number}", commit)
    print(f"{prefix}{number}")
    return 0


def hook_verdict(event: dict) -> None:
    """Store the verdict an agent ended its report with, if there is one."""
    kind = event.get("hook_event_name")
    if kind == "PostToolUse" and event.get("tool_name") == "SubagentHandback":
        text = event["tool_input"]["message"]
    elif kind == "SubagentStop":
        text = event.get("last_assistant_message")
    else:
        return
    # An agent from outside this plugin may share a name with one of ours.
    plugin, _, agent = event["agent_type"].partition(":")
    if plugin != "house" or agent not in records.REQUIRED["full"]:
        return
    found = verdicts.parse(text)
    cwd = event["cwd"]
    if found is None or not cwd:
        return
    repo = repos.find_repo(Path(cwd))
    # Only a check creates a record, so a mistyped tree leaves nothing behind.
    if repo is None or records.load(repo, found.tree) is None:
        return

    def change(record):
        set_verdict(record, agent, found.result)
        if agent == "reviewer" and found.needs_full:
            record["mode"] = "full"

    records.update(repo, found.tree, change)


def hook_command(event: dict) -> None:
    """Print a decision about a shell command, or nothing to let it be."""
    command = event["tool_input"]["command"]
    if not isinstance(command, str) or not command.strip():
        return
    found = judge.decide(command, event.get("cwd"), event.get("permission_mode"))
    if found is None:
        return
    decision, reason = found
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
        "permissionDecisionReason": reason,
    }}))


HOOKS = {"verdict": hook_verdict, "command": hook_command}


def cmd_hook(args: list[str]) -> int:
    """Run a plugin hook on the JSON from stdin. A hook always exits 0."""
    hook = HOOKS.get(args[0]) if len(args) == 1 else None
    if hook is None:
        print(f"house: unknown hook, expected one of: {', '.join(HOOKS)}",
              file=sys.stderr)
        return 0
    try:
        hook(json.loads(sys.stdin.buffer.read()))
    except Exception:
        # Input of the wrong shape or a git or disk error: nothing is stored or
        # printed, and Claude is not disturbed. Errors while judging a command
        # never get here; judge.decide turns them into a decision.
        pass
    return 0


COMMANDS = {
    "tree": cmd_tree,
    "where": cmd_where,
    "check": cmd_check,
    "status": cmd_status,
    "verdict": cmd_verdict,
    "accept": cmd_accept,
    "shipped": cmd_shipped,
    "hook": cmd_hook,
}


def main(argv: list[str]) -> int:
    try:
        command = COMMANDS.get(argv[0]) if argv else None
        if command is None:
            raise Failure(f"usage: house <command>, one of: {', '.join(COMMANDS)}")
        return command(argv[1:])
    except Failure as error:
        message = str(error)
    except subprocess.CalledProcessError as error:
        message = repos.explain(error)
    except OSError as error:
        message = str(error)
    print(f"house: {message}", file=sys.stderr)
    return 1
