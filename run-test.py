#!/usr/bin/env python3
"""Tests of run.py, with a small fake program in place of shall."""

import contextlib
import io
import signal
import subprocess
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


# a write command on a real repository, which behaves in one of several ways under a signal
WRITER = """#!/usr/bin/env python3
import os, signal, subprocess, sys, time
from pathlib import Path

def git(*args):
    subprocess.run(["git", *args], check=True, capture_output=True)

def change():
    with open("file", "a") as file:
        file.write("line\\n")
    git("add", "file")
    git("commit", "-q", "-m", "change")

signals = {signal.SIGINT, signal.SIGTERM}
command, kind = sys.argv[1], Path(sys.argv[0]).name
for number in signals:
    signal.signal(number, signal.SIG_IGN if kind == "ignores" else signal.SIG_DFL)
if command == "init":
    git("init", "-q")
    change()
elif command == "new" and kind == "locks":
    lock = Path(".git/refs/heads/other.lock")
    lock.touch()
    time.sleep(0.1)
    change()
    lock.unlink()
elif command == "new" and kind != "idle":
    time.sleep(0.05)
    # the children of git inherit the mask, so the change cannot be cut in half
    signal.pthread_sigmask(signal.SIG_BLOCK, signals)
    change()
    signal.pthread_sigmask(signal.SIG_UNBLOCK, signals)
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

    def test_order_is_free_only_in_the_output_and_its_error(self):
        swapped = [2, 1]
        for key in ("errors", "notices"):
            self.check({key: [1, 2]}, {key: swapped})
            self.check({"error": {key: [1, 2]}}, {"error": {key: swapped}})
            for expected, actual in (
                ({"a": {key: [1, 2]}}, {"a": {key: swapped}}),
                ({"error": {"a": {key: [1, 2]}}}, {"error": {"a": {key: swapped}}}),
                ({"a": {"error": {key: [1, 2]}}}, {"a": {"error": {key: swapped}}}),
            ):
                self.mismatch(expected, actual)
            with self.assertRaises(run.StepFailure):
                run.match_json({key: [1, 2]}, {key: swapped}, {}, output=False)

    def test_lists_inside_unordered_entries_keep_their_order(self):
        for key in ("ids", "terms", "errors"):
            expected = {"errors": [{"code": "c"}, {key: [1, 2]}]}
            self.check(expected, {"errors": [{key: [1, 2]}, {"code": "c"}]})
            message = self.mismatch(expected, {"errors": [{key: [2, 1]}, {"code": "c"}]})
            self.assertIn(f"errors[1].{key}[0]: expected 1, got 2", message)

    def test_unordered_without_assignment(self):
        message = self.mismatch({"notices": ["<id A>", "<id A>"]}, {"notices": [ID_A, ID_B]})
        self.assertIn("no one-to-one assignment", message)

    def test_unordered_names_the_closest_entry(self):
        message = self.mismatch(
            {"errors": [{"code": "history", "n": 1}]}, {"errors": [{"code": "history", "n": 2}]}
        )
        self.assertIn("errors[0].n: expected 1, got 2", message)

    def test_shortened_names(self):
        names = {"A": ID_A, "V": HASH}
        short = ID_A[:8]
        self.check(
            {"a": "{A:8}", "b": "x-{A:1}", "c": "{A:64}"},
            {"a": short, "b": "x-g", "c": ID_A},
            names,
        )
        self.check({"a": "{A}:{V}"}, {"a": f"{ID_A}:{HASH}"}, names)
        self.check({"a": "{A:V}"}, {"a": "{A:V}"}, names)
        run.match_stdout("s-{A:8} <hash>", f"s-{short} {HASH}", names)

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
            "from 1 to 64": step + """json = '{"a": "<id A>"}'\n[[step]]\nshall = "x {A:65}"\n""",
            "length must be": step + 'stdout = "<id A>"\n[[step]]\nwrite = "{A:0}"\ncontent=""\n',
            "{B} is used before": '[[step]]\nshall = "show {B:8}"\n',
            "cannot split": '[[step]]\nshall = "new \'"\n',
            "name A is used as": step + """json = '{"a": "<id A>", "b": "<hash A>"}'\n""",
            "relative path": step + 'in = "/tmp"\n',
            "leaves the case": '[[step]]\nwrite = "../../x"\ncontent = ""\n',
            "needs 'content'": '[[step]]\nwrite = "x"\n',
            "exactly one of 'json'": '[[step]]\nfile = "x"\n',
            "and 'absent'": '[[step]]\nfile = "x"\ntext = ""\nabsent = true\n',
            "can only be true": '[[step]]\nfile = "x"\nabsent = false\n',
            "'text' makes no sense": step + 'text = ""\n',
            "'text' must be a string": '[[step]]\nfile = "x"\ntext = 1\n',
            "in 'text'": '[[step]]\nfile = "x"\ntext = "<uuid>"\n',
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
write = "s-{{A:8}}/f"
content = "{{A:4}}"
[[step]]
file = "s-{ID_A[:8]}/f"
text = "{ID_A[:4]}"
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
            steps = '[[step]]\nshall = "env TMPDIR"\nstdout = "-"\n'
            self.assertRegex(self.run_steps(steps), r"/shall-case-[^/]+/tmp")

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

    def test_file_text_is_exact(self):
        write = '[[step]]\nwrite = "f"\ncontent = "a\\r\\n' + ID_A + '\\n"\n'
        read = '[[step]]\nfile = "f"\ntext = "a\\r\\n<id A>\\n"\n'
        again = '[[step]]\nfile = "f"\ntext = "a\\r\\n{A}\\n"\n'
        self.assertIsNone(self.run_steps(write + read + again))
        for wrong in ("a\\r\\n<id>", "a\\n<id>\\n", "a\\r\\n<id>\\n\\n"):
            with self.subTest(wrong):
                report = self.run_steps(f'{write}[[step]]\nfile = "f"\ntext = "{wrong}"\n')
                self.assertIn("text: expected", report)

    def test_file_absent(self):
        absent = '[[step]]\nfile = "{}"\nabsent = true\n'
        self.assertIsNone(self.run_steps(absent.format("no/such")))
        for target in ("nowhere", "/"):
            with self.subTest(target):
                link = f'[[step]]\nshall = "link {target} x"\n'
                self.assertIn("but it exists", self.run_steps(link + absent.format("x")))
        link = f'[[step]]\nshall = "link {self.tmp} out"\n'
        self.assertIn("leaves the case", self.run_steps(link + absent.format("out/f")))

    def test_case_directory_cannot_be_removed(self):
        report = self.run_steps('[[step]]\nremove = "."\nin = "."\n')
        self.assertIn("leaves the case directory", report)

    def interrupt(self, kind, name, keep=False):
        self.fake = self.tmp / kind
        self.fake.write_text(WRITER, encoding="utf-8")
        self.fake.chmod(0o755)
        steps = (
            '[[step]]\nshall = "init"\n'
            f'[[step]]\nshall = "new"\ninterrupt = "{name}"\n'
            '[[step]]\ngit = "rev-list --count HEAD"\nstdout = "2"\n'
        )
        with mock.patch.object(run, "RUNS", 12):
            return self.run_steps(steps, keep)

    def test_interrupted_command_that_behaves(self):
        for kind in ("clean", "ignores"):
            for name in ("INT", "TERM"):
                with self.subTest(kind=kind, signal=name):
                    self.assertIsNone(self.interrupt(kind, name))

    def test_interrupted_command_that_leaves_a_lock(self):
        for name in ("INT", "TERM"):
            with self.subTest(name):
                report = self.interrupt("locks", name, keep=True)
                for part in (
                    "of 12 interrupted runs",
                    f"SIG{name} after",
                    "lock file left: work/.git/refs/heads/other.lock",
                    f"exit code: -{signal.Signals['SIG' + name].value}",
                ):
                    self.assertIn(part, report)
                kept = Path(report.split("kept: ")[1])
                self.assertTrue((kept / "work/.git/refs/heads/other.lock").is_file())
                run.shutil.rmtree(kept.parent)

    def test_interrupted_command_that_changes_nothing(self):
        self.assertIn("exit code 0, but HEAD did not move", self.interrupt("idle", "INT"))

    def test_interrupt_is_validated(self):
        step = '[[step]]\nshall = "new"\ninterrupt = "INT"\n'
        invalid = {
            '"INT" or "TERM"': '[[step]]\nshall = "new"\ninterrupt = "KILL"\n',
            "and 'exit'": step + "exit = 0\n",
            "and 'json'": step + "json = '{}'\n",
            "and 'stdout'": step + 'stdout = ""\n',
            "makes no sense": '[[step]]\ngit = "status"\ninterrupt = "INT"\n',
        }
        for message, steps in invalid.items():
            with self.subTest(message), self.assertRaisesRegex(run.CaseError, message):
                run.load_case(self.case(steps))

    def test_ignored_signals_are_not_passed_on(self):
        self.fake.write_text(
            "#!/usr/bin/env python3\nimport signal\n"
            "print(signal.getsignal(signal.SIGINT) != signal.SIG_IGN,\n"
            "      signal.getsignal(signal.SIGTERM) == signal.SIG_DFL)\n",
            encoding="utf-8",
        )
        case = self.case('[[step]]\nshall = "x"\nstdout = "True True"\n')

        def ignore():
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)

        done = subprocess.run(
            [sys.executable, run.__file__, str(self.fake), str(case)],
            capture_output=True,
            text=True,
            preexec_fn=ignore,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_coverage(self):
        listed = [(ID_A, "active"), (ID_B, "active"), ("j" * 16, "draft")]
        answer = {"requirements": [{"id": i, "status": s} for i, s in listed]}
        self.fake.write_text(
            f"#!/usr/bin/env python3\nimport json\nprint(json.dumps({answer}))\n",
            encoding="utf-8",
        )
        case = self.case('[[step]]\nshall = "x"\n')
        code, out, err = self.main("--coverage", str(self.fake), str(case))
        self.assertEqual((code, out), (0, ID_B + "\n"))
        self.assertIn("1 of 2 active", err)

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
