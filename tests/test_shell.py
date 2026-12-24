import os
import unittest
from pathlib import Path

from support import HouseCase

from house_lib import shell
from house_lib.shell import split

HERE = Path("/work")


def argvs(command):
    return [simple.argv for simple in split(command, HERE)]


class SplitTest(unittest.TestCase):
    def check(self, table):
        for command, expected in table.items():
            with self.subTest(command=command):
                self.assertEqual(argvs(command), expected)

    def test_separators(self):
        self.check({
            "": [],
            "a 1 && b;c|d || e & f\ng": [["a", "1"], ["b"], ["c"], ["d"], ["e"], ["f"], ["g"]],
            "(a; b)": [["a"], ["b"]],
            "a \\\n  b": [["a", "b"]],
        })

    def test_quoted_operators_are_text(self):
        self.check({
            "echo ';' ssh h": [["echo", ";", "ssh", "h"]],
            'echo "&&" \\| ssh': [["echo", "&&", "|", "ssh"]],
            "echo $'it\\'s; ssh h'": [["echo", "it's; ssh h"]],
            'echo "a\nssh h"': [["echo", "a\nssh h"]],
            "echo '$HOME' '~'": [["echo", "$HOME", "~"]],
        })

    def test_redirections_are_dropped(self):
        self.check({
            "a >x 2>&1 <y b": [["a", "b"]],
            "a &>x; b >>y": [["a"], ["b"]],
            "echo 2": [["echo", "2"]],
        })

    def test_comments(self):
        self.check({
            "# don't ssh h": [],
            "a # b; c\nd": [["a"], ["d"]],
            "a x#y && b": [["a", "x#y"], ["b"]],
        })

    def test_wrappers_and_their_options(self):
        for prefix in ("sudo", "sudo -E", "sudo -u me", "sudo -Eu me --", "sudo --user me",
                       "env -i", "env -u X", "time -p", "nohup", "timeout 5", "timeout -k 1 5s",
                       "timeout --signal=INT 5", "exec", "exec -a n", "command", "nice -n 5",
                       "nice", "builtin", "npx", "npx -y", "npx -p x", "npx --package=x --", "bunx --bun",
                       "npm exec --", "pnpm dlx", "pnpm exec", "yarn dlx -q", "setsid -w", "stdbuf -oL", "stdbuf -o L", "sudo nohup nice"):
            with self.subTest(prefix=prefix):
                self.assertEqual(argvs(prefix + " run x"), [["run", "x"]])

    def test_asking_where_a_command_is_does_not_run_it(self):
        self.check({"command -v ssh": [["command", "-v", "ssh"]],
                    "bash -n x.sh": [["bash", "-n", "x.sh"]]})

    def test_environment(self):
        for command in ("A=1 run", "env A=1 run", "sudo A=1 run", "export A=1; run",
                        "A=1 bash -c run"):
            with self.subTest(command=command):
                self.assertEqual(split(command, HERE)[-1][:3], (["run"], {"A": "1"}, HERE))
        self.assertEqual(split("A=1; run", HERE)[0][:3], (["run"], {}, HERE))

    def test_nested_shells(self):
        self.check({
            "bash -c 'a; b'": [["a"], ["b"]],
            "bash -lc a": [["a"]],
            "bash -euo pipefail -c a": [["a"]],
            "bash -x f.sh 1": [["f.sh", "1"]],
            "source f.sh": [["f.sh"]],
            "eval 'a 1' '&& b'": [["a", "1"], ["b"]],
            "bash <<< 'a 1'": [["a", "1"]],
            "bash -s x <<E\na\nE": [["a"]],
            "bash f.sh <<E\na\nE": [["f.sh"]],
        })

    def test_substitutions(self):
        self.check({
            "x $(a 1)": [["a", "1"], ["x", "$(a 1)"]],
            'x "`a`"': [["a"], ["x", "`a`"]],
            "x <(a) y": [["a"], ["x", "<(a)", "y"]],
            "x '$(a)' \\$b": [["x", "$(a)", "$b"]],
            "x $((1 << 2)) y": [["x", "$((1 << 2))", "y"]],
        })

    def test_heredocs(self):
        self.check({
            "cat <<'E' >f && b\ndon't $(a) (\nE\nc": [["cat"], ["b"], ["c"]],
            "cat <<-E\n\tx\n\tE\nc": [["cat"], ["c"]],
            "cat <<A <<B\n1\nA\n2\nB\nc": [["cat"], ["c"]],
        })
        # Without quotes around the delimiter the shell runs what is inside.
        self.assertIn(["a"], argvs("cat <<E\n$(a)\nE"))

    def test_commit_message_written_the_usual_way(self):
        command = "git commit -m \"$(cat <<'EOF'\nDon't (yet)\n\nssh h\nEOF\n)\" && b"
        self.assertEqual([argv[0] for argv in argvs(command)], ["cat", "git", "b"])

    def test_keywords_and_functions(self):
        self.check({
            "if ! a; then b; else c; fi": [["a"], ["b"], ["c"]],
            "while read h; do a $h; done <f": [["read", "h"], ["a", "$h"]],
            "f() { a; }": [["f"], ["a"]],
        })

    def test_time_function_and_coproc(self):
        self.check({
            "time { a; }; b": [["a"], ["b"]], "time -p if a; then b; fi": [["a"], ["b"]],
            "! time { a 1; }": [["a", "1"]], "time while a; do b; done": [["a"], ["b"]],
            "time function f { a; }": [["function", "f"], ["a"]],
            "function f { a; }; b": [["function", "f"], ["a"], ["b"]],
            "function f() { a; }": [["function", "f"], ["a"]],
            "function f\n{ a; }": [["function", "f"], ["a"]],
            "coproc a 1": [["a", "1"]], "coproc { a; }": [["a"]],
            "coproc N { a; }": [["a"]], "coproc N while a; do b; done": [["a"], ["b"]],
        })

    def test_parameter_expansions(self):
        self.check({
            "x ${y/ #/}; a": [["x", "${y/ #/}"], ["a"]],
            "x ${y//;/ }; a": [["x", "${y//;/ }"], ["a"]],
            "x ${y%%(*}; a": [["x", "${y%%(*}"], ["a"]],
            "x ${y/' }'/ #}; a": [["x", "${y/' }'/ #}"], ["a"]],
            "x ${y:-${z/ #/}}; a": [["x", "${y:-${z/ #/}}"], ["a"]],
            "x ${y/ \\} #/}; a": [["x", "${y/ \\} #/}"], ["a"]],
            'x "${y:-"a #b"}"; a': [["x", '${y:-"a #b"}'], ["a"]],
            'x "${y:-it\'s}"; a': [["x", "${y:-it's}"], ["a"]],
            'x "${y//\'"\'/}"; a': [["x", "${y//'\"'/}"], ["a"]],
            "x ${#y} $# ${y}; a": [["x", "${#y}", "$#", "${y}"], ["a"]],
        })
        self.assertIn(["b", "1"], argvs('x "${y:-$(b 1)}"'))
        self.assertIn(["b", "1"], argvs("x ${y:-`b 1`}"))

    def test_a_case_inside_a_substitution(self):
        self.check({
            "x $(case a in a) b;; esac); c":
                [["case", "a", "in", "a"], ["b"], ["esac"], ["x", "$(case a in a) b;; esac)"], ["c"]],
            "x $({ case a in a) b;; esac; }); c":
                [["case", "a", "in", "a"], ["b"], ["esac"],
                 ["x", "$({ case a in a) b;; esac; })"], ["c"]],
            "x $(echo case); c": [["echo", "case"], ["x", "$(echo case)"], ["c"]],
        })

    def test_quoted_words_in_a_substitution_open_and_close_no_case(self):
        self.check({
            'x $(grep "if case x" f); c': [["grep", "if case x", "f"],
                                         ["x", '$(grep "if case x" f)'], ["c"]],
            """x $(case "$v" in 'a') echo "y) esac";; esac); c""":
                [["case", "$v", "in", "a"], ["echo", "y) esac"], ["esac"],
                 ["x", """$(case "$v" in 'a') echo "y) esac";; esac)"""], ["c"]],
            """x $(case a in "b") echo 'then case';; esac); c""":
                [["case", "a", "in", "b"], ["echo", "then case"], ["esac"],
                 ["x", """$(case a in "b") echo 'then case';; esac)"""], ["c"]],
        })

    def test_a_heredoc_ended_by_the_substitution_around_it(self):
        self.check({"x $(cat <<E\nit's\nE); c": [["cat"], ["x", "$(cat <<E\nit's\nE)"], ["c"]]})

    def test_a_last_backslash_is_text(self):
        self.check({"a; b \\": [["a"], ["b", "\\"]]})

    def test_cd(self):
        home = Path(os.path.expanduser("~"))
        for command, expected in {
            "cd a && x": HERE / "a", "cd a; cd ..; x": HERE, "cd /b && x": Path("/b"),
            "cd 'a b' && x": HERE / "a b", "cd && x": home, "cd ~/a && x": home / "a",
            "cd $HOME/a && x": home / "a", "cd a && cd - && x": HERE,
            "(cd a && y); x": HERE, "bash -c 'cd a'; x": HERE, "y $(cd a); x": HERE,
            "D=a/b; cd \"$D\" && x": HERE / "a/b",
            "command cd a && x": HERE / "a", "builtin cd a && x": HERE / "a",
            "pushd a && x": HERE / "a", "pushd a; pushd b; popd; x": HERE / "a",
            "pushd a; popd; x": HERE, "popd; x": HERE, "pushd a; pushd; x": HERE,
            "(pushd a); popd; x": HERE, "cd a; cd $OLDPWD; x": HERE,
            "D=$(pwd)/b; cd a; cd $D; x": HERE / "b", "cd a; cd `pwd`/b; x": HERE / "a/b",
            "cd $UNKNOWN_FOLDER && x": HERE, "cd $(mktemp -d) && x": HERE,
        }.items():
            with self.subTest(command=command):
                last = split(command, HERE)[-1]
                self.assertEqual((last.argv, last.cwd), (["x"], expected))

    def test_variables(self):
        self.check({
            "D=/a; $D/b": [["/a/b"]],
            '"${PWD}/b"': [["/work/b"]],
            "S='ssh -i k'; $S h": [["ssh", "-i", "k", "h"]],
            "$NOT_SET_ANYWHERE/b": [["$NOT_SET_ANYWHERE/b"]],
        })

    def test_package_runners(self):
        self.check({
            "npx -y wrangler@latest deploy": [["wrangler", "deploy"]],
            "npx @scope/tool@1.2 x": [["@scope/tool", "x"]],
            "npx -c 'a 1 && b'": [["a", "1"], ["b"]],
            "npm install x@1": [["npm", "install", "x@1"]],
        })

    def test_arrays_are_data(self):
        self.check({
            "f=(a 'b c' # d\n e); x ${f[@]}": [["x", "${f[@]}"]],
            "f+=(a); x": [["x"]],
            "declare -a f=(a b); x": [["declare", "-a", "f=(a b)"], ["x"]],
        })
        self.assertIn(["a", "1"], argvs("f=($(a 1) b)"))

    def test_tests_are_not_commands(self):
        self.check({
            "[[ $x =~ ^(a|b)$ && c < d ]] && e":
                [["[[", "$x", "=~", "^", "(", "a", "|", "b", ")", "$", "&&", "c", "<", "d", "]]"],
                 ["e"]],
            "if [[ a || b ]]; then c; fi": [["[[", "a", "||", "b", "]]"], ["c"]],
        })
        self.assertIn(["a"], argvs("[[ $(a) == (b) ]]"))

    def test_long_quoted_strings_are_read_like_short_ones(self):
        long = "y" * 1000
        self.check({
            f"x '{long};\\\"$A'": [["x", f"{long};\\\"$A"]],
            f'A=1; x "{long}\\"$A `a` \\$A \\n"': [["a"], ["x", f'{long}"1 `a` $A \\n']],
            f"f=(\"{long}$(a)\")": [["a"], ["$(a)"]],
            f"bash -c '# {long}\na'": [["a"]],
        })

    def test_unparseable(self):
        for command in ("a 'b", 'a "b', "a $(b", "a `b", "bash -c \"a 'b\"",
                        "X='eval $X'; eval $X", "[[ a"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                split(command, HERE)


class ReadTest(unittest.TestCase):
    """What a shell runs before it finds out that the rest makes no sense."""

    def test_the_complete_lines_before_a_bad_one_are_read(self):
        for command, commands, unread in (
            ("a; b\nc 'x", [["a"], ["b"]], ["c 'x"]),
            ("a\nb \"$(c", [["a"]], ['b "$(c']),
            ("cat <<E\nit's\nE\nb 'x\ny", [["cat"]], ["b 'x\ny"]),
            ("a 'x\nb", [], ["a 'x\nb"]),
            ("bash -c \"a\nb 'x\"; c", [["a"], ["c"]], ["b 'x"]),
            ("a; b", [["a"], ["b"]], []),
            # What is inside these is only looked at when they are reached.
            ("a; x `b\nc 'd`", [["a"], ["b"], ["x", "`b\nc 'd`"]], ["c 'd"]),
            ("x `[[ a`; b", [["x", "`[[ a`"], ["b"]], ["`[[ a`"]),
            ("a; cat <<E\n$(b) $(c\nE\nd", [["a"], ["b"], ["$(b)"], ["cat"], ["d"]], []),
        ):
            with self.subTest(command=command):
                found = shell.read(command, HERE)
                self.assertEqual([simple.argv for simple in found.simples], commands)
                self.assertEqual(found.unread, unread)

    def test_a_folder_change_counts_for_the_next_line(self):
        self.assertEqual(shell.read("cd a\nb\nc 'x", HERE).simples[-1].cwd, HERE / "a")


class OrderTest(unittest.TestCase):
    """What is said about a command besides its words."""

    def field(self, name, command):
        return [getattr(simple, name) for simple in split(command, HERE)]

    def test_writes(self):
        for command, expected in {
            "a > f; b < f; c 2>&1; d >/dev/null; e >&-": [True, False, False, False, False],
            "a > $F": [True], "> f": [True], "(a; b) > f": [False, True],
            "bash -c 'a' > f; b": [True, False],
        }.items():
            with self.subTest(command=command):
                self.assertEqual(self.field("writes", command), expected)

    def test_direct(self):
        self.assertEqual(self.field("direct", "a; bash b; npx c; . d; bash -c e"),
                         [True, False, False, False, True])

    def test_overlaps(self):
        for command, expected in {
            "a; b | c": [None, None, None], "a & b": [1, None], "a; b | c & d": [None, 3, 3, None],
            "a && b || c": [None] * 3, "a |& b": [None, None],
            "a; while b; do c; done; d": [None, 1, 1, None], "(a; b) & c": [2, 2, None],
            "a; coproc b; c": [None, 2, None], "(coproc a); b": [1, None],
            "coproc { a; b; }; c": [2, 2, None], "a <(b) >(c)": [0, 1, None],
        }.items():
            with self.subTest(command=command):
                self.assertEqual(self.field("overlaps", command), expected)


class NothingRunsTest(HouseCase):
    def test_nothing_is_run(self):
        split("touch a; echo $(touch b) `touch c`; bash -c 'touch d'; eval touch e\n"
              "bash <<E\ntouch f\nE", self.root)
        self.assertEqual([p.name for p in self.root.iterdir()], [".git"])


if __name__ == "__main__":
    unittest.main()
