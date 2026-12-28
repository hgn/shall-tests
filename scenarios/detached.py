"""Writing inside of a submodule, where no branch is checked out."""

from scenarios import landscape

DESCRIPTION = "Somebody writes inside of a submodule, then the project updates its submodules."
KIND = "scheduled"

# a command that would create a commit fails without a branch, changes nothing and names the way
NO_BRANCH = "tnpthvqxtgkgnqjy:146ac5afd4855948889fa9ccf7b6086fe7fc4afcde3cc2bfc904963df70c7988"
NO_BRANCH_SYNC = "thqykppyzqvmvhkv:b11a6be76a31e5b701b52c390f5b5d032226e07c8274250df911862d1cb6b616"
# the command it names is the one that switches to a branch
SWITCH = "plumbing branch"


def system(land):
    """The origins of brake and its partner sensor, and a project that includes brake."""
    sensor = land.origin("sensor")
    brake = land.origin("brake")
    sara = land.actor("sara", "sara/sensor")
    sara.init(sensor)
    sara.new("sensor-1")
    sara.sync()

    bruno = land.actor("bruno", "bruno/brake")
    bruno.init(brake)
    for args in (
        ("group", "add", "wheels"),
        ("group", "add", "spare"),
        ("label", "add", "safety"),
        ("label", "add", "spare"),
        ("field", "add", "x-spare", "--type", "string", "--default", "no"),
        ("remote", "add", "sensor", str(sensor)),
    ):
        bruno.change(*args)
    bruno.term("add", "Caliper", "--description", "The part that presses the pads")
    for n in (1, 2, 3):
        bruno.new(f"brake-{n}", "--group", "wheels", "--labels", "safety")
    bruno.link("brake-2", "depends-on", "brake-1")
    drawing = bruno.path.parent / "drawing.txt"
    drawing.write_text("a drawing\n")
    bruno.change(
        "attach", land.ids["brake-1"], str(drawing), "--description", "drawing",
        logs=["brake-1"],
    )  # fmt: skip
    bruno.sync()
    bruno.shall("plumbing", "branch", "side")
    land.has[bruno.path, "side"] = set(land.has[bruno.path, "main"])
    bruno.new("brake-side")
    bruno.sync()
    bruno.shall("plumbing", "branch", "main")
    bruno.new("brake-4")
    bruno.sync()
    land.checkpoint(sara, bruno)
    # the partner moves on, so that remote update has something to do
    sara.new("sensor-2")
    sara.sync()
    return brake, drawing


def project(land, brake):
    project = land.origin("project", listed=False)
    dora = land.actor("dora", "dora/project")
    land.actor("dora", ".").git("init", "-q", str(dora.path))
    dora.git("remote", "add", "origin", str(project))
    dora.git("submodule", "--quiet", "add", str(brake), "requirements/brake")
    dora.git("commit", "-qm", "include the requirements of brake")
    dora.git("push", "-q", "-u", "origin", "main")
    return project


def writes(land, drawing):
    ids = land.ids
    text = ("-m", "written without a branch")
    return [
        ("new", "--text", "written without a branch", *text),
        ("modify", ids["brake-1"], "--text", "changed without a branch", *text),
        ("link", ids["brake-3"], "depends-on", ids["brake-1"], *text),
        ("unlink", ids["brake-2"], "depends-on", ids["brake-1"], *text),
        ("attach", ids["brake-2"], str(drawing), "--description", "drawing", *text),
        ("detach", ids["brake-1"], "drawing", *text),
        ("group", "add", "doors"),
        ("group", "remove", "spare"),
        ("label", "add", "comfort"),
        ("label", "remove", "spare"),
        ("field", "add", "x-new", "--type", "integer", "--default", "0"),
        ("field", "remove", "x-spare"),
        ("remote", "add", "again", str(land.origins[0])),
        ("remote", "update", "sensor"),
        ("remote", "remove", "sensor"),
        ("term", "add", "Pad", "--description", "The part that is pressed", *text),
        ("term", "modify", "Caliper", "--description", "Presses the pads", *text),
        ("term", "remove", "Caliper", *text),
        ("snapshot", "new", "--name", "without-branch"),
        ("plumbing", "apply", *text),
        ("plumbing", "merge", "side"),
        ("sync",),
    ]


def state(actor):
    """Everything that a command which changes nothing has to leave alone."""
    probe = actor.land.probe
    files = {
        str(f.relative_to(actor.path)): f.read_bytes()
        for f in sorted(actor.path.rglob("*"))
        if f.is_file() and f.name != ".git"
    }
    commands = (("rev-parse", "HEAD"), ("ls-files", "-s"), ("status", "--porcelain"))
    return [probe.git(actor.path, *c).out for c in commands], actor.branch(), files


def restore(actor, commit):
    actor.git("reset", "-q", "--hard", commit)
    actor.git("clean", "-qfd")


def stdin_of(command):
    return "new --text one\n" if command[:2] == ("plumbing", "apply") else None


def control(land, origin, commands):
    """On a branch, every command makes a commit. Otherwise its failure would prove nothing."""
    where = land.root / "control"
    land.probe.shall(land.root, "clone", str(origin), str(where))
    head = land.probe.git(where, "rev-parse", "HEAD").out.strip()
    for command in commands:
        if command == ("sync",):
            continue
        result = land.probe.shall(where, *command, "--json", stdin=stdin_of(command))
        if result.code or not result.data or land.probe.git(where, "rev-parse", "HEAD").out == head:
            raise RuntimeError(f"the command makes no commit on a branch either:\n{result}")
        land.probe.git(where, "reset", "-q", "--hard", head)


def lose_work(land, project_dir, sub):
    """Write without a branch and let the project update. Return what went wrong."""
    before = sub.head()
    result = sub.shall("new", "--text", "my work", "-m", "work without a branch", expect=None)
    if result.code == 0:
        identifier = result.data["changed"][0]["id"].removeprefix("req-")
        project_dir.git("submodule", "--quiet", "update")
        kept = (sub.path / "requirements" / identifier).exists()
        restore(sub, before)
        gone = "" if kept else ", and after git submodule update the requirement is gone"
        return [f"new succeeds without a branch{gone}:\n{result}"]
    return []


def run(land, rng):
    brake, drawing = system(land)
    project_origin = project(land, brake)
    emil = land.actor("emil", "emil/project")
    land.actor("emil", ".").git(
        "clone", "-q", "--recurse-submodules", str(project_origin), str(emil.path)
    )
    sub = emil.at(emil.path / "requirements" / "brake")
    land.upstream[sub.path] = brake
    for branch in ("", "main"):
        land.has[sub.path, branch] = set(land.has[brake, "main"])
    if sub.branch():
        raise RuntimeError("the submodule of a new clone has a branch")

    sub.shall("plumbing", "fetch", why=[NO_BRANCH])
    anchor = next(iter(next(c for c in sub.has() if c.anchors).anchors))
    for command in (
        ("list",),
        ("show", land.ids["brake-1"]),
        ("check", "--history"),
        ("term",),
        ("snapshot",),
        ("remote",),
        ("diff", "--since-commit", sub.head()),
        ("outdated", anchor),
    ):
        sub.shall(*command, expect=(0, 1) if command[0] == "outdated" else 0, why=[NO_BRANCH])

    commands = writes(land, drawing)
    control(land, brake, commands)
    faults = lose_work(land, emil, sub)
    head = sub.head()
    accepted, unnamed = [], []
    for command in rng.sample(commands, len(commands)):
        before = state(sub)
        result = sub.shall(*command, expect=None, stdin=stdin_of(command))
        name = " ".join(command[:2] if command[0] in landscape.ACTIONS else command[:1])
        if command[0] == "plumbing":
            name = " ".join(command[:2])
        changed = state(sub) != before
        if result.code != 2 or changed:
            what = "and changes the repository" if changed else "without changing anything"
            accepted.append(f"{name} (exit {result.code} {what})")
        # sync is covered by its own requirement, here it would only fast-forward
        elif command != ("sync",) and SWITCH not in result.data["error"]["message"]:
            unnamed.append(name)
        if changed:
            restore(sub, head)
    if accepted:
        faults.append("not refused without a branch: " + ", ".join(sorted(accepted)))
    if unnamed:
        faults.append(f"refused without naming shall {SWITCH}: " + ", ".join(sorted(unnamed)))

    sub.shall("plumbing", "branch", "main", why=[NO_BRANCH])
    sub.sync()
    sub.new("brake-from-submodule")
    sub.sync()
    emil.git("submodule", "--quiet", "update", "--remote", "requirements/brake")
    emil.git("commit", "-qam", "follow brake")
    emil.git("submodule", "--quiet", "update")
    land.has[sub.key()] = set(land.has[brake, "main"])
    if not sub.requirement("brake-from-submodule"):
        faults.append("work that was sent from a branch is gone after git submodule update")
    if faults:
        raise landscape.Violation("no branch", faults, [NO_BRANCH, NO_BRANCH_SYNC])
    bruno = land.actor("bruno", "bruno/brake")
    bruno.sync()
    land.checkpoint(bruno, sub)
