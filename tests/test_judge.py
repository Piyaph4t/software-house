import json
import os
import re
import shlex
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from support import PLUGIN, HouseCase

from house_lib import judge, record, repo
from house_lib.repo import find_repo

ALL = dict(reviewer="pass", qa="pass", security="pass")
SHIP_WAYS = (".house/ship", "cd .house && ./ship", "cd src; $UNKNOWN/.house/ship")


class DecideCase(HouseCase):
    def setUp(self):
        super().setUp()
        self.write(".house/ship", "#!/bin/sh\n", exe=True)
        self.write(".house/guarded", "git push origin main\n")
        self.write("src/a.py", "")
        self.tree = self.commit()

    def passed(self, tree=None, **change):
        values = {"tests": True, "verdicts": ALL, **change}
        record.update(find_repo(self.root), tree or self.tree, lambda r: r.update(values))

    def decide(self, command, mode="default", cwd=None):
        return judge.decide(command, cwd or self.root, mode)

    def expect(self, decision, command, *says, **where):
        found = self.decide(command, **where)
        self.assertIsNotNone(found, command)
        self.assertEqual(found[0], decision, found)
        for words in says:
            self.assertIn(words, found[1])
        return found[1]

    def fake_git(self, body):
        """Put a script in front of the real git."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        real = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
        script = Path(tmp.name) / "git"
        script.write_text(f'#!/bin/sh\nREAL={real}\n{body}\n')
        script.chmod(0o755)
        os.environ["PATH"] = f"{tmp.name}:{os.environ['PATH']}"


class DecideTest(DecideCase):
    def test_ship_with_uncommitted_changes(self):
        self.passed()
        self.write("new.py", "x")
        self.expect("deny", ".house/ship", "uncommitted", "new.py")

    def test_ship_without_a_record(self):
        self.expect("deny", ".house/ship", "run house check")

    def test_ship_before_the_first_commit(self):
        self.git("update-ref", "-d", "HEAD")
        self.git("rm", "-rq", "--cached", ".")
        (self.root / ".git/info/exclude").write_text("*\n")
        self.expect("deny", ".house/ship", "run house check")

    def test_ship_with_an_unfinished_record(self):
        self.passed(tests=False, verdicts={"reviewer": "pass", "qa": "bench"})
        found = record.load(find_repo(self.root), self.tree)
        self.expect("deny", ".house/ship", *record.missing(found))

    def test_ship_that_passed(self):
        self.passed()
        reason = self.expect("ask", ".house/ship", self.git("rev-parse", "HEAD")[:7], "full check")
        self.assertNotIn("blocker", reason)

    def test_ship_shows_the_light_check_and_the_accepted_blocker(self):
        self.passed(mode="light", accepted="slow on\nold phones",
                    verdicts={"reviewer": "blockers"})
        self.expect("ask", ".house/ship", "light check", "reviewer", "slow on old phones")

    def test_an_acceptance_that_is_no_longer_needed_is_not_shown(self):
        self.passed(accepted="old news")
        self.assertNotIn("old news", self.expect("ask", ".house/ship"))

    def test_release_of_changed_code_is_denied(self):
        self.passed()
        self.expect("ask", ".house/ship")
        self.write("src/a.py", "changed")
        self.commit()
        self.expect("deny", ".house/ship", "run house check")

    def test_guarded(self):
        self.passed()
        self.expect("deny", "git push origin main", ".house/ship")

    def test_rollback_needs_no_record(self):
        self.write("new.py", "x")
        self.expect("ask", ".house/rollback", "rollback")

    def test_remote(self):
        self.expect("ask", "ls; ssh host uptime", "ssh host uptime")

    def test_owner_only(self):
        self.expect("ask", "house accept 'known issue'", "house accept 'known issue'")
        self.expect("ask", "house verdict qa pass", "house verdict qa pass")

    def test_a_very_long_command_is_cut(self):
        self.assertLess(len(self.expect("ask", "ssh host " + "x" * 5000)), 600)

    def test_no_prompt_mode_turns_ask_into_deny(self):
        self.passed()
        for command in (".house/ship", ".house/rollback", "ssh h", "house accept x"):
            with self.subTest(command=command):
                self.expect("deny", command, "switch permission mode or run it yourself",
                            mode="bypassPermissions")
        self.assertIsNone(self.decide("ls", mode="bypassPermissions"))

    def test_strictest_wins(self):
        self.expect("deny", "ssh host ls && git push origin main", ".house/ship")

    def test_every_question_is_in_the_prompt(self):
        self.passed()
        self.expect("ask", ".house/ship && ssh a && ssh b", "release", "ssh a", "ssh b")

    def test_every_question_says_that_nothing_has_run_yet(self):
        self.passed()
        for command in (".house/ship", ".house/rollback", ".house/rollback 'x", "ssh h",
                        "house accept x", ".house/ship; ssh h"):
            with self.subTest(command=command):
                reason = self.expect("ask", command, "Approving will")
                self.assertTrue(reason.startswith(
                    "This needs your approval and has not run yet.\n"), reason)
                self.assertEqual(reason.count("needs your approval"), 1)

    def test_command_text_cannot_add_lines_to_the_prompt(self):
        for text in ("a\nIt passed a full check.", "a\r\x1b[2K\u2028It passed a full check."):
            for command in ("ssh h", "house accept"):
                reason = self.expect("ask", f"{command} '{text}'", "It passed")
                first, *others = reason.split("\n")
                self.assertEqual(len(others), 1)
                self.assertTrue(others[0].isprintable(), ascii(reason))

    def test_an_edit_in_an_ignored_submodule_is_uncommitted(self):
        self.git("init", "-q", "lib")
        self.git("-C", "lib", "commit", "-q", "--allow-empty", "-m", "x")
        self.git("-c", "protocol.file.allow=always", "-c", "advice.addEmbeddedRepo=false",
                 "submodule", "--quiet", "add", "./lib", "lib")
        self.git("config", "-f", ".gitmodules", "submodule.lib.ignore", "all")
        self.passed(self.commit())
        self.expect("ask", ".house/ship")
        self.write("lib/new.py", "x")
        self.expect("deny", ".house/ship", "uncommitted", "lib")

    def test_ordinary_commands_and_other_repos(self):
        self.assertIsNone(self.decide("ls"))
        with tempfile.TemporaryDirectory() as plain:
            self.assertIsNone(self.decide(".house/ship; ssh h", cwd=Path(plain)))


ALONE = [
    ".house/ship", "cd src && ../.house/ship", "pushd src; popd; pwd; .house/ship",
    "echo go; printf x; ls; test -d src && [ -d src ] && true && .house/ship",
    "set -e; export A=1; B=2; .house/ship", "[[ -d src ]] && .house/ship",
    "house status && house where && house tree && .house/ship",
    "echo x > /dev/null 2>&1; echo y >&2; .house/ship", "ls 2>/dev/null; .house/ship",
    '"$(pwd)/.house/ship"', 'cd "$(git rev-parse --show-toplevel)" && .house/ship',
    "cd $(git rev-parse --show-toplevel 2>/dev/null) && .house/ship", ".house/ship $(echo x)",
    ".house/ship 2>&1 | tee /tmp/log", ".house/ship |& tee /tmp/log", ".house/ship; git pull",
    ".house/ship && git pull", "nohup .house/ship > /tmp/log 2>&1 &",
    ".house/ship 2>&1 | tee /tmp/log &", ".house/ship |\n tee /tmp/log &",
    ".house/ship; sleep 5 & git pull", "bash -c '.house/ship' > /tmp/log",
    "if true; then .house/ship; fi", "{ .house/ship; } > /tmp/log", "while true; do ls; done; .house/ship",
    ".house/ship; while true; do git pull; done", "sudo -E .house/ship", "echo $(.house/ship)",
    "cd src || exit 1; ../.house/ship", "wait; .house/ship", "time { .house/ship; }",
    "coproc .house/ship", "echo ${x/ #/}; .house/ship", ".house/ship ${x:-$(pwd)}",
    "cd .house && ./ship\necho 'x",
]
NOT_ALONE = [
    "git pull && .house/ship", "make build && .house/ship", "git stash; .house/ship",
    "echo x > src/a.py; git commit -qam x; .house/ship", "git pull\n.house/ship",
    # a harmless command that writes
    "echo x > src/a.py; .house/ship", "echo x >> src/a.py; .house/ship",
    "echo x &> src/a.py; .house/ship", "echo x >| src/a.py; .house/ship",
    "ls 2> src/a.py; .house/ship", "echo x >& src/a.py; .house/ship", "echo x > $F; .house/ship",
    "> src/a.py; .house/ship", "A=1 > src/a.py; .house/ship", "{ echo x; } > src/a.py; .house/ship",
    "(echo x) > src/a.py; .house/ship", "bash -c 'echo x' > src/a.py; .house/ship",
    "eval 'echo x' > src/a.py; .house/ship", "echo x > >(git apply); .house/ship",
    # a substitution that runs first
    ".house/ship $(git pull)", ".house/ship `git pull`", 'A="$(git pull)" .house/ship',
    "A=$(git pull); .house/ship", ".house/ship < <(git pull)", ".house/ship <<E\n$(git pull)\nE",
    "cd $(git pull) && .house/ship", ".house/ship ${A:-$(git pull)}",
    "{ .house/ship; } < <(git pull)", "(.house/ship) < <(git pull)",
    # pipelines, loops and the background
    "git pull | .house/ship", "for i in 1 2; do .house/ship; done",
    "while true; do .house/ship; done", "until .house/ship; do git pull; done",
    "while true; do .house/ship; git pull; done", "while true; do bash -c .house/ship; done",
    "while true; do (true; .house/ship); done",
    "git pull & .house/ship", ".house/ship & git pull", "(.house/ship) & git pull",
    "{ .house/ship; } & git pull", ".house/ship | tee /tmp/log & git pull",
    ".house/ship |\n tee /tmp/log & git pull", "bash -c '.house/ship &'; git pull",
    "if true; then .house/ship; fi & git pull",
    # a harmless name that is something else
    "./echo; .house/ship", "bash test; .house/ship", "source set; .house/ship",
    "npx ls; .house/ship", "echo() { git pull; }; echo; .house/ship",
    "function f { .house/ship; }; git pull; f", "coproc .house/ship; git pull",
    "coproc git pull; .house/ship", "coproc { .house/ship; }; git pull",
    "echo ${x/ #/}; git pull; .house/ship", "git pull\n.house/ship\necho 'x",
    "cat <(.house/ship)", "diff <(.house/ship) <(git pull)", "ls > >(.house/ship)",
    "cat <(true; bash -c .house/ship)",
    "f() { .house/ship; }; git pull; f", "house check; .house/ship", ".house/ship; .house/ship",
]


class AloneTest(DecideCase):
    def test_a_release_on_its_own_is_asked_about(self):
        self.passed()
        for command in ALONE:
            with self.subTest(command=command):
                self.expect("ask", command, "Approving will release", "It passed a full check")

    def test_a_release_after_or_beside_other_commands_is_denied(self):
        self.passed()
        for command in NOT_ALONE:
            with self.subTest(command=command):
                self.expect("deny", command, "run the release on its own")

    def test_from_the_parent_folder(self):
        self.passed()
        name = shlex.quote(self.root.name)
        self.expect("ask", f"cd {name} && .house/ship", cwd=self.root.parent)

    def test_other_questions_do_not_have_to_be_alone(self):
        self.expect("ask", "git pull; .house/rollback; ssh h")


class SetupTextTest(DecideCase):
    """The guarded lines the setup text gives, used as the gate would use them."""

    def block(self, path, start):
        found = re.search(rf"^```\n({start}.*?)^```$", path.read_text(encoding="utf-8"),
                          re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(found, f"no guarded block in {path.name}")
        return [line for line in found[1].splitlines() if not line.startswith("#")]

    def skill_lines(self):
        return self.block(PLUGIN / "skills/project/SKILL.md", "= git push")

    def test_every_way_of_pushing_main_is_blocked(self):
        self.write(".house/guarded", "\n".join(self.skill_lines()) + "\n")
        self.passed(self.commit())
        for command in ("git push", "git push origin", "git push origin main",
                        "git push -u origin main", "git push --force origin main",
                        "git commit -am x && git push", "git push --force", "git push -f",
                        "git push --force-with-lease", "git push -u origin",
                        "git push origin HEAD", "git push -u origin HEAD",
                        "git push origin main:main", "git push origin +main"):
            with self.subTest(command=command):
                self.expect("deny", command, "without its checks")
        for command in ("git push origin feature", "git push -u origin feature",
                        "git push -f origin feature",
                        "git push --force-with-lease origin feature",
                        "git push origin HEAD:feature"):
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command))

    def test_the_readme_gives_the_same_lines(self):
        readme = self.block(PLUGIN.parent / "README.md", "# Pushing main")
        self.assertEqual(sorted(readme), sorted(self.skill_lines()))
        self.assertEqual(set(self.skill_lines()), {
            "= git push", "= git push origin", "git push origin main",
            "git push origin HEAD:main", "git push -u origin main",
            "git push --set-upstream origin main", "git push --force origin main",
            "git push -f origin main", "git push --force-with-lease origin main", "gh pr merge",
            "= git push --force", "= git push -f", "= git push --force-with-lease",
            "= git push -u origin", "= git push origin HEAD", "= git push -u origin HEAD",
            "git push origin main:main", "git push origin +main"})


class QuotedCaseTest(DecideCase):
    """The word "case" in quoted text opens no case, so the line stays readable."""
    QUOTED = [f'n=$(grep -c "{word} case matters" README.md)'
              for word in ("if", "then", "do", "else", "while", "time")]
    QUOTED += ["n=$(grep -c 'if case matters' README.md)", "n=$(grep -c $'if case' README.md)"]

    def test_a_release_after_it_is_still_judged(self):
        self.write("base/.keep", "")
        self.passed(self.commit())
        outside = self.root.parent
        for first in self.QUOTED:
            with self.subTest(first=first):
                self.expect("deny", f"{first}; cd .house && ./ship", "on its own")
                self.expect("ask", f"{first}; ssh h", "ssh h")
                self.expect("deny", f"{first}; cd {shlex.quote(self.root.name)} && .house/ship",
                            "on its own", cwd=outside)

    def test_reading_about_a_release_is_left_alone(self):
        for command in ('git commit -m "$(printf "%s" "skip it if case is wrong, see .house/ship")"',
                        'n=$(grep -c "if case matters" README.md); cat .house/ship'):
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command))


class NestedHouseTest(DecideCase):
    """A .house/ below the top of its repo is refused, not passed over."""
    TOP = ".house/ only works at the top of a repo"

    def setUp(self):
        super().setUp()
        for name in ("ship", "rollback", "check", "status"):
            self.write(f"apps/web/.house/{name}", "#!/bin/sh\n", exe=True)
        self.tree = self.commit()
        self.web = self.root / "apps/web"

    def refused(self):
        for command, cwd in ((".house/ship", self.web), ("apps/web/.house/ship", None),
                             ("cd apps/web && .house/ship", None),
                             ("cd apps/web/.house && ./ship", None),
                             ("bash apps/web/.house/ship", None)):
            with self.subTest(command=command):
                self.expect("deny", command, self.TOP, cwd=cwd)
        self.expect("ask", "apps/web/.house/rollback", self.TOP)
        self.expect("ask", ".house/rollback", self.TOP, cwd=self.web)
        self.expect("deny", ".house/rollback", self.TOP, cwd=self.web, mode="bypassPermissions")

    def test_the_root_has_its_own(self):
        self.passed()
        self.refused()
        self.expect("ask", ".house/ship", "Approving will release")

    def test_the_root_has_none(self):
        self.git("rm", "-rq", ".house")
        self.commit()
        self.refused()

    def test_other_commands_there_are_left_alone(self):
        for command in ("cat apps/web/.house/ship", "chmod +x apps/web/.house/ship",
                        "apps/web/.house/status", "bash -n apps/web/.house/ship",
                        "cd apps/web && ls .house"):
            with self.subTest(command=command):
                self.assertIsNone(self.decide(command))

    def test_a_repo_of_its_own_in_the_folder_keeps_working(self):
        lib = self.root / "lib"
        self.write("lib/.house/ship", "#!/bin/sh\n", exe=True)
        self.git("init", "-q", "lib")
        self.expect("deny", "lib/.house/ship", "lib was not released", "run house check")

    def test_a_link_to_the_top_folder_is_the_project_itself(self):
        (self.root / "src/.house").symlink_to("../.house")
        self.tree = self.commit()
        self.passed()
        self.expect("ask", "src/.house/ship", "Approving will release")

    def test_check_says_the_same(self):
        self.git("rm", "-rq", ".house")
        self.commit()
        for cwd in (self.web, self.web / ".house"):
            done = self.house("check", cwd=cwd)
            self.assertEqual((done.returncode, done.stdout), (1, ""))
            self.assertIn(self.TOP, done.stderr)
            self.assertNotIn("missing or not executable", done.stderr)
        self.assertIsNone(record.load(find_repo(self.root), self.git("rev-parse", "HEAD^{tree}")))
        self.assertIn("missing or not executable", self.house("check").stderr)


class UnreadableTest(DecideCase):
    def test_release(self):
        self.passed()
        for command in (".house/ship 'x", 'git push origin main "x',
                        ".house/rollback; .house/ship 'x"):
            with self.subTest(command=command):
                self.expect("deny", command, "could not be read", "run the release on its own")

    def test_rollback(self):
        self.passed()
        reason = self.expect("ask", ".house/rollback 'x", "could not be read", "roll back")
        self.assertNotIn("release", reason)


class TroubleTest(DecideCase):
    def test_crash_blocks_release_only(self):
        with mock.patch.object(judge, "classify", side_effect=RuntimeError("boom")):
            for command in (".house/ship", "x/.house/rollback 2"):
                self.expect("deny", command, "release gate failed", "boom", "run it themselves")
            self.assertIsNone(self.decide("ls"))

    def test_failure_after_a_release_is_recognised_is_a_deny(self):
        self.passed()
        self.fake_git('case "$*" in *status*) echo "fatal: bad index" >&2; exit 128;; esac\n'
                      'exec "$REAL" "$@"')
        for command in SHIP_WAYS:
            with self.subTest(command=command):
                self.expect("deny", command, "bad index", "run it themselves")
        self.assertEqual(self.decide("ssh h")[0], "ask")

    def test_running_out_of_time_is_a_crash(self):
        self.passed()
        with mock.patch.object(judge, "TIME_LIMIT", 0.5):
            self.fake_git('case "$*" in *status*) exec sleep 20;; esac\nexec "$REAL" "$@"')
            start = time.monotonic()
            self.expect("deny", "cd .house && ./ship", "0.5 seconds", "run it themselves")
            self.assertLess(time.monotonic() - start, 3)

    def test_git_hangs(self):
        self.fake_git("exec sleep 20")
        with mock.patch.object(repo, "LOOKUP_LIMIT", 0.3):
            self.check_git_trouble()

    def test_a_hanging_git_is_waited_for_once(self):
        self.fake_git("exec sleep 20")
        with mock.patch.object(repo, "LOOKUP_LIMIT", 0.5):
            start = time.monotonic()
            self.expect("ask", 'cd "$(git rev-parse --show-toplevel)"; ssh h; cd src; ssh h; '
                               "cd ../.house; $(git rev-parse --show-toplevel)/x; ssh h")
            self.assertLess(time.monotonic() - start, 0.9)

    def test_lookups_leave_time_to_judge(self):
        self.assertLessEqual(repo.LOOKUP_LIMIT, 3)
        self.assertLess(repo.LOOKUP_LIMIT, judge.TIME_LIMIT / 2)

    def test_the_time_limit_is_over_after_the_decision(self):
        with mock.patch.object(judge, "TIME_LIMIT", 0.1):
            self.assertIsNone(self.decide("ls"))
            time.sleep(0.2)

    def check_git_trouble(self):
        top = "$(git rev-parse --show-toplevel)"
        for command in SHIP_WAYS + ("git push origin main", 'git push origin main "x',
                                    f'cd "{top}" && git push origin main',
                                    f"cd {top}/.house && ./ship", f"cd src; {top}/.house/ship"):
            with self.subTest(command=command):
                self.expect("deny", command)
        self.expect("deny", ".house/ship", "git")
        self.expect("ask", "ssh h", "ssh h")
        self.expect("ask", "ssh h", cwd=self.root / "src")
        self.expect("ask", ".house/rollback")
        self.assertIsNone(self.decide("ls && git status"))
        with tempfile.TemporaryDirectory() as away:
            path = shlex.quote(str(self.root / ".house/ship"))
            self.expect("deny", path, cwd=Path(away))

    def test_git_refuses_the_owner(self):
        self.passed()
        os.environ["GIT_TEST_ASSUME_DIFFERENT_OWNER"] = "1"
        self.check_git_trouble()

    def test_corrupt_repo(self):
        self.passed()
        (self.root / ".git/HEAD").write_text("garbage")
        self.check_git_trouble()

    def test_corrupt_repo_inside_another_repo(self):
        self.git("init", "-q", "inner")
        self.root = self.root / "inner"
        self.write(".house/ship", "")
        self.write(".house/guarded", "git push origin main\n")
        self.write("src/a.py", "")
        (self.root / ".git/HEAD").write_text("garbage")
        self.check_git_trouble()

    def test_git_is_missing(self):
        os.environ["PATH"] = "/nowhere"
        self.check_git_trouble()


class CommandHookTest(DecideCase):
    def run_hook(self, stdin):
        done = self.house("hook", "command", stdin=stdin)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def event(self, command, **change):
        return json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                           "tool_input": {"command": command}, "cwd": str(self.root),
                           "permission_mode": "default", **change})

    def test_output(self):
        found = json.loads(self.run_hook(self.event("ssh h")))
        reason = found["hookSpecificOutput"].pop("permissionDecisionReason")
        self.assertIn("ssh h", reason)
        self.assertEqual(found, {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "ask"}})

    def test_permission_mode_is_passed_on(self):
        out = self.run_hook(self.event("ssh h", permission_mode="bypassPermissions"))
        self.assertIn('"deny"', out)

    def test_plain_command_prints_nothing(self):
        self.assertEqual(self.run_hook(self.event("ls")), "")

    def test_bad_stdin_prints_nothing(self):
        for stdin in ("", "not json", "null", "[]", "{}", '{"tool_input": 3}',
                      '{"tool_input": {}}', "[" * 100000,
                      *(self.event(command) for command in ("", "  ", None, 5, [".house/ship"]))):
            with self.subTest(stdin=stdin[:60]):
                self.assertEqual(self.run_hook(stdin), "")

    def test_release_without_a_usable_folder_is_denied(self):
        for cwd in (None, 3):
            self.assertIn('"deny"', self.run_hook(self.event(".house/ship", cwd=cwd)))
            self.assertEqual(self.run_hook(self.event("ls", cwd=cwd)), "")

    def test_hook_is_fast(self):
        event = self.event("ls")
        took = []
        for _ in range(3):  # the best of three, so a busy machine is not a failure
            start = time.monotonic()
            self.run_hook(event)
            took.append(time.monotonic() - start)
        self.assertLess(min(took), 0.3)

    def test_hooks_file(self):
        hooks = json.loads((PLUGIN / "hooks/hooks.json").read_text())["hooks"]
        found = {(event, entry["matcher"], hook["command"].split()[-1])
                 for event, entries in hooks.items()
                 for entry in entries for hook in entry["hooks"]}
        self.assertEqual(found, {
            ("PreToolUse", "Bash|Monitor", "command"),
            ("PostToolUse", "SubagentHandback", "verdict"),
            ("SubagentStop", "^house:(reviewer|qa|security)$", "verdict")})
        for entries in hooks.values():
            hook = entries[0]["hooks"][0]
            self.assertTrue(hook["command"].startswith('"${CLAUDE_PLUGIN_ROOT}/bin/house" hook '))
            self.assertEqual((hook["type"], hook["timeout"]), ("command", 15))
            self.assertLess(judge.TIME_LIMIT, hook["timeout"])


if __name__ == "__main__":
    unittest.main()
