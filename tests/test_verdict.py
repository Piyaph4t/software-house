import json
import unittest

from support import HouseCase
from test_cli import CliCase

TREE = "0123456789abcdef0123456789abcdef01234567"
PASS = f"HOUSE-VERDICT: pass tree={TREE}"
BLOCKERS = f"HOUSE-VERDICT: blockers tree={TREE}"


def parse(text):
    from house_lib import verdict
    return verdict.parse(text)


class ParseTest(unittest.TestCase):
    def test_parse_plain(self):
        self.assertEqual(parse(f"Looks good.\n{PASS}\n"), ("pass", TREE, False))
        found = parse(f"HOUSE-VERDICT: bench tree={'a' * 64}")
        self.assertEqual((found.result, found.tree), ("bench", "a" * 64))

    def test_parse_with_scope(self):
        found = parse(f"{BLOCKERS} scope=full")
        self.assertEqual((found.result, found.tree, found.needs_full),
                         ("blockers", TREE, True))

    def test_tolerates_formatting(self):
        for text in (f"{PASS}   ", f"x\r\n{PASS}\r\n", f"`{PASS}`",
                     f"**{PASS}**", f"**`{PASS}`**  \r\n", f"```\n{PASS}\n```"):
            with self.subTest(text=text):
                self.assertEqual(parse(text), ("pass", TREE, False))

    def test_last_line_wins(self):
        self.assertEqual(parse(f"{PASS}\ntext\n{BLOCKERS}\n").result, "blockers")

    def test_rejects_inline_mention(self):
        for text in (f"end with {PASS}", f"{PASS} when all is well",
                     f"`{PASS}` is what I would write", f"> {PASS}",
                     f"end with\u2028{PASS}"):
            with self.subTest(text=text):
                self.assertIsNone(parse(text))

    def test_rejects_malformed_lines(self):
        for text in ("", f"HOUSE-VERDICT: ok tree={TREE}",
                     f"HOUSE-VERDICT: pass tree={TREE[:-1]}",
                     f"HOUSE-VERDICT: pass tree={TREE}0",
                     f"{PASS} scope=light"):
            with self.subTest(text=text):
                self.assertIsNone(parse(text))

    def test_decorated_later_row_never_leaves_an_earlier_pass(self):
        lower = BLOCKERS.replace("HOUSE-VERDICT", "house-verdict")
        for later in (
                f"  {BLOCKERS}", f"\t{BLOCKERS}", f"- {BLOCKERS}",
                f"* {BLOCKERS}", f"+ {BLOCKERS}", f"1. {BLOCKERS}",
                f"> {BLOCKERS}", f"__{BLOCKERS}__", f"_{BLOCKERS}_",
                f"## {BLOCKERS}", f"- **{BLOCKERS}**", f"> - `{BLOCKERS}`",
                f"Verdict: {BLOCKERS}", f"**Verdict:** {BLOCKERS}",
                f"**Verdict**: `{BLOCKERS}`", f"Final verdict - {BLOCKERS}",
                lower, f"Verdict: {lower}",
                f"**HOUSE-VERDICT**: blockers tree={TREE}",
                f"`HOUSE-VERDICT`: blockers tree={TREE}"):
            with self.subTest(later=later):
                found = parse(f"{PASS}\n{later}\n")
                self.assertIn(found and found.result, (None, "blockers"))

    def test_a_later_mid_sentence_mention_is_ignored(self):
        for later in (f"I ended with {BLOCKERS} last time.",
                      f"The HOUSE-VERDICT: line is above."):
            with self.subTest(later=later):
                self.assertEqual(parse(f"{PASS}\n{later}").result, "pass")

    def test_malformed_last_line_voids_earlier_ones(self):
        for last in (f"HOUSE-VERDICT: blocked tree={TREE}",
                     f"**{BLOCKERS} scope=ful**",
                     f"{BLOCKERS} (two of them)"):
            with self.subTest(last=last):
                self.assertIsNone(parse(f"{PASS}\n{last}"))


class HookCase(CliCase):
    def setUp(self):
        super().setUp()
        self.tree = self.project()
        self.ok("check")

    def hook(self, payload, name="verdict"):
        stdin = payload if isinstance(payload, str) else json.dumps(payload)
        done = self.house("hook", name, stdin=stdin)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def handback(self, text, agent="house:reviewer"):
        self.hook({"hook_event_name": "PostToolUse",
                   "tool_name": "SubagentHandback",
                   "tool_input": {"message": text},
                   "agent_type": agent, "cwd": str(self.root)})

    def stop(self, text, agent="house:reviewer"):
        self.hook({"hook_event_name": "SubagentStop",
                   "last_assistant_message": text,
                   "agent_type": agent, "cwd": str(self.root)})

    def line(self, result="pass", extra="", tree=None):
        return f"Report.\nHOUSE-VERDICT: {result} tree={tree or self.tree}{extra}"

    def verdicts(self):
        return self.record(self.tree)["verdicts"]


class HookTest(HookCase):
    def test_capture_from_handback(self):
        self.handback(self.line())
        self.assertEqual(self.verdicts(), {"reviewer": "pass"})

    def test_capture_from_stop(self):
        self.stop(self.line("bench"), agent="house:qa")
        self.assertEqual(self.verdicts(), {"qa": "bench"})

    def test_stop_without_line_keeps_handback_verdict(self):
        self.handback(self.line())
        before = self.record(self.tree)
        self.stop("Done.")
        self.assertEqual(self.record(self.tree), before)

    def test_new_blockers_clear_acceptance(self):
        self.ok("accept", "known")
        self.handback(self.line("blockers"), agent="house:security")
        self.assertIsNone(self.record(self.tree)["accepted"])

    def test_verdict_goes_to_the_named_tree_not_head(self):
        self.write("a.py", "x")
        head = self.commit()
        self.ok("check")
        self.handback(self.line())
        self.assertEqual(self.verdicts(), {"reviewer": "pass"})
        self.assertEqual(self.record(head)["verdicts"], {})

    def light(self):
        self.git("tag", "shipped/2026-01-01-1")
        self.write("a.py", "x")
        self.tree = self.commit()
        self.ok("check", "--light")

    def test_reviewer_scope_full_upgrades_light(self):
        self.light()
        self.handback(self.line(extra=" scope=full"))
        self.assertEqual(self.record(self.tree)["mode"], "full")
        self.assertEqual(self.verdicts(), {"reviewer": "pass"})
        done = self.fails("status", says="qa")
        self.assertIn("security", done.stderr)

    def test_scope_from_other_agents_ignored(self):
        self.light()
        self.handback(self.line(extra=" scope=full"), agent="house:qa")
        self.assertEqual(self.record(self.tree)["mode"], "light")
        self.assertEqual(self.verdicts(), {"qa": "pass"})

    def test_unknown_tree_is_ignored(self):
        records = self.root / ".git" / "house" / "records"
        before = sorted(records.iterdir())
        self.handback(self.line(tree=TREE))
        self.assertEqual(sorted(records.iterdir()), before)
        self.assertEqual(self.verdicts(), {})

    def test_damaged_record_is_left_alone(self):
        path = self.root / ".git" / "house" / "records" / f"{self.tree}.json"
        path.write_text("[]")
        self.handback(self.line())
        self.assertEqual(path.read_text(), "[]")

    def test_other_agent_types_ignored(self):
        for agent in ("Explore", "house:ops", "other:reviewer",
                      "reviewer", "qa", "security", None, 3):
            with self.subTest(agent=agent):
                self.handback(self.line(), agent=agent)
                self.assertEqual(self.verdicts(), {})

    def test_other_events_and_tools_ignored(self):
        common = {"agent_type": "house:reviewer", "cwd": str(self.root),
                  "tool_input": {"message": self.line()},
                  "last_assistant_message": self.line()}
        self.hook({**common, "hook_event_name": "PostToolUse",
                   "tool_name": "Bash"})
        self.hook({**common, "hook_event_name": "Stop"})
        self.assertEqual(self.verdicts(), {})


class HookInputTest(HouseCase):
    def test_bad_stdin_exits_zero(self):
        stop = {"hook_event_name": "SubagentStop", "agent_type": "house:qa",
                "last_assistant_message": PASS}
        for stdin in ("not json", "", "[]", "null", "[" * 100000,
                      json.dumps(stop),
                      json.dumps({**stop, "cwd": "/no/such/folder"}),
                      json.dumps({**stop, "cwd": 3}),
                      json.dumps({"hook_event_name": "PostToolUse",
                                  "tool_name": "SubagentHandback",
                                  "tool_input": "x", "agent_type": "house:qa",
                                  "cwd": str(self.root)})):
            with self.subTest(stdin=stdin[:60]):
                done = self.house("hook", "verdict", stdin=stdin)
                self.assertEqual(
                    (done.returncode, done.stdout, done.stderr), (0, "", ""))

    def test_unknown_hook_exits_zero_with_a_message(self):
        for args in (["hook", "nope"], ["hook"]):
            with self.subTest(args=args):
                done = self.house(*args)
                self.assertEqual((done.returncode, done.stdout), (0, ""))
                self.assertIn("unknown hook", done.stderr)


if __name__ == "__main__":
    unittest.main()
