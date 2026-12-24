import datetime
import json

from support import HouseCase


class CliCase(HouseCase):
    def script(self, name, body):
        self.write(f".house/{name}", f"#!/bin/sh\n{body}\n", exe=True)

    def project(self, check="exit 0", status="exit 0"):
        self.script("check", check)
        self.script("status", status)
        return self.commit()

    def record(self, tree):
        path = self.root / ".git" / "house" / "records" / f"{tree}.json"
        return json.loads(path.read_text()) if path.exists() else None

    def ok(self, *args):
        done = self.house(*args)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done

    def fails(self, *args, says=""):
        done = self.house(*args)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertNotIn("Traceback", done.stderr)
        self.assertIn(says, done.stderr)
        return done

    def pass_verdicts(self):
        for agent in ("reviewer", "qa", "security"):
            self.ok("verdict", agent, "pass")

    def tags(self):
        return self.git("tag", "--list", "shipped/*").split()


class CheckTest(CliCase):
    def test_check_records_pass(self):
        tree = self.project()
        done = self.ok("check")
        self.assertEqual(done.stdout.splitlines(), [
            f"tree={tree}", "mode=full", "base=none: review the whole project",
            "agents=reviewer,qa,security"])
        self.assertIs(self.record(tree)["tests"], True)
        self.assertEqual(self.record(tree)["mode"], "full")

    def test_check_records_failure(self):
        tree = self.project(check="echo boom; echo bang >&2; exit 3")
        done = self.fails("check", says="3")
        self.assertIn("boom", done.stdout)
        self.assertIn("bang", done.stderr)
        self.assertIs(self.record(tree)["tests"], False)

    def test_check_runs_at_the_root(self):
        self.project(check="test -f .house/check")
        (self.root / ".git" / "info" / "exclude").write_text("sub/\n")
        (self.root / "sub").mkdir()
        done = self.house("check", cwd=self.root / "sub")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_check_refuses_dirty_tree(self):
        tree = self.project()
        self.write("new.txt", "x")
        self.fails("check", says="uncommitted")
        self.assertIsNone(self.record(tree))

    def test_check_that_leaves_files_behind_fails(self):
        tree = self.project(check="echo x > out.txt")
        done = self.fails("check", says="out.txt")
        self.assertIn(".gitignore", done.stderr)
        self.assertIs(self.record(tree)["tests"], False)

    def test_check_that_commits_fails(self):
        tree = self.project(check="git commit -q --allow-empty -m x && "
                                  "echo x > f && git add f && git commit -qm y")
        self.fails("check", says="changed")
        self.assertIs(self.record(tree)["tests"], False)

    def test_check_that_cannot_start_replaces_an_earlier_pass(self):
        self.write(".house/check", "#!/no/such/interpreter\n", exe=True)
        tree = self.commit()
        self.fails("check", says=".house/check")
        self.assertIs(self.record(tree)["tests"], False)

    def test_check_missing_script(self):
        self.commit()
        self.fails("check", says=".house/check")

    def test_check_script_not_executable(self):
        self.write(".house/check", "#!/bin/sh\n")
        self.commit()
        self.fails("check", says=".house/check")

    def test_check_without_commits(self):
        self.script("check", "exit 0")
        self.fails("check", says="no commits")

    def test_check_rejects_unknown_argument(self):
        tree = self.project()
        self.fails("check", "--ligth", says="usage")
        self.assertIsNone(self.record(tree))

    def test_first_release_cannot_be_light(self):
        tree = self.project()
        done = self.ok("check", "--light")
        self.assertIn("mode=full", done.stdout)
        self.assertIn("no earlier release", done.stderr)
        self.assertEqual(self.record(tree)["mode"], "full")

    def test_light_after_a_release(self):
        self.project()
        self.git("tag", "shipped/2026-01-01-1")
        self.write("a.py", "x")
        tree = self.commit()
        lines = self.ok("check", "--light").stdout.splitlines()
        self.assertEqual(lines, [f"tree={tree}", "mode=light",
                                 "base=shipped/2026-01-01-1", "agents=reviewer"])
        self.assertEqual(self.record(tree)["mode"], "light")
        self.assertIn("mode=full", self.ok("check").stdout)

    def test_recheck_keeps_full_mode_and_verdicts(self):
        tree = self.project()
        self.git("tag", "shipped/2026-01-01-1")
        self.ok("check")
        self.ok("verdict", "reviewer", "blockers")
        self.ok("accept", "known")
        done = self.ok("check", "--light")
        self.assertIn("mode=full", done.stdout)
        self.assertIn("already", done.stderr)
        self.assertEqual(self.record(tree), {
            "tree": tree, "mode": "full", "tests": True,
            "verdicts": {"reviewer": "blockers"}, "accepted": "known"})


class InterruptedCheckTest(CliCase):
    def test_interrupted_recheck_does_not_keep_the_earlier_pass(self):
        # .git/die is outside the tree, so the same code is checked both times.
        tree = self.project(check="test ! -f .git/die || kill -9 $PPID")
        self.ok("check")
        self.pass_verdicts()
        self.ok("status")
        (self.root / ".git" / "die").write_text("")
        self.assertEqual(self.house("check").returncode, -9)
        self.assertEqual(self.record(tree), {
            "tree": tree, "mode": "full", "tests": False, "accepted": None,
            "verdicts": dict(reviewer="pass", qa="pass", security="pass")})
        self.fails("status")

    def test_interrupted_first_light_check_stays_light(self):
        self.project(check="test ! -f .git/die || kill -9 $PPID")
        self.git("tag", "shipped/2026-01-01-1")
        self.write("a.py", "x")
        tree = self.commit()
        (self.root / ".git" / "die").write_text("")
        self.assertEqual(self.house("check", "--light").returncode, -9)
        self.assertEqual(self.record(tree)["mode"], "light")
        self.assertIs(self.record(tree)["tests"], False)


class StatusTest(CliCase):
    def test_status_lists_reasons_then_passes(self):
        self.project()
        self.fails("status", says="house check")
        self.ok("check")
        done = self.fails("status")
        for agent in ("reviewer", "qa", "security"):
            self.assertIn(agent, done.stderr)
        self.pass_verdicts()
        self.assertEqual(self.ok("status").stdout, "passed\n")

    def test_status_survives_a_wrong_shaped_record(self):
        tree = self.project()
        self.ok("check")
        path = self.root / ".git" / "house" / "records" / f"{tree}.json"
        for text in ("[]", '{"mode": "quick"}'):
            with self.subTest(text=text):
                path.write_text(text)
                self.fails("status", says="house check")
                self.fails("verdict", "qa", "pass", says="house check")


class VerdictTest(CliCase):
    def test_verdict_and_accept_are_recorded(self):
        tree = self.project()
        self.ok("check")
        self.ok("verdict", "qa", "bench")
        self.ok("accept", "  known issue ")
        self.assertEqual(self.record(tree)["verdicts"], {"qa": "bench"})
        self.assertEqual(self.record(tree)["accepted"], "known issue")

    def test_new_blockers_need_a_new_acceptance(self):
        tree = self.project()
        self.ok("check")
        self.pass_verdicts()
        self.ok("verdict", "reviewer", "blockers")
        self.ok("accept", "known")
        self.ok("status")
        self.ok("verdict", "security", "blockers")
        self.assertIsNone(self.record(tree)["accepted"])
        self.fails("status", says="security")

    def test_bad_input_is_rejected(self):
        tree = self.project()
        self.ok("check")
        before = self.record(tree)
        self.fails("verdict", "ops", "pass", says="ops")
        self.fails("verdict", "qa", "ok", says="ok")
        self.fails("verdict", "qa", says="usage")
        self.fails("accept", says="usage")
        self.fails("accept", "  ", says="reason")
        self.assertEqual(self.record(tree), before)

    def test_needs_an_existing_record(self):
        tree = self.project()
        self.fails("verdict", "qa", "pass", says="house check")
        self.fails("accept", "why", says="house check")
        self.assertIsNone(self.record(tree))

    def test_refuses_dirty_tree(self):
        tree = self.project()
        self.ok("check")
        before = self.record(tree)
        self.write("new.txt", "x")
        self.fails("verdict", "qa", "pass", says="uncommitted")
        self.fails("accept", "why", says="uncommitted")
        self.assertEqual(self.record(tree), before)


    def test_dirty_tree_never_drops_a_bad_verdict(self):
        tree = self.project()
        self.ok("check")
        self.pass_verdicts()
        self.write("new.txt", "x")
        self.ok("verdict", "qa", "bench")
        self.ok("verdict", "security", "blockers")
        self.assertEqual(self.record(tree)["verdicts"],
                         dict(reviewer="pass", qa="bench", security="blockers"))
        self.fails("status")

    def test_bad_verdict_without_a_record_stops_carry_over(self):
        self.project()
        self.ok("check")
        self.pass_verdicts()
        self.write("docs/x.md", "x")
        tree = self.commit()
        self.ok("status")
        self.ok("verdict", "security", "blockers")
        self.assertIs(self.record(tree)["tests"], False)
        self.fails("status", says="security")


class ShippedTest(CliCase):
    def passed(self, status="exit 0"):
        self.project(status=status)
        self.ok("check")
        self.pass_verdicts()

    def test_shipped_tags_when_healthy(self):
        self.passed()
        self.ok("shipped")
        self.ok("shipped")
        today = datetime.date.today().isoformat()
        self.assertEqual(self.tags(), [f"shipped/{today}-1", f"shipped/{today}-2"])

    def test_shipped_ignores_tag_signing_config(self):
        self.passed()
        self.git("config", "tag.gpgSign", "true")
        self.git("config", "tag.forceSignAnnotated", "true")
        self.ok("shipped")
        self.assertEqual(len(self.tags()), 1)

    def test_shipped_refuses_when_unhealthy(self):
        self.passed(status="exit 1")
        self.fails("shipped", says=".house/status")
        self.assertEqual(self.tags(), [])

    def test_shipped_refuses_unchecked_code(self):
        self.project()
        self.fails("shipped", says="house check")
        self.assertEqual(self.tags(), [])

    def test_shipped_needs_status_script(self):
        self.script("check", "exit 0")
        self.commit()
        self.ok("check")
        self.pass_verdicts()
        self.fails("shipped", says=".house/status")
        self.assertEqual(self.tags(), [])
