"""Commands are killed, a partner is gone, a push is refused. Then work goes on."""

import shlex
import shutil
import signal
import time

from scenarios import landscape

DESCRIPTION = "Commands are killed at random moments, partners vanish, a push is refused."
KIND = "race"

INTERRUPTED = (
    "ktqjkksgmrkwppnt:da09b195606e02871f99cdae7cb254aae12f327e294a9fc21204e2ee51af52c9",
    "gknnrshnyqtjqqkp:fa8f7d6e4661123bea55aed2cb439e531050fc7c2a859a4d0d8ffdbaa3fb095f",
)
NO_LOSS = ("vvmtmygnmxvgpqnq:4ae4ca9d6aafdae00953e3ba0648504a60332030559cb919a5e53728fa2571e6",)
NO_HALF_MERGE = (
    "wntwqhrvhsvnywhs:bcc0503719f86635c9cea98e797b558bc1b84ce7df984700b4e2ed3a5131109d",
)
RECOVERS = (
    "twwszyyjxrjrqtjr:c2b081788c2dc497d21436d9726bdac9835e6b33e7272f11a4be3f5a4238fbe9",
    "mhgrrxpwxnjtyxrq:97f4025a3d25ce8071353dc131cc814cbf70f2011677b6b5ba01bb62e145d619",
)
UNREACHABLE = (
    "kjjxmgpqyjrkhjms:df847c7a02a14f2309762eb0f701edb04668a6b6b19b79e19b1b1ea88574b53b",
    "qtqtsysrqrjmxxwk:cddfd3636341df203947d3efffaf7cab2875e453c370e6434d45fccaa682c7fe",
    "wjkkygxynzvppttj:75a08438d8bc199e09720c238aaaa72b566120eeb1b262a081f2c521d87b86b7",
)
NOT_SENT = (
    "pqstrnpryqytnsrp:d9dad8f703d8a2df32a98fd8fa4120eec4178746796c48fd314877a48221190c",
    "hjqmsktynsymtpwm:27ba0978dbe5d6e297f6914cb68b10f1ee4d4d2f2d8160a011298b305d79189c",
)
KILLS = 6
SIGNALS = {"KILL": signal.SIGKILL, "INT": signal.SIGINT, "TERM": signal.SIGTERM}
COMMANDS = ("new", "modify", "sync", "snapshot")


def shield_server(land, copy):
    """Let the receiving end of a push of this copy survive a signal, return its lock.

    The origin is a local directory, so git-receive-pack belongs to the process group of the
    command and would die with it, leaving its locks in the origin. A real origin is another
    machine that does not notice the signal. setsid moves it out of the group. flock takes the
    lock before that and passes it on, so it is held as long as the server side runs.
    """
    lock = land.root / "receive-pack.lock"
    wrapper = land.root / "receive-pack"
    setup = land.actor("setup", ".")
    setup.write(
        wrapper.name,
        f'#!/bin/sh\nexec flock -s {shlex.quote(str(lock))} setsid -w git-receive-pack "$@"\n',
    )
    setup.run(["chmod", "+x", str(wrapper)])
    copy.git("config", "remote.origin.receivepack", shlex.quote(str(wrapper)))
    return lock


def wait_for_server(copy, lock):
    result = copy.run(["flock", "-w", "20", str(lock), "true"])
    if result.code:
        raise RuntimeError(f"the server side of a push does not end:\n{result}")


class Outage:
    def __init__(self, land, rng, olaf, pia):
        self.land, self.rng, self.olaf, self.pia = land, rng, olaf, pia
        self.server = shield_server(land, olaf)
        self.count = 0
        # how long each command takes, the moment of a signal is chosen within that
        self.duration = {}

    def command(self, kind):
        """The arguments of one write of olaf, and the log that it changes."""
        self.count += 1
        number = self.count
        if kind == "new":
            return ("new", "--text", f"new {number}"), []
        if kind == "modify":
            return ("modify", self.land.ids["base"], "--text", f"base {number}"), ["base"]
        if kind == "snapshot":
            return ("snapshot", "new", "--name", f"s{number}"), []
        # something has to come in, so that there is a merge to interrupt
        self.pia.sync()
        self.pia.new(f"pia-{number}")
        self.pia.sync()
        self.olaf.new(f"olaf-{number}")
        return ("sync",), []

    def measure(self):
        for kind in COMMANDS:
            args, logs = self.command(kind)
            start = time.monotonic()
            if kind == "sync":
                self.olaf.sync()
            elif kind == "new":
                self.olaf.new(f"measured-{self.count}")
            else:
                self.olaf.change(*args, logs=logs)
            self.duration[kind] = time.monotonic() - start

    def interrupt(self, kind, name):
        olaf, land = self.olaf, self.land
        args, logs = self.command(kind)
        message = land.message(olaf, args)
        before = olaf.head()
        delay = self.rng.uniform(0, 1.1 * self.duration[kind])
        result = olaf.run(
            ["shall", *args, "-m", message, "--json"], interrupt=(SIGNALS[name], delay)
        )
        # a push that was under way still finishes or gives up
        wait_for_server(olaf, self.server)
        what = f"shall {kind} with SIG{name}"
        descends = land.probe.git(olaf.path, "merge-base", "--is-ancestor", before, "HEAD")
        if descends.code:
            raise landscape.Violation("work lost", f"{what}: HEAD left {before}", NO_LOSS)
        if land.probe.git(olaf.path, "rev-parse", "-q", "--verify", "MERGE_HEAD").code == 0:
            raise landscape.Violation("half merge", f"{what}: a merge is unfinished", NO_HALF_MERGE)
        if name == "KILL":
            self.after_kill(what)
        else:
            faults = landscape.unclean(land.probe, olaf.path)
            faults += landscape.sound(land.probe, olaf.path)
            if faults:
                raise landscape.Violation("interrupted", [what, *faults], INTERRUPTED)
        self.account(message, logs, result)

    def account(self, message, logs, result):
        """A command that was interrupted may or may not have made its change."""
        olaf, land = self.olaf, self.land
        subjects = land.probe.git(olaf.path, "log", "--format=%s").out.splitlines()
        if message in subjects and not message.endswith(" sync"):
            keys = [land.key_of(log) for log in logs]
            olaf.has().add(landscape.Change(message, olaf.author, keys))
        elif result.code == 0 and not message.endswith(" sync"):
            details = f"{message!r} ended with 0 and is not in the history"
            raise landscape.Violation("work lost", details, NO_LOSS)

    def after_kill(self, what):
        """SIGKILL cannot be prepared for. The copy still has to be usable without repairs."""
        olaf, land = self.olaf, self.land
        invalid = landscape.sound(land.probe, olaf.path)
        dirty = land.probe.git(olaf.path, "status", "--porcelain").out
        if invalid or dirty:
            result = olaf.shall("recover", "--discard", expect=None)
            if result.code:
                if invalid:
                    details = [f"{what}: the invalid repository cannot be recovered", str(result)]
                    raise landscape.Violation("recover", details, RECOVERS)
                land.note(f"after {what}, recover --discard fails: {result.data['error']}")
        probe = olaf.shall("new", "--text", "after the kill", "-m", f"probe {self.count}",
                           expect=None)  # fmt: skip
        if probe.code:
            locks = sorted(olaf.path.joinpath(".git").rglob("*.lock"))
            locks = [p for p in locks if p.name != "shall.lock"]
            if not locks:
                details = [f"{what}: no write is possible afterwards", str(probe)]
                raise landscape.Violation("recover", details, RECOVERS)
            names = ", ".join(str(p.relative_to(olaf.path)) for p in locks)
            land.note(
                f"after SIGKILL, writes fail until {names} is removed by hand; no requirement "
                "covers locks of a killed command",
                RECOVERS,
            )
            for lock in locks:
                olaf.run(["rm", str(lock)])
            probe = olaf.shall("new", "--text", "after the kill", "-m", f"probe {self.count}")
        olaf.has().add(landscape.Change(f"probe {self.count}", olaf.author))

    def unreachable(self, sensor):
        olaf, land = self.olaf, self.land
        recorded = olaf.toml("shall.toml")["remote"][0]["commit"]
        away = sensor.with_name("sensor-away")
        shutil.move(sensor, away)
        olaf.new(f"offline-{self.count}")
        result = olaf.sync(why=UNREACHABLE)
        shutil.move(away, sensor)
        codes = [n["code"] for n in result.data.get("notices", [])]
        faults = []
        if "remote-unreachable" not in codes:
            faults.append(f"the partner is gone, the notices are {codes}")
        if olaf.toml("shall.toml")["remote"][0]["commit"] != recorded:
            faults.append("the recorded commit of the partner moved")
        if faults:
            raise landscape.Violation("unreachable partner", faults, UNREACHABLE)
        land.lines().append("# the partner is back")

    def refused(self, origin, incoming):
        olaf, land = self.olaf, self.land
        self.count += 1
        if incoming:
            self.pia.sync()
            self.pia.new(f"pia-refused-{self.count}")
            self.pia.sync()
        olaf.new(f"olaf-refused-{self.count}")
        hook = origin / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        land.lines().append(f"# a hook at {origin.name} refuses every push")
        olaf.sync(expect=2, why=NOT_SENT)
        hook.unlink()
        faults = landscape.unclean(land.probe, olaf.path)
        head = land.probe.git(origin, "rev-parse", "main").out.strip()
        if incoming and land.probe.git(olaf.path, "merge-base", "--is-ancestor", head, "HEAD").code:
            faults.append("the merge of what was fetched is not kept")
        if faults:
            raise landscape.Violation("refused push", faults, NOT_SENT)
        olaf.sync(why=NOT_SENT)
        if land.probe.git(origin, "rev-parse", "main").out.strip() != olaf.head():
            raise landscape.Violation("refused push", "the next sync sends nothing", NOT_SENT)


def run(land, rng):
    sensor = land.origin("sensor")
    origin = land.origin("vehicle")
    sara = land.actor("sara", "sensor")
    sara.init(sensor)
    sara.new("sensor-1")
    sara.sync()
    olaf = land.actor("olaf")
    olaf.init(origin)
    olaf.change("remote", "add", "sensor", str(sensor))
    olaf.new("base")
    olaf.sync()
    pia = land.actor("pia")
    pia.clone(origin)
    outage = Outage(land, rng, olaf, pia)
    outage.measure()
    for number in range(1, land.rounds + 1):
        for _ in range(KILLS):
            outage.interrupt(rng.choice(COMMANDS), rng.choice(sorted(SIGNALS)))
        outage.unreachable(sensor)
        outage.refused(origin, incoming=number % 2 == 1)
        land.converge((olaf, pia))
