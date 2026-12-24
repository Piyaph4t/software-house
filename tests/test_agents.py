import unittest

from support import PLUGIN
from test_verdict import TREE, parse

AGENTS = PLUGIN / "agents"
CHECKERS = ("reviewer", "qa", "security")
TOOLS = {
    "reviewer": "tools: Read, Grep, Glob, Bash",
    "qa": ("tools: Read, Grep, Glob, Bash, ToolSearch, "
           "mcp__plugin_playwright_playwright__*, "
           "mcp__plugin_chrome-devtools-mcp_chrome-devtools__*"),
    "security": "tools: Read, Grep, Glob, Bash, WebSearch, WebFetch",
    "ops": "tools: Read, Grep, Glob, Bash",
}


def read(name):
    return (AGENTS / f"{name}.md").read_text(encoding="utf-8")


def frontmatter(name):
    start, head, _ = read(name).split("---\n", 2)
    assert start == "", f"{name}.md does not start with frontmatter"
    return head.splitlines()


class AgentTest(unittest.TestCase):
    def test_frontmatter(self):
        for name, tools in TOOLS.items():
            with self.subTest(agent=name):
                lines = frontmatter(name)
                keys = [line.partition(":")[0] for line in lines]
                self.assertIn(f"name: {name}", lines)
                self.assertIn("description", keys)
                self.assertEqual(
                    [line for line in lines
                     if line.startswith(("tools:", "disallowedTools:"))], [tools])
                for banned in ("model", "hooks", "permissionMode"):
                    self.assertNotIn(banned, keys)

    def test_under_60_lines(self):
        for name in TOOLS:
            with self.subTest(agent=name):
                self.assertLess(len(read(name).splitlines()), 60)

    def test_ops_has_no_verdict(self):
        self.assertNotIn("HOUSE-VERDICT", read("ops"))


def section(name, heading):
    """The lines under a heading, up to the next heading."""
    after = read(name).split(f"\n## {heading}\n", 1)[1]
    return after.split("\n## ", 1)[0].strip()


class RuleTest(unittest.TestCase):
    """Rules that keep a pass from being recorded for unexamined code."""

    def assert_says(self, names, *phrases):
        for name in names:
            text = " ".join(read(name).split())
            for phrase in phrases:
                with self.subTest(agent=name, phrase=phrase):
                    self.assertIn(phrase, text)

    def test_secrets_are_never_quoted(self):
        self.assert_says(TOOLS, "Say where a secret is, never its value.")

    def test_no_verdict_without_an_examination(self):
        self.assert_says(
            CHECKERS,
            "Software that does not start as documented is a `blocker`.",
            "for a reason outside the code (missing toolchain or secret, "
            "unreadable spec, failed `git diff`), say why and write no verdict line.")

    def test_verdict_is_tied_to_the_examined_code(self):
        self.assert_says(
            CHECKERS,
            "`git diff <base> <tree>`",
            "run `house tree` and `git status --porcelain` again",
            "If the tree moved or there are uncommitted changes, "
            "say so and write no verdict line.")

    def test_agents_running_together_do_not_mix_up_servers(self):
        self.assert_says(
            CHECKERS,
            "use a free port the system picks",
            "confirm the process answering is the one you started before you "
            "send it anything",
            "Stop only processes you started.")

    def test_small_fix_without_a_spec(self):
        self.assert_says(
            CHECKERS,
            "the prompt then states what the change is meant to do; "
            "treat that as the spec.")

    def test_qa_stays_off_live_systems(self):
        self.assert_says(
            ["qa"],
            "`git clone <repo root> <temp folder>`",
            "`git -C <temp folder> remote remove origin`",
            "`git -C <temp folder> rev-parse HEAD^{tree}` equals the prompt's tree",
            "A failure caused only by running in a copy is not a blocker: say so.",
            "If it stops the software from running, that is a reason outside "
            "the code: say why and write no verdict line.",
            "locally or in a throwaway copy",
            "Never send requests to, or change anything on, a live or remote system",
            "Never run a command listed in `.house/guarded`.",
            "`bench` is only for hardware you cannot reach.")

    def test_qa_may_download_dependencies(self):
        self.assert_says(
            ["qa"],
            "Downloading the project's dependencies from package registries "
            "into the temp copy is allowed.")
        self.assertNotIn("git archive", read("qa"))

    def test_light_change_that_does_not_qualify_is_still_reviewed(self):
        self.assert_says(
            ["reviewer"],
            "still review all of it",
            "`<result>` reflects your findings",
            "only asks for qa and security as well")

    def test_security_privacy_covers_fetches(self):
        self.assert_says(["security"], "Web searches and fetched URLs name only")

    def test_ops_does_not_rely_on_the_gate(self):
        self.assert_says(
            ["ops"],
            "Do not rely on the gate",
            "`curl -X POST`",
            "run nothing that changes a machine",
            "If `.house/SHIPPING.md`, `status` or `logs` is missing, report that")

    def test_checkers_share_their_text(self):
        for heading in ("Every time", "Findings", "Verdict line"):
            found = {name: [line for line in section(name, heading).split("\n")
                            if not line.startswith("- `<result>`")]
                     for name in CHECKERS}
            with self.subTest(heading=heading):
                self.assertEqual(found["qa"], found["reviewer"])
                self.assertEqual(found["security"], found["reviewer"])


class VerdictExampleTest(unittest.TestCase):
    """The format the checkers are told to write is the one the hook reads."""

    def example(self, name):
        rows = [row for row in read(name).split("\n") if "HOUSE-VERDICT:" in row]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def test_filled_in_example_parses(self):
        results = {"reviewer": ("pass", "blockers"),
                   "qa": ("pass", "blockers", "bench"),
                   "security": ("pass", "blockers")}
        for name in CHECKERS:
            for result in results[name]:
                with self.subTest(agent=name, result=result):
                    line = self.example(name).replace("<result>", result)
                    self.assertEqual(parse(line.replace("<tree>", TREE)),
                                     (result, TREE, False))

    def test_reviewer_scope_suffix_parses(self):
        self.assertIn("` scope=full`", read("reviewer"))
        line = self.example("reviewer").replace("<result>", "pass")
        self.assertEqual(parse(line.replace("<tree>", TREE) + " scope=full"),
                         ("pass", TREE, True))

    def test_unfilled_example_is_no_verdict(self):
        for name in CHECKERS:
            with self.subTest(agent=name):
                self.assertIsNone(parse(self.example(name)))


if __name__ == "__main__":
    unittest.main()
