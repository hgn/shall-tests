"""A software project includes the requirements of five products as submodules."""

from scenarios import landscape

DESCRIPTION = "A project follows five products that are submodules, and builds an old state."
KIND = "scheduled"

OUTDATED = (
    "sgmjsmyytszzwvgq:c9638667838f686b4d70d8f7edd93922788e4268620bd71d99e39dd5f6459569",
    "nyhgrzmksjrwgzjy:79a5f37524cf01749ab40e9413fdff8f42b08192d22efbaa25edc8d623936704",
    "kykpzqnwtwnjtzxw:e8ae7cd1f31534ecaeed88a56683b81e227ed38ead92d4f555b3feb29c658ae4",
    "jrjjnhmwnwyhqjnp:a0bf219836f820e3a8c2b1bce81c59c20b93d29d3db96035a985aa5726d67640",
)
REPRODUCIBLE = (
    "hpqvnzwzjvqvxkst:960209383d4ca13990a945df7a7a4301327f937ee1b3f8c3f6fa1ebc7e66b4bb",
    "ynpqjvsmjkjsynzr:17da50fccae5cc4fd20b6a513485aa52c96f19f8c6850b759674dfa987285704",
)
RELATIVE = (
    "zvtmhqqmrqmrkxgh:e8fd9e2d65a6fa5dba1e591e76e86f214f2624931b78df3e1913a5c7056fb947",
    "wznjnmnmxmygxrsz:a8ca98e8d724561ee5e87dcacd774f1586c3835ac07a2f80a02e239eab66de9b",
)
# fetch fails and names the partners that it cannot fetch or that are still missing afterwards
INCOMPLETE = (
    "wqqrtnsgmmphzjqj:76e569041bfe3688157d70de460eb8b845c07fa125a698d443e51678a19c9bec"
)
WITHOUT_BRANCH = (
    "tnpthvqxtgkgnqjy:146ac5afd4855948889fa9ccf7b6086fe7fc4afcde3cc2bfc904963df70c7988",
)
SCAN = (
    "qzxhyktnrskmsntz:e7b03bba97ec4b00b0a5237f14a7f47286db24dc28122a7a3c7cddfbb06ba927",
    "szwyvtqwwgyhtpgy:626219596b90db71ca1761d199a5c8be07f4cf868705188e3c3e9c866d095a36",
    "xhqqyprqphmvqxtp:7510645345d06f8e73d7477f8000604ed8c532f124dec0c9999e35ddf0434008",
)
# in the order in which a clone needs them next to each other, partners first
PRODUCTS = {
    "sensor": (),
    "brake": (),
    "display": (),
    "gateway": ("sensor",),
    "vehicle": ("brake", "sensor", "gateway", "display"),
}
ROUNDS = 3


class System:
    """The five products, their owners, and what every commit of them holds."""

    def __init__(self, land, rng):
        self.land, self.rng = land, rng
        self.owners = {}
        self.names = {}
        # requirement name -> (version, status), and the same as it was at each commit
        self.current = {}
        self.states = {}
        self.changes = {}
        self.fetch_faults = []
        for product, partners in PRODUCTS.items():
            origin = land.origin(product)
            # the workspace of the owners, where the relative addresses of partners lead
            owner = land.actor(f"owner-{product}", f"work/{product}")
            owner.init(origin)
            self.owners[product] = owner
            self.names[product] = []
            for partner in partners:
                owner.change("remote", "add", partner, f"../{partner}")
            for n in range(1, 4):
                name = self.add(product)
                if partners:
                    target = f"{partners[(n - 1) % len(partners)]}-{n}"
                    owner.link(name, "depends-on", target)
            self.send(product)

    def apply(self, name, data):
        changed = data["changed"][0]
        self.current[name] = (changed["to"], changed["status"])

    def add(self, product):
        name = f"{product}-{len(self.names[product]) + 1}"
        self.apply(name, self.owners[product].new(name))
        self.names[product].append(name)
        return name

    def send(self, product):
        owner = self.owners[product]
        owner.sync()
        self.record(product, owner)

    def record(self, product, copy):
        head = copy.head()
        self.states[head] = {n: self.current[n] for n in self.names[product]}
        self.changes[head] = set(self.land.has[copy.origin_key()])

    def move(self, product, note):
        owner = self.owners[product]
        name = self.rng.choice(self.names[product])
        action = self.rng.choices(("text", "status", "new"), (5, 2, 1))[0]
        if action == "new":
            self.add(product)
        elif action == "status":
            status = self.rng.choice(("active", "retired", "rejected"))
            self.apply(name, owner.modify(name, "--status", status, "--rationale", note))
        else:
            self.apply(name, owner.modify(name, "--text", f"{name} {note}"))

    def step(self, number):
        """Products move on, those that build on them follow where their owners like."""
        for product in self.rng.sample(sorted(PRODUCTS), 3):
            self.move(product, f"in round {number}")
            self.send(product)
        for product in ("gateway", "vehicle"):
            partners = PRODUCTS[product]
            for partner in self.rng.sample(partners, self.rng.randint(1, len(partners))):
                self.owners[product].change("remote", "update", partner)
            self.send(product)


class Project:
    """A working copy of the software project."""

    def __init__(self, land, system, actor):
        self.land, self.system, self.actor = land, system, actor

    def sub(self, product):
        return self.actor.at(self.actor.path / "requirements" / product)

    def adopt(self, product):
        """The model of a submodule follows the commit that is checked out."""
        sub = self.sub(product)
        self.land.upstream[sub.path] = self.system.owners[product].origin_key()[0]
        self.land.has[sub.key()] = set(self.system.changes[sub.head()])
        return sub

    def missing(self, product):
        result = self.sub(product).shall("check", expect=(0, 1))
        errors = result.data["errors"]
        return [e["message"] for e in errors if e["code"] == "remote-missing"]

    def fetch(self, product):
        """Get the partners, which are the sibling submodules."""
        if not PRODUCTS[product]:
            return
        sub = self.sub(product)
        result = sub.shall("plumbing", "fetch", expect=(0, 2), why=WITHOUT_BRANCH)
        missing = self.missing(product)
        if not missing:
            if result.code:
                raise landscape.Violation("partners", [product, str(result)], RELATIVE)
            return
        # which partners it is about, the names are data and not wording
        names = [p for p in PRODUCTS[product] if any(p in message for message in missing)]
        message = result.data.get("error", {}).get("message", "")
        if result.code != 2:
            fault = f"{product}: fetch ends with {result.code} and leaves {names} missing"
            self.system.fetch_faults.append((fault, str(result)))
        elif unnamed := [n for n in names if n not in message]:
            fault = f"{product}: the failed fetch does not name {unnamed}"
            self.system.fetch_faults.append((fault, str(result)))
        # what a person can do: bring the branch of the siblings up to date
        for partner in PRODUCTS[product]:
            sibling = self.adopt(partner)
            before = sibling.head()
            sibling.shall("plumbing", "branch", "main")
            sibling.sync()
            sibling.git("checkout", "-q", "--detach", before)
        sub.shall("plumbing", "fetch", why=WITHOUT_BRANCH)
        if faults := self.missing(product):
            raise landscape.Violation("partners", [product, *faults], RELATIVE)

    def code(self):
        """The anchors in the code, by product and requirement name."""
        anchors = {}
        for product in PRODUCTS:
            file = self.actor.path / "code" / f"{product}.c"
            lines = file.read_text().splitlines() if file.exists() else []
            anchors[product] = dict(line.split()[1:3] for line in lines)
        return anchors

    def write_code(self, product, anchors):
        lines = [f"// {name} {anchor}\n" for name, anchor in sorted(anchors.items())]
        self.actor.write(f"code/{product}.c", "".join(lines))

    def anchor(self, name, state):
        return f"{self.land.ids[name]}:{state[name][0]}"

    def implement(self, product):
        """Bring the code to the requirements of the checked out state, some stay behind."""
        state = self.system.states[self.sub(product).head()]
        anchors = self.code()[product]
        for name in self.system.names[product]:
            if name in state and (name not in anchors or self.system.rng.random() < 0.5):
                anchors[name] = self.anchor(name, state)
        if product == "vehicle" and "sensor-1" not in anchors:
            through = self.partner_state("sensor")
            anchors |= {n: self.anchor(n, through) for n in self.system.names["sensor"][:3]}
        self.write_code(product, anchors)

    def partner_state(self, partner):
        tables = self.sub("vehicle").toml("shall.toml")["remote"]
        commit = next(t["commit"] for t in tables if t["name"] == partner)
        return self.system.states[commit]

    def outdated(self, product):
        """What shall says about the code, checked against the model."""
        sub = self.sub(product)
        state = dict(self.system.states[sub.head()])
        if product == "vehicle":
            state |= self.partner_state("sensor")
        anchors = self.code()[product]
        args = [anchor for _, anchor in sorted(anchors.items())]
        result = sub.shall("outdated", *args, expect=(0, 1), why=OUTDATED)
        names = {anchor: name for name, anchor in anchors.items()}
        found = {
            names[e["anchor"].removeprefix("req-")]: sorted(e["results"])
            for e in result.data["outdated"]
        }
        expected = {}
        for name, anchor in anchors.items():
            results = ["changed"] if anchor.split(":")[1] != state[name][0] else []
            results += ["ended"] if state[name][1] in ("rejected", "retired") else []
            if results:
                expected[name] = sorted(results)
        if found != expected:
            details = f"{product}: expected {expected}, reported {found}"
            raise landscape.Violation("outdated", [details, str(result)], OUTDATED)
        return found

    def scan(self):
        """All the code at once, every reference belongs to one of the five products."""
        states = {p: self.system.states[self.sub(p).head()] for p in PRODUCTS}
        expected, current = {}, 0
        for file in sorted((self.actor.path / "code").glob("*.c")):
            for number, line in enumerate(file.read_text().splitlines(), 1):
                name, anchor = line.split()[1:3]
                version, status = states[name.rpartition("-")[0]][name]
                results = ["changed"] if anchor.split(":")[1] != version else []
                results += ["ended"] if status in ("rejected", "retired") else []
                if results:
                    places = expected.setdefault(anchor, (sorted(results), []))[1]
                    places.append((f"code/{file.name}", number))
                else:
                    current += 1
        code = 1 if expected else 0
        result = self.actor.shall("outdated", "--scan", ".", expect=code, why=SCAN)
        found = {
            e["anchor"].removeprefix("req-"): (
                sorted(e["results"]),
                [(p["path"], p["line"]) for p in e["places"]],
            )
            for e in result.data["outdated"]
        }
        if (found, result.data["current"]) != (expected, current):
            details = f"expected {current} current and {expected}, reported {found}"
            raise landscape.Violation("scan", [details, str(result)], SCAN)
        return found

    def build(self):
        """Everything the project reads from the checked out state."""
        seen = {}
        for product in PRODUCTS:
            sub = self.sub(product)
            seen[product] = (
                sub.head(),
                self.outdated(product),
                sub.shall("list", "--all", "--full").data["requirements"],
            )
        seen["scan"] = self.scan()
        return seen

    def checkpoint(self):
        subs = [self.adopt(product) for product in PRODUCTS]
        self.land.checkpoint(*self.system.owners.values(), *subs)


def same_build(one, two, what):
    for product in (*PRODUCTS, "scan"):
        if one[product] != two[product]:
            details = f"{what}: {product} differs\n{one[product]}\n{two[product]}"
            raise landscape.Violation("reproducible", details, REPRODUCIBLE)


def run(land, rng):
    system = System(land, rng)
    hub = land.origin("project", listed=False)
    pete = land.actor("pete", "project")
    land.actor("pete", ".").git("init", "-q", str(pete.path))
    pete.git("remote", "add", "origin", str(hub))
    for product in PRODUCTS:
        pete.git("submodule", "--quiet", "add", f"../{product}", f"requirements/{product}")
    project = Project(land, system, pete)
    for product in PRODUCTS:
        project.fetch(product)
        project.implement(product)

    builds = []

    def commit(message):
        pete.git("add", "-A")
        pete.git("commit", "-qm", message)
        variable = f"state_{len(builds)}"
        land.remember(variable, pete.head(), pete, "rev-parse", "HEAD")
        builds.append((pete.head(), project.build()))

    commit("state 0")
    for number in range(1, ROUNDS + 1):
        system.step(number)
        for product in rng.sample(sorted(PRODUCTS), len(PRODUCTS)):
            pete.git("submodule", "--quiet", "update", "--remote", f"requirements/{product}")
            project.fetch(product)
            project.outdated(product)
            project.implement(product)
        commit(f"state {number}")
        project.checkpoint()
    pete.git("push", "-q", "-u", "origin", "main")

    old, build = builds[rng.randrange(len(builds) - 1)]
    pete.git("checkout", "-q", old)
    pete.git("submodule", "--quiet", "update")
    for product in PRODUCTS:
        project.fetch(product)
    same_build(build, project.build(), "the old state built again")
    pete.git("checkout", "-q", "main")
    pete.git("submodule", "--quiet", "update")

    nina = land.actor("nina", "newdev")
    land.actor("nina", ".").git("clone", "-q", "--recurse-submodules", str(hub), str(nina.path))
    fresh = Project(land, system, nina)
    for product in PRODUCTS:
        fresh.fetch(product)
    same_build(builds[-1][1], fresh.build(), "a new clone")

    sub = fresh.sub("brake")
    origin = system.owners["brake"].origin_key()[0]
    land.upstream[sub.path] = origin
    land.has[sub.path, "main"] = set(system.changes[sub.head()])
    sub.shall("plumbing", "branch", "main")
    sub.sync()
    system.apply("brake-1", sub.modify("brake-1", "--text", "changed inside of the project"))
    sub.sync()
    system.record("brake", sub)
    pete.git("submodule", "--quiet", "update", "--remote", "requirements/brake")
    project.outdated("brake")
    commit("state after work in a submodule")
    project.checkpoint()
    if system.fetch_faults:
        faults, examples = zip(*system.fetch_faults)
        details = ["\n".join(faults), examples[0]]
        raise landscape.Violation("incomplete fetch", details, [INCOMPLETE])
