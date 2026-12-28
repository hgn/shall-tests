#!/usr/bin/env python3
"""Tests of run.py, with a small fake program in place of shall."""

import contextlib
import io
import json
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
# as shall outputs them
REQ_A = f"req-{ID_A}"
REQ_B = f"req-{ID_B}"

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
elif command == "terminal":
    columns = os.get_terminal_size(1).columns if os.isatty(1) else 0
    try:
        open("/dev/tty")
        tty = "controlling"
    except OSError:
        tty = "none"
    print(os.isatty(1), columns, os.isatty(0), os.isatty(2), tty)
elif command == "bytes":
    sys.stdout.write("a\\nb")
elif command == "big":
    print("x" * 1000000 + "end")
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


# waits for the lock of the repository, or ignores it
LOCKER = """#!/usr/bin/env python3
import fcntl, subprocess, sys
if sys.argv[1] == "init":
    subprocess.run(["git", "init", "-q"], check=True)
elif sys.argv[1] in ("wait", "commits", "writes"):
    # the last two change the repository first and wait afterwards
    if sys.argv[1] == "commits":
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "early"], check=True)
    if sys.argv[1] == "writes":
        open("early", "w").close()
    with open(".git/shall.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
"""


# asks on the terminal, the arguments say what about
ASKER = """#!/usr/bin/env python3
import os, subprocess, sys, tempfile, time

def ask():
    time.sleep(0.1)
    return input("? ")

kind = sys.argv[1]
if kind == "keys":
    for _ in range(int(sys.argv[2])):
        try:
            print("got", ask())
        except EOFError:
            print("end of input")
        except KeyboardInterrupt:
            print("interrupted")
elif kind == "init":
    subprocess.run(["git", "init", "-q"], check=True)
elif kind == "tty":
    with open("/dev/tty") as tty:
        print(os.isatty(0), os.isatty(1), tty.isatty())
elif kind == "ask":
    for _ in range(int(sys.argv[2])):
        print("got", ask())
elif kind == "edit":
    handle, path = tempfile.mkstemp()
    os.write(handle, b"head\\n<<<<<<< a\\none\\n=======\\ntwo\\n>>>>>>> b\\n")
    while ask() == "e":
        code = subprocess.run(os.environ["GIT_EDITOR"] + " " + path, shell=True).returncode
        text = open(path).read()
        if not code and "<<<<<<<" not in text and ">>>>>>>" not in text:
            print(repr(text))
            sys.exit(0)
    print("kept", path)
    sys.exit(1)
"""


class MatcherTest(unittest.TestCase):
    def check(self, expected, actual, names=None):
        return run.match_json(expected, actual, names or {})

    def mismatch(self, expected, actual, names=None):
        with self.assertRaises(run.StepFailure) as caught:
            self.check(expected, actual, names)
        return str(caught.exception)

    def test_extra_keys_are_ignored_and_names_bound(self):
        names = self.check({"id": "<id A>"}, {"id": REQ_A, "more": 1})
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
        names = self.check(expected, {"errors": [{"id": REQ_A}, {"id": REQ_B}], "first": REQ_B})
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
        message = self.mismatch({"notices": ["<id A>", "<id A>"]}, {"notices": [REQ_A, REQ_B]})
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

    def test_an_output_id_needs_the_prefix_and_is_bound_without_it(self):
        for placeholder in ("<id>", "<id A>"):
            self.mismatch({"a": placeholder}, {"a": ID_A})
            with self.assertRaises(run.StepFailure):
                run.match_stdout(placeholder, ID_A, {})
        self.assertEqual(run.match_stdout("x <id A>", f"x {REQ_A}", {}), {"A": ID_A})
        run.match_stdout("<id A> {A}", f"{REQ_A} {ID_A}", {"A": ID_A})
        message = self.mismatch({"a": "<id A>"}, {"a": REQ_B}, {"A": ID_A})
        self.assertIn(f'expected <id A> = "{REQ_A}" (bound earlier)', message)
        self.check({"a": "req-{A}"}, {"a": REQ_A}, {"A": ID_A})

    def test_a_value_that_looks_like_a_placeholder_stays_literal(self):
        self.mismatch({"a": "{T}"}, {"a": "anything"}, {"T": "<text>"})
        self.check({"a": "{T}"}, {"a": "<text>"}, {"T": "<text>"})

    def test_stdout(self):
        names = run.match_stdout("<commit C>\n", "1" * 40 + "\n", {})
        self.assertEqual(run.match_stdout("at {C}", "at " + "1" * 40, names), names)
        run.match_stdout("<id A> <id A>", f"{REQ_A} {REQ_A}", {})
        for actual in (f"{REQ_A} {REQ_B}", f" {REQ_A} {REQ_A}", f"{REQ_A} {REQ_A}\n\n"):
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
shall = "echo {REQ_A}"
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
        write = '[[step]]\nwrite = "f"\ncontent = "a\\r\\n' + REQ_A + '\\n"\n'
        read = '[[step]]\nfile = "f"\ntext = "a\\r\\n<id A>\\n"\n'
        again = '[[step]]\nfile = "f"\ntext = "a\\r\\nreq-{A}\\n"\n'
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
        listed = [(REQ_A, "active"), (REQ_B, "active"), ("req-" + "j" * 16, "draft")]
        answer = {"requirements": [{"id": i, "status": s} for i, s in listed]}
        self.fake.write_text(
            f"#!/usr/bin/env python3\nimport json\nprint(json.dumps({answer}))\n",
            encoding="utf-8",
        )
        case = self.case('[[step]]\nshall = "x"\n')
        code, out, err = self.main("--coverage", str(self.fake), str(case))
        self.assertEqual((code, out), (0, ID_B + "\n"))
        self.assertIn("1 of 2 active", err)

    def schema(self, schema, common=None):
        """Put a schema and the shared definitions where the runner reads them."""
        root = self.tmp / "requirements"
        for identifier, content in ((ID_A, schema), (run.COMMON_SCHEMA, common or {"$defs": {}})):
            directory = root / "requirements" / identifier
            (directory / "attachments").mkdir(parents=True, exist_ok=True)
            (directory / "attachments" / HASH).write_text(json.dumps(content), encoding="utf-8")
            (directory / "requirement.toml").write_text(
                f'[[content.attachment]]\ntype = "application/json"\nhash = "{HASH}"\n',
                encoding="utf-8",
            )
        patch = mock.patch.object(run, "REQUIREMENTS", root)
        patch.start()
        self.addCleanup(patch.stop)

    def test_schema(self):
        self.schema(
            {
                "type": "object",
                "properties": {"id": {"$ref": "common.json#/$defs/id"}},
                "required": ["id"],
            },
            {"$defs": {"id": {"type": "string", "pattern": "^g+$"}}},
        )
        step = '[[step]]\nshall = """echo \'{}\'"""\nschema = "' + ID_A + '"\n'
        self.assertIsNone(self.run_steps(step.format('{"id": "gg", "more": 1}')))
        for output, message in (
            ('{"id": "gh"}', 'id: "gh" does not match'),
            ('{"id": "g\\\\n"}', "does not match"),
            ("{}", "the key 'id' is missing"),
            ("[]", "not a JSON object"),
            ("x", "not valid JSON"),
        ):
            with self.subTest(output):
                self.assertIn(message, self.run_steps(step.format(output)))

    def test_schema_keywords(self):
        cases = (
            ({"type": ["string", "null"]}, None, 1),
            ({"type": "integer"}, 1.0, True),
            ({"enum": ["a"]}, "a", "b"),
            ({"anyOf": [{"type": "null"}, {"minimum": 2}]}, 2, 1),
            ({"oneOf": [{"required": ["a"]}, {"required": ["b"]}]}, {"a": 1}, {"a": 1, "b": 1}),
            ({"allOf": [{"not": {"required": ["a"]}}]}, {}, {"a": 1}),
            ({"minLength": 1, "maxLength": 2}, "ab", "abc"),
            ({"minItems": 1, "maxItems": 2, "uniqueItems": True}, [1, True], [1, 1]),
            ({"items": {"type": "string"}}, ["a"], [1]),
            ({"dependentRequired": {"a": ["b"]}}, {"b": 1}, {"a": 1}),
            ({"propertyNames": {"pattern": "^x-"}}, {"x-a": 1}, {"a": 1}),
            (
                {"patternProperties": {"^x-": {}}, "additionalProperties": {"type": "null"}},
                {"x-a": 1, "b": None},
                {"b": 1},
            ),
        )
        for schema, good, bad in cases:
            with self.subTest(schema):
                documents = {"": schema}
                run.check_schema(schema, "", documents)
                self.assertEqual(list(run.schema_errors(good, schema, "", documents)), [])
                self.assertNotEqual(list(run.schema_errors(bad, schema, "", documents)), [])

    def test_schema_is_validated_with_the_case(self):
        step = '[[step]]\nshall = "x"\nschema = "{}"\n'
        for schema, identifier, message in (
            ({"const": 1}, ID_A, "unsupported keyword 'const'"),
            ({"properties": {"a": {"format": "x"}}}, ID_A, "unsupported keyword 'format'"),
            ({"type": "number"}, ID_A, "unsupported type"),
            ({"$ref": "other.json#/$defs/a"}, ID_A, "unknown \\$ref"),
            ({}, ID_B, "must be in 'checks'"),
            ({}, "x", "must be a requirement ID"),
        ):
            self.schema(schema)
            with self.subTest(message), self.assertRaisesRegex(run.CaseError, message):
                run.load_case(self.case(step.format(identifier)))

    def test_contains_and_lacks(self):
        step = f'[[step]]\nshall = "echo {REQ_A}"\nstdout = "<id A>"\n'
        step += "[[step]]\nshall = \"echo 'id {A:8} <date>'\"\n"
        good = 'contains = ["{A:8} <date>", "id"]\nlacks = ["<id>"]\n'
        self.assertIsNone(self.run_steps(step + good))
        self.assertIn("does not contain", self.run_steps(step + 'contains = ["{A}"]\n'))
        self.assertIn("lacks: stdout contains", self.run_steps(step + 'lacks = ["{A:4}"]\n'))

    def test_terminal(self):
        steps = '[[step]]\nshall = "terminal"\nstdin = "x"\n{}stdout = "{}"\n'
        self.assertIsNone(
            self.run_steps(steps.format("terminal = true\n", "True 80 False False none"))
        )
        self.assertIsNone(self.run_steps(steps.format("", "False 0 False False none")))
        exact = '[[step]]\nshall = "bytes"\nterminal = true\ncontains = ["a\\nb"]\n'
        self.assertIsNone(self.run_steps(exact + 'lacks = ["\\r"]\n'))
        big = '[[step]]\nshall = "big"\nterminal = true\ncontains = ["end"]\n'
        self.assertIsNone(self.run_steps(big))

    def test_locked(self):
        steps = '[[step]]\nshall = "init"\n[[step]]\nshall = "{}"\nlocked = true\n'
        self.fake = self.tmp / "locker"
        self.fake.write_text(LOCKER, encoding="utf-8")
        self.fake.chmod(0o755)
        with mock.patch.object(run, "LOCKED_WAIT", 0.3):
            self.assertIsNone(self.run_steps(steps.format("wait")))
            self.assertIn("did not wait", self.run_steps(steps.format("barge")))
            self.assertIn("HEAD was", self.run_steps(steps.format("commits")))
            self.assertIn("git status was", self.run_steps(steps.format("writes")))
            report = self.run_steps(steps.format("wait") + "exit = 1\n")
            self.assertIn("expected 1, got 0", report)
        self.assertIn(
            "needs a repository", self.run_steps('[[step]]\nshall = "wait"\nlocked = true\n')
        )

    def test_new_keys_are_validated(self):
        step = '[[step]]\nshall = "x"\n'
        interrupt = step + 'interrupt = "INT"\n'
        invalid = {
            "non-empty list": step + "contains = []\n",
            "list of strings": step + 'lacks = [""]\n',
            "true or false": step + "terminal = 1\n",
            "makes no sense": '[[step]]\ngit = "status"\nlocked = true\n',
            "used before": step + 'contains = ["{A}"]\n',
        }
        for key in ('contains = ["a"]', 'lacks = ["a"]', "terminal = true", "locked = true"):
            invalid[f"and '{key.split()[0]}'"] = f"{interrupt}{key}\n"
        for message, steps in invalid.items():
            with self.subTest(message), self.assertRaisesRegex(run.CaseError, message):
                run.load_case(self.case(steps))

    def dialog(self, command, keys):
        self.fake = self.tmp / "asker"
        self.fake.write_text(ASKER, encoding="utf-8")
        self.fake.chmod(0o755)
        steps = f'[[step]]\nshall = "init"\n[[step]]\nshall = "{command}"\n{keys}'
        with mock.patch.object(run, "QUIET_AFTER_LAST", 0.8):
            return self.run_steps(steps)

    def test_dialog(self):
        self.assertIsNone(
            self.dialog("tty", 'answers = []\ncontains = ["True True True"]\n'),
        )
        answers = 'answers = ["a", "", "b c"]\ncontains = ["got a", "got \\n", "got b c"]\n'
        self.assertIsNone(self.dialog("ask 3", answers))
        for command, keys, message in (
            ("ask 1", 'answers = ["a", "b"]', "answers unused"),
            ("ask 2", 'answers = ["a"]', "still waits for input"),
            ("ask 1", "answers = []", "still waits for input"),
            ("ask 1", 'answers = [{ shall = "nonsense 1" }, "a"]\nexit = 3', "expected 3, got 0"),
        ):
            with self.subTest(message):
                self.assertIn(message, self.dialog(command, keys + "\n"))

    def test_control_keys(self):
        run.restore_signals()
        keys = 'answers = ["\\u0003", "a", "\\u0004", "b"]\n'
        wanted = 'contains = ["interrupted", "got a", "end of input", "got b"]\n'
        self.assertIsNone(self.dialog("keys 4", keys + wanted))
        # the interrupt reaches a program that does not catch it
        self.assertIn(
            "expected 1, got -2", self.dialog("ask 1", 'answers = ["\\u0003"]\nexit = 1\n')
        )

    def test_sort(self):
        first = f'[[step]]\nshall = "echo {REQ_B}"\nstdout = "<id A>"\n'
        second = '[[step]]\nshall = "echo {}"\nstdout = "<id B>"\nsort = ["A", "B"]\n'
        check = f'[[step]]\nshall = "echo \'{{A}} {{B}}\'"\nstdout = "{ID_A} {ID_B}"\n'
        self.assertIsNone(self.run_steps(first + second.format(REQ_A) + check))
        for keys, message in (
            ('sort = ["A"]', "at least two"),
            ('sort = ["A", "A"]', "at least two"),
            ('sort = ["A", "C"]', "bound by then"),
        ):
            with self.subTest(keys), self.assertRaisesRegex(run.CaseError, message):
                run.load_case(self.case(first + keys + "\n"))

    def test_editor(self):
        edited = """answers = ["e", "e", "e"]
editor = [
    { exit = 1 },
    { resolve = "half", append = ">>>>>>> left", conflict = ["one", "two"] },
    { contains = ["half"], resolve = "" },
]
contains = ["head\\\\nhalf"]
"""
        self.assertIsNone(self.dialog("edit", edited))
        kept = 'answers = ["e", "q"]\neditor = [{}]\nkept = true\nexit = 1\n'
        self.assertIsNone(self.dialog("edit", kept))
        for keys, message in (
            ('answers = ["e"]\neditor = [{ conflict = ["head"], resolve = "x" }]', "between"),
            ('answers = ["e", "q"]\neditor = [{}, {}]\nexit = 1', "started 1 times, not 2"),
            ('answers = ["e", "e", "q"]\neditor = [{}]\nexit = 1', "more often"),
            ('answers = ["q"]\nexit = 1', None),
        ):
            with self.subTest(keys):
                report = self.dialog("edit", keys + "\n")
                self.assertIsNone(report) if message is None else self.assertIn(message, report)

    def test_dialog_is_validated(self):
        step = '[[step]]\nshall = "x"\n'
        invalid = {
            "needs 'answers'": step + "editor = [{}]\n",
            "and 'stdin'": step + 'answers = []\nstdin = ""\n',
            "and 'json'": step + "answers = []\njson = '{}'\n",
            "one line of text": step + 'answers = ["a\\nb"]\n',
            "with only 'shall'": step + 'answers = [{ git = "x" }]\n',
            "Ctrl-C or Ctrl-D alone": step + 'answers = ["a\\u0004"]\n',
            "unknown key or wrong type": step + "answers = []\neditor = [{ exit = true }]\n",
            "needs 'editor'": step + "answers = []\nkept = true\n",
            "used before": step + 'answers = ["{A}"]\n',
        }
        for message, steps in invalid.items():
            with self.subTest(message), self.assertRaisesRegex(run.CaseError, message):
                run.load_case(self.case(steps))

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
