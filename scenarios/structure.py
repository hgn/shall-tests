"""One person restructures while others still work in copies from before."""

from scenarios import landscape

DESCRIPTION = "Groups, labels, fields and terms are renamed and removed under stale copies."
KIND = "scheduled"

# declarations of one side are taken over, a removed one stays if something needs it
DECLARATIONS = (
    "hrqpxmvmsqjtyvkg:744cbcb7e03a402a148dc7806369ed624c9495ca5cb80d94c2fdf9041e086b5e",
    "wnkhxztgnhrqrswt:7dd8c0746c4a441341820cd9d4b5808ca1da271300a18e4aeccc73e863757d3b",
    "gqmqvzswwstxytrh:a59b5bcbc0eeba461fa4f1ba2ee2003517b6f8c5138e7369a59523ba3e2aad7e",
    "kytzsswtzgzkjzgm:77712bff606f0387e6237fa257b6c80adc2ce04e9bdf7f51863c3357c1cfefa3",
)
OTHERS = ("paul", "rita", "sven")
TERMS = ("Caliper", "Rotor", "Booster")
ROUNDS = 3


class Story:
    def __init__(self, land, rng):
        self.land, self.rng = land, rng
        self.names = []
        # what was declared at some time and what olga removed since
        self.groups = {("gui",), ("gui", "left"), ("engine",)}
        self.labels = {f"old-{n}" for n in range(1, ROUNDS + 1)}
        self.removed_groups = set()
        self.removed_labels = set()
        self.kept = set()

    def use(self, actor, note):
        """One change that uses what the copy of the actor declares."""
        config = actor.toml("shall.toml")
        groups = sorted(":".join(g) for g in config.get("groups", []))
        labels = [x for x in config.get("labels", []) if not x.startswith("spare")]
        fields = sorted(n for n, f in config.get("field", {}).items() if not f.get("retired"))
        known = actor.known(self.names)
        action = self.rng.choices(("new", "group", "label", "field", "term"), (3, 3, 3, 2, 2))[0]
        options = []
        if action in ("new", "group"):
            options += ["--group", self.rng.choice(groups)]
        if action in ("new", "label"):
            options += ["--labels", self.rng.choice(labels)]
        if action == "field" and fields:
            field = self.rng.choice(fields)
            value = "7" if field == "x-cost" else f"high in {note}"
            options += [f"--{field}", value]
        if action == "new":
            self.names.append(f"part-{len(self.names) + 1}")
            actor.new(self.names[-1], *options)
        elif action == "term":
            terms = actor.shall("term").data["terms"]
            if active := [t["term"] for t in terms if t["term"] in TERMS]:
                text = f"as {actor.name} says {note}"
                actor.term("modify", self.rng.choice(active), "--description", text)
        elif options:
            actor.modify(self.rng.choice(known), *options, "--rationale", f"{actor.name} {note}")

    def rename_group(self, olga, old, new):
        olga.change("group", "add", ":".join(new))
        for name in olga.known(self.names):
            if tuple(olga.requirement(name)["group"]) == old:
                olga.modify(name, "--group", ":".join(new))
        olga.change("group", "remove", ":".join(old))
        self.groups.add(new)
        self.removed_groups.add(old)

    def rename_label(self, olga, old, new):
        olga.change("label", "add", new)
        for name in olga.known(self.names):
            labels = olga.requirement(name)["labels"]
            if old in labels:
                olga.modify(name, "--labels", ",".join(sorted({*labels, new} - {old})))
        olga.change("label", "remove", old)
        self.labels.add(new)
        self.removed_labels.add(old)

    def used(self, copy):
        current = [copy.requirement(name) for name in copy.known(self.names)]
        groups = {tuple(r["group"][:n]) for r in current for n in range(1, len(r["group"]) + 1)}
        return groups | {x for r in current for x in r["labels"]}, current

    def exchange(self, actor, choose):
        actor.exchange(choose)
        # what a merge needed stays declared, also if nothing uses it later
        self.kept |= self.used(actor)[0]

    def check_declarations(self, copy, removed_fields):
        config = copy.toml("shall.toml")
        used, current = self.used(copy)
        faults = []
        for kind, found, ever, removed, needed in (
            (
                "groups",
                {tuple(g) for g in config.get("groups", [])},
                self.groups,
                self.removed_groups,
                {u for u in used if isinstance(u, tuple)},
            ),
            (
                "labels",
                set(config.get("labels", [])),
                self.labels,
                self.removed_labels,
                {u for u in used if isinstance(u, str)},
            ),
        ):
            if missing := ((ever - removed) | needed) - found:
                faults.append(f"{kind} missing: {sorted(missing)}")
            if back := found - (ever - removed) - self.kept:
                faults.append(f"{kind} removed but declared: {sorted(back)}")
        fields = config.get("field", {})
        for field in removed_fields:
            needed = any(field in r or field in r["content"] for r in current)
            if needed and field not in fields:
                faults.append(f"{field} is used but not declared")
            if field == "x-prio" and field in fields and not fields[field].get("retired"):
                faults.append(f"{field} was removed and is in use again")
        if faults:
            raise landscape.Violation("declarations", faults, DECLARATIONS)


def run(land, rng):
    origin = land.origin("vehicle")
    olga = land.actor("olga")
    olga.init(origin)
    story = Story(land, rng)
    for group in ("gui", "gui:left", "engine"):
        olga.change("group", "add", group)
    for label in sorted(story.labels):
        olga.change("label", "add", label)
    story.labels.add("assumption")  # comes with every new repository
    # nobody uses these, so their removal has to arrive everywhere
    spares = [f"spare-{n}" for n in range(1, ROUNDS + 1)]
    for label in spares:
        olga.change("label", "add", label)
        story.labels.add(label)
    olga.change("field", "add", "x-prio", "--type", "string", "--default", "low")
    for term in TERMS:
        olga.term("add", term, "--description", f"the first meaning of {term}")
    for n in range(1, 10):
        story.names.append(f"part-{n}")
        olga.new(
            f"part-{n}",
            "--group",
            rng.choice(("gui", "gui:left", "engine")),
            "--labels",
            f"old-{n % ROUNDS + 1}",
        )
    # declared after the requirements exist, so that only newer ones carry it
    olga.change("field", "add", "x-cost", "--type", "integer", "--default", "0")
    olga.sync()
    others = [land.actor(name) for name in OTHERS]
    for actor in others:
        actor.clone(origin)

    def choose(key, alone):
        return rng.choice(("mine", "theirs"))

    removed_fields = []
    groups = [("engine",), ("gui", "left")]
    renames = {("engine",): ("motor",), ("gui", "left"): ("gui", "port")}
    fields = ["x-cost", "x-prio"]
    for number in range(1, ROUNDS + 1):
        for actor in others:
            for step in range(rng.randint(1, 3)):
                story.use(actor, f"in round {number}.{step}")
        story.rename_label(olga, f"old-{number}", f"new-{number}")
        if groups:
            old = groups.pop(0)
            story.rename_group(olga, old, renames[old])
        if fields:
            removed_fields.append(fields.pop(0))
            olga.change("field", "remove", removed_fields[-1])
        olga.change("label", "remove", spares[number - 1])
        story.removed_labels.add(spares[number - 1])
        olga.term("remove", TERMS[number - 1])
        olga.sync()
        # one of them works on for a while without having heard of anything
        late = rng.choice(others)
        for step in range(2):
            story.use(late, f"late in round {number}.{step}")
        for actor in rng.sample(others, len(others)):
            story.exchange(actor, choose)
        everyone = [olga, *others]
        for actor in (*everyone, *everyone):
            story.exchange(actor, choose)
        land.checkpoint(*everyone, converged=True)
        story.check_declarations(olga, removed_fields)
