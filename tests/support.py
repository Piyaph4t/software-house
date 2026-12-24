"""Shared helper: a throwaway git repo and a way to run the real `house`."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN = Path(__file__).resolve().parent.parent / "house"
sys.path.insert(0, str(PLUGIN / "lib"))


class HouseCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="house ทดสอบ ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

        # Patched in this process so that in-process calls and subprocesses
        # both ignore the machine's git configuration.
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for name in [n for n in os.environ if n.startswith("GIT_")]:
            del os.environ[name]
        os.environ.update(
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_SYSTEM=os.devnull,
            GIT_AUTHOR_NAME="test",
            GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_NAME="test",
            GIT_COMMITTER_EMAIL="test@example.invalid",
        )
        self.git("init", "-q")

    def git(self, *args):
        done = subprocess.run(
            ["git", *args], cwd=self.root, check=True,
            capture_output=True, encoding="utf-8",
        )
        return done.stdout.strip()

    def write(self, rel, text, exe=False):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if exe:
            path.chmod(0o755)

    def commit(self, msg="x"):
        """Commit everything and return the new tree."""
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", msg)
        return self.git("rev-parse", "HEAD^{tree}")

    def house(self, *args, stdin="", cwd=None):
        return subprocess.run(
            [str(PLUGIN / "bin" / "house"), *args], cwd=cwd or self.root,
            input=stdin, capture_output=True, encoding="utf-8",
        )
