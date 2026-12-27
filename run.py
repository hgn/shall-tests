#!/usr/bin/env python3
"""Run the language independent test cases of shall, see README.md for the case format."""

import argparse
import datetime
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TIMEOUT = 30
SIGNALS = {"INT": signal.SIGINT, "TERM": signal.SIGTERM}
# interrupted runs per step: a command of 100 ms takes about 10 s for all of them
RUNS = 40
ACTIONS = ("shall", "git", "write", "remove", "file")
# the keys each kind of step accepts in addition to its action and "in"
OPTIONS = {
    "shall": {"exit", "json", "stdout", "stdin", "env", "interrupt"},
    "git": {"exit", "stdout", "stdin", "env"},
    "write": {"content", "append"},
    "remove": set(),
    "file": {"json", "text", "absent"},
}
FORMS = {
    "id": r"[ghjkmnpqrstvwxyz]{16}",
    "hash": r"[0-9a-f]{64}",
    "commit": r"(?:[0-9a-f]{64}|[0-9a-f]{40})",
    "date": r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ",
    "text": r".+",
}
ANCHOR = re.compile(f"{FORMS['id']}:{FORMS['hash']}")
# names start with a capital so that git syntax such as HEAD^{commit} stays literal
NAME = r"[A-Z][A-Za-z0-9]*"
# {A} is the whole value, {A:8} its first 8 characters
USE = re.compile(rf"\{{({NAME})(?::([0-9]+))?\}}")
# in stdout only these words make "<...>" a placeholder, "<test@example.org>" stays text
TOKEN = re.compile(r"(<(?:id|hash|commit|date|text|list|absent)(?: [^<>]*)?>)")
PLACEHOLDER = re.compile(rf"<(id|hash|commit|date|text)(?: ({NAME}))?>")
UNORDERED = ("errors", "notices")

running = set()
running_lock = threading.Lock()
stopping = threading.Event()


class CaseError(Exception):
    """A case file that must not be run."""


class StepFailure(Exception):
    """A step that did not do what the case expects."""


class Literal(str):
    """A string with substituted values, never to be read as a placeholder."""


class AnyOrder(list):
    """An expected list whose entries may appear in any order."""


# names and substitution


def substitute(text, names):
    return USE.sub(lambda m: names[m[1]][: int(m[2]) if m[2] else None], text)


def substitute_value(value, names):
    if isinstance(value, str):
        return Literal(substitute(value, names)) if USE.search(value) else value
    if isinstance(value, list):
        return [substitute_value(item, names) for item in value]
    if isinstance(value, dict):
        return {substitute(k, names): substitute_value(v, names) for k, v in value.items()}
    return value


# matching


def parse_placeholder(value):
    if isinstance(value, Literal) or not isinstance(value, str):
        return None
    return PLACEHOLDER.fullmatch(value)


def show(value):
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 300 else text[:297] + "..."


def join_path(path, key):
    if isinstance(key, int):
        return f"{path}[{key}]"
    if not re.fullmatch(r"[\w-]+", key):
        return f"{path}[{show(key)}]"
    return f"{path}.{key}" if path else key


def same_scalar(expected, actual):
    number = (int, float)
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected is actual
    if isinstance(expected, number):
        return isinstance(actual, number) and expected == actual
    if isinstance(expected, str):
        return isinstance(actual, str) and expected == actual
    return expected is None and actual is None


def free_order(expected):
    """Mark the lists of an output whose order is free: at the top level and inside "error"."""
    if not isinstance(expected, dict):
        return expected
    marked = {
        k: AnyOrder(v) if k in UNORDERED and isinstance(v, list) else v for k, v in expected.items()
    }
    if isinstance(error := marked.get("error"), dict):
        marked["error"] = {
            k: AnyOrder(v) if k in UNORDERED and isinstance(v, list) else v
            for k, v in error.items()
        }
    return marked


def solve(expected, actual, names):
    """Yield every set of names under which actual satisfies expected.

    There can be several because the order of some lists is free, and a later value may only fit
    one of the possible assignments.
    """
    if isinstance(expected, dict):
        if isinstance(actual, dict):
            yield from solve_members(list(expected.items()), actual, names)
    elif isinstance(expected, list):
        if not isinstance(actual, list) or len(expected) != len(actual):
            return
        if isinstance(expected, AnyOrder):
            yield from solve_unordered(expected, actual, names)
        else:
            yield from solve_members(list(enumerate(expected)), actual, names)
    elif expected == "<list>" and not isinstance(expected, Literal):
        if isinstance(actual, list) and actual:
            yield names
    elif found := parse_placeholder(expected):
        kind, name = found.groups()
        if isinstance(actual, str) and re.fullmatch(FORMS[kind], actual, re.DOTALL):
            if name is None:
                yield names
            elif name not in names:
                yield {**names, name: actual}
            elif names[name] == actual:
                yield names
    elif same_scalar(expected, actual):
        yield names


def solve_members(members, actual, names):
    if not members:
        yield names
        return
    (key, expected), rest = members[0], members[1:]
    present = isinstance(key, int) or key in actual
    if expected == "<absent>" and not isinstance(expected, Literal):
        if not present:
            yield from solve_members(rest, actual, names)
    elif present:
        for bound in solve(expected, actual[key], names):
            yield from solve_members(rest, actual, bound)


def solve_unordered(expected, actual, names):
    seen = set()

    def walk(index, used, names):
        state = (index, used, tuple(sorted(names.items())))
        if state in seen:
            return
        seen.add(state)
        if index == len(expected):
            yield names
            return
        for other in range(len(actual)):
            if other not in used:
                for bound in solve(expected[index], actual[other], names):
                    yield from walk(index + 1, used | {other}, bound)

    # without this an entry that fits nowhere makes the search try every permutation
    if all(any(next(solve(e, a, names), None) is not None for a in actual) for e in expected):
        yield from walk(0, frozenset(), names)


def explain(expected, actual, names, path=""):
    """Describe the first difference of a pair for which solve() yields nothing."""
    where = path or "(top level)"
    if isinstance(expected, (dict, list)):
        wanted = dict if isinstance(expected, dict) else list
        if not isinstance(actual, wanted):
            kind = "an object" if wanted is dict else "a list"
            return f"{where}: expected {kind}, got {show(actual)}"
        if isinstance(expected, list) and len(expected) != len(actual):
            return (
                f"{where}: expected {len(expected)} entries, got {len(actual)}\n"
                f"expected: {show(expected)}\nactual: {show(actual)}"
            )
        if isinstance(expected, AnyOrder):
            return explain_unordered(expected, actual, names, path)
        members = expected.items() if isinstance(expected, dict) else enumerate(expected)
        states = [names]
        for child, value in members:
            below = join_path(path, child)
            found = [
                bound
                for state in states
                for bound in solve_members([(child, value)], actual, state)
            ]
            if found:
                states = list({tuple(sorted(s.items())): s for s in found}.values())
                continue
            if value == "<absent>" and not isinstance(value, Literal):
                return f"{below}: the key must be absent, got {show(actual[child])}"
            if isinstance(expected, dict) and child not in actual:
                return f"{below}: expected {show(value)}, but the key is missing"
            return explain(value, actual[child], states[0], below)
        return f"{where}: no difference found"
    found = parse_placeholder(expected)
    if found and found[2] in names:
        return (
            f"{where}: expected {expected} = {show(names[found[2]])} (bound earlier), "
            f"got {show(actual)}"
        )
    return f"{where}: expected {show(expected)}, got {show(actual)}"


def closeness(expected, actual, names):
    if isinstance(expected, dict) and isinstance(actual, dict):
        return sum(
            next(solve_members([pair], actual, names), None) is not None
            for pair in expected.items()
        )
    return 0


def explain_unordered(expected, actual, names, path):
    for index, entry in enumerate(expected):
        if all(next(solve(entry, other, names), None) is None for other in actual):
            best = max(range(len(actual)), key=lambda i: closeness(entry, actual[i], names))
            detail = explain(entry, actual[best], names, join_path(path, index))
            return (
                f"{path}: no entry matches expected entry {index}, order does not matter here\n"
                f"closest is actual entry {best}: {detail}"
            )
    return (
        f"{path}: every expected entry matches some actual entry, but there is no one-to-one "
        f"assignment with consistent names\nexpected: {show(expected)}\nactual: {show(actual)}"
    )


def match_json(expected, actual, names, output=True):
    """Return the names after matching, or raise StepFailure with the path that differs.

    Only the output of a program has lists in free order, a file does not.
    """
    expected = substitute_value(expected, names)
    if output:
        expected = free_order(expected)
    bound = next(solve(expected, actual, names), None)
    if bound is None:
        raise StepFailure(explain(expected, actual, names))
    return bound


def match_text(expected, actual, names, label):
    pattern = []
    groups = set()
    wanted = []
    for part in TOKEN.split(expected):
        if found := PLACEHOLDER.fullmatch(part):
            kind, name = found.groups()
            wanted.append(part)
            if name in names:
                pattern.append(re.escape(names[name]))
            elif name in groups:
                pattern.append(f"(?P={name})")
            elif name:
                groups.add(name)
                pattern.append(f"(?P<{name}>{FORMS[kind]})")
            else:
                pattern.append(f"(?:{FORMS[kind]})")
        else:
            literal = substitute(part, names)
            wanted.append(literal)
            pattern.append(re.escape(literal))
    found = re.fullmatch("".join(pattern), actual)
    if not found:
        known = [f"{{{n}}} = {names[n]}" for n in sorted(names) if f" {n}>" in expected]
        note = f"\nbound earlier: {', '.join(known)}" if known else ""
        # not shortened as in show(): the difference may be anywhere in a long text
        wanted, got = (json.dumps(t, ensure_ascii=False) for t in ("".join(wanted), actual))
        raise StepFailure(f"{label}: expected {wanted}, got {got}{note}")
    return {**names, **found.groupdict()}


def match_stdout(expected, actual, names):
    """Like match_text(), but one trailing line break does not count."""
    return match_text(expected.removesuffix("\n"), actual.removesuffix("\n"), names, "stdout")


# loading and validation


def parse_json(text):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            keys = [key for key, _ in pairs]
            raise ValueError(f"duplicate key {min(k for k in result if keys.count(k) > 1)!r}")
        return result

    def no_constant(word):
        raise ValueError(f"{word} is not JSON")

    return json.loads(text, object_pairs_hook=unique, parse_constant=no_constant)


def check_name(name, kind, kinds):
    if name and kinds.setdefault(name, kind) != kind:
        raise CaseError(f"name {name} is used as <{kinds[name]}> and as <{kind}>")


def check_expected(value, kinds, in_object=False):
    """Check the placeholders of expected JSON and return the names it binds."""
    names = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if re.fullmatch(r"<[^<>]*>", key):
                raise CaseError(f"placeholder {key!r} cannot be used as a key")
            names |= check_expected(child, kinds, in_object=True)
    elif isinstance(value, list):
        for child in value:
            names |= check_expected(child, kinds)
    elif isinstance(value, str) and re.fullmatch(r"<[^<>]*>", value):
        if value == "<absent>":
            if not in_object:
                raise CaseError('"<absent>" is only possible as the value of a key')
        elif found := PLACEHOLDER.fullmatch(value):
            check_name(found[2], found[1], kinds)
            names |= {found[2]} - {None}
        elif value != "<list>":
            raise CaseError(f"unknown placeholder {value!r}")
    return names


def check_text(text, kinds, key):
    names = set()
    bare = text.removesuffix("\n")
    if re.fullmatch(r"<[^<>]*>", bare) and not PLACEHOLDER.fullmatch(bare):
        raise CaseError(f"unknown placeholder {bare!r} in {key!r}")
    for token in TOKEN.findall(text):
        found = PLACEHOLDER.fullmatch(token)
        if not found:
            raise CaseError(f"unknown placeholder {token!r} in {key!r}")
        check_name(found[2], found[1], kinds)
        names |= {found[2]} - {None}
    return names


def strings_of(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for child in value:
            yield from strings_of(child)
    elif isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from strings_of(child)


def split_command(text):
    try:
        return shlex.split(text)
    except ValueError as error:
        raise CaseError(f"cannot split {text!r} as a shell would: {error}") from None


def check_relative(path, what):
    if not path or "\0" in path or os.path.isabs(path):
        raise CaseError(f"{what} must be a relative path, got {path!r}")


def check_step(step, bound, kinds):
    if not isinstance(step, dict):
        raise CaseError("a step must be a table")
    actions = [key for key in ACTIONS if key in step]
    if len(actions) != 1:
        found = ", ".join(actions) or "none"
        raise CaseError(f"a step needs exactly one of {', '.join(ACTIONS)}, found {found}")
    action = actions[0]
    if unknown := sorted(set(step) - set().union(*OPTIONS.values(), ACTIONS, {"in"})):
        raise CaseError(f"unknown key {unknown[0]!r}")
    if misplaced := sorted(set(step) - OPTIONS[action] - {action, "in"}):
        raise CaseError(f"key {misplaced[0]!r} makes no sense for a {action!r} step")
    for key in (action, "in", "json", "stdout", "stdin", "content", "text"):
        if key in step and not isinstance(step[key], str):
            raise CaseError(f"{key!r} must be a string")
    if "exit" in step and (type(step["exit"]) is not int or not 0 <= step["exit"] <= 255):
        raise CaseError("'exit' must be an integer from 0 to 255")
    if "append" in step and not isinstance(step["append"], bool):
        raise CaseError("'append' must be true or false")
    env = step.get("env", {})
    if not isinstance(env, dict) or not all(
        isinstance(v, str) and k and "=" not in k and "\0" not in k + v for k, v in env.items()
    ):
        raise CaseError("'env' must be a table of strings")
    if action == "write" and "content" not in step:
        raise CaseError("a 'write' step needs 'content'")
    if action == "file" and len(OPTIONS["file"] & set(step)) != 1:
        raise CaseError("a 'file' step needs exactly one of 'json', 'text' and 'absent'")
    if "absent" in step and step["absent"] is not True:
        raise CaseError("'absent' can only be true")
    if "json" in step and "stdout" in step:
        raise CaseError("'json' and 'stdout' cannot both be given")
    if "interrupt" in step:
        if step["interrupt"] not in list(SIGNALS):
            raise CaseError('\'interrupt\' must be "INT" or "TERM"')
        if excluded := sorted({"exit", "json", "stdout"} & set(step)):
            raise CaseError(f"'interrupt' and {excluded[0]!r} cannot both be given")

    step = dict(step)
    if "json" in step:
        try:
            step["json"] = parse_json(step["json"])
        except ValueError as error:
            raise CaseError(f"invalid JSON in 'json': {error}") from None
    used = [step[action], step.get("in", ""), step.get("content", ""), step.get("stdin", "")]
    used += [
        step.get("stdout", ""),
        step.get("text", ""),
        *strings_of(step.get("json")),
        *env.values(),
    ]
    for name, length in sorted({use for text in used for use in USE.findall(text)}):
        if length and not 1 <= int(length) <= 64:
            raise CaseError(f"{{{name}:{length}}}: the length must be from 1 to 64")
        if name not in bound:
            raise CaseError(f"{{{name}}} is used before a placeholder of an earlier step binds it")

    if action in ("shall", "git"):
        args = split_command(step[action])
        if action == "git" and not args:
            raise CaseError("'git' needs arguments")
    else:
        check_relative(step[action], f"{action!r}")
    check_relative(step.get("in", "work"), "'in'")
    # names can hold anything, so only literal paths are decidable here, the rest at run time
    if not USE.search(step.get("in", "")):
        base = step.get("in", "work")
        paths = [("'in'", base)]
        if action in ("write", "remove", "file") and not USE.search(step[action]):
            paths.append((f"{action!r}", os.path.join(base, step[action])))
        for what, path in paths:
            if os.path.normpath(path).split(os.sep)[0] == "..":
                raise CaseError(f"{what} leaves the case directory: {path!r}")

    if "json" in step:
        bound |= check_expected(step["json"], kinds)
    for key in ("stdout", "text"):
        if key in step:
            bound |= check_text(step[key], kinds, key)
    return step


def load_case(path):
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise CaseError(str(error)) from None
    if unknown := sorted(set(data) - {"description", "checks", "step"}):
        raise CaseError(f"unknown key {unknown[0]!r}")
    if not isinstance(data.get("description"), str) or not data["description"]:
        raise CaseError("'description' must be a non-empty string")
    checks = data.get("checks")
    if not isinstance(checks, list) or not checks:
        raise CaseError("'checks' must be a non-empty list of anchors")
    for anchor in checks:
        if not isinstance(anchor, str) or not ANCHOR.fullmatch(anchor):
            raise CaseError(f"malformed anchor in 'checks': {anchor!r}")
    if not isinstance(data.get("step"), list) or not data["step"]:
        raise CaseError("at least one [[step]] is needed")
    bound, kinds, steps = set(), {}, []
    for number, step in enumerate(data["step"], 1):
        try:
            steps.append(check_step(step, bound, kinds))
        except CaseError as error:
            raise CaseError(f"step {number}: {error}") from None
    return {"path": path, "checks": checks, "steps": steps}


def find_cases(paths):
    files = {}
    for path in paths:
        if path.is_dir():
            found = sorted(path.rglob("*.toml"))
            if not found:
                raise CaseError(f"{path}: no case files (*.toml) in this directory")
        elif path.is_file():
            found = [path]
        else:
            raise CaseError(f"{path}: no such file or directory")
        for file in found:
            files.setdefault(file.resolve(), file)
    return list(files.values())


# execution


def inside(root, path):
    """Resolve path, following symlinks, and refuse anything outside of root."""
    resolved = Path(os.path.realpath(path))
    if not resolved.is_relative_to(root):
        raise StepFailure(f"path leaves the case directory: {path} resolves to {resolved}")
    return resolved


def entry(root, path):
    """Like inside(), but a symlink as the last component stands for itself, not its target."""
    head, tail = os.path.split(path.rstrip(os.sep))
    if tail in (".", ".."):
        head, tail = os.path.split(os.path.realpath(path))
    return inside(root, head) / tail


def make_environment(tmp):
    dropped = ("GIT_", "SHALL_", "XDG_", "LC_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(dropped)}
    for key in ("LANGUAGE", "EDITOR", "VISUAL", "PAGER", "FORCE_COLOR", "CLICOLOR_FORCE"):
        env.pop(key, None)
    (tmp / "home").mkdir()
    # an interrupted program leaves temporary files, which go away with the case
    (tmp / "tmp").mkdir()
    config = tmp / "gitconfig"
    config.write_text(
        "[user]\n\tname = Test\n\temail = test@example.org\n"
        "[init]\n\tdefaultBranch = main\n"
        '[protocol "file"]\n\tallow = always\n',
        encoding="utf-8",
    )
    env |= {
        "HOME": str(tmp / "home"),
        "TMPDIR": str(tmp / "tmp"),
        "GIT_CONFIG_GLOBAL": str(config),
        "GIT_CONFIG_NOSYSTEM": "1",
        # a case run below some other repository must not find it
        "GIT_CEILING_DIRECTORIES": str(tmp),
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
        "TERM": "dumb",
    }
    return env


def kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def wait_for_group(process):
    """Wait for the children of an interrupted program, which can outlive it."""
    end = time.monotonic() + 2
    while time.monotonic() < end:
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.005)
    kill_group(process)


def run_command(argv, cwd, env, stdin, interrupt=None):
    """Return (exit code, stdout, stderr) of a process that has no terminal.

    interrupt is (signal, delay in seconds): signal the process group if it still runs then.
    """
    try:
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except (OSError, ValueError) as error:
        raise StepFailure(f"cannot start {argv[0]}: {error}") from None
    with running_lock:
        running.add(process)
    timed_out = False
    try:
        data = None if stdin is None else stdin.encode()
        try:
            if interrupt:
                number, delay = interrupt
                try:
                    out, err = process.communicate(data, timeout=delay)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, number)
                    # the input is already on its way and must not be passed twice
                    out, err = process.communicate(timeout=TIMEOUT)
                wait_for_group(process)
            else:
                out, err = process.communicate(data, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_group(process)
            out, err = process.communicate()
    finally:
        with running_lock:
            running.discard(process)
    result = (process.returncode, out.decode(errors="replace"), err.decode(errors="replace"))
    if timed_out:
        raise StepFailure(f"timeout after {TIMEOUT} s", result)
    return result


def plain(value):
    """Turn TOML dates into the strings that JSON output uses for them."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat().replace("+00:00", "Z")
    return value


def read_structured(path):
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise StepFailure(f"cannot read the file: {error}") from None
    try:
        return plain(tomllib.loads(text)) if path.suffix == ".toml" else parse_json(text), text
    except ValueError as error:
        kind = "TOML" if path.suffix == ".toml" else "JSON"
        raise StepFailure(f"not valid {kind}: {error}\ncontent: {show(text)}") from None


def git_locks(root):
    """Return the lock files in all Git directories below root."""
    locks = set()
    for head in root.rglob("HEAD"):
        if (head.parent / "objects").is_dir():
            for lock in head.parent.rglob("*.lock"):
                # an empty file that is only used with flock does not block anybody
                if not (lock.name == "shall.lock" and lock.stat().st_size == 0):
                    locks.add(str(lock.relative_to(root)))
    return sorted(locks)


def git(cwd, env, *args):
    return run_command(["git", *args], cwd, env, None)


def leftovers(program, root, cwd, env, before, code):
    """Return what a write command that ended with code left wrong."""
    found = [f"lock file left: {lock}" for lock in git_locks(root)]
    status, head, error = git(cwd, env, "rev-parse", "--verify", "HEAD")
    if status:
        found.append(f"HEAD cannot be read: {error.strip()}")
    elif git(cwd, env, "merge-base", "--is-ancestor", before, "HEAD")[0]:
        found.append(f"HEAD is {head.strip()}, which does not descend from {before}")
    elif code == 0 and head.strip() == before:
        found.append("exit code 0, but HEAD did not move")
    status, out, error = git(cwd, env, "status", "--porcelain", "--untracked-files=all")
    if status or out:
        found.append(f"git status:\n{(out or error).rstrip()}")
    status, out, error = run_command([str(program), "check"], cwd, env, None)
    if status:
        found.append(f"shall check failed with exit code {status}:\n{(out + error).rstrip()}")
    return found


def replace_tree(source, target):
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target, symlinks=True)


def run_interrupted(step, program, root, cwd, env, extra, stdin, argv, report):
    """Interrupt the command at many points in time and check what each run leaves behind.

    Every run starts from the same copy of the case directory, put back at the same path, since a
    repository can hold absolute paths of its remotes. The case goes on with the result of the
    uninterrupted run.
    """
    number = SIGNALS[step["interrupt"]]
    code, head, _ = git(cwd, env, "rev-parse", "--verify", "HEAD")
    if code or git(cwd, env, "status", "--porcelain", "--untracked-files=all")[1]:
        raise StepFailure("'interrupt' needs a clean repository with a commit before the step")
    head = head.strip()
    before, after, failed = (root.parent / name for name in ("before", "after", "failed"))
    replace_tree(root, before)

    start = time.monotonic()
    report["result"] = run_command(argv, cwd, env | extra, stdin)
    duration = time.monotonic() - start
    code = report["result"][0]
    if code:
        raise StepFailure(f"exit code: expected 0 without a signal, got {code}")
    found = leftovers(program, root, cwd, env, head, code)
    if found:
        raise StepFailure("without a signal:\n" + "\n".join(found))
    replace_tree(root, after)

    span = duration * 1.2 + 0.005
    failures, first = 0, None
    for index in range(RUNS):
        if stopping.is_set():
            break
        replace_tree(before, root)
        delay = span * index / (RUNS - 1)
        result = run_command(argv, cwd, env | extra, stdin, (number, delay))
        if found := leftovers(program, root, cwd, env, head, result[0]):
            failures += 1
            if not first:
                first = (index, delay, result, found)
                replace_tree(root, failed)
    if first:
        index, delay, report["result"], found = first
        # for --keep: show the state that was found wrong
        replace_tree(failed, root)
        raise StepFailure(
            f"{failures} of {RUNS} interrupted runs left something wrong, the first one:\n"
            f"run {index + 1}, SIG{step['interrupt']} after {delay * 1000:.1f} ms "
            f"(without a signal: {duration * 1000:.1f} ms)\n" + "\n".join(found)
        )
    replace_tree(after, root)


def run_step(step, program, root, env, names, report):
    """Run one step and return the names bound afterwards. report collects what to print."""
    action = next(key for key in ACTIONS if key in step)
    base = substitute(step.get("in", "work"), names)
    argv = None
    if action in ("shall", "git"):
        # split first: a substituted value is always a single argument or part of one
        args = [substitute(a, names) for a in shlex.split(step[action])]
        argv = [str(program) if action == "shall" else "git", *args]
        report["command"] = shlex.join(argv)
    else:
        target = substitute(step[action], names)
        report["command"] = f"{action} {shlex.quote(target)}"
    report["in"] = base

    cwd = inside(root, root / base)
    cwd.mkdir(parents=True, exist_ok=True)

    if argv:
        extra = {k: substitute(v, names) for k, v in step.get("env", {}).items()}
        if extra:
            report["env"] = shlex.join(f"{k}={v}" for k, v in sorted(extra.items()))
        stdin = substitute(step["stdin"], names) if "stdin" in step else None
        try:
            if "interrupt" in step:
                run_interrupted(step, program, root, cwd, env, extra, stdin, argv, report)
                return names
            result = run_command(argv, cwd, env | extra, stdin)
        except StepFailure as failure:
            if len(failure.args) > 1:
                report["result"] = failure.args[1]
            raise StepFailure(failure.args[0]) from None
        report["result"] = code, out, _ = result
        expected_code = step.get("exit", 0)
        if code != expected_code:
            raise StepFailure(f"exit code: expected {expected_code}, got {code}")
        if "stdout" in step:
            return match_stdout(step["stdout"], out, names)
        if "json" in step:
            try:
                actual = parse_json(out)
            except ValueError as error:
                raise StepFailure(f"stdout is not valid JSON: {error}") from None
            return match_json(step["json"], actual, names)
    elif action == "write":
        path = inside(root, f"{cwd}/{target}")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a" if step.get("append") else "w", encoding="utf-8", newline="") as file:
            file.write(substitute(step["content"], names))
    elif action == "remove":
        path = entry(root, f"{cwd}/{target}")
        if path == root:
            raise StepFailure("refusing to remove the case directory itself")
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    elif "absent" in step:
        path = entry(root, f"{cwd}/{target}")
        if os.path.lexists(path):
            raise StepFailure(f"{target}: expected nothing at this path, but it exists")
    elif "text" in step:
        try:
            # bytes, so that line ends are compared as they are in the file
            text = inside(root, f"{cwd}/{target}").read_bytes().decode()
        except (OSError, UnicodeDecodeError) as error:
            raise StepFailure(f"cannot read the file: {error}") from None
        report["content"] = text
        return match_text(step["text"], text, names, "text")
    else:
        actual, text = read_structured(inside(root, f"{cwd}/{target}"))
        report["content"] = text
        return match_json(step["json"], actual, names, output=False)
    return names


def indent(label, text):
    lines = text.removesuffix("\n").split("\n") if text else []
    if len(lines) > 60:
        lines = [*lines[:40], f"... ({len(lines) - 60} lines omitted)", *lines[-20:]]
    body = "".join(f"\n    | {line}" for line in lines)
    return f"  {label}:{body if lines else ' (empty)'}"


def describe(number, total, report, message):
    lines = [f"  step {number} of {total}: {report['command']}", f"  in: {report.get('in')}"]
    if "env" in report:
        lines.append(f"  env: {report['env']}")
    lines.append("  error: " + message.replace("\n", "\n    "))
    if "result" in report:
        code, out, err = report["result"]
        lines += [f"  exit code: {code}", indent("stdout", out), indent("stderr", err)]
    elif "content" in report:
        lines.append(indent("content", report["content"]))
    return "\n".join(lines)


def run_case(case, program, keep):
    """Return None if the case passed, else the description of the failure."""
    tmp = Path(tempfile.mkdtemp(prefix=f"shall-{case['path'].stem}-")).resolve()
    failure = None
    try:
        root = tmp / "case"
        (root / "work").mkdir(parents=True)
        env = make_environment(tmp)
        names = {}
        for number, step in enumerate(case["steps"], 1):
            report = {}
            try:
                names = run_step(step, program, root, env, names, report)
            except (StepFailure, OSError, ValueError) as error:
                failure = describe(number, len(case["steps"]), report, str(error))
                break
        if failure and keep:
            failure += f"\n  kept: {root}"
    finally:
        if not (failure and keep):
            shutil.rmtree(tmp, ignore_errors=True)
    return failure


def restore_signals():
    """Give SIGINT and SIGTERM their default in the programs that are started.

    A shell without job control starts background jobs with SIGINT ignored, and children inherit
    that. A signal with a handler, unlike an ignored one, is reset when a program is executed.
    """
    signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS.values())
    if signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
        signal.signal(signal.SIGINT, signal.default_int_handler)
    if signal.getsignal(signal.SIGTERM) == signal.SIG_IGN:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)


def print_coverage(program, cases):
    """Print the IDs of the active requirements that no case names."""
    requirements = Path(__file__).resolve().parent / "requirements"
    with tempfile.TemporaryDirectory() as tmp:
        env = make_environment(Path(tmp).resolve())
        try:
            code, out, err = run_command([str(program), "list", "--json"], requirements, env, None)
            if code:
                raise StepFailure(f"exit code {code}: {(out + err).strip()}")
            listed = parse_json(out)["requirements"]
            active = {r["id"] for r in listed if r["status"] == "active"}
        except (StepFailure, OSError, ValueError, KeyError, TypeError) as error:
            print(f"error: cannot list {requirements}: {error}", file=sys.stderr)
            return 2
    named = {anchor.split(":")[0] for case in cases for anchor in case["checks"]}
    for identifier in sorted(active - named):
        print(identifier)
    print(
        f"{len(active & named)} of {len(active)} active requirements are named by a case",
        file=sys.stderr,
    )
    if unknown := sorted(named - active):
        print(f"named, but not active in requirements/: {' '.join(unknown)}", file=sys.stderr)
    return 0


def positive(text):
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def display(path):
    absolute = path.absolute()
    return str(
        absolute.relative_to(Path.cwd()) if absolute.is_relative_to(Path.cwd()) else absolute
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        usage="%(prog)s <program> [case file or directory]... [-j N] [--keep]\n"
        "       %(prog)s --anchors [case file or directory]...\n"
        "       %(prog)s --coverage <program> [case file or directory]...",
        epilog="Exit codes: 0 all passed, 1 a case failed, 2 usage error or invalid case.",
    )
    parser.add_argument("arguments", nargs="*", help="the program to test, then the cases")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--anchors", action="store_true", help="print the anchors of the cases")
    mode.add_argument(
        "--coverage",
        action="store_true",
        help="print the active requirements that no case names, listed by the program",
    )
    parser.add_argument("-j", "--jobs", type=positive, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--keep", action="store_true", help="keep directories of failing cases")
    options = parser.parse_intermixed_args()

    arguments = options.arguments
    program = None
    if not options.anchors:
        if not arguments:
            parser.error("the program to test is missing")
        program, arguments = shutil.which(arguments[0]), arguments[1:]
        if program is None:
            parser.error(f"not an executable program: {options.arguments[0]}")
        program = Path(program).absolute()

    paths = [Path(a) for a in arguments] or [Path(__file__).resolve().parent / "cases"]
    try:
        files = find_cases(paths)
    except CaseError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    cases, invalid = [], False
    for file in files:
        try:
            cases.append(load_case(file))
        except CaseError as error:
            print(f"invalid case {display(file)}: {error}", file=sys.stderr)
            invalid = True
    if invalid:
        return 2

    restore_signals()
    if options.coverage:
        return print_coverage(program, cases)
    if options.anchors:
        for anchor in sorted({anchor for case in cases for anchor in case["checks"]}):
            print(anchor)
        return 0

    failed = 0
    pool = ThreadPoolExecutor(options.jobs)
    try:
        results = pool.map(lambda case: run_case(case, program, options.keep), cases)
        for case, failure in zip(cases, results):
            if failure:
                failed += 1
                print(f"FAIL {display(case['path'])}\n{failure}", flush=True)
            else:
                print(f"ok   {display(case['path'])}", flush=True)
    except KeyboardInterrupt:
        stopping.set()
        pool.shutdown(wait=False, cancel_futures=True)
        with running_lock:
            for process in running:
                kill_group(process)
        print("interrupted", file=sys.stderr)
        return 130
    pool.shutdown()
    print(f"{len(cases)} cases: {len(cases) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
