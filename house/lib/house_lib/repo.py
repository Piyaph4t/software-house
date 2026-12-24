"""Questions about a git repo.

A git command that fails where an answer is required raises
subprocess.CalledProcessError; a guess such as "not dirty" is never returned.
"""
import os
import subprocess
import time
from pathlib import Path
from typing import NamedTuple


class Repo(NamedTuple):
    root: Path
    common_dir: Path  # shared by all worktrees of the repo


def _git(cwd: Path, *args: str, check: bool = False,
         timeout: float | None = None) -> subprocess.CompletedProcess:
    """Run git. Output stays in bytes, because paths need not be valid text."""
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                          check=check, timeout=timeout)


def _line(done: subprocess.CompletedProcess) -> str | None:
    """The single line a git command printed, or None if it failed."""
    if done.returncode != 0:
        return None
    return os.fsdecode(done.stdout).removesuffix("\n") or None


def explain(error: subprocess.CalledProcessError) -> str:
    """What git said about a failure, in one line."""
    lines = error.stderr.decode(errors="replace").strip().splitlines()
    return lines[0] if lines else f"git exited with {error.returncode}"


def find_repo(start: Path, timeout: float | None = None) -> Repo | None:
    if not start.is_dir():
        return None
    done = _git(start, "rev-parse", "--path-format=absolute",
                "--show-toplevel", "--git-common-dir", timeout=timeout)
    if done.returncode != 0:
        return None
    root, common_dir = os.fsdecode(done.stdout).removesuffix("\n").split("\n")
    return Repo(Path(root), Path(common_dir))


LOOKUP_LIMIT = 3  # seconds


class Finder:
    """find_repo for a hook: it never fails, and git never holds it up for long.

    All lookups together wait at most LOOKUP_LIMIT. None means that git gave no
    answer, whether it refused, is missing, hangs or prints something unexpected.
    """

    def __init__(self):
        self._answers: dict[Path, Repo | None] = {}
        self._left = LOOKUP_LIMIT

    def __call__(self, folder: Path) -> Repo | None:
        if folder not in self._answers:
            self._answers[folder] = self._ask(folder)
        return self._answers[folder]

    def _ask(self, folder: Path) -> Repo | None:
        if self._left <= 0:
            return None
        start = time.monotonic()
        try:
            return find_repo(folder, timeout=self._left)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None
        finally:
            self._left -= time.monotonic() - start


def likely_root(folder: Path) -> Path | None:
    """Where a repo seems to start, going by the files alone."""
    return next((place for place in (folder, *folder.parents)
                 if (place / ".git").exists() or (place / ".house").is_dir()), None)


def is_house(repo: Repo) -> bool:
    return (repo.root / ".house").is_dir()


def head_tree(repo: Repo) -> str | None:
    """The tree of the last commit, or None when there are no commits."""
    return _line(_git(repo.root, "rev-parse", "--verify", "--quiet", "HEAD^{tree}"))


def head_commit(repo: Repo) -> str | None:
    return _line(_git(repo.root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}"))


def dirty_files(repo: Repo) -> list[str]:
    """Paths with uncommitted changes, including untracked ones."""
    # Without optional locks, so that a git command of the owner never finds one.
    done = _git(repo.root, "--no-optional-locks", "status", "--porcelain", "-z", "--no-renames",
                "--untracked-files=normal", "--ignore-submodules=none", check=True)
    # Each entry is two status letters, a space and the path.
    return [os.fsdecode(entry[3:]) for entry in done.stdout.split(b"\0") if entry]


def is_dirty(repo: Repo) -> bool:
    return bool(dirty_files(repo))


def tags(repo: Repo, pattern: str) -> list[str]:
    done = _git(repo.root, "tag", "--list", pattern, check=True)
    return os.fsdecode(done.stdout).splitlines()


def add_tag(repo: Repo, name: str, commit: str) -> None:
    """A plain local tag, whatever the user's signing settings are."""
    _git(repo.root, "tag", "--no-sign", name, commit, check=True)


def last_shipped(repo: Repo) -> str | None:
    """The nearest shipped/* tag reachable from HEAD."""
    return _line(_git(repo.root, "describe", "--tags", "--match", "shipped/*",
                      "--abbrev=0", "HEAD"))


def docs_only(repo: Repo, old_tree: str, new_tree: str) -> bool:
    """True if nothing but documentation differs between the two trees.

    False when git cannot compare them, for instance because the old tree has
    been garbage collected.
    """
    if (repo.root / ".house" / "docs-are-product").exists():
        return False
    # --no-renames lists both sides of a move, so code moved into docs/ shows up.
    done = _git(repo.root, "diff", "--name-only", "-z", "--no-renames",
                "--ignore-submodules=none", old_tree, new_tree)
    if done.returncode != 0:
        return False
    return all(_is_doc(os.fsdecode(path))
               for path in done.stdout.split(b"\0") if path)


def _is_doc(path: str) -> bool:
    if path.startswith("docs/"):
        return True
    return path.lower() in ("readme", "readme.md", "readme.rst", "readme.txt")
