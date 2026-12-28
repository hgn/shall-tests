"""Eight agents write in the same directory while others read."""

import collections
import threading

from scenarios import landscape

DESCRIPTION = "Eight agents write in the same directory at the same time, while others read."
KIND = "race"

ONE_AFTER_ANOTHER = (
    "kmyktspqtzhghjhr:770278763faf972b30af641d05f49435a0ce896000303314fa642266e95274d0",
    "ywmxmtwwgwpmrkzt:4442007ed673cda9d2464d371b4592001b1f8f70942ebc012252485a583559a9",
    "kskwvwrstxnztsqs:51b199c6ec58762515be8836011bfb90feb338c5102601f5dc5e4cd8664f5ac0",
)
AGENT_IN_LOG = (
    "sjkgnvrjvpwgxjxq:92795ef983266c0278e9a27c619453b29f3514eb40d8306093c91ffc69da8d7d",
)
# a command that only reads shows the state before or after a change and does not fail because of it
WHILE_WRITING = (
    "jzxtntzgyghnssmh:9e675959892781c1796abb0255d5f09ef6954d5b6fd96d3b0027153e10872310"
)
AGENTS, READERS = 8, 3
WRITES = 3


def writer(land, agent, number, plan):
    for step, action in enumerate(plan):
        own = f"{agent.name}-{number}-{step}"
        if action == "new":
            agent.new(own)
        elif action == "shared":
            # everybody changes the same requirement
            agent.modify("shared", "--text", f"shared by {own}")
        elif action == "link":
            agent.new(own)
            agent.link(own, "depends-on", "shared")
        else:
            agent.change("label", "add", own)


class Readers:
    """What all readers saw that was not a state before or after a write."""

    def __init__(self, land):
        self.land = land
        self.counts = collections.Counter()
        self.examples = {}

    def saw(self, what, example):
        with self.land.lock:
            self.counts[what] += 1
            self.examples.setdefault(what, str(example))

    def read(self, actor, stop):
        # requirement -> the versions this reader saw, in their order; all texts are unique
        seen = {}
        for _ in range(60):
            shared = self.land.ids["shared"]
            for command in (("list", "--all", "--full"), ("check",), ("show", shared)):
                result = actor.shall(*command, expect=None)
                errors = result.data.get("errors", [])
                for code in sorted({e["code"] for e in errors}):
                    self.saw(f"shall {command[0]}: error {code}", result)
                if result.code and not errors:
                    self.saw(f"shall {command[0]}: exit {result.code}", result)
                if result.code or errors:
                    continue
                if command[0] == "list":
                    listed = result.data["requirements"]
                    for fault in mixed(listed, seen):
                        self.saw(f"shall list: {fault}", result)
                elif command[0] == "show":
                    for fault in went_back([result.data["requirement"]], seen):
                        self.saw(f"shall show: {fault}", result)
            if stop.is_set():
                break

    def check(self):
        if self.counts:
            counts = [f"{n} times {what}" for what, n in sorted(self.counts.items())]
            examples = [self.examples[what] for what in sorted(self.examples)]
            details = ["\n".join(counts), examples[0]]
            raise landscape.Violation("reading during a write", details, [WHILE_WRITING])


def went_back(requirements, seen):
    faults = []
    for requirement in requirements:
        versions = seen.setdefault(requirement["id"], [])
        version = requirement["version"]
        if version in versions[:-1]:
            faults.append("a change that was seen is gone again")
        elif versions[-1:] != [version]:
            versions.append(version)
    return faults


def mixed(listed, seen):
    """What no single state of the repository can look like."""
    ids = [r["id"] for r in listed]
    faults = went_back(listed, seen)
    if len(set(ids)) != len(ids):
        faults.append("a requirement is listed twice")
    if not all(r.get("content", {}).get("text") for r in listed):
        faults.append("a requirement has no content")
    if set(seen) - set(ids):
        faults.append("a requirement that was seen is gone")
    links = {(r["id"], x["type"], x["target"]) for r in listed for x in r["links"]}
    back = {(x["source"], x["type"], r["id"]) for r in listed for x in r["backlinks"]}
    if links != back:
        faults.append("links and backlinks do not agree")
    return faults


def run(land, rng):
    origin = land.origin("vehicle")
    owner = land.actor("owner", "work")
    owner.init(origin)
    owner.new("shared")
    names = [f"agent-{n}" for n in range(AGENTS)]
    agents = [land.actor(name, "work", {"SHALL_AGENT": name}) for name in names]
    readers = [land.actor(f"reader-{n}", "work") for n in range(READERS)]
    watching = Readers(land)
    # all of them write to the same branch of the same copy
    for number in range(1, land.rounds + 1):
        plans = [rng.choices(("new", "shared", "link", "label"), k=WRITES) for _ in agents]
        before = int(land.probe.git(owner.path, "rev-list", "--count", "HEAD").out)
        known = set(owner.has())
        stop = threading.Event()
        left = [len(agents)]

        def write(agent, plan, number=number, stop=stop, left=left):
            try:
                writer(land, agent, number, plan)
            finally:
                with land.lock:
                    left[0] -= 1
                    if not left[0]:
                        stop.set()

        jobs = [lambda a=a, p=p, w=write: w(a, p) for a, p in zip(agents, plans)]
        jobs += [lambda r=r, s=stop: watching.read(r, s) for r in readers]
        for error in land.parallel(*jobs):
            if error:
                raise error
        written = owner.has() - known
        made = int(land.probe.git(owner.path, "rev-list", "--count", "HEAD").out) - before
        if made != len(written):
            details = f"{len(written)} successful writes, {made} commits"
            raise landscape.Violation("one after another", details, ONE_AFTER_ANOTHER)
        check_agents(land, owner, written)
        owner.sync()
        land.checkpoint(owner)
    watching.check()


def check_agents(land, owner, written):
    entries = [e for log in landscape.logs_of(owner.path).values() for e in log]
    agents = {e["message"]: e.get("agent") for e in entries}
    wrong = [
        f"{c.message!r} has the agent {agents[c.message]}"
        for c in sorted(written, key=lambda c: c.message)
        if c.logs and agents[c.message] != c.author.split()[0]
    ]
    if wrong:
        raise landscape.Violation("agent", wrong, AGENT_IN_LOG)
