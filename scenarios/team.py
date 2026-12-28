"""Five people work on the same requirements and exchange whenever they like."""

DESCRIPTION = "Five people create, change, link and retire, and decide their conflicts."
KIND = "scheduled"

PEOPLE = ("anna", "bert", "cleo", "dora", "emil")
LABELS = ("safety", "comfort")
TERMS = ("Caliper", "Rotor", "Booster")
STATUSES = ("draft", "active", "rejected", "retired")
PHASES, STEPS, MOST = 3, 24, 30


def run(land, rng):
    origin = land.origin("brake")
    team = [land.actor(name) for name in PEOPLE]
    first = team[0]
    first.init(origin)
    for label in LABELS:
        first.change("label", "add", label)
    names = []

    def new(actor):
        names.append(f"brake-{len(names) + 1}")
        actor.new(names[-1])

    for _ in range(6):
        new(first)
    first.sync()
    for actor in team[1:]:
        actor.clone(origin)

    def choose(actor, note):
        def side(key, alone):
            answers = ["mine", "theirs"]
            if alone and key[0] == "req":
                answers.append(["--text", f"combined by {actor.name} {note}"])
            return rng.choice(answers)

        return side

    for phase in range(PHASES):
        for step in range(phase * STEPS, (phase + 1) * STEPS):
            actor = rng.choice(team)
            action = rng.choices(
                ("new", "text", "status", "labels", "link", "unlink", "term", "exchange"),
                (10, 28, 8, 8, 12, 6, 10, 18),
            )[0]
            known = actor.known(names)
            name = rng.choice(known)
            note = f"{actor.name} in step {step}"
            if action == "new" and len(names) < MOST:
                new(actor)
            elif action == "text":
                actor.modify(name, "--text", f"{name} changed by {note}")
            elif action == "status":
                actor.modify(name, "--status", rng.choice(STATUSES), "--rationale", note)
            elif action == "labels":
                labels = sorted(rng.sample(LABELS, rng.randint(0, len(LABELS))))
                actor.modify(name, "--labels", ",".join(labels), "--rationale", note)
            elif action == "link" and len(known) > 1:
                # from a newer requirement to an older one, so that no cycle can form
                target, source = sorted(rng.sample(known, 2), key=names.index)
                actor.link(source, rng.choice(("depends-on", "refines")), target)
            elif action == "unlink":
                linked = [n for n in known if actor.requirement(n).get("link")]
                if linked:
                    source = rng.choice(linked)
                    link = actor.requirement(source)["link"][0]
                    actor.change(
                        "unlink", land.ids[source], link["type"], link["target"], logs=[source]
                    )
            elif action == "term":
                word(actor, rng, note)
            else:
                actor.exchange(choose(actor, f"in step {step}"))
            if step == phase * STEPS + STEPS // 2:
                land.checkpoint(*team)
        for actor in rng.sample(team, len(team)):
            actor.exchange(choose(actor, f"after phase {phase}"))
        land.converge(team)


def word(actor, rng, note):
    term = rng.choice(TERMS)
    found = [t for t in actor.shall("term", "--all").data["terms"] if t["term"] == term]
    message = ("--description", f"{term} as said by {note}")
    if not found or found[0]["status"] == "removed":
        actor.term("add", term, *message)
    elif rng.random() < 0.3:
        actor.term("remove", term)
    else:
        actor.term("modify", term, *message)
