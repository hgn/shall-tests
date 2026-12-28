#!/usr/bin/env python3
"""Run the scenario tests of shall, see scenarios/README.md."""

import argparse
import importlib
import re
import shutil
import sys
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import run
from scenarios import landscape

SCENARIOS = Path(__file__).resolve().parent / "scenarios"


def load_scenarios():
    names = sorted(p.stem for p in SCENARIOS.glob("*.py") if p.stem != "landscape")
    return {name: importlib.import_module(f"scenarios.{name}") for name in names}


def anchors_used():
    found = set()
    for file in SCENARIOS.glob("*.py"):
        found.update(run.ANCHOR.findall(file.read_text()))
    return sorted(found)


def report(land, violation):
    lines = [f"  violated: {violation.check}"]
    lines += [f"    {anchor}" for anchor in violation.anchors]
    lines += [run.indent("detail", d) for d in violation.details]
    lines += [run.indent("command", command) for command in land.recent]
    return lines


def run_scenario(module, name, seed, program, rounds, keep):
    """Return "ok", "note" or "FAIL", the seconds and the lines of the report."""
    start = time.monotonic()
    tmp = Path(tempfile.mkdtemp(prefix=f"shall-scenario-{name}-{seed}-")).resolve()
    land = landscape.Landscape(program, tmp, name, seed, rounds)
    lines = []
    status = "ok"
    try:
        module.run(land, landscape.random_for(name, seed))
    except landscape.Violation as violation:
        status, lines = "FAIL", report(land, violation)
    except Exception:  # an error of the scenario itself must not end the others
        status = "FAIL"
        lines = [run.indent("error in the scenario", traceback.format_exc())]
        lines += [run.indent("command", command) for command in land.recent]
    finally:
        land.write_journal()
    for text, anchors in land.notes:
        status = "note" if status == "ok" else status
        lines.append(run.indent("note", "\n".join([text, *anchors])))
    if keep or status == "FAIL":
        lines.append(f"  kept: {tmp}")
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    return status, time.monotonic() - start, lines


def seed_range(text):
    if not (found := re.fullmatch(r"(\d+)(?:-(\d+))?", text)):
        raise argparse.ArgumentTypeError(f"not a number or a range: {text!r}")
    first, last = int(found[1]), int(found[2] or found[1])
    if last < first:
        raise argparse.ArgumentTypeError(f"empty range: {text!r}")
    return range(first, last + 1)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Exit codes: 0 all passed, 1 a scenario failed, 2 usage error.",
    )
    parser.add_argument("arguments", nargs="*", help="the program to test, then the scenarios")
    seeds = parser.add_mutually_exclusive_group()
    seeds.add_argument("--seed", type=int, help="the sequence of actions (default 1)")
    seeds.add_argument("--seeds", type=seed_range, help="several of them, such as 1-20")
    parser.add_argument("-j", "--jobs", type=run.positive, default=1)
    parser.add_argument("--rounds", type=run.positive, default=5, help="rounds of the races")
    parser.add_argument("--keep", action="store_true", help="keep all directories")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="names and descriptions")
    mode.add_argument("--anchors", action="store_true", help="the anchors of the scenarios")
    options = parser.parse_intermixed_args()

    if options.anchors:
        print("\n".join(anchors_used()))
        return 0
    scenarios = load_scenarios()
    if options.list:
        for name, module in scenarios.items():
            print(f"{name:11} {module.KIND:9} {module.DESCRIPTION}")
        return 0
    if not options.arguments:
        parser.error("the program to test is missing")
    program = shutil.which(options.arguments[0])
    if program is None:
        parser.error(f"not an executable program: {options.arguments[0]}")
    names = options.arguments[1:] or list(scenarios)
    if unknown := [n for n in names if n not in scenarios]:
        parser.error(f"unknown scenario: {unknown[0]}")
    wanted = options.seeds or [1 if options.seed is None else options.seed]
    jobs = [(name, seed) for name in names for seed in wanted]

    run.restore_signals()
    failed = 0
    pool = ThreadPoolExecutor(options.jobs)
    try:
        results = pool.map(
            lambda job: run_scenario(
                scenarios[job[0]],
                *job,
                Path(program).absolute(),
                options.rounds,
                options.keep,
            ),
            jobs,
        )
        for (name, seed), (status, seconds, lines) in zip(jobs, results):
            failed += status == "FAIL"
            print(f"{status:4} {name:11} seed {seed:<4} {seconds:6.1f} s")
            for line in lines:
                print(line)
            sys.stdout.flush()
    except KeyboardInterrupt:
        pool.shutdown(wait=False, cancel_futures=True)
        with run.running_lock:
            for process in run.running:
                run.kill_group(process)
        print("interrupted", file=sys.stderr)
        return 130
    pool.shutdown()
    print(f"{len(jobs)} runs: {len(jobs) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
