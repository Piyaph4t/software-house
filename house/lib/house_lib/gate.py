"""Which shell commands release a project, roll it back or reach a server."""
import os
import re
import shlex
from enum import Enum, auto
from functools import cache
from pathlib import Path
from typing import NamedTuple

from .repo import Finder, Repo, is_house
from .shell import Simple, read, split


class Kind(Enum):
    SHIP = auto()
    ROLLBACK = auto()
    GUARDED = auto()  # would release the project without its ship script
    REMOTE = auto()
    OWNER_ONLY = auto()
    UNREADABLE_RELEASE = auto()  # cannot be parsed, but names a release
    UNREADABLE_ROLLBACK = auto()
    NESTED_SHIP = auto()  # in a .house/ below the top of its repo
    NESTED_ROLLBACK = auto()


TOP_ONLY = ".house/ only works at the top of a repo"


class Unanswered(NamedTuple):
    """A folder with a .house/ that git gives no usable answer about."""
    root: Path


class Hit(NamedTuple):
    kind: Kind
    repo: Repo | Unanswered
    text: str
    alone: bool = True  # nothing in the same line can change the code before it runs


_SCRIPTS = {"ship": Kind.SHIP, "rollback": Kind.ROLLBACK}
_NESTED = {Kind.SHIP: Kind.NESTED_SHIP, Kind.ROLLBACK: Kind.NESTED_ROLLBACK}
# These change no files, so they may come before a release.
_HARMLESS = frozenset(
    "cd pushd popd pwd echo printf ls test [ [[ true : export set exit wait".split())
_HARMLESS_CALLS = (["house", "status"], ["house", "where"], ["house", "tree"],
                   ["git", "rev-parse", "--show-toplevel"])
_REMOTE = frozenset(
    "ssh scp sftp mosh kubectl helm ansible ansible-playbook terraform"
    " flyctl fly vercel wrangler railway".split())
_DOCKER_REMOTE = re.compile(r"-H.*|-c|--(?:host|context)(?:=.*)?", re.DOTALL)
_DOCKER_VALUES = ("--config", "-l", "--log-level", "--tlscacert", "--tlscert", "--tlskey")
_GIT_VALUES = ("-c", "--git-dir", "--work-tree", "--namespace")


def classify(command: str, cwd: Path) -> list[Hit]:
    """The parts of a command that matter, in repos that have a .house/ folder.

    git is only asked once a command looks like a hit.
    """
    folders = _Folders()
    simples, unread = read(command, cwd, folders.find_repo)
    others = [at for at, simple in enumerate(simples) if not _is_harmless(simple)]
    hits = []
    for at, simple in enumerate(simples):
        for hit in _hits(simple, cwd, folders):
            if hit.kind is Kind.SHIP:  # itself one of the others
                hit = hit._replace(alone=others[0] >= at and (
                    simple.overlaps is None or others[-1] < simple.overlaps))
            hits.append(hit)
    if unread:
        hits += _classify_unread("\n".join(unread), cwd, folders)
    return hits


def _is_harmless(simple: Simple) -> bool:
    return simple.direct and not simple.writes and (
        simple.argv[0] in _HARMLESS or simple.argv in _HARMLESS_CALLS)


class _Folders:
    """What the folders in one command belong to, each looked up only once."""

    def __init__(self):
        self.find_repo = Finder()
        self.marked = cache(_marked_folders)
        self.guarded_lines = cache(_guarded_lines)
        self.guarded = cache(self._guarded)

    def house_repo(self, cwd: Path) -> Repo | Unanswered | None:
        marked = self.marked(cwd)
        if not marked:
            return None
        repo = self.find_repo(_existing(cwd))
        if repo is None:
            return Unanswered(marked[0])
        for folder in marked:
            # git passes over a damaged repo and answers for one further up.
            if repo.root in folder.parents and (folder / ".git").exists():
                return Unanswered(folder)
        return repo if is_house(repo) else None

    def repo_above(self, folder: Path) -> Repo | None:
        """The repo that has this folder's .house/ below its top, if one does."""
        if not (folder / ".house").is_dir():
            return None
        repo = self.find_repo(folder)
        return repo if repo and repo.root in folder.parents else None

    def _guarded(self, root: Path) -> list[tuple[Simple, bool]]:
        """Each guarded line as a command, and whether it must match exactly."""
        commands = []
        for line, exact in self.guarded_lines(root):
            # Read like a command, so "sudo x" or "bash x" match their kind.
            try:
                [wanted] = split(line, root, self.find_repo)
            except ValueError:  # cannot be parsed, or is not one single command
                continue
            commands.append((_without_git_options(wanted), exact))
        return commands


def _hits(simple: Simple, start: Path, folders: _Folders) -> list[Hit]:
    script = _script(simple, folders)
    if script:
        return [Hit(*script, _text(simple))]
    hits = []
    if _is_remote(simple):
        # A server matters to the project whatever folder it is reached from.
        repo = folders.house_repo(simple.cwd) or folders.house_repo(start)
        if repo:
            hits.append(Hit(Kind.REMOTE, repo, _text(simple)))
    if _is_owner_only(simple.argv) and (repo := folders.house_repo(simple.cwd)):
        hits.append(Hit(Kind.OWNER_ONLY, repo, _text(simple)))
    plain = _without_git_options(simple)
    if any(_is_guarded(plain, root, folders) for root in folders.marked(plain.cwd)):
        repo = folders.house_repo(plain.cwd)
        if repo and (isinstance(repo, Unanswered) or _is_guarded(plain, repo.root, folders)):
            hits.append(Hit(Kind.GUARDED, repo, _text(simple)))
    return hits


def _text(simple: Simple) -> str:
    return shlex.join([*(f"{name}={value}" for name, value in simple.env.items()),
                       *simple.argv])


def _classify_unread(command: str, cwd: Path, folders: _Folders) -> list[Hit]:
    def mentioned(root: Path) -> Kind | None:
        if ".house/ship" in command or any(
                re.search(re.escape(line) + (r"\s*(?:$|[;&|)\n])" if exact else ""), command)
                for line, exact in folders.guarded_lines(root)):
            return Kind.UNREADABLE_RELEASE
        return Kind.UNREADABLE_ROLLBACK if ".house/rollback" in command else None

    kinds = [kind for root in folders.marked(cwd) if (kind := mentioned(root))]
    repo = folders.house_repo(cwd) if kinds else None
    if repo is None:
        return []
    if isinstance(repo, Unanswered):
        kind = min(kinds, key=lambda kind: kind.value)  # a release before a rollback
    else:
        kind = mentioned(repo.root)
    return [Hit(kind, repo, command)] if kind else []


def _script(simple: Simple, folders: _Folders) -> tuple[Kind, Repo | Unanswered] | None:
    """Is this a project's own ship or rollback, whatever folder we are in?"""
    program = simple.argv[0]
    nested = None
    for cwd in filter(None, (simple.cwd, simple.otherwise)):
        path = cwd / program
        # As written first, because the script may itself be a link to elsewhere.
        for script in (path, Path(os.path.realpath(path))):
            if script.name in _SCRIPTS and script.parent.name == ".house":
                root = Path(os.path.realpath(script.parent.parent))
                repo = folders.house_repo(root)
                if repo and repo.root == root:
                    return _SCRIPTS[script.name], repo
                # Kept back: read another way, it may be the script at the top.
                if outer := folders.repo_above(root):
                    nested = _NESTED[_SCRIPTS[script.name]], outer
    # In "$X/.house/ship" with X unknown, X is most likely this project.
    unknown = re.fullmatch(r".*[$`].*/\.house/(ship|rollback)", program, re.DOTALL)
    if unknown and (repo := folders.house_repo(simple.cwd)):
        return _SCRIPTS[unknown[1]], repo
    return nested


def _existing(folder: Path) -> Path:
    """The folder, or the nearest one above it that is already there."""
    while not folder.is_dir() and folder != folder.parent:
        folder = folder.parent
    return Path(os.path.realpath(folder))


def _marked_folders(cwd: Path) -> list[Path]:
    """Folders at or above cwd with a .house/, found without asking git."""
    here = _existing(cwd)
    return [folder for folder in (here, *here.parents) if (folder / ".house").is_dir()]


def _is_owner_only(argv: list[str]) -> bool:
    return Path(argv[0]).name == "house" and argv[1:2] in (["accept"], ["verdict"])


def _is_remote(simple: Simple) -> bool:
    name, args = Path(simple.argv[0]).name, simple.argv[1:]
    if name == "tailscale":
        return args[:1] == ["ssh"]
    if name == "rsync":
        return any(re.match(r"rsync://|[^-/:][^/:]*:", arg) for arg in args)
    if name == "docker":
        return bool(simple.env.get("DOCKER_HOST")) or _docker_goes_elsewhere(args)
    return name in _REMOTE


def _docker_goes_elsewhere(args: list[str]) -> bool:
    """Looks only before the subcommand: later options mean other things."""
    while args and args[0].startswith("-"):
        if _DOCKER_REMOTE.fullmatch(args[0]):
            return True
        args = args[2 if args[0] in _DOCKER_VALUES else 1:]
    return False


def _guarded_lines(root: Path) -> list[tuple[str, bool]]:
    """Each line of .house/guarded, and whether it must match exactly."""
    path = root / ".house" / "guarded"
    if not path.is_file():
        return []
    lines = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        words = line.removeprefix("=").strip()
        if words and not line.startswith("#"):
            lines.append((words, line.startswith("=")))
    return lines


def _is_guarded(simple: Simple, root: Path, folders: _Folders) -> bool:
    return any(_matches(simple, wanted, exact, root)
               for wanted, exact in folders.guarded(root))


def _matches(simple: Simple, wanted: Simple, exact: bool, root: Path) -> bool:
    program, *args = wanted.argv
    if "/" in program:
        same = os.path.realpath(root / program) == os.path.realpath(simple.cwd / simple.argv[0])
    else:
        same = program == simple.argv[0]
    given = simple.argv[1:] if exact else simple.argv[1:len(wanted.argv)]
    return same and given == args and wanted.env.items() <= simple.env.items()


def _without_git_options(simple: Simple) -> Simple:
    """Read `git -C folder push` as `git push` in that folder."""
    if simple.argv[0] != "git":
        return simple
    args, cwd = simple.argv[1:], simple.cwd
    while args and args[0].startswith("-"):
        if args[0] == "-C" and len(args) > 1:
            cwd = cwd / args[1]
        args = args[2 if args[0] == "-C" or args[0] in _GIT_VALUES else 1:]
    return simple._replace(argv=["git", *args], cwd=cwd)
