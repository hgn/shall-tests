"""Eight agents write in the same directory while others read."""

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


def reader(land, actor, stop):
    """A write in progress must not make a reading command fail."""
    for _ in range(60):
        for command in (("list", "--all", "--full"), ("check",), ("show", land.ids["shared"])):
            result = actor.shall(*command, expect=None)
            if result.code or result.data.get("errors"):
                codes = {e["code"] for e in result.data.get("errors", [])}
                what = sorted(codes) or result.data.get("error")
                land.note(
                    f"no requirement says what shall {command[0]} shows during a write: "
                    f"exit {result.code}, {what}"
                )
        if stop.is_set():
            break


def run(land, rng):
    origin = land.origin("vehicle")
    owner = land.actor("owner", "work")
    owner.init(origin)
    owner.new("shared")
    names = [f"agent-{n}" for n in range(AGENTS)]
    agents = [land.actor(name, "work", {"SHALL_AGENT": name}) for name in names]
    readers = [land.actor(f"reader-{n}", "work") for n in range(READERS)]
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
        jobs += [lambda r=r, s=stop: reader(land, r, s) for r in readers]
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
