"""Changes that are fine alone but not together."""

from scenarios import landscape

DESCRIPTION = "A cycle, a link to what was just retired, declarations and snapshots that clash."
KIND = "scheduled"

INVALID_MERGE = (
    "ggtwgzmmgqshyznz:e7c378229d797e1042354a7b4c71446008471be5d6b82565efee6b144ce72611",
    "srktqxxjtqprqzmg:eb63b3edd959f8a6a4e150236299fce3366ed6992bdcea6fce4a55b69545cdf1",
    "txsyzvtkxhyqpzqs:3742471d6f73f693d5c75f4a53ef6b4c38b9e1fa71287ffc96522edbea43a32c",
)
RETIRED_TARGET = (
    "tkjkqmkhqphvhwms:3b8bba50447b205195235192d37cea247890c7b3ec2d32d93c353728a873892d",
)
KEPT_DECLARATION = (
    "hrqpxmvmsqjtyvkg:744cbcb7e03a402a148dc7806369ed624c9495ca5cb80d94c2fdf9041e086b5e",
)
SAME_NAME = (
    "wgpwyjqhvvjykgty:3a7b6cbf414a9c885318afe977b9f7b62a9193540ef2ec3c9ffc0671a4268b4e",
    "swjmkqrshjjtkhgp:f81cfb136abb478abb29bc92f820513c225ac9490448ec7afb97259e6356b507",
    "xqxxgjxqthgprgxy:985200e799f8eb03682cb9e27d2c05d2d673f3c3ec361878e7e0d00b11ce7b4f",
)
CLASHING_FIELD = (
    "qqxgvqvmngtspmrw:c80a90552dc71582adcdbcac1cff8b269742baf28f4a5cc41a9acee4a781cf1c",
)


def refused(land, person, why):
    """The sync fails and nothing changes, here or at the origin."""
    origin = land.upstream[person.path]
    before = person.head(), land.probe.git(origin, "rev-parse", "main").out
    person.sync(expect=2, why=why)
    if (person.head(), land.probe.git(origin, "rev-parse", "main").out) != before:
        raise landscape.Violation("stays unchanged", f"{person.name}: refused sync moved", why)


def codes(person, level):
    return {f["code"] for f in person.shall("check").data.get(level, [])}


def cycle(land, rng, one, two, number):
    for name in (f"x-{number}", f"y-{number}"):
        one.new(name)
    one.sync()
    two.sync()
    one.link(f"x-{number}", "depends-on", f"y-{number}")
    one.sync()
    two.link(f"y-{number}", "depends-on", f"x-{number}")
    refused(land, two, INVALID_MERGE)
    two.unlink(f"y-{number}", "depends-on", f"x-{number}")
    two.sync()


def retired(land, rng, one, two, number):
    source, target = f"s-{number}", f"t-{number}"
    one.new(source)
    one.new(target)
    one.sync()
    two.sync()
    status = rng.choice(("retired", "rejected"))
    one.modify(target, "--status", status)
    two.link(source, "depends-on", target)
    first, second = rng.sample((one, two), 2)
    first.sync()
    second.sync()
    first.sync()
    for person in (one, two):
        notices = person.shall("check").data.get("notices", [])
        named = {i for n in notices if n["code"] == "inactive-target" for i in n["ids"]}
        if f"req-{land.ids[source]}" not in named:
            details = f"{person.name}: {notices}"
            raise landscape.Violation("inactive target", details, RETIRED_TARGET)


def declaration(land, rng, one, two, number):
    label, group = f"label-{number}", f"group-{number}"
    one.change("label", "add", label)
    one.change("group", "add", group)
    one.sync()
    two.sync()
    one.change("label", "remove", label)
    one.change("group", "remove", group)
    two.new(f"labelled-{number}", "--labels", label, "--group", group)
    first, second = rng.sample((one, two), 2)
    first.sync()
    second.sync()
    first.sync()
    for person in (one, two):
        config = person.toml("shall.toml")
        if label not in config.get("labels", []) or [group] not in config.get("groups", []):
            details = f"{person.name}: a removed declaration that is in use is gone"
            raise landscape.Violation("declarations", details, KEPT_DECLARATION)


def snapshot(land, rng, one, two, number):
    name = f"release-{number}"
    for person in (one, two):
        person.new(f"released-{person.name}-{number}")
        person.change("snapshot", "new", "--name", name)
    first, second = rng.sample((one, two), 2)
    first.sync()
    second.sync()
    first.sync()
    for person in (one, two):
        listed = person.shall("snapshot").data["snapshots"]
        if [s["name"] for s in listed].count(name) != 2:
            raise landscape.Violation("snapshots", f"{person.name}: {listed}", SAME_NAME)
        if "snapshot-name" not in codes(person, "notices"):
            raise landscape.Violation("snapshots", "no notice snapshot-name", SAME_NAME)
        # the name no longer says which one is meant, the directory still does
        person.shall("list", "--snapshot", name, expect=2, why=SAME_NAME)
        for directory in sorted((person.path / "snapshots").iterdir()):
            person.shall("list", "--snapshot", directory.name, why=SAME_NAME)
    two.change("snapshot", "new", "--name", f"{name}-final")
    two.sync()
    one.sync()


def field(land, rng, one, two, number):
    name = f"x-size-{number}"
    one.change("field", "add", name, "--type", "string", "--default", "small")
    two.change("field", "add", name, "--type", "integer", "--default", "0")
    first, second = rng.sample((one, two), 2)
    first.sync()
    refused(land, second, CLASHING_FIELD)
    # the way out: give up the own declaration, which nothing uses
    second.change("field", "remove", name)
    second.sync()
    first.sync()


def run(land, rng):
    origin = land.origin("vehicle")
    kim, lee = land.actor("kim"), land.actor("lee")
    kim.init(origin)
    lee.clone(origin)
    cases = [cycle, retired, declaration, snapshot, field]
    for number, case in enumerate(rng.sample(cases, len(cases)) + [rng.choice(cases)], 1):
        land.lines().append(f"# {case.__name__}")
        kim.sync()
        lee.sync()
        case(land, rng, *rng.sample((kim, lee), 2), number)
        land.converge((kim, lee))
