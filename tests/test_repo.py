import json
import os
import tempfile
import unittest
from pathlib import Path

from support import HouseCase

from house_lib.repo import (
    docs_only, find_repo, head_tree, is_dirty, is_house, last_shipped,
)


class RepoTest(HouseCase):
    def test_not_a_repo(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(find_repo(Path(d)))
            p = self.house("tree", cwd=d)
            self.assertEqual(p.returncode, 1)
            self.assertIn("not a git repository", p.stderr)
            self.assertNotIn("Traceback", p.stderr)

    def test_missing_folder_is_not_a_repo(self):
        self.assertIsNone(find_repo(self.root / "nowhere"))

    def test_no_commits(self):
        self.assertIsNone(head_tree(find_repo(self.root)))
        p = self.house("tree")
        self.assertEqual(p.returncode, 1)
        self.assertIn("no commits", p.stderr)

    def test_found_from_subfolder(self):
        self.write("src/a.py", "a"); self.commit()
        self.assertEqual(find_repo(self.root / "src").root, self.root.resolve())

    def test_worktrees_share_the_common_dir(self):
        self.commit()
        with tempfile.TemporaryDirectory() as d:
            other = Path(d) / "wt"
            self.git("worktree", "add", "-q", str(other))
            linked = find_repo(other)
            self.assertEqual(linked.root, other.resolve())
            self.assertEqual(linked.common_dir, find_repo(self.root).common_dir)

    def test_is_house_needs_a_directory(self):
        self.assertFalse(is_house(find_repo(self.root)))
        self.write(".house", "")
        self.assertFalse(is_house(find_repo(self.root)))
        (self.root / ".house").unlink()
        (self.root / ".house").mkdir()
        self.assertTrue(is_house(find_repo(self.root)))

    def test_untracked_counts_as_dirty(self):
        self.write("a", "1"); self.commit()
        self.assertFalse(is_dirty(find_repo(self.root)))
        self.write("b", "2")
        self.assertTrue(is_dirty(find_repo(self.root)))

    def test_untracked_counts_even_if_git_is_told_to_hide_it(self):
        self.commit()
        self.git("config", "status.showUntrackedFiles", "no")
        self.write("b", "2")
        self.assertTrue(is_dirty(find_repo(self.root)))

    def test_asking_leaves_the_index_alone(self):
        self.write("a", "x")
        self.commit()
        os.utime(self.root / "a", (1000, 1000))  # a plain git status would note this
        index = self.root / ".git" / "index"
        before = index.read_bytes()
        self.assertFalse(is_dirty(find_repo(self.root)))
        self.assertEqual(index.read_bytes(), before)

    def test_submodules_told_to_hide_changes_still_count(self):
        self.git("init", "-q", "lib")
        self.write("lib/a", "x")
        self.git("-C", "lib", "add", "a")
        self.git("-C", "lib", "commit", "-q", "-m", "x")
        self.git("-c", "protocol.file.allow=always", "submodule", "--quiet", "add", "./lib", "lib")
        for ignore in ("dirty", "all"):
            self.git("config", "-f", ".gitmodules", "submodule.lib.ignore", ignore)
            self.git("config", "submodule.lib.ignore", ignore)
            self.git("add", "--force", "lib")
            self.commit()
            with self.subTest(ignore=ignore):
                self.assertFalse(is_dirty(find_repo(self.root)))
                self.write("lib/a", ignore)
                self.assertTrue(is_dirty(find_repo(self.root)), "edit inside")
                self.git("-C", "lib", "commit", "-qam", "y")
                self.assertTrue(is_dirty(find_repo(self.root)), "new commit")
            self.git("-C", "lib", "reset", "-q", "--hard", "HEAD~")

    def test_last_shipped(self):
        self.commit()
        self.assertIsNone(last_shipped(find_repo(self.root)))
        self.git("tag", "shipped/1")
        self.commit()
        self.git("tag", "shipped/2")
        self.git("tag", "v9")
        self.commit()
        self.assertEqual(last_shipped(find_repo(self.root)), "shipped/2")

    def test_docs_only(self):
        self.write("a.py", "1"); one = self.commit()
        self.write("docs/ภาษาไทย.md", "x"); self.write("README.md", "x"); two = self.commit()
        self.write("a.py", "2"); three = self.commit()
        r = find_repo(self.root)
        self.assertTrue(docs_only(r, one, two))
        self.assertFalse(docs_only(r, one, three))

    def test_readme_below_the_root_is_not_docs(self):
        one = self.commit()
        self.write("src/README.md", "x"); two = self.commit()
        self.assertFalse(docs_only(find_repo(self.root), one, two))

    def test_only_plain_readme_names_are_docs(self):
        r = find_repo(self.root)
        one = self.commit()
        for name in ("README", "README.md", "ReadMe.RST", "readme.txt"):
            self.write(name, "x")
        docs = self.commit()
        self.assertTrue(docs_only(r, one, docs))
        for name in ("README.py", "README_setup.py", "README.md.sh", "READMEs"):
            with self.subTest(name=name):
                self.write(name, "x")
                self.assertFalse(docs_only(r, docs, self.commit()))
                (self.root / name).unlink()
                docs = self.commit()

    def test_missing_tree_is_not_docs_only(self):
        tree = self.commit()
        self.assertFalse(docs_only(find_repo(self.root), "0" * 40, tree))

    def test_moving_code_into_docs_is_not_docs_only(self):
        self.write("a.py", "1\n" * 50); one = self.commit()
        (self.root / "docs").mkdir(); (self.root / "a.py").rename(self.root / "docs/a.py")
        self.assertFalse(docs_only(find_repo(self.root), one, self.commit()))

    def test_docs_can_be_declared_part_of_the_product(self):
        self.write(".house/docs-are-product", ""); one = self.commit()
        self.write("docs/x.md", "x"); two = self.commit()
        self.assertFalse(docs_only(find_repo(self.root), one, two))


class CommandTest(HouseCase):
    def test_tree(self):
        tree = self.commit()
        p = self.house("tree")
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, tree + "\n", ""))

    def test_where(self):
        self.write(".house/ship", "", exe=True)
        self.write(".house/check", "", exe=True)
        tree = self.commit()
        self.git("tag", "shipped/1")
        p = self.house("where")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout), {
            "root": str(self.root.resolve()), "house": True,
            "files": ["check", "ship"], "tree": tree, "dirty": False,
            "last_shipped": "shipped/1",
        })

    def test_where_in_an_empty_repo(self):
        p = self.house("where")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout), {
            "root": str(self.root.resolve()), "house": False, "files": [],
            "tree": None, "dirty": False, "last_shipped": None,
        })

    def test_unknown_or_missing_command(self):
        for args in (["nope"], []):
            p = self.house(*args)
            self.assertEqual(p.returncode, 1)
            self.assertEqual(len(p.stderr.splitlines()), 1, p.stderr)
            self.assertIn("tree, where", p.stderr)

    def test_git_failure_is_one_line(self):
        self.commit()
        (self.root / ".git" / "index").write_bytes(b"garbage")
        p = self.house("where")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(len(p.stderr.splitlines()), 1, p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_project_files_are_never_imported(self):
        self.write("json.py", "raise SystemExit('imported from project')")
        self.commit()
        os.environ["PYTHONPATH"] = str(self.root)
        p = self.house("where")
        self.assertEqual(p.returncode, 0, p.stderr)


if __name__ == "__main__":
    unittest.main()
