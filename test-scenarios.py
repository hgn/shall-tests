#!/usr/bin/env python3
"""Tests of the machinery of the scenarios, above all that each check can fail.

Run with pytest or directly. The program is taken from $SHALL, else from the PATH.
"""

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import run
from scenarios import landscape

ROOT = Path(__file__).resolve().parent
PROGRAM = shutil.which(os.environ.get("SHALL", "shall"))
pytestmark = pytest.mark.skipif(PROGRAM is None, reason="no shall to test with")


@pytest.fixture
def land(tmp_path):
    return landscape.Landscape(PROGRAM, tmp_path, "test", 1)


@pytest.fixture
def pair(land):
    """An origin and two copies that have one requirement and one term."""
    origin = land.origin("brake")
    one, two = land.actor("one"), land.actor("two")
    one.init(origin)
    one.new("brake-1")
    one.term("add", "Caliper", "--description", "a part")
    one.sync()
    two.clone(origin)
    return one, two


def log_file(copy):
    return copy.path / "requirements" / copy.land.ids["brake-1"] / "log.toml"


def commit(copy, message="planted"):
    copy.env = copy.env | {"SHALL_COMMIT": "1"}
    copy.git("commit", "-qam", message)


def test_a_sound_pair_passes(land, pair):
    one, two = pair
    land.checkpoint(one, two, converged=True)


def test_lost_change(land, pair):
    one, _ = pair
    one.modify("brake-1", "--text", "new text")
    one.git("reset", "-q", "--hard", "HEAD~1")
    faults = landscape.lost(land.probe, one.path, one.has())
    assert any("0 times in the history" in f for f in faults)
    assert any("0 times in the log" in f for f in faults)


def test_duplicate_log_entry(land, pair):
    one, _ = pair
    text = log_file(one).read_text()
    log_file(one).write_text(f"{text}\n{text}")
    faults = landscape.lost(land.probe, one.path, one.has())
    assert any("2 times in the log" in f for f in faults)
    assert any("is twice in the log" in f for f in faults)


def test_wrong_author(land, pair):
    one, _ = pair
    change = next(c for c in one.has() if c.logs)
    change.author = "nobody <nobody@example.org>"
    assert any("has the author" in f for f in landscape.lost(land.probe, one.path, [change]))


@pytest.mark.parametrize(
    "plant, expected",
    [
        (lambda c: (c.path / ".git" / "index.lock").touch(), "lock file left"),
        (lambda c: log_file(c).write_text("changed"), "git status"),
        (lambda c: (c.path / "requirements" / "new").write_text("x"), "git status"),
        (lambda c: log_file(c).write_text("<<<<<<< ours\n"), "conflict marker"),
    ],
)
def test_unclean(land, pair, plant, expected):
    one, _ = pair
    assert landscape.unclean(land.probe, one.path) == []
    plant(one)
    assert any(expected in f for f in landscape.unclean(land.probe, one.path))


def test_copies_that_differ(land, pair):
    one, two = pair
    copies = {"one": one.path, "two": two.path}
    assert landscape.different(land.probe, copies) == []
    two.modify("brake-1", "--text", "only here")
    assert "differs" in landscape.different(land.probe, copies)[0]


def test_log_that_shrinks(land, pair):
    one, _ = pair
    one.modify("brake-1", "--text", "new text")
    before = landscape.entry_ids(one.path)
    one.git("reset", "-q", "--hard", "HEAD~1")
    assert "1 entries gone" in landscape.shrunk(before, landscape.entry_ids(one.path))[0]


def test_unsound(land, pair):
    one, _ = pair
    assert landscape.sound(land.probe, one.path) == []
    (one.path / "shall.index").write_text("")
    commit(one)
    assert any(f.startswith("index") for f in landscape.sound(land.probe, one.path))


def test_unknown_anchor(land, pair):
    one, _ = pair
    known = {a for c in one.has() for a in c.anchors}
    assert landscape.unknown(land.probe, one.path, known) == []
    planted = f"{land.ids['brake-1']}:{'0' * 64}"
    assert "is unknown" in landscape.unknown(land.probe, one.path, [planted])[0]


@pytest.mark.parametrize(
    "code, data, after",
    [
        (0, {"commit": "b"}, ("c", ["b"], "")),
        (0, {"commit": "c"}, ("c", ["b"], "")),
        (0, {"commit": None}, ("b", ["a"], "")),
        (2, {}, ("b", ["a"], "")),
        (2, {}, ("a", [], " M shall.toml")),
    ],
)
def test_commit_fault(code, data, after):
    assert landscape.commit_fault(code, data, ("a", [], ""), after)


@pytest.mark.parametrize(
    "code, data, after",
    [(0, {"commit": "b"}, ("b", ["a"], "")), (2, {}, ("a", [], "")), (0, {}, ("a", [], ""))],
)
def test_no_commit_fault(code, data, after):
    assert landscape.commit_fault(code, data, ("a", [], ""), after) is None


def test_checkpoint_raises_with_anchors(land, pair):
    one, _ = pair
    (one.path / ".git" / "index.lock").touch()
    with pytest.raises(landscape.Violation) as caught:
        land.checkpoint(one, fresh=False)
    assert caught.value.check == "clean"
    assert caught.value.anchors == landscape.CHECKS["clean"]


def test_conflict_that_the_model_does_not_expect(land, pair):
    one, two = pair
    one.modify("brake-1", "--text", "of one")
    two.modify("brake-1", "--text", "of two")
    one.sync()
    two.has().clear()
    with pytest.raises(landscape.Violation) as caught:
        two.exchange(lambda key, alone: "mine")
    assert caught.value.check == "conflicts"


def test_conflict_is_decided(land, pair):
    one, two = pair
    one.modify("brake-1", "--text", "of one")
    two.modify("brake-1", "--text", "of two")
    one.sync()
    two.exchange(lambda key, alone: "theirs")
    one.sync()
    land.checkpoint(one, two, converged=True)
    assert two.requirement("brake-1")["content"]["text"] == "of one"


def test_journal_can_be_replayed(land, pair):
    one, _ = pair
    one.modify("brake-1", "--text", 'quotes " and $ and `')
    land.write_journal()
    journal = land.tmp / "journal.sh"
    assert land.ids["brake-1"] not in journal.read_text()
    replay = land.tmp.parent / f"{land.tmp.name}-replay"
    shutil.copytree(land.tmp, replay, symlinks=True)
    shutil.rmtree(land.root)
    (land.root).mkdir()
    for config in replay.glob("land/*.gitconfig"):
        shutil.copy(config, land.root)
    done = subprocess.run(["sh", "-e", str(journal)], capture_output=True, text=True, env=land.env)
    shutil.rmtree(replay)
    assert done.returncode == 0, done.stderr
    text = (land.root / "one" / "requirements").glob("*/requirement.toml")
    assert "quotes" in next(text).read_text()


def normalized(directory):
    text = (directory / "journal.sh").read_text().replace(str(directory), "DIR")
    text = re.sub(run.ID, "ID", text)
    text = re.sub(r"\d{4}-\d\d-\d\d-[0-9a-f]{8}", "SNAPSHOT", text)
    text = re.sub(r"[0-9a-f]{40,64}", "HASH", text)
    return re.sub(r"\d{4}-\d\d-\d\dT[\d:]+Z?", "DATE", text)


@pytest.mark.parametrize("name", ["crossing", "team"])
def test_same_seed_same_actions(tmp_path, name):
    journals = []
    for number in (1, 2):
        base = tmp_path / str(number)
        base.mkdir()
        done = subprocess.run(
            [sys.executable, str(ROOT / "run-scenarios.py"), PROGRAM, name, "--keep"],
            env=os.environ | {"TMPDIR": str(base)},
            capture_output=True,
            text=True,
        )
        assert done.returncode == 0, done.stdout
        journals.append(normalized(next(base.glob("shall-scenario-*"))))
    assert journals[0] == journals[1]


@pytest.mark.parametrize("shielded", [False, True])
def test_push_killed_while_the_origin_holds_locks(land, pair, shielded):
    """The hook kills the client in the middle of the update of the refs, without any timing."""
    one, _ = pair
    outage = importlib.import_module("scenarios.outage")
    lock = outage.shield_server(land, one) if shielded else None
    one.modify("brake-1", "--text", "to be pushed")
    origin = land.upstream[one.path]
    group = land.root / "group"
    hook = origin / "hooks" / "reference-transaction"
    hook.write_text(f'#!/bin/sh\n[ "$1" != prepared ] || kill -s KILL -- "-$(cat {group})"\n')
    hook.chmod(0o755)
    one.run(["sh", "-c", f"echo $$ > {group}; exec git push -q origin main"])
    if shielded:
        outage.wait_for_server(one, lock)
    assert bool(list(origin.rglob("*.lock"))) != shielded


def test_mixed_reads():
    agents = importlib.import_module("scenarios.agents")

    def requirement(name, version="1", text="t", links=()):
        return {
            "id": name,
            "version": version,
            "content": {"text": text},
            "links": [{"type": "depends-on", "target": t} for t in links],
            "backlinks": [],
        }

    seen = {}
    assert agents.mixed([requirement("a")], seen) == []
    assert agents.mixed([requirement("a", "2")], seen) == []
    faults = agents.mixed([requirement("a"), requirement("a", "2", text="", links="b")], seen)
    assert len(faults) == 4
    assert agents.mixed([], seen) == ["a requirement that was seen is gone"]


def test_anchors_are_listed():
    spec = importlib.util.spec_from_file_location("runner", ROOT / "run-scenarios.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    found = runner.anchors_used()
    assert set(landscape.CHECKS["clean"]) <= set(found)
    assert all(run.ANCHOR.fullmatch(a) for a in found)


def test_no_placeholder_is_left():
    for file in (ROOT / "scenarios").glob("*.py"):
        assert "@@" not in file.read_text(), file.name


@pytest.mark.parametrize("arguments", [[], ["shall", "no-such-scenario"], ["no-such-program"]])
def test_usage_error(arguments):
    command = [sys.executable, str(ROOT / "run-scenarios.py"), *arguments]
    assert subprocess.run(command, capture_output=True).returncode == 2


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
