"""On a Python that is too old, the gate must still stop a release."""
import ast
import json
import subprocess
import sys
import unittest

from support import PLUGIN

BIN = PLUGIN / "bin" / "house"
# Runs bin/house as an old Python would see itself, with house_lib impossible to
# import, as it is there.
AS_OLD = """
import runpy, sys
sys.version_info = (3, 9, 18, "final", 0)
sys.modules["house_lib"] = None
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def old(*args, stdin=""):
    return subprocess.run([sys.executable, "-I", "-c", AS_OLD, str(BIN), *args],
                          input=stdin, capture_output=True, encoding="utf-8")


def event(command):
    return json.dumps({"tool_input": {"command": command}})


class OldPythonTest(unittest.TestCase):
    def test_a_release_or_rollback_is_denied(self):
        for command in (".house/ship", "cd app && .house/rollback", "cd .house && ./ship",
                        "cd .house; bash rollback"):
            with self.subTest(command=command):
                done = old("hook", "command", stdin=event(command))
                self.assertEqual((done.returncode, done.stderr), (0, ""))
                found = json.loads(done.stdout)["hookSpecificOutput"]
                reason = found.pop("permissionDecisionReason")
                self.assertIn("3.10 or later", reason)
                self.assertIn("too old", reason)
                self.assertEqual(found, {"hookEventName": "PreToolUse",
                                         "permissionDecision": "deny"})

    def test_ordinary_commands_and_bad_input_are_left_alone(self):
        for stdin in (event("ls"), event("ls .house"), event("git push origin main"), event(""), event(None), event([".house/ship"]), "",
                      "not json .house/ship", "null", "[]", "{}", '{"tool_input": 3}',
                      "[" * 100000):
            with self.subTest(stdin=stdin[:60]):
                done = old("hook", "command", stdin=stdin)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def test_verdict_hook_does_nothing(self):
        done = old("hook", "verdict", stdin=event(".house/ship"))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def test_other_commands_say_why(self):
        for args in (["status"], ["check"], ["hook"], []):
            with self.subTest(args=args):
                done = old(*args)
                self.assertEqual((done.returncode, done.stdout), (1, ""))
                self.assertRegex(done.stderr, r"\Ahouse: .*3\.10 or later.*\n\Z")

    def test_the_script_parses_on_old_python(self):
        source = BIN.read_text(encoding="utf-8")
        for version in ((3, 6), (3, 7)):
            try:
                tree = ast.parse(source, feature_version=version)
                break
            except ValueError:  # this Python accepts no version that old
                continue
        else:
            self.fail("no old feature_version accepted")
        # ast does not report f-strings, which 3.5 cannot read.
        self.assertFalse([n for n in ast.walk(tree) if isinstance(n, ast.JoinedStr)])


if __name__ == "__main__":
    unittest.main()
