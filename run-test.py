#!/usr/bin/env python3
"""Tests of run.py, with a small fake program in place of shall."""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
import run

ID_A = "g" * 16
ID_B = "h" * 16
HASH = "0" * 64
ANCHOR = f"{ID_A}:{HASH}"

FAKE = """#!/usr/bin/env python3
import os, sys, time
command, *args = sys.argv[1:]
if command == "echo":
    print(args[0])
elif command == "cat":
    sys.stdout.write(sys.stdin.read())
elif command == "env":
    print(os.environ.get(args[0], "<unset>"))
elif command == "tty":
    try:
        open("/dev/tty")
        print("terminal")
    except OSError:
        print("none")
elif command == "sleep":
    time.sleep(60)
elif command == "link":
    os.symlink(args[0], args[1])
elif command == "fail":
    print("some output")
    print("some diagnostics", file=sys.stderr)
    sys.exit(3)
"""


class MatcherTest(unittest.TestCase):
    def check(self, expected, actual, names=None):
        return run.match_json(expected, actual, names or {})

    def mismatch(self, expected, actual, names=None):
        with self.assertRaises(run.StepFailure) as caught:
            self.check(expected, actual, names)
        return str(caught.exception)

    def test_extra_keys_are_ignored_and_names_bound(self):
        names = self.check({"id": "<id A>"}, {"id": ID_A, "more": 1})
        self.assertEqual(names, {"A": ID_A})

    def test_path_of_the_difference(self):
        message = self.mismatch(
            {"outdated": [{"status": "draft"}]}, {"outdated": [{"status": "final"}]}
        )
        self.assertEqual(message, 'outdated[0].status: expected "draft", got "final"')

    def test_null_absent_and_booleans(self):
        self.check({"a": None, "b": "<absent>"}, {"a": None})
        self.assertIn("missing", self.mismatch({"a": None}, {}))
        self.assertIn("must be absent", self.mismatch({"a": "<absent>"}, {"a": None}))
        self.mismatch({"a": 1}, {"a": True})
        self.mismatch({"a": False}, {"a": 0})

    def test_lists_are_ordered_and_of_equal_length(self):
        self.mismatch({"ids": [1, 2]}, {"ids": [2, 1]})
        self.mismatch({"errors": [1]}, {"errors": [1, 2]})
        self.mismatch({"new": "<list>"}, {"new": []})

    def test_unordered_matching_backtracks(self):
        # taking the first fit for "<id A>" would leave no entry for {A} further down
        expected = {"errors": [{"id": "<id A>"}, {"id": "<id B>"}], "first": "<id A>"}
        names = self.check(expected, {"errors": [{"id": ID_A}, {"id": ID_B}], "first": ID_B})
        self.assertEqual(names, {"A": ID_B, "B": ID_A})

    def test_unordered_without_assignment(self):
        message = self.mismatch({"notices": ["<id A>", "<id A>"]}, {"notices": [ID_A, ID_B]})
        self.assertIn("no one-to-one assignment", message)

    def test_unordered_names_the_closest_entry(self):
        message = self.mismatch(
            {"errors": [{"code": "history", "n": 1}]}, {"errors": [{"code": "history", "n": 2}]}
        )
        self.assertIn("errors[0].n: expected 1, got 2", message)

    def test_a_value_that_looks_like_a_placeholder_stays_literal(self):
        self.mismatch({"a": "{T}"}, {"a": "anything"}, {"T": "<text>"})
        self.check({"a": "{T}"}, {"a": "<text>"}, {"T": "<text>"})

    def test_stdout(self):
        names = run.match_stdout("<commit C>\n", "1" * 40 + "\n", {})
        self.assertEqual(run.match_stdout("at {C}", "at " + "1" * 40, names), names)
        run.match_stdout("<id A> <id A>", f"{ID_A} {ID_A}", {})
        for actual in (f"{ID_A} {ID_B}", f" {ID_A} {ID_A}", f"{ID_A} {ID_A}\n\n"):
            with self.assertRaises(run.StepFailure):
                run.match_stdout("<id A> <id A>", actual, {})


class CaseTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.fake = self.tmp / "fake"
        self.fake.write_text(FAKE, encoding="utf-8")
        self.fake.chmod(0o755)

    def case(self, steps, head=None):
        path = self.tmp / "case.toml"
        head = head if head is not None else f'description = "d"\nchecks = ["{ANCHOR}"]\n'
        path.write_text(head + steps, encoding="utf-8")
        return path

    def run_steps(self, steps, keep=False):
        return run.run_case(run.load_case(self.case(steps)), self.fake, keep)

    def test_invalid_cases(self):
        step = '[[step]]\nshall = "init"\n'
        invalid = {
            "exactly one of": "[[step]]\nexit = 0\n",
            "found shall, git": step + 'git = "status"\n',
            "unknown key 'exot'": step + "exot = 1\n",
            "makes no sense": '[[step]]\nremove = "a"\nexit = 1\n',
            "cannot both": step + 'json = "{}"\nstdout = ""\n',
            "invalid JSON": step + "json = '{'\n",
            "duplicate key": step + """json = '{"a": 1, "a": 2}'\n""",
            "unknown placeholder": step + """json = '{"a": "<uuid>"}'\n""",
            "used before": '[[step]]\nshall = "show {A}"\n',
            "cannot split": '[[step]]\nshall = "new \'"\n',
            "name A is used as": step + """json = '{"a": "<id A>", "b": "<hash A>"}'\n""",
            "relative path": step + 'in = "/tmp"\n',
            "leaves the case": '[[step]]\nwrite = "../../x"\ncontent = ""\n',
            "needs 'content'": '[[step]]\nwrite = "x"\n',
            "'exit' must be": step + "exit = true\n",
        }
        for message, steps in invalid.items():
            with self.subTest(message), self.assertRaisesRegex(run.CaseError, message):
                run.load_case(self.case(steps))

    def test_malformed_anchor(self):
        head = f'description = "d"\nchecks = ["{ID_A}:abc"]\n'
        with self.assertRaisesRegex(run.CaseError, "malformed anchor"):
            run.load_case(self.case('[[step]]\nshall = "init"\n', head))

    def test_passing_case(self):
        self.assertIsNone(
            self.run_steps(f"""
[[step]]
shall = "echo {ID_A}"
stdout = "<id A>"
[[step]]
shall = "echo '{{\\"id\\": \\"{{A}}\\"}}'"
json = '{{"id": "{{A}}"}}'
[[step]]
shall = "cat"
stdin = "value {{A}}"
stdout = "value {ID_A}"
[[step]]
write = "d/f.toml"
content = "id = '{{A}}'\\nat = 2026-12-25T18:00:00Z\\n"
[[step]]
file = "d/f.toml"
json = '{{"id": "{{A}}", "at": "<date>"}}'
[[step]]
remove = "d"
[[step]]
shall = "env HOME"
in = "."
stdout = "<text>"
[[step]]
shall = "tty"
stdout = "none"
""")
        )

    def test_environment_is_isolated(self):
        with mock.patch.dict("os.environ", {"SHALL_X": "1", "GIT_DIR": "/x", "XDG_Y": "1"}):
            for name in ("SHALL_X", "GIT_DIR", "XDG_Y"):
                steps = f'[[step]]\nshall = "env {name}"\nstdout = "<unset>-"\n'
                self.assertIn('got "<unset>"', self.run_steps(steps))

    def test_failure_report_and_keep(self):
        report = self.run_steps('[[step]]\nshall = "fail"\n', keep=True)
        for part in (
            "step 1 of 1",
            "fake fail",
            "expected 0, got 3",
            "| some output",
            "| some diagnostics",
            "kept: ",
        ):
            self.assertIn(part, report)
        kept = Path(report.split("kept: ")[1])
        self.assertTrue((kept / "work").is_dir())
        run.shutil.rmtree(kept.parent)

    def test_timeout(self):
        with mock.patch.object(run, "TIMEOUT", 0.5):
            self.assertIn("timeout", self.run_steps('[[step]]\nshall = "sleep"\n'))

    def test_symlinks_cannot_leave_the_case_directory(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "f").write_text("keep", encoding="utf-8")
        link = f'[[step]]\nshall = "link {outside} out"\n'
        for step in (
            'write = "out/f"\ncontent = "x"',
            'remove = "out/f"',
            'file = "out/f"\njson = "{}"',
            'shall = "echo"\nin = "work/out"',
            'remove = "out/."',
        ):
            with self.subTest(step):
                self.assertIn("leaves the case", self.run_steps(f"{link}[[step]]\n{step}\n"))
        self.assertIsNone(self.run_steps(f'{link}[[step]]\nremove = "out/"\n'))
        self.assertEqual((outside / "f").read_text(encoding="utf-8"), "keep")

    def test_case_directory_cannot_be_removed(self):
        report = self.run_steps('[[step]]\nremove = "."\nin = "."\n')
        self.assertIn("leaves the case directory", report)

    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        argv = mock.patch.object(sys, "argv", ["run.py", *argv])
        with argv, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return run.main(), out.getvalue(), err.getvalue()

    def test_exit_codes_and_anchors(self):
        case = self.case('[[step]]\nshall = "echo x"\nstdout = "x"\n')
        self.assertEqual(self.main(str(self.fake), str(case))[0], 0)
        self.assertEqual(self.main("--anchors", str(case), str(case))[:2], (0, ANCHOR + "\n"))
        self.case('[[step]]\nshall = "fail"\n')
        self.assertEqual(self.main(str(self.fake), str(case))[0], 1)
        self.case("[[step]]\n")
        code, _, err = self.main(str(self.fake), str(case))
        self.assertEqual(code, 2)
        self.assertIn("invalid case", err)


if __name__ == "__main__":
    unittest.main()
