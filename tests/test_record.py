import json
import os
import threading
import unittest

from support import HouseCase

from house_lib import record
from house_lib.record import missing
from house_lib.repo import find_repo


def rec(mode="full", tests=True, accepted=None, **v):
    return {"tree": "t", "mode": mode, "tests": tests, "verdicts": v, "accepted": accepted}


ALL = dict(reviewer="pass", qa="pass", security="pass")


class MissingTest(unittest.TestCase):
    def test_full_needs_all_three(self):
        self.assertEqual(missing(rec(**ALL)), [])
        self.assertEqual(len(missing(rec(reviewer="pass"))), 2)

    def test_light_needs_reviewer(self):
        self.assertEqual(missing(rec("light", reviewer="pass")), [])
        self.assertEqual(len(missing(rec("light"))), 1)

    def test_owner_can_accept_blockers_only(self):
        ok = dict(qa="pass", security="pass")
        self.assertTrue(missing(rec(reviewer="blockers", **ok)))
        self.assertEqual(missing(rec(reviewer="blockers", accepted="known", **ok)), [])
        self.assertTrue(missing(rec(tests=False, accepted="known", reviewer="pass", **ok)))
        self.assertTrue(missing(rec(accepted="known", reviewer="pass", security="pass", qa="bench")))
        self.assertTrue(missing(rec(accepted="known", **ok)))

    def test_wrong_shape_never_passes(self):
        good = rec(**ALL)
        bad = [None, [], "passed", 1, {},
               *({k: v for k, v in good.items() if k != key} for key in good),
               {**good, "mode": "quick"}, {**good, "mode": []},
               {**good, "tests": "false"}, {**good, "tests": 1},
               {**good, "verdicts": ["reviewer"]},
               {**good, "verdicts": {**ALL, "qa": "ok"}},
               {**good, "verdicts": {**ALL, "qa": []}},
               {**good, "accepted": True}, {**good, "tree": 5}]
        for value in bad:
            with self.subTest(value=value):
                self.assertTrue(missing(value))

    def test_any_recorded_bad_verdict_holds_back_a_light_pass(self):
        for agent in ("qa", "security"):
            for verdict in ("blockers", "bench"):
                with self.subTest(agent=agent, verdict=verdict):
                    bad = {"reviewer": "pass", agent: verdict}
                    self.assertEqual(len(missing(rec("light", **bad))), 1)
        self.assertEqual(missing(rec("light", accepted="known", reviewer="pass",
                                     security="blockers")), [])
        self.assertTrue(missing(rec("light", accepted="known", reviewer="pass",
                                    qa="bench")))

    def test_blank_reason_accepts_nothing(self):
        self.assertTrue(missing(rec(accepted="  ", **{**ALL, "qa": "blockers"})))


class RecordTest(HouseCase):
    def setUp(self):
        super().setUp()
        self.write("a.py", "one\n")
        self.tree = self.commit()
        self.repo = find_repo(self.root)

    def path(self, tree):
        return self.repo.common_dir / "house" / "records" / f"{tree}.json"

    def mark_passed(self, tree):
        record.update(self.repo, tree,
                      lambda r: r.update(tests=True, verdicts=dict(ALL)))

    def test_parallel_updates_all_survive(self):
        start = threading.Barrier(20)

        def add(i):
            start.wait()
            record.update(self.repo, self.tree,
                          lambda r: r["verdicts"].__setitem__(f"a{i}", "pass"))

        threads = [threading.Thread(target=add, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(set(record.load(self.repo, self.tree)["verdicts"]),
                         {f"a{i}" for i in range(20)})

    def test_corrupt_file_is_no_record(self):
        self.mark_passed(self.tree)
        self.assertIsNotNone(record.passing(self.repo))
        for text in ("{", "[]", "{}", "null", "[" * 100000,
                     json.dumps({**rec(**ALL), "tree": "0" * 40})):
            with self.subTest(text=text[:40]):
                self.path(self.tree).write_text(text)
                self.assertIsNone(record.load(self.repo, self.tree))
                self.assertIsNone(record.passing(self.repo))
        self.path(self.tree).write_bytes(b"\xff\xfe")
        self.assertIsNone(record.load(self.repo, self.tree))

    def test_docs_change_carries_over_and_code_change_does_not(self):
        self.mark_passed(self.tree)
        self.write("docs/x.md", "hello\n")
        self.commit()
        self.assertEqual(record.passing(self.repo)["tree"], self.tree)
        self.write("a.py", "two\n")
        self.commit()
        self.assertIsNone(record.passing(self.repo))

    def test_a_failure_on_head_is_not_overridden_by_an_older_pass(self):
        self.mark_passed(self.tree)
        self.write("docs/x.md", "hello\n")
        docs_tree = self.commit()
        for change in (dict(tests=False),
                       dict(tests=True, verdicts={"reviewer": "blockers"}),
                       dict(tests=True, verdicts={"qa": "bench"})):
            with self.subTest(change=change):
                record.update(self.repo, docs_tree, lambda r: r.update(change))
                self.assertIsNone(record.passing(self.repo))
        record.update(self.repo, docs_tree,
                      lambda r: r.update(tests=True, verdicts={}))
        self.assertEqual(record.passing(self.repo)["tree"], self.tree)

    def test_a_failure_on_equivalent_code_stops_every_carry_over(self):
        self.mark_passed(self.tree)
        self.write("docs/b.md", "b\n")
        tree_b = self.commit()
        self.write("docs/c.md", "c\n")
        tree_c = self.commit()
        for change in (dict(tests=False),
                       dict(tests=True, verdicts={"reviewer": "blockers"}),
                       dict(tests=True, verdicts={"security": "bench"})):
            with self.subTest(change=change):
                record.update(self.repo, tree_b, lambda r: r.update(change))
                self.assertIsNone(record.passing(self.repo))
        self.mark_passed(tree_c)
        self.assertEqual(record.passing(self.repo)["tree"], tree_c)

    def test_a_failure_on_different_code_does_not_stop_carry_over(self):
        record.update(self.repo, self.tree, lambda r: r.update(tests=False))
        self.write("a.py", "two\n")
        fixed = self.commit()
        self.mark_passed(fixed)
        self.write("docs/x.md", "x\n")
        self.commit()
        self.assertEqual(record.passing(self.repo)["tree"], fixed)

    def test_merge_with_identical_code_keeps_the_pass(self):
        main = self.git("branch", "--show-current")
        self.git("checkout", "-q", "-b", "feature")
        self.write("a.py", "two\n")
        self.mark_passed(self.commit())
        self.git("checkout", "-q", main)
        self.git("merge", "-q", "--no-ff", "-m", "merge", "feature")
        self.assertIsNotNone(record.passing(self.repo))

    def test_the_most_recent_of_several_carried_passes_is_used(self):
        self.mark_passed(self.tree)
        self.write("docs/x.md", "x")
        other = self.commit()
        self.mark_passed(other)
        self.write("docs/x.md", "y")
        self.commit()
        for newest, older in ((self.tree, other), (other, self.tree)):
            with self.subTest(newest=newest):
                os.utime(self.path(older), (1000, 1000))
                os.utime(self.path(newest), (2000, 2000))
                self.assertEqual(record.passing(self.repo)["tree"], newest)

    def test_why_not_names_a_failure_on_equivalent_code(self):
        record.update(self.repo, self.tree, lambda r: r.update(
            tests=True, verdicts={**ALL, "qa": "blockers"}))
        self.write("docs/x.md", "x")
        head = self.commit()
        said = "\n".join(record.why_not(self.repo))
        self.assertIn("qa reported blockers", said)
        self.assertIn("documentation", said)
        self.assertIn("run house check", said)
        self.assertNotIn("no check is recorded", said)
        # HEAD's own failure is the nearer reason.
        record.update(self.repo, head, lambda r: r.update(
            tests=True, verdicts={**ALL, "security": "blockers"}))
        self.assertEqual(record.why_not(self.repo), ["security reported blockers"])

    def test_uncommitted_changes_are_ignored(self):
        self.mark_passed(self.tree)
        self.write("a.py", "two\n")
        self.assertIsNotNone(record.passing(self.repo))


if __name__ == "__main__":
    unittest.main()
