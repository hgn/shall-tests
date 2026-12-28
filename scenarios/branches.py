"""Long-lived branches in their own worktrees, merged in both directions."""

from scenarios import landscape

DESCRIPTION = "Branches in worktrees are merged back and forth, a release is compared later."
KIND = "scheduled"

FROZEN = (
    "whmwzxxrvzjxrgqk:8d9a97bfb998a2306beb2c8392705f70f485cf2151368b4bff1254eba580aba3",
    "yttwxzttvytnsqsx:17efe57249ab72b42c0307cce5f5b5c369ad7d9ac89f01966181484d28b93d3c",
    "hpqvnzwzjvqvxkst:960209383d4ca13990a945df7a7a4301327f937ee1b3f8c3f6fa1ebc7e66b4bb",
    "qrpwwmgnmqnvspww:f4452928cdb7a99728d0de3b379e2276789eeec785a3868be6c22358bf626145",
)
DIFF = (
    "kzsgjjxjqjgktzwx:5047d3e78dd25fccf4f2ec4372432d7720869b9306f1bde13706319430cc026c",
    "zrzngyqqxpzmpqsn:228b2e475d75837f414b24fbbf1ab04630b5ddeecdc1939666af721d454fa6af",
    "mysvssjtspntjzsh:6bf0d217d23eb77792bf31257449acb8f279329aa70d5268f4126e1ae782ada1",
)
BRANCHES = ("feature-a", "feature-b")
CYCLES = 4


def files(copy, names):
    """The current state of every requirement as the files have it."""
    return {f"req-{copy.land.ids[n]}": copy.requirement(n) for n in copy.known(names)}


def released(copy):
    return copy.shall("list", "--snapshot", "release", "--all", "--full").data["requirements"]


def check_release(copy, names, then, listed):
    if (found := released(copy)) != listed:
        different = [r["id"] for r in found if r not in listed]
        details = f"{copy.path.name}: the snapshot lists {different} differently than before"
        raise landscape.Violation("snapshot frozen", details, FROZEN)
    now = files(copy, names)
    data = copy.shall("diff", "--since-snapshot", "release").data
    expected = {
        "new": set(now) - set(then),
        "missing": set(then) - set(now),
        "changed": {i for i in set(now) & set(then) if now[i] != then[i]},
    }
    for key, ids in expected.items():
        found = {e if isinstance(e, str) else e["id"] for e in data[key]}
        if found != ids:
            details = f"{copy.path.name}: {key} expected {sorted(ids)}, reported {sorted(found)}"
            raise landscape.Violation("diff", details, DIFF)


def work(land, rng, copy, names, note):
    known = copy.known(names)
    action = rng.choices(("new", "text", "status", "link"), (2, 5, 1, 2))[0]
    name = rng.choice(known)
    if action == "new":
        names.append(f"part-{len(names) + 1}")
        copy.new(names[-1])
    elif action == "text":
        copy.modify(name, "--text", f"{name} {note}")
    elif action == "status":
        status = rng.choice(("active", "retired"))
        copy.modify(name, "--status", status, "--rationale", note)
    else:
        target, source = sorted(rng.sample(known, 2), key=names.index)
        copy.link(source, "depends-on", target)


def run(land, rng):
    origin = land.origin("vehicle")
    main = land.actor("mara", "main")
    main.init(origin)
    names = []
    for n in range(1, 9):
        names.append(f"part-{n}")
        main.new(names[-1])
    main.sync()
    copies = {"main": main}
    for branch in BRANCHES:
        copy = main.at(land.root / branch)
        main.shall("plumbing", "branch", branch, "--worktree", str(copy.path))
        land.has[copy.path, branch] = set(main.has())
        land.upstream[copy.path] = origin
        copies[branch] = copy
    then = listed = None

    def choose(key, alone):
        return rng.choice(("mine", "theirs"))

    for cycle in range(1, CYCLES + 1):
        for step in range(8):
            branch = rng.choice(list(copies))
            work(land, rng, copies[branch], names, f"on {branch} in step {cycle}.{step}")
        for merge in range(3):
            into, source = rng.sample(list(copies), 2)
            copies[into].exchange(choose, source=copies[source])
            work(land, rng, copies[source], names, f"after merge {cycle}.{merge}")
        for branch, copy in copies.items():
            # a branch of its own at the origin, created when it is sent first
            key = (origin, branch)
            land.has.setdefault(key, set())
            copy.sync()
        if cycle == 2:
            main.change("snapshot", "new", "--name", "release")
            then, listed = files(main, names), released(main)
        land.checkpoint(*copies.values(), fresh=False)

    # everything comes together on main and goes back to the branches
    for branch in BRANCHES:
        main.exchange(choose, source=copies[branch])
    for branch in BRANCHES:
        copies[branch].exchange(choose, source=main)
    for copy in copies.values():
        copy.sync()
        check_release(copy, names, then, listed)
    land.checkpoint(*copies.values(), converged=True)
