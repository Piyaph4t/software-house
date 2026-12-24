"""Split a shell command into the simple commands it would run.

This only reads text; no part of the command is ever run. It understands
ordinary shell writing, not every trick: it guards against mistakes.

Two passes. _Scanner copies the command, taking out what shlex cannot follow:
comments, heredoc bodies, arrays, substitutions and long strings. _Reader then goes through the
shlex tokens, keeping track of folders and variables as the shell would.
"""
import os
import re
import shlex
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

from .repo import Finder, likely_root


class Simple(NamedTuple):
    argv: list[str]
    env: dict[str, str]  # only what the command itself sets or exports
    cwd: Path
    otherwise: Path | None = None  # the folder if the cd to cwd fails
    writes: bool = False  # its output, or that of the group it ends, goes to a file
    direct: bool = True  # False when another program, such as npx or bash, looks it up
    # Commands from this place in the list on may run before or during this one,
    # because of a loop or the background.
    overlaps: int | None = None


class Commands(NamedTuple):
    simples: list[Simple]
    unread: list[str]  # the parts that cannot be parsed


def read(command: str, cwd: Path, find: Finder | None = None) -> Commands:
    """The simple commands in `command`, in the order in which they start.

    Like a shell, this still reads the complete lines before one that makes no
    sense. A redirection without a command is read as ":", which does the same.
    """
    found = Commands([], [])
    try:
        _read(command, _Shell(Path(os.path.abspath(cwd))), found, find or Finder())
    except RecursionError:
        found.unread.append(command)
    return found


def split(command: str, cwd: Path, find: Finder | None = None) -> list[Simple]:
    """Like read, but ValueError if any part of the command cannot be parsed."""
    simples, unread = read(command, cwd, find)
    if unread:
        raise ValueError("cannot be parsed")
    return simples


# Quoted characters that would mean something unquoted are moved to a private
# Unicode plane, so that shlex output still shows which ones were quoted.
_PLANE = 0x100000
_MASK = {ord(c): _PLANE + ord(c) for c in ";&|()<>\n$~'\"\\"}
_UNMASK = {masked: char for char, masked in _MASK.items()}
# A removed part of the command, as a number between two private characters.
_OPEN, _CLOSE = chr(_PLANE + 0xF000), chr(_PLANE + 0xF001)
_MARK = re.compile(f"{_OPEN}([0-9]+){_CLOSE}")
# Quoted text that was taken out, because shlex is slow on long words.
_OPEN_TEXT = chr(_PLANE + 0xF002)
_TEXT_MARK = re.compile(f"{_OPEN_TEXT}([0-9]+){_CLOSE}")
_LONG = 200

_WORD_BREAKS = frozenset(" \t;&|()<>")
_ANSI_QUOTED = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.DOTALL)
_HEREDOC = re.compile(
    r"""<<(-?)[ \t]*((?:'[^'\n]*'|"[^"\n]*"|\\.|[^\s;&|()<>'"\\`])+)""")


_CASE = re.compile(r"(?:^|[;&|({!]|\b(?:then|do|else|elif|if|while|until|time|coproc)\s)\s*case\s")
_ESAC = re.compile(r"(?:^|[;\s])esac\b")
_ARRAY_START = re.compile(r"(?:^|[\s;&|()])[A-Za-z_][A-Za-z0-9_]*\+?=$")


class _Part(NamedTuple):
    script: str  # scanned text of the commands inside
    source: str  # as written; for a heredoc, its body; for quoted text, masked
    beside: bool = False  # <(...) or >(...), which runs next to its command


def _substitution_marks(text: str, parts: list[_Part]) -> list[str]:
    """The marks in scanned text, including those inside long strings."""
    text = _TEXT_MARK.sub(lambda m: parts[int(m[1])].source, text)
    return [found[0] for found in _MARK.finditer(text)]


def _scan(source: str, parts: list[_Part], unread: list[str]) -> str:
    """Scan as much as makes sense: all of it, or else the lines before."""
    scanner = _Scanner(source, parts, unread)
    try:
        return scanner.script()
    except ValueError:
        unread.append(source[scanner.complete:])
        return _Scanner(source[:scanner.complete], parts, unread).script()


class _Scanner:
    """Copies a command as text that shlex can tokenise."""

    def __init__(self, source: str, parts: list[_Part], unread: list[str]):
        self.source = source
        self.parts = parts
        self.unread = unread
        self.pos = 0
        self.complete = 0  # the end of the last line that was read in full
        self.heredocs = []  # started on this line, body still to come

    def script(self, closer: str = "") -> str:
        """Scan to the end, or past the `closer` that ends a substitution."""
        source, out, depth = self.source, [], 0
        cases = counted = 0  # open "case"s, and how much of out they are counted in
        while self.pos < len(source):
            char = source[self.pos]
            if self._at("\\\n"):
                self.pos += 2
            elif char == "\\":
                following = source[self.pos + 1:self.pos + 2]
                out.append((char + following.translate(_MASK)) if following
                           else char.translate(_MASK))
                self.pos += 2
            elif char == "'" or self._at("$'"):
                out.append(self._single_quoted())
            elif char == '"':
                out.append(self._double_quoted())
            elif (part := self._parameter() or self._substitution() or self._arithmetic("((")):
                out.append(part)
            elif char == "(" and out and out[-1] == "=" and _ARRAY_START.search(
                    "".join(out[-_LONG:])):
                out.append(self._array())
            elif self._at("<<<"):
                out.append("<<<")
                self.pos += 3
            elif self._at("<<"):
                self._start_heredoc(out)
            elif char == "#" and (not out or out[-1] in _WORD_BREAKS):
                end = source.find("\n", self.pos)
                self.pos = end if end >= 0 else len(source)
            elif char == "\n":
                self.pos += 1
                self._take_heredoc_bodies(closer)
                out.append(";")
                if not closer:
                    self.complete = self.pos
            elif char == closer and depth == 0:
                self.pos += 1
                # Quoted words are no keywords, however they read.
                recent = "".join('""' if piece.startswith('"') else piece
                                 for piece in out[counted:])
                cases += len(_CASE.findall(recent)) - len(_ESAC.findall(recent))
                if cases <= 0:
                    return "".join(out)
                out.append(char)  # the ")" after a pattern of a case
                counted = len(out)
            else:
                if char in "()":
                    depth += 1 if char == "(" else -1
                elif char in "<>":
                    _drop_descriptor(out)
                out.append(char)
                self.pos += 1
        if closer:
            raise ValueError("unclosed substitution")
        return "".join(out)

    def _at(self, text: str) -> bool:
        return self.source.startswith(text, self.pos)

    def _mark(self, script: str, source: str, beside: bool = False) -> str:
        self.parts.append(_Part(script, source, beside))
        return f"{_OPEN}{len(self.parts) - 1}{_CLOSE}"

    def _quoted(self, content: str) -> str:
        """Masked text as one shlex word."""
        # A lone "$x" is taken out too, which shows that it was quoted.
        if len(content) <= _LONG and not content.startswith("$"):
            return f'"{content}"'
        self.parts.append(_Part("", content))
        return f"{_OPEN_TEXT}{len(self.parts) - 1}{_CLOSE}"

    def _array(self) -> str:
        """Take the (...) of name=(...): words, not commands."""
        start = self.pos
        self.pos += 1
        marks = _substitution_marks(self.script(closer=")"), self.parts)
        return self._mark("".join(marks), self.source[start:self.pos])

    def _single_quoted(self) -> str:
        if self._at("$'"):
            found = _ANSI_QUOTED.match(self.source, self.pos)
            if found is None:
                raise ValueError("unclosed quote")
            self.pos = found.end()
            text = re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1]),
                          found[1], flags=re.DOTALL)
        else:
            end = self.source.find("'", self.pos + 1)
            if end < 0:
                raise ValueError("unclosed quote")
            text = self.source[self.pos + 1:end]
            self.pos = end + 1
        return self._quoted(text.translate(_MASK))

    def _double_quoted(self) -> str:
        source, out = self.source, []
        self.pos += 1
        while self.pos < len(source):
            char = source[self.pos]
            if char == '"':
                self.pos += 1
                return self._quoted("".join(out))
            if char == "\\":
                following = source[self.pos + 1:self.pos + 2]
                self.pos += 2
                if following in ("$", "`", '"', "\\"):
                    out.append(following.translate(_MASK))
                elif following != "\n":
                    out.append((char + following).translate(_MASK))
            elif (part := self._parameter(quoted=True) or self._substitution(quoted=True)):
                out.append(part)
            else:
                out.append(char if char == "$" else char.translate(_MASK))
                self.pos += 1
        raise ValueError("unclosed quote")

    def _parameter(self, quoted: bool = False) -> str | None:
        """Take a ${...}, where # ; and ( are not shell syntax. ${NAME} stays."""
        if not self._at("${"):
            return None
        source, start, inner = self.source, self.pos, []
        if (plain := re.compile(_VARIABLE).match(source, start)):
            self.pos = plain.end()
            return plain[0]
        # In "${x:-it's}" the quote is text, but in "${x//'/}" it is not.
        quotes = not quoted or re.compile(r"\$\{!?\w+(?:\[[^]]*\])?[#%/^,]").match(source, start)
        self.pos += 2
        while self.pos < len(source):
            char = source[self.pos]
            if char == "}":
                self.pos += 1
                marks = [mark for mark in _substitution_marks("".join(inner), self.parts)
                         if self.parts[int(mark[1:-1])].script]
                # The marks are words of a command that does nothing.
                return self._mark(" ".join([":", *marks]) if marks else "",
                                  source[start:self.pos])
            if char == "\\":
                self.pos += 2
            elif char == "'" and quotes or not quoted and self._at("$'"):
                self._single_quoted()
            elif char == '"':
                inner.append(self._double_quoted())
            elif (part := self._parameter(quoted) or self._substitution(quoted)):
                inner.append(part)
            else:
                self.pos += 1
        raise ValueError("unclosed ${")

    def _substitution(self, quoted: bool = False) -> str | None:
        """Take a $(...), `...`, <(...) or >(...) that starts here."""
        start, beside = self.pos, self._at("<(") or self._at(">(")
        if self._at("$(("):
            part = self._arithmetic("$((")
            if part:
                return part
        if self._at("$(") or not quoted and beside:
            self.pos += 2
            inner = self.script(closer=")")
        elif self._at("`"):
            found = re.compile(r"`((?:[^`\\]|\\.)*)`", re.DOTALL).match(self.source, start)
            if found is None:
                raise ValueError("unclosed substitution")
            self.pos = found.end()
            # The shell does not look inside before it gets here.
            inner = _scan(re.sub(r"\\([\\`$])", r"\1", found[1]), self.parts, self.unread)
        else:
            return None
        return self._mark(inner, self.source[start:self.pos], beside)

    def _arithmetic(self, opener: str) -> str | None:
        """Take a ((...)) or $((...)), where < and # are not shell syntax."""
        if not self._at(opener):
            return None
        start, depth = self.pos, 0
        for end in range(start + len(opener) - 2, len(self.source)):
            depth += {"(": 1, ")": -1}.get(self.source[end], 0)
            if depth == 0:
                break
        else:
            return None
        if self.source[end - 1] != ")":
            return None  # "$((a) | b)": a subshell inside a substitution
        self.pos = end + 1
        inside = self.source[start + len(opener):end - 1]
        return self._mark(self._substitutions_in(inside), self.source[start:end + 1])

    def _substitutions_in(self, text: str) -> str:
        """Only the substitutions of text that is otherwise not commands."""
        scanner, out = _Scanner(text, self.parts, self.unread), []
        while scanner.pos < len(text):
            if text[scanner.pos] == "\\":
                scanner.pos += 2
                continue
            try:
                part = scanner._substitution(quoted=True)
            except ValueError:  # the shell only fails when it gets here
                break
            if part:
                out.append(part)
            else:
                scanner.pos += 1
        return "".join(out)

    def _start_heredoc(self, out: list[str]) -> None:
        found = _HEREDOC.match(self.source, self.pos)
        if found is None:
            raise ValueError("heredoc without a delimiter")
        self.pos = found.end()
        out.append(" ")  # replaced once the body has been read
        self.heredocs.append((found[1], found[2], out, len(out) - 1))

    def _take_heredoc_bodies(self, closer: str) -> None:
        for dash, word, out, slot in self.heredocs:
            delimiter = re.sub(r"""['"\\]""", "", word)
            lines = []
            while self.pos < len(self.source):
                end = self.source.find("\n", self.pos)
                line = self.source[self.pos:end if end >= 0 else None]
                if closer and line.lstrip("\t" if dash else "").startswith(delimiter + closer):
                    self.pos = self.source.index(closer, self.pos)
                    break
                self.pos += len(line) + 1
                if dash:
                    line = line.lstrip("\t")
                if line == delimiter:
                    break
                lines.append(line)
            body = "\n".join(lines)
            # The shell expands the body unless the delimiter was quoted.
            inner = self._substitutions_in(body) if delimiter == word else ""
            out[slot] = "<" + self._mark(inner, body)
        self.heredocs = []


def _drop_descriptor(out: list[str]) -> None:
    """Remove the 2 of a "2>" that is about to be written."""
    start = len(out)
    while start and out[start - 1].isdecimal():
        start -= 1
    if start == 0 or out[start - 1] in _WORD_BREAKS:
        del out[start:]


_OPERATOR = re.compile(r"&>>?|>[>&|]?|<<<|<[>&]?|&&|\|[|&]?|[;&()]")
_NO_FILE = re.compile(r"/dev/(?:null|stdout|stderr|tty)")
_CLOSERS = {"{": "}", "if": "fi", "while": "done", "until": "done", "for": "done",
            "select": "done", "(": ")"}
_KEYWORDS = frozenset("if then elif else fi do done while until ! { }".split())
_BEFORE_COMMANDS = _KEYWORDS | {"time", "coproc", "function", "for", "select"}
_ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\+?=(.*)", re.DOTALL)
_VARIABLE = r"\$(?:([A-Za-z_][A-Za-z0-9_]*)|\{([A-Za-z_][A-Za-z0-9_]*)\})"
_EXPANSION = re.compile(rf"{_MARK.pattern}|{_VARIABLE}|{_TEXT_MARK.pattern}|\$")
_PWD = re.compile(r"\$\(\s*pwd\s*\)|`\s*pwd\s*`")
_TOPLEVEL = re.compile(r"(?:\$\(|`)\s*git rev-parse --show-toplevel\s*(?:2>\s*/dev/null\s*)?[)`]")
_SHELLS = ("bash", "sh", "zsh", "fish")
# Commands that run another command, and package runners among them: the short and the long options that take a
# separate value.
_WRAPPERS = {
    "sudo": ("CDRTUghprtu", "--close-from --chdir --chroot --command-timeout --other-user"
                            " --group --host --prompt --role --type --user"),
    "env": ("CSu", "--chdir --split-string --unset"),
    "time": ("fo", "--format --output"),
    "nohup": ("", ""),
    "timeout": ("ks", "--kill-after --signal"),
    "exec": ("a", ""),
    "command": ("", ""),
    "nice": ("n", "--adjustment"),
    "setsid": ("", ""),
    "stdbuf": ("eio", "--error --input --output"),
    "builtin": ("", ""),
}
_NPX = ("cpw", "--call --package --workspace")
_PACKAGE_RUNNERS = {
    "npx": _NPX,
    "npm exec": _NPX,
    "bunx": ("p", "--package"),
    "pnpm dlx": ("", "--allow-build --package"),
    "pnpm exec": ("C", "--dir --filter"),
    "yarn dlx": ("p", "--package"),
}
_WRAPPERS |= _PACKAGE_RUNNERS


@dataclass
class _Shell:
    """What a running shell would remember between commands."""
    cwd: Path
    otherwise: Path | None = None  # as in Simple
    previous: Path | None = None
    pushed: tuple[tuple[Path, Path | None], ...] = ()
    variables: dict[str, str] = field(default_factory=dict)  # known values only
    exported: dict[str, str] = field(default_factory=dict)

    def copy(self) -> "_Shell":
        return replace(self, variables=dict(self.variables), exported=dict(self.exported))

    def value(self, name: str) -> str | None:
        if name in self.variables:
            return self.variables[name]
        if name == "OLDPWD" and self.previous:
            return str(self.previous)
        return {"PWD": str(self.cwd), "HOME": os.path.expanduser("~")}.get(name)

    def assign(self, name: str, value: str, known: bool) -> None:
        if known:
            self.variables[name] = value
        else:
            self.variables.pop(name, None)

    def cd(self, target: str) -> None:
        if target == "-":
            target = str(self.previous or self.cwd)
        # Like the shell, take ".." off the path as written, links included.
        folder = Path(os.path.normpath(self.cwd / target))
        otherwise = None
        if not folder.is_dir():  # may be created first, or the cd may fail
            stay = self.otherwise or self.cwd
            otherwise = Path(os.path.normpath(stay / target))
            if not otherwise.is_dir():
                otherwise = stay
        self.previous, self.cwd, self.otherwise = self.cwd, folder, otherwise

    def pushd(self, target: str | None) -> None:
        here = (self.cwd, self.otherwise)
        if target is not None:
            self.cd(target)
            self.pushed += (here,)
        elif self.pushed:  # alone, it swaps the two latest folders
            self.popd()
            self.pushed += (here,)

    def popd(self) -> None:
        if self.pushed:
            self.previous = self.cwd
            *rest, (self.cwd, self.otherwise) = self.pushed
            self.pushed = tuple(rest)


def _read(text: str, shell: _Shell, found: Commands, find: Finder) -> None:
    if any(ord(char) >= _PLANE for char in text):
        found.unread.append(text)
        return
    parts: list[_Part] = []
    script = _scan(text, parts, found.unread)
    try:
        _Reader(parts, found, find).run(script, shell)
    except ValueError:  # what came before it has been added already
        found.unread.append(text)


@dataclass
class _Block:
    """An open { }, ( ), if or loop. Places are positions in the list found."""
    closer: str
    start: int
    line: int  # where the current list of commands, up to a ; or &, began
    background: bool = False  # that list has a coproc


class _Reader:
    """Follows scanned text command by command, adding to `found`."""

    def __init__(self, parts: list[_Part], found: Commands, find: Finder):
        self.parts = parts
        self.commands = found
        self.found = found.simples
        self.find = find
        self.blocks: list[_Block] = []

    def run(self, script: str, shell: _Shell) -> None:
        around, self.blocks = self.blocks, []
        self._open("")
        try:
            self._follow(script, shell)
        finally:
            while self.blocks:
                self._close(self.blocks[-1].closer)
            self.blocks = around

    def _open(self, closer: str) -> None:
        self.blocks.append(_Block(closer, len(self.found), len(self.found)))

    def _close(self, closer: str) -> None:
        if self.blocks[-1].closer == closer:
            self._end_line()
            block = self.blocks.pop()
            if closer == "done":  # it may come round again
                self._overlap(block.start, block.start)

    def _end_line(self, background: bool = False) -> None:
        block = self.blocks[-1]
        if background or block.background:
            self._overlap(block.line, len(self.found))
        block.line, block.background = len(self.found), False

    def _overlap(self, first: int, place: int) -> None:
        """Commands from `place` on may overlap all those since `first`."""
        for at in range(first, len(self.found)):
            simple = self.found[at]
            if simple.overlaps is None or place < simple.overlaps:
                self.found[at] = simple._replace(overlaps=place)

    def _follow(self, script: str, shell: _Shell) -> None:
        lexer = shlex.shlex(script, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        outer: list[_Shell] = []  # shells around the current ( )
        words: list[str] = []
        redirections: list[tuple[str, str]] = []
        redirect = operator = ""
        in_test = False  # inside [[ ]], where ( | && < are not shell syntax
        for token in lexer:
            if in_test or token == "[[" and _KEYWORDS.issuperset(words):
                words.append(token)
                in_test = token != "]]"
                continue
            if token[:1] not in lexer.punctuation_chars or not token:
                if redirect:
                    redirections.append((redirect, token))
                    redirect = ""
                else:
                    words.append(token)
                continue
            for symbol in _OPERATOR.findall(token):
                if "<" in symbol or ">" in symbol:
                    redirect = symbol
                    continue
                # After "a |" or "a &&" a new line does not end anything.
                goes_on = symbol == ";" and not words and operator in ("|", "|&", "&&", "||")
                self._command(words, redirections, shell)
                words, redirections, redirect = [], [], ""
                if goes_on:
                    continue
                operator = symbol
                if operator == "(":
                    outer.append(shell)
                    shell = shell.copy()
                    self._open(")")
                elif operator == ")" and outer:  # "a)" of a case has no "("
                    shell = outer.pop()
                    self._close(")")
                elif operator in (";", "&"):
                    self._end_line(background=operator == "&")
        if in_test:
            raise ValueError("unclosed [[")
        self._command(words, redirections, shell)

    def _command(self, words: list[str], redirections: list[tuple[str, str]],
                 shell: _Shell) -> None:
        words = self._keywords(words, shell)
        if words and words[0] in ("for", "select"):
            self._open("done")
        # Redirections without words belong to the group that was just closed.
        start = len(self.found) if words else self.blocks[-1].line
        before = len(self.found)
        for word in [*words, *(target for _, target in redirections)]:
            for mark in _substitution_marks(word, self.parts):
                part, at = self.parts[int(mark[1:-1])], len(self.found)
                try:
                    self.run(part.script, shell.copy())
                except ValueError:  # fails by itself; the command around it goes on
                    self.commands.unread.append(part.source)
                if part.beside:
                    self._overlap(at, at)
        if not words and len(self.found) > before:
            self._overlap(start, before)
        self._simple(words, redirections, shell)
        if any(self._writes(*redirection, shell) for redirection in redirections):
            if len(self.found) == start:
                self.found.append(Simple([":"], {}, shell.cwd, shell.otherwise))
            self.found[-1] = self.found[-1]._replace(writes=True)

    def _keywords(self, words: list[str], shell: _Shell) -> list[str]:
        """Take the shell's own words off the front of a command."""
        while words:
            word, rest = words[0], words[1:]
            if word in _KEYWORDS:
                if word in _CLOSERS:
                    self._open(_CLOSERS[word])
                else:
                    self._close(word)
            elif word == "time":  # otherwise a wrapper like any other
                while rest and rest[0] in ("-p", "--"):
                    rest = rest[1:]
                if not rest or rest[0] not in _BEFORE_COMMANDS:
                    return words
            elif word == "coproc":
                self.blocks[-1].background = True
                if len(rest) > 1 and rest[1] in _CLOSERS:  # a name before a group
                    rest = rest[1:]
            elif word == "function":
                self.found.append(Simple(words[:2], {}, shell.cwd, shell.otherwise))
                rest = rest[1:]
            else:
                break
            words = rest
        return words

    def _writes(self, operator: str, target: str, shell: _Shell) -> bool:
        """Does this redirection write to a file?"""
        if ">" not in operator:
            return False
        name = self._expand(target, shell)[0]
        if operator == ">&" and re.fullmatch(r"[0-9]+-?|-", name):
            return False
        return not _NO_FILE.fullmatch(name)

    def _simple(self, words: list[str], redirections: list[tuple[str, str]],
                shell: _Shell) -> None:
        """Add a command without its keywords and substitutions."""
        env = dict(shell.exported)
        assigned = []
        while words and (found := _ASSIGNMENT.fullmatch(words[0])):
            value, known = self._expand(found[2], shell)
            appends = words[0].startswith(found[1] + "+")  # A+=x is not followed
            assigned.append((found[1], value, known and not appends))
            words = words[1:]
        if not words:
            for assignment in assigned:
                shell.assign(*assignment)
            return
        env.update((name, value) for name, value, _ in assigned)

        expanded = [self._expand(word, shell) for word in words]
        argv = [text for text, _ in expanded]
        if re.fullmatch(_VARIABLE, words[0]) and argv[0] != words[0]:
            argv[:1] = argv[0].split()  # SSH="ssh -i key"; $SSH host
        written, argv = argv, _unwrap(argv, env)
        if not argv:
            return
        simple = Simple(argv, env, shell.cwd, shell.otherwise, direct=argv == written)
        if Path(argv[0]).name in _SHELLS:
            self._nested_shell(simple, self._stdin(redirections, shell))
        elif argv[0] == "eval":
            _read(" ".join(argv[1:]), shell, self.commands, self.find)
        elif argv[0] in (".", "source") and len(argv) > 1:
            self.found.append(simple._replace(argv=argv[1:], direct=False))
        else:
            self.found.append(simple)
            if argv[0] in ("cd", "pushd", "popd"):
                unknown = {text for text, known in expanded if not known}
                self._change_folder(argv, unknown, shell)
            elif words[0] == "export":
                self._export(words[1:], shell)

    def _expand(self, word: str, shell: _Shell) -> tuple[str, bool]:
        """The word's text, and whether all of it is known.

        What cannot be known without running something stays as written.
        """
        known = True

        def value(found: re.Match) -> str:
            nonlocal known
            result, written = None, found[0]
            if found[1]:
                written = self.parts[int(found[1])].source
                if _PWD.fullmatch(written):
                    result = str(shell.cwd)
                elif _TOPLEVEL.fullmatch(written):
                    repo = self.find(shell.cwd)
                    root = repo.root if repo else likely_root(shell.cwd)
                    result = str(root) if root else None
            elif found[2] or found[3]:
                result = shell.value(found[2] or found[3])
            elif found[4]:
                return _EXPANSION.sub(value, self.parts[int(found[4])].source)
            if result is None:
                known = False
                return written
            return result

        user = re.match(r"~[^/]*", word)
        if user:
            word = os.path.expanduser(user[0]) + word[user.end():]
        return _EXPANSION.sub(value, word).translate(_UNMASK), known

    def _stdin(self, redirections: list[tuple[str, str]], shell: _Shell) -> str | None:
        """The text of the command's heredoc or here-string, if it has one."""
        for operator, target in reversed(redirections):
            if operator == "<<<":
                return self._expand(target, shell)[0]
            mark = _MARK.fullmatch(target)
            # A mark can also be a <(...) used as a file name.
            if operator == "<" and mark:
                return self.parts[int(mark[1])].source
        return None

    def _nested_shell(self, simple: Simple, stdin: str | None) -> None:
        flags, operands = _shell_arguments(simple.argv[1:])
        inner = _Shell(simple.cwd, simple.otherwise, variables=dict(simple.env), exported=dict(simple.env))
        if "n" in flags:  # only checks the syntax
            self.found.append(simple)
        elif "c" in flags and operands:
            _read(operands[0], inner, self.commands, self.find)
        elif stdin is not None and ("s" in flags or not operands):
            _read(stdin, inner, self.commands, self.find)
        else:
            self.found.append(simple._replace(argv=operands or simple.argv,
                                              direct=not operands))

    def _change_folder(self, argv: list[str], unknown: set[str], shell: _Shell) -> None:
        name, *words = argv
        if name == "popd":
            shell.popd()
            return
        target = next((word for word in words if word == "-" or not word.startswith("-")), None)
        if target in unknown:
            # Stay, but let a later popd find something to undo.
            target = str(shell.cwd)
            if name == "cd":
                return
        if name == "pushd":
            shell.pushd(target)
        else:
            shell.cd(os.path.expanduser("~") if target is None else target)

    def _export(self, words: list[str], shell: _Shell) -> None:
        for word in words:
            found = _ASSIGNMENT.fullmatch(word)
            if found:
                value, known = self._expand(found[2], shell)
                shell.assign(found[1], value, known)
                shell.exported[found[1]] = value
            elif word in shell.variables:
                shell.exported[word] = shell.variables[word]


def _unwrap(argv: list[str], env: dict[str, str]) -> list[str]:
    """Peel sudo, env, timeout and the like, moving NAME=value into env."""
    while argv:
        name, rest = Path(argv[0]).name, argv[1:]
        if rest and f"{name} {rest[0]}" in _WRAPPERS:  # "npm exec"
            name, rest = f"{name} {rest[0]}", rest[1:]
        if name not in _WRAPPERS:
            return argv
        short, long = _WRAPPERS[name]
        if name == "command" and rest and re.fullmatch(r"-p?[vV]", rest[0]):
            return argv  # asks where a command is, does not run it
        while rest and rest[0].startswith("-"):
            option, rest = rest[0], rest[1:]
            if option == "--":
                break
            if _WRAPPERS[name] is _NPX and option in ("-c", "--call") and rest:
                return ["sh", "-c", rest[0]]
            if option.startswith("--"):
                takes_value = option in long.split()
            else:  # in "-Eu", u is the first that takes a value, and it is last
                takes_value = next((at == len(option) - 1 for at, letter in enumerate(option)
                                    if at and letter in short), False)
            if takes_value:
                rest = rest[1:]
        if name == "timeout":
            rest = rest[1:]
        while rest and (found := _ASSIGNMENT.fullmatch(rest[0])):
            env[found[1]] = found[2]
            rest = rest[1:]
        if not rest:
            return argv
        if name in _PACKAGE_RUNNERS:  # wrangler@latest
            rest[0] = re.sub(r"(?<=.)@[^/]*$", "", rest[0])
        argv = rest
    return argv


def _shell_arguments(args: list[str]) -> tuple[str, list[str]]:
    """The one-letter flags given to bash, and what follows the options."""
    flags = ""
    while args and re.match(r"[-+].", args[0]):
        option, args = args[0], args[1:]
        if option == "--":
            break
        if option.startswith("--"):
            flags += {"--command": "c", "--no-execute": "n"}.get(option, "")
            if option in ("--rcfile", "--init-file"):
                args = args[1:]
            continue
        if option.startswith("-"):
            flags += option[1:]
        args = args[option.lower().count("o"):]  # each -o or -O takes a name
    return flags, args
