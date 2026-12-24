import shlex
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from support import HouseCase

from house_lib import repo
from house_lib.gate import Kind, classify

SHIP = [".house/ship", "./.house/ship --now", "bash .house/ship", "sudo -E .house/ship",
        "cd .house && ./ship", "make build && .house/ship | tee log", "FOO=1 .house/ship",
        "timeout 60 .house/ship", "bash -c 'cd . && .house/ship'", "echo $(.house/ship)",
        "bash <<'EOF'\n.house/ship\nEOF", "true\n.house/ship"]
NOTHING = ["git commit -m 'run .house/ship later'", "grep -rn ssh .", "cat .house/ship",
           "chmod +x .house/ship", "echo ssh host", "rsync -a src/ dst/", "docker compose up -d",
           "cat > notes.md <<'EOF'\nssh host\n.house/ship\nEOF", ".house/status", ".house/logs",
           ".house/try", "git push -u origin feature", "house status", ""]
REMOTE = ["ssh host uptime", "scp a host:b", "rsync -a dist/ me@host:/srv/", "docker -H ssh://h ps",
          "DOCKER_HOST=tcp://h docker ps", "docker --context prod ps", "git diff && ssh host ls"]
GUARDED = ["git push origin main", "git push origin main --force", "git push", "npm test && git push"]

MORE_SHIP = ["nohup .house/ship > log 2>&1 &", "cd src && ../.house/ship", "cd .house && bash ship",
             "if make; then .house/ship; fi", "(cd src && make); .house/ship", "$PWD/.house/ship",
             "cd src && cd \"$(git rev-parse --show-toplevel)\" && .house/ship",
             "$(pwd)/.house/ship", '"$(pwd)/.house/ship"', "`pwd`/.house/ship",
             "ROOT=$(pwd); $ROOT/.house/ship", 'S="$(pwd)/.house/ship"; "$S"',
             'ROOT="$(pwd)"; cd src; "$ROOT/.house/ship"', "cd src; $OLDPWD/.house/ship",
             "$SOMEWHERE_UNKNOWN/.house/ship", '"${ROOT:-.}/.house/ship"', "$(dirname x)/.house/ship",
             "pushd src && ../.house/ship", "pushd .house && ./ship", "pushd src; popd; .house/ship",
             "command cd src && ../.house/ship", "builtin cd src && ../.house/ship",
             "cd build 2>/dev/null; .house/ship", "[ -d build ] && cd build; .house/ship",
             "cd build; cd src; ../.house/ship", "pushd build; .house/ship",
             "source .house/ship", "sudo \\\n  .house/ship",
             "time { .house/ship; }", "function f { .house/ship; }; f", "coproc .house/ship",
             "coproc X { .house/ship; }", "echo ${x/ #/}; .house/ship", "cd .house && ./ship \\"]
MORE_NOTHING = ["ls # .house/ship", "command -v ssh", "bash -n .house/ship", "echo ';' ssh host",
                "docker exec web curl -H 'A: b' localhost", "docker run --rm x --context y",
                "rsync -a --chown=a:b src/ ./x:y", "npx prettier .",
                "f=(.house/ship .house/rollback); chmod +x ${f[@]}",
                "[[ $x =~ ^(ssh|scp)$ ]]", "$SOMEWHERE_UNKNOWN/.house/status", "tailscale status",
                "git commit -m \"$(cat <<'EOF'\nDon't run .house/ship or ssh\nEOF\n)\"",
                "cd src && .house/ship"]
MORE_REMOTE = ["/usr/bin/ssh host", "tailscale ssh host", "rsync rsync://h/x .", "docker --host=h ps",
               "export DOCKER_HOST=ssh://h && docker ps", "mkdir new && cd new && ssh host",
               "for h in a b; do ssh $h; done", "docker --log-level debug -c prod ps",
               "cd /tmp && ssh h", "cd ~ && ssh h", "npx vercel --prod",
               "npx -y wrangler@latest deploy", "bunx wrangler deploy", "npm exec vercel -- --prod",
               "pnpm dlx vercel", "pnpm exec vercel", "yarn dlx vercel"]


class ClassifyTest(HouseCase):
    def setUp(self):
        super().setUp()
        self.write(".house/guarded", "# deploys\n\ngit push origin main\n= git push\n")
        self.write("src/a.py", "")

    def kinds(self, command, cwd=None):
        return {hit.kind for hit in classify(command, cwd or self.root)}

    def check(self, commands, expected):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(self.kinds(command), expected)

    def plain_repo(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        subprocess.run(["git", "init", "-q", tmp.name], check=True)
        return Path(tmp.name)

    def test_ship(self):
        self.check(SHIP, {Kind.SHIP})

    def test_nothing(self):
        self.check(NOTHING, set())

    def test_remote(self):
        self.check(REMOTE, {Kind.REMOTE})

    def test_guarded(self):
        self.check(GUARDED, {Kind.GUARDED})

    def test_more_ordinary_writing(self):
        self.check(MORE_SHIP, {Kind.SHIP})
        self.check(MORE_NOTHING, set())
        self.check(MORE_REMOTE, {Kind.REMOTE})

    def test_rollback(self):
        self.check([".house/rollback", "cd .house && ./rollback 3"], {Kind.ROLLBACK})

    def test_unknown_folder_rollback(self):
        self.check(["$SOMEWHERE_UNKNOWN/.house/rollback"], {Kind.ROLLBACK})

    def test_from_the_parent_folder(self):
        parent = self.plain_repo()
        (parent / "r").symlink_to(self.root)
        for command, kind in {"pushd r && ./.house/ship": Kind.SHIP,
                              "pushd r >/dev/null; git push; popd": Kind.GUARDED,
                              "cd r && ssh h": Kind.REMOTE}.items():
            with self.subTest(command=command):
                self.assertEqual(self.kinds(command, parent), {kind})
        self.assertEqual(self.kinds("pushd r; popd; git push; ssh h", parent), set())

    def test_owner_only(self):
        self.check(["house accept x", "/opt/bin/house verdict qa pass"], {Kind.OWNER_ONLY})

    def test_absolute_path_from_elsewhere(self):
        path = shlex.quote(str(self.root / ".house/ship"))
        hits = classify(path, self.plain_repo())
        self.assertEqual([(h.kind, h.repo.root) for h in hits],
                         [(Kind.SHIP, self.root.resolve())])

    def test_plain_repo_is_untouched(self):
        plain = self.plain_repo()
        for command in REMOTE + GUARDED + SHIP + ["house accept x", ".house/ship 'x"]:
            with self.subTest(command=command):
                self.assertEqual(classify(command, plain), [])

    def test_plain_repo_inside_a_house_repo_is_untouched(self):
        self.git("init", "-q", "vendor")
        self.assertEqual(self.kinds("ssh h; git push", self.root / "vendor"), set())
        self.assertEqual(self.kinds("cd vendor && git push"), set())

    def test_unparseable_release_is_a_hit(self):
        self.check(['.house/ship "unclosed', 'git push origin main "x', 'git push; echo "x',
                    '.house/rollback; .house/ship "x'], {Kind.UNREADABLE_RELEASE})
        self.check(['.house/rollback "x'], {Kind.UNREADABLE_ROLLBACK})

    def test_lines_before_an_unreadable_one_are_judged(self):
        for bad in ("echo 'x", 'echo "$(x'):
            self.check([f"cd .house && ./ship\n{bad}", f".house/ship\n{bad}",
                        f'bash -c "cd .house && ./ship\n{bad}"'.replace('"$(x', "'x")],
                       {Kind.SHIP})
            self.check([f"cd src; git push origin main\n{bad}"], {Kind.GUARDED})
            self.check([f"cat .house/ship\n{bad}"], set())
            name = shlex.quote(self.root.name)
            self.assertEqual(self.kinds(f"cd {name} && .house/ship\n{bad}", self.root.parent),
                             {Kind.SHIP})
        self.check([".house/ship\n.house/rollback 'x"], {Kind.SHIP, Kind.UNREADABLE_ROLLBACK})
        self.check(["ls\n.house/ship 'x"], {Kind.UNREADABLE_RELEASE})

    def test_unparseable_other_is_not(self):
        self.check(['echo "unclosed', 'git push -u origin feature "x'], set())

    def test_symlinks(self):
        away = self.plain_repo()
        (away / "link").symlink_to(self.root)
        (away / "deep").symlink_to(self.root / "src")
        (away / "release").symlink_to(self.root / ".house/ship")
        self.write(".house/ship", "")
        for command in ("link/.house/ship", "cd link && .house/ship", "deep/../.house/ship",
                        "cd deep && ../.house/ship", "./release"):
            with self.subTest(command=command):
                self.assertEqual(self.kinds(command, away), {Kind.SHIP})
        # The shell's own cd goes back to where the link is.
        self.assertEqual(self.kinds("cd deep/.. && .house/ship", away), set())

    def test_ship_that_is_itself_a_link(self):
        self.write("deploy.sh", "")
        (self.root / ".house/ship").symlink_to(self.root / "deploy.sh")
        self.assertEqual(self.kinds(".house/ship"), {Kind.SHIP})

    def test_guarded_push_of_another_folder(self):
        away = self.plain_repo()
        root = shlex.quote(str(self.root))
        self.assertEqual(self.kinds(f"git -C {root} push origin main", away), {Kind.GUARDED})
        self.assertEqual(self.kinds(f"git -C {shlex.quote(str(away))} push"), set())

    def test_guarded_line_forms(self):
        self.write(".house/guarded", "bash deploy.sh\n./tools/up\nSTAGE=prod make deploy\n=\n"
                                     "vercel --prod\n")
        self.check(["bash deploy.sh now", "cd tools && ./up", "tools/up", "bash tools/up",
                    "STAGE=prod make deploy"], {Kind.GUARDED})
        self.check(["make deploy", "ls", "STAGE=test make deploy"], set())
        self.check(["vercel --prod"], {Kind.GUARDED, Kind.REMOTE})

    def test_a_guarded_line_may_be_an_otherwise_harmless_command(self):
        self.write(".house/guarded", "echo deploy\n")
        self.check(["echo deploy", "ls && echo deploy"], {Kind.GUARDED})

    def test_text_is_the_command_that_hit(self):
        self.assertEqual([h.text for h in classify("ls && DOCKER_HOST=h docker ps", self.root)],
                         ["DOCKER_HOST=h docker ps"])

    def test_long_quoted_message(self):
        for quote in "'\"":
            message = quote + "some words\n" * 20_000 + quote
            start = time.monotonic()
            self.assertEqual(self.kinds(f"git commit -m {message} && .house/ship"), {Kind.SHIP})
            self.assertLess(time.monotonic() - start, 2)

    def test_many_commands(self):
        start = time.monotonic()
        self.assertEqual(len(classify("ssh h\n" * 2000, self.root)), 2000)
        self.assertLess(time.monotonic() - start, 2)

    def test_many_patterns_in_a_case(self):
        start = time.monotonic()
        self.kinds("x $(case a in " + "a) b;; " * 5000 + "esac)")
        self.assertLess(time.monotonic() - start, 2)

    def test_git_and_the_guarded_file_are_read_once(self):
        with mock.patch.object(repo, "find_repo", side_effect=repo.find_repo) as find, \
                mock.patch.object(Path, "read_text", autospec=True,
                                  side_effect=Path.read_text) as read:
            classify("ssh h; git push; .house/ship\n"
                     "cd $(git rev-parse --show-toplevel)\n" * 5, self.root)
        self.assertEqual((find.call_count, read.call_count), (1, 1))

    def test_git_is_not_asked_about_ordinary_commands(self):
        with mock.patch.object(repo, "find_repo", side_effect=AssertionError):
            self.check(["ls", "npm test", "git status", 'echo "x'], set())
            self.assertEqual(self.kinds("ssh host", self.plain_repo()), set())


if __name__ == "__main__":
    unittest.main()
