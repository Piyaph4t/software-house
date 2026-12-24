"""The skills and the README name only things that exist, and are safe to publish."""
import re
import unittest

from support import PLUGIN

from house_lib.cli import COMMANDS
from house_lib.gate import _REMOTE

NAMES = ("project", "stack", "check", "ship", "incident")
README = PLUGIN.parent / "README.md"

_CODE = re.compile(r"^```.*?^```|`[^`\n]+`", re.DOTALL | re.MULTILINE)
_COMMAND = re.compile(r"(?<![\w./:-])house ([a-z][\w-]*)")
_PART = re.compile(r"\bhouse:([a-z][\w-]*)")


def skill(name):
    return PLUGIN / "skills" / name / "SKILL.md"


def pages():
    return [*map(skill, NAMES), README]


class SkillsTest(unittest.TestCase):
    def test_frontmatter(self):
        for name in NAMES:
            with self.subTest(skill=name):
                text = skill(name).read_text(encoding="utf-8")
                found = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
                self.assertIsNotNone(found, "no frontmatter")
                fields = dict(line.split(": ", 1) for line in found[1].splitlines())
                self.assertEqual(fields.keys(), {"name", "description"})
                self.assertEqual(fields["name"], name)
                self.assertTrue(fields["description"].startswith("Use when"))

    def test_skills_are_under_100_lines(self):
        for name in NAMES:
            with self.subTest(skill=name):
                lines = skill(name).read_text(encoding="utf-8").splitlines()
                self.assertLess(len(lines), 100)

    def test_mentioned_commands_exist(self):
        mentioned = set()
        for page in pages():
            for code in _CODE.findall(page.read_text(encoding="utf-8")):
                for command in _COMMAND.findall(code):
                    mentioned.add(command)
                    with self.subTest(page=str(page.relative_to(PLUGIN.parent)),
                                      command=command):
                        self.assertIn(command, COMMANDS)
        self.assertIn("check", mentioned)

    def test_mentioned_skills_and_agents_exist(self):
        mentioned = set()
        for page in pages():
            for part in _PART.findall(page.read_text(encoding="utf-8")):
                mentioned.add(part)
                if part in NAMES:
                    continue  # a skill; reading pages() proved that it exists
                with self.subTest(page=str(page.relative_to(PLUGIN.parent)),
                                  agent=part):
                    self.assertTrue((PLUGIN / "agents" / f"{part}.md").is_file())
        self.assertLessEqual({"reviewer", "qa", "security", "ops"}, mentioned)

    def test_published_files_hold_no_personal_details(self):
        repo = PLUGIN.parent
        files = [README, *(path for folder in (repo / ".claude-plugin", PLUGIN)
                           for path in sorted(folder.rglob("*"))
                           if path.is_file() and "__pycache__" not in path.parts)]
        for path in files:
            with self.subTest(file=str(path.relative_to(repo))):
                text = path.read_text(encoding="utf-8", errors="replace")
                self.assertNotIn("/home/", text)
                self.assertNotRegex(text, r"[\w.+-]+@[\w-]+\.[\w.-]+")

    def test_remote_prompts_are_not_overstated(self):
        readme = README.read_text(encoding="utf-8")
        prompts, limits = readme.split("## Limits\n")
        for tool in sorted(_REMOTE):
            with self.subTest(tool=tool):
                self.assertIn(f"`{tool}`", prompts)
        for gap in ("`curl`", "`psql`"):
            with self.subTest(gap=gap):
                self.assertIn(gap, limits)
        self.assertIn("run without a prompt", skill("incident").read_text(encoding="utf-8"))

    def test_withdrawn_and_failed_releases_leave_a_note(self):
        for name in ("project", "ship", "incident"):
            with self.subTest(skill=name):
                text = skill(name).read_text(encoding="utf-8")
                self.assertIn("docs/incidents/", text)
                self.assertIn("`Status: open`", text)
        for name in ("ship", "incident"):
            with self.subTest(skill=name):
                text = skill(name).read_text(encoding="utf-8")
                self.assertIn("`Status: resolved`", text)
                self.assertIn("git tag -d", text)

    def test_readme_names_the_python_it_needs(self):
        self.assertIn("Python 3.10 or later, on Linux or macOS", README.read_text(encoding="utf-8"))

    def test_the_limits_of_guarded_pushes_are_said(self):
        for page in (skill("project"), README):
            with self.subTest(page=page.name):
                self.assertIn("Push a feature branch by name, because the `HEAD` lines block "
                              "that spelling on every branch.", page.read_text(encoding="utf-8"))
        limits = README.read_text(encoding="utf-8").split("## Limits\n")[1]
        self.assertRegex(limits, r"the flags in another order, is not stopped.*branch protection "
                                 r"on the server is the sure way")

    def test_house_folder_belongs_at_the_top(self):
        for page in (skill("project"), README):
            with self.subTest(page=page.name):
                self.assertIn("`.house/` belongs at the top of the repo, with one release per repo",
                              page.read_text(encoding="utf-8"))

    def test_the_session_is_opened_in_the_project(self):
        project = skill("project").read_text(encoding="utf-8")
        self.assertRegex(project, r"(?i)stop and ask the owner to open Claude Code there")
        check = skill("check").read_text(encoding="utf-8")
        start, result = check.split("## 3. Start the agents")[1].split("## 4. Read the result")
        self.assertIn("make sure this session was opened inside this project", start)
        row = next(line for line in result.splitlines()
                   if line.startswith("| No verdict from an agent that has finished"))
        for phrase in ("carries the `tree` that `house check` printed",
                       "probably outside the project",
                       "Do not run the agents again", "open Claude Code in the project",
                       "If the tree differs or the line is malformed, run that agent again"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, row)

    def test_old_build_output_is_not_released(self):
        rule = next(line for line in skill("project").read_text(encoding="utf-8").splitlines()
                    if line.startswith("| `ship` |"))
        for phrase in ("Builds from the commit", "clean export",
                       "removing old build output", "never releases a build left from earlier"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, rule)
        self.assertIn("Do not edit anything while the prompt waits or while `ship` runs",
                      skill("ship").read_text(encoding="utf-8"))
        limits = README.read_text(encoding="utf-8").split("## Limits\n")[1]
        self.assertIn("The pass covers the commit", limits)
        self.assertIn("`dist/`", limits)

    def test_readme_says_ship_runs_on_its_own(self):
        self.assertRegex(README.read_text(encoding="utf-8"), r"`\.house/ship`.* on its own")

    def test_merging_cannot_release_unchecked_code(self):
        text = skill("project").read_text(encoding="utf-8")
        for phrase in ("before `house:check`", "`git push origin HEAD:main`",
                       "git merge-base --is-ancestor", "--match-head-commit",
                       '"$(git rev-parse HEAD)"', "`--merge`, `--squash` or `--rebase`",
                       "merge queue", "Read the reason",
                       "Never force"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)

    def test_a_note_does_not_promise_a_light_check(self):
        for name in ("ship", "incident"):
            with self.subTest(skill=name):
                self.assertIn("which can be light if `house:check` allows it for "
                              "what changed since the last release",
                              skill(name).read_text(encoding="utf-8"))

    def test_note_is_committed_after_a_rollback(self):
        text = skill("ship").read_text(encoding="utf-8")
        self.assertRegex(text, r"`\.house/rollback`.* commit the updated note")


if __name__ == "__main__":
    unittest.main()
