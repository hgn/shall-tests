"""The shared part of the scenarios: actors, the journal, the model and the checks.

An actor works in one directory under its own Git identity. Every command of an actor is recorded
in journal.sh. The model knows for every copy which successful changes it has to contain, so that
the checks can ask for exactly these.
"""

import collections
import hashlib
import json
import os
import random
import shlex
import shutil
import threading
import tomllib
from pathlib import Path

import run

# the requirements each check follows from
CHECKS = {
    "sound": (
        "khsthjxxkmmsnxtm:141d2f6a6133565d9f72cb9fd4e269ab89212b1235e264e9e5ed6ded60e40525",
        "mtxmnwqpnpjjnsmv:8697b62f77ebc53636ec96c6c074dba7accb31b88bcec620f08db3bf2e8e84a1",
        "pthysqtwkvmzgktm:914c90774886d75662a19706e009f484d4d4c03600136a06a0a1d8040ed3af57",
    ),
    "nothing lost": (
        "sqkgmpqnvxvqwhtr:466506059671485d74fa46e7724325c22a46edd2f0ecc662d99dc438c0d0be54",
        "mmrjtmwzzyxyhnzr:130174dff9ecac9efbbcdf5c9801d92bfea39c442d499ac0bd733e42cc2c1e19",
        "kskwvwrstxnztsqs:51b199c6ec58762515be8836011bfb90feb338c5102601f5dc5e4cd8664f5ac0",
        "vvmtmygnmxvgpqnq:4ae4ca9d6aafdae00953e3ba0648504a60332030559cb919a5e53728fa2571e6",
        "hnqqpnyhykgtqrnq:ba2bb9c8a197d1934e93e24deddc0a3c8ba9e7a160d88b3114f1545212c897d3",
        "jzzhmhrtqkjrswwt:8cb3fac1cacc69a396181dad491bdfae635f0dd9fee9f6c21d53ee14d9fdf6d9",
    ),
    "same everywhere": (
        "vpwnvmvshshxtrmn:a45753ed0f1342e2cad3f69f1b976e61bc1b3a3c7e88a774b08cc8b367ee5fa5",
        "rptsqqgjqzxmkqsx:f2b105c5223077ac511ffdb1c0807d9439b099878cc9c4fc2691a89b76173a19",
        "kvhhmtngxnrqhvgn:34eb95f5fbed6edebea89b721760e56a35da7ceb26011ccb4aefedd85cc9c8d2",
        "trvsmxgjgrtjmgzq:7728060ca3cc1f3dfe7d0b2a084f4c3cf49cfecf236a536efdc2e20c80cbad71",
    ),
    "only grows": (
        "sqkgmpqnvxvqwhtr:466506059671485d74fa46e7724325c22a46edd2f0ecc662d99dc438c0d0be54",
        "gyrtgnqkpnrwhwmv:b6db6c5406121ef3a5b51505a918cbf49cdcc983f853031143d557f5b24f90eb",
        "qnkqvszprxrqrzyr:ce06472341fbec966e4cd4dd783d2e649c0ad515d56b5e2115c0847daea69cc7",
    ),
    "clean": (
        "gknnrshnyqtjqqkp:fa8f7d6e4661123bea55aed2cb439e531050fc7c2a859a4d0d8ffdbaa3fb095f",
        "qhhrnywzsjzrkzqp:50908df19004abb7d36643785d672c459bfccb6cc5437574081034061ea4c1d1",
        "ywmxmtwwgwpmrkzt:4442007ed673cda9d2464d371b4592001b1f8f70942ebc012252485a583559a9",
        "tnynxypggknktznh:981b0e4b101ba5709fa91de4eb81a17149ce404eef5e06fc34dc07e1356b94be",
    ),
    "one commit": (
        "kskwvwrstxnztsqs:51b199c6ec58762515be8836011bfb90feb338c5102601f5dc5e4cd8664f5ac0",
        "gknnrshnyqtjqqkp:fa8f7d6e4661123bea55aed2cb439e531050fc7c2a859a4d0d8ffdbaa3fb095f",
        "qtgkmxkhhmgtxtrg:88d2a051dda1a70ce0e362ba9fcac373883a8f3c2d0015953afc60def13be4a1",
    ),
    "anchors hold": (
        "jrjjnhmwnwyhqjnp:a0bf219836f820e3a8c2b1bce81c59c20b93d29d3db96035a985aa5726d67640",
        "qwtngkxwrxqzngmx:79acc3a1160495d7246ef65b9d90c41d802e920b18c5377fabd10319e673b581",
        "gyrtgnqkpnrwhwmv:b6db6c5406121ef3a5b51505a918cbf49cdcc983f853031143d557f5b24f90eb",
    ),
    "conflicts": (
        "nxqvgzxwysrhkkgx:e151b59a8287cbbc6430e2b6c48777868e151433e95046948a68aacf1f44d926",
        "trvsmxgjgrtjmgzq:7728060ca3cc1f3dfe7d0b2a084f4c3cf49cfecf236a536efdc2e20c80cbad71",
        "tygqhgxqnmzhsjjv:4454b580db056245807ad23281ac4fdc057cccce7d3555ab4a8f46ea85a81e72",
        "tthqkjhrgkpgrgww:d1f781534ddecd21dca9eaf5175887b40ad8e53c41a2bc1362df5a92abed2a21",
    ),
    "stays unchanged": (
        "txsyzvtkxhyqpzqs:3742471d6f73f693d5c75f4a53ef6b4c38b9e1fa71287ffc96522edbea43a32c",
        "wntwqhrvhsvnywhs:bcc0503719f86635c9cea98e797b558bc1b84ce7df984700b4e2ed3a5131109d",
    ),
    "json": ("hmmpnxmrgpwgqszm:070360294c11debe43a4271bf38402d6353a09a8c424ce838de06deca66680b7",),
}

# a decision for either side, or for a combination of both, has to work
DECIDING = (
    "xjpqgxnzhwspqvsr:1f3e774a4db4082fb7ac185bc573eedc2667b1a22626133d422729f89a85d089",
    "hyjtsmnkhwzrgntn:75ae3e994b9c392ef464189d2eade769aafe0a56f32ec49858d5a3bed1e03412",
)

# commands that the scenarios expect to succeed, with the requirement that defines them
COMMANDS = {
    "init": "wgrmvywvpnkqzwgt:f4825a2d5ddd576fc916c824aed249d080dc995e6e0b38a315c1b37975a8cbaf",
    "clone": "thtttvzwnwkrqqkp:554d7f765ef0402a515b28213011546c5cfc05c5b281d8c59a5b28294d8db103",
    "new": "phtmvgmgstvrynnz:830bfbca573700e0195ed8a3c474559682a4cf94cff4f85a458f96eecc164afe",
    "modify": "hyttvhrxhrvrwpzv:213745493ea7799816bb6a0eb801c4fe516a1a2e967f0a4b2f19cebe15de2370",
    "link": "jjwnxyxphsyrgvkr:9f06ea766897dacad680445ff05ad31d7207dcb9ec64d8995d27632824926928",
    "unlink": "rhpkgqqjkphksmjj:fc163ae5f0d96a6f7a3e9dc4cd3aa9dd6d45260c11f09ea4cfccfc269dec1fb5",
    "attach": "qmnrxykqtnvtnrkp:bae86cfc30f8c6b1fa12ed5bc6c59e07d3fe301444e7e1d1269258d224f33e25",
    "detach": "mpxtvmjggjnmtmmm:76d7be44c9032edaed00590111169b705bad2e83a419e4c59ea8167114289393",
    "group": "ggkwykhpzzyxxxmq:be91b3cc6fbac800078e368c53f7ea066ef6efb83955f9aae6269b9629cc4cde",
    "label": "wtpyhgwghsqgshhq:ed12c0db000689b2f37fa95b98e689b2d150b5545c4cff2e38e11c4d8e05ff5c",
    "field": "shrymqyknnzvrtsz:6649eef63c2832c925284f4bd8e45f6bc66dcb82b711b6909570c7e224e2c266",
    "remote": "mrsgjtnjjnvjmgvg:c98af49e58550204c75763d3101508dc4fdd83d6ac2338f0b6af553396d5b04b",
    "term": "mkhvwvyymyzqpntw:b2547c431c3cf4d7b9609df185249b25f617e6a66cd4571ccf3fd7fc82f0acf2",
    "snapshot": "zgjjqqnxypkxtgzn:47c2af61a88c845c1f939217b5e4b3f9ad15e78e94f88335dc66f584c96ec0ea",
    "sync": "kvhhmtngxnrqhvgn:34eb95f5fbed6edebea89b721760e56a35da7ceb26011ccb4aefedd85cc9c8d2",
    "recover": "mhgrrxpwxnjtyxrq:97f4025a3d25ce8071353dc131cc814cbf70f2011677b6b5ba01bb62e145d619",
    "show": "knxwggrvykwthnjy:990dceed41b4a19b873d8e6fd239223d2a09aca44f67d7a15e4bd6d84ce11612",
    "list": "kzrmstwxtwyqygps:27fdff2b35a14dc9f2ff3d54524b1c79655d7b017113f921b65a538c6a5bb909",
    "check": "zhpqvrjthhswttry:745281bdb697c0022b3ee83be4f9daef642b1b400c0137a7c8369625a1cbce25",
    "outdated": "kpqtwnhhqxsvyzkg:bfe63d9a8df6285d6a6b956de69acdd029f0e13ade2ed6f207bf913fdade5f25",
    "diff": "mysvssjtspntjzsh:6bf0d217d23eb77792bf31257449acb8f279329aa70d5268f4126e1ae782ada1",
    "merge": "jzmyrnvyppvpvkjg:626711fa34e46a5e8f476a40fd8d7f5acbfd3f5a94c46389e77873f742b6da70",
    "branch": "qkmmvzjjppyxksvg:f880cde105ff08f792529b222eb82630afd741bc45c0660ed1e63e3dcbed17fa",
    "fetch": "wznjnmnmxmygxrsz:a8ca98e8d724561ee5e87dcacd774f1586c3835ac07a2f80a02e239eab66de9b",
    "apply": "hjsrwkwkqhthszxz:11730afb2471052a2d0833457b103c05a86ad42f02063e526a5bcb494c525560",
}

# the commands that make exactly one commit, sync and merge can take over any number
LOCAL_WRITES = ("new", "modify", "link", "unlink", "attach", "detach", "recover", "apply")
ACTIONS = {
    "group": ("add", "remove"),
    "label": ("add", "remove"),
    "field": ("add", "remove"),
    "remote": ("add", "remove", "update"),
    "term": ("add", "modify", "remove"),
    "snapshot": ("new",),
}
# how much of the output of a command is kept for the report
SHOWN = 1500


def random_for(name, seed):
    # a string seeds the same way in every process, unlike a hash
    return random.Random(f"{name} {seed}")


class Violation(Exception):
    """A requirement that the program did not follow."""

    def __init__(self, check, details, anchors=None):
        self.check = check
        self.anchors = CHECKS[check] if anchors is None else tuple(anchors)
        self.details = [details] if isinstance(details, str) else list(details)
        super().__init__(f"{check}: {'; '.join(self.details)}")


class Result:
    def __init__(self, argv, code, out, err):
        self.argv, self.code, self.out, self.err = argv, code, out, err
        try:
            self.data = json.loads(out) if out.startswith("{") else None
        except ValueError:
            self.data = None

    def __str__(self):
        text = (self.out + self.err).strip()
        if len(text) > SHOWN:
            text = f"{text[:SHOWN]}..."
        return f"$ {shlex.join(self.argv)}  (exit {self.code})\n{text}"


class Probe:
    """Runs commands quietly, for the checks: nothing of this goes into the journal."""

    def __init__(self, program, env):
        self.program, self.env = program, env

    def shall(self, path, *args, stdin=None):
        code, out, err = run.run_command([str(self.program), *args], path, self.env, stdin)
        return Result(["shall", *args], code, out, err)

    def git(self, path, *args):
        code, out, err = run.run_command(["git", *args], path, self.env, None)
        return Result(["git", *args], code, out, err)


def term_key(term):
    return ("term", hashlib.sha256(term.lower().encode()).hexdigest())


def logs_of(copy):
    """Return the entries of every log in the files of a copy, by ("req"|"term", key)."""
    logs = {}
    for file in sorted(copy.glob("requirements/*/log.toml")):
        logs["req", file.parent.name] = tomllib.loads(file.read_text())["entry"]
    for file in sorted(copy.glob("terms/*.toml")):
        logs["term", file.stem] = tomllib.loads(file.read_text()).get("entry", [])
    return logs


def sound(probe, copy, fetched=True):
    """Without fetched partners, for a copy made by Git, remote-missing says nothing."""
    result = probe.shall(copy, "check", "--history", "--json")
    if result.data is None:
        return [f"no JSON from check:\n{result}"]
    errors = result.data.get("errors")
    if errors is None:
        return [f"check failed:\n{result}"]
    return [
        f"{e['code']}: {e['message']} {' '.join(e['ids'])}"
        for e in errors
        if fetched or e["code"] != "remote-missing"
    ]


class Change:
    """A change that a command reported as successful.

    logs are the keys of the logs that got an entry with the message, anchors the versions that
    the change produced.
    """

    def __init__(self, message, author, logs=(), anchors=()):
        self.message, self.author = message, author
        self.logs, self.anchors = tuple(logs), tuple(anchors)


def lost(probe, copy, changes):
    """Every change is in the log of the requirement or term and in the history, exactly once."""
    faults = []
    logs = logs_of(copy)
    subjects = collections.Counter(probe.git(copy, "log", "--format=%s", "HEAD").out.splitlines())
    for change in sorted(changes, key=lambda c: c.message):
        if subjects[change.message] != 1:
            count = subjects[change.message]
            faults.append(f"commit {change.message!r} is {count} times in the history")
        for key in change.logs:
            entries = [e for e in logs.get(key, []) if e["message"] == change.message]
            if len(entries) != 1:
                faults.append(f"{change.message!r} is {len(entries)} times in the log of {key[1]}")
            elif entries[0]["author"] != change.author:
                faults.append(f"{change.message!r} has the author {entries[0]['author']}")
    for key, entries in logs.items():
        counts = collections.Counter(e["id"] for e in entries if "id" in e)
        faults += [f"entry {i} is twice in the log of {key[1]}" for i, n in counts.items() if n > 1]
    return faults


def view(probe, copy):
    """Return what a copy says it has, without what may differ between copies."""
    found = {}
    for command in (
        ("list", "--all", "--full"),
        ("term", "--all"),
        ("group",),
        ("label",),
        ("field",),
    ):
        result = probe.shall(copy, *command, "--json")
        data = result.data
        if result.code or data is None:
            found[command[0]] = f"failed:\n{result}"
            continue
        data.pop("sync-needed", None)
        for key, value in data.items():
            if key in ("requirements", "terms", "snapshots"):
                for entry in value:
                    name = entry.get("id") or entry.get("term") or entry.get("name")
                    found[f"{key} {name}"] = entry
            else:
                found[f"{command[0]} {key}"] = value
    return found


def different(probe, copies):
    """Compare what copies, given as a dict of labels and paths, list."""
    faults = []
    views = {label: view(probe, path) for label, path in copies.items()}
    first, *others = views
    for other in others:
        for key in sorted(set(views[first]) | set(views[other])):
            one, two = views[first].get(key), views[other].get(key)
            if one != two:
                text = f"{first}: {json.dumps(one)[:300]}\n{other}: {json.dumps(two)[:300]}"
                faults.append(f"{key} differs\n{text}")
                break
    return faults


def entry_ids(copy):
    return {
        key: {json.dumps(e, sort_keys=True, default=str) for e in entries}
        for key, entries in logs_of(copy).items()
    }


def shrunk(earlier, later):
    """Compare two results of entry_ids()."""
    return [
        f"{len(entries - later.get(key, set()))} entries gone from the log of {key[1]}"
        for key, entries in sorted(earlier.items())
        if entries - later.get(key, set())
    ]


def unclean(probe, copy):
    faults = []
    status = probe.git(copy, "status", "--porcelain", "--untracked-files=all")
    if status.code or status.out:
        faults.append(f"git status:\n{(status.out or status.err).rstrip()}")
    directories = [copy]
    for option in ("--git-dir", "--git-common-dir"):
        directories.append(copy / probe.git(copy, "rev-parse", option).out.strip())
    locks = set()
    for directory in directories:
        for lock in directory.rglob("*.lock"):
            # an empty file that is only used with flock does not block anybody
            if not (lock.name == "shall.lock" and lock.stat().st_size == 0):
                locks.add(str(lock.resolve()))
    faults += [f"lock file left: {lock}" for lock in sorted(locks)]
    patterns = ("requirements/**/*.toml", "terms/*.toml", "snapshots/**/*", "shall.*")
    for pattern in patterns:
        for file in sorted(copy.glob(pattern)):
            if file.is_file() and any(
                line.startswith((b"<<<<<<< ", b">>>>>>> ")) or line == b"======="
                for line in file.read_bytes().splitlines()
            ):
                faults.append(f"conflict marker in {file.relative_to(copy)}")
    return faults


def unknown(probe, copy, anchors):
    if not anchors:
        return []
    result = probe.shall(copy, "outdated", "-", "--json", stdin="\n".join(sorted(anchors)))
    if result.code not in (0, 1) or result.data is None:
        return [f"outdated failed:\n{result}"]
    return [
        f"anchor {entry['anchor']} is unknown"
        for entry in result.data["outdated"]
        if "unknown" in entry["results"]
    ]


def commit_fault(code, data, before, after):
    """Say what is wrong with a local write command.

    before and after are (HEAD, parents of HEAD, git status) around it.
    """
    if code == 0 and data.get("commit"):
        if after[0] != data["commit"]:
            return f"commit {data['commit']} is reported, HEAD is {after[0]}"
        if after[1] != [before[0]]:
            return f"not exactly one commit on {before[0]}, the parents are {after[1]}"
    elif after[0] != before[0]:
        return f"HEAD moved from {before[0]} to {after[0]} without a reported commit"
    elif code and after[2] != before[2]:
        return f"the failed command changed the files:\n{after[2]}"
    return None


class Actor:
    """A person or agent with a Git identity, working in one directory."""

    def __init__(self, land, name, path, env=None):
        self.land, self.name, self.path = land, name, path
        self.extra = env or {}
        self.author = f"{name} <{name}@example.org>"
        config = land.root / f"{name}.gitconfig"
        if not config.exists():
            text = (land.tmp / "gitconfig").read_text()
            text = text.replace("name = Test", f"name = {name}")
            config.write_text(text.replace("test@example.org", f"{name}@example.org"))
        self.env = land.env | {"GIT_CONFIG_GLOBAL": str(config)} | self.extra

    def at(self, path):
        """The same person in another directory."""
        return Actor(self.land, self.name, path, self.extra)

    def branch(self):
        return self.land.probe.git(self.path, "symbolic-ref", "--short", "-q", "HEAD").out.strip()

    def key(self):
        return (self.path, self.branch())

    def head(self):
        return self.land.probe.git(self.path, "rev-parse", "HEAD").out.strip()

    def has(self):
        return self.land.has[self.key()]

    def toml(self, relative):
        return tomllib.loads((self.path / relative).read_text())

    def requirement(self, name):
        """The current state of a requirement in the files, or None."""
        relative = f"requirements/{self.land.ids[name]}/requirement.toml"
        return self.toml(relative) if (self.path / relative).exists() else None

    def known(self, names):
        return [n for n in names if self.requirement(n)]

    def run(self, argv, stdin=None, interrupt=None):
        """Run and record a command. The first word "shall" means the program under test."""
        command = [str(self.land.program), *argv[1:]] if argv[0] == "shall" else argv
        cwd = self.path if self.path.is_dir() else self.land.root
        try:
            code, out, err = run.run_command(command, cwd, self.env, stdin, interrupt)
        except run.StepFailure as failure:
            self.land.record(self, cwd, argv, stdin, str(failure))
            details = f"{shlex.join(argv)}: {failure}"
            raise Violation("json", details, self.land.why(argv)) from None
        result = Result(argv, code, out, err)
        self.land.record(self, cwd, argv, stdin, f"exit {code}", result)
        return result

    def git(self, *args, expect=0):
        result = self.run(["git", *args])
        if expect is not None and result.code != expect:
            raise RuntimeError(f"the scenario cannot go on:\n{result}")
        return result

    def write(self, relative, text):
        path = self.path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        line = f"printf %s {self.land.quote(text)} > {self.land.quote(str(path))}"
        self.land.lines().append(line)

    def state(self):
        """(HEAD, parents of HEAD, status) as commit_fault() takes it."""
        line = self.land.probe.git(self.path, "rev-list", "--parents", "-n", "1", "HEAD")
        head, *parents = line.out.split() or [""]
        status = self.land.probe.git(self.path, "status", "--porcelain", "--untracked-files=all")
        return head, parents, status.out

    def shall(self, *args, expect=0, why=None, stdin=None):
        """Run shall with --json. expect is an exit code, several of them, or None for any."""
        local = args[0] in LOCAL_WRITES or (
            len(args) > 1 and args[1] in ACTIONS.get(args[0], ())
        )
        if args[:2] == ("plumbing", "apply"):
            local = True
        before = None
        alone = not self.land.parallel_job()
        if alone and (local or args[0] == "sync" or args[:2] == ("plumbing", "merge")):
            before = self.state() if (self.path / ".git").exists() else None
        result = self.run(["shall", *args, "--json"], stdin)
        if result.data is None:
            raise Violation("json", f"not exactly one JSON object:\n{result}")
        if before:
            after = self.state()
            if local and (fault := commit_fault(result.code, result.data, before, after)):
                raise Violation("one commit", f"{fault}\n{result}")
            if result.code == 1 and after[0] != before[0]:
                raise Violation("stays unchanged", f"undecided conflicts moved HEAD\n{result}")
        allowed = (expect,) if isinstance(expect, int) else expect
        if allowed is not None and result.code not in allowed:
            anchors = why or self.land.why(["shall", *args])
            wanted = " or ".join(map(str, allowed))
            raise Violation("exit code", f"expected {wanted}:\n{result}", anchors)
        return result

    def change(self, *args, logs=(), stdin=None):
        """Run a write command with a message of its own and add what it did to the model."""
        message = self.land.message(self, args)
        result = self.shall(*args, "-m", message, stdin=stdin)
        if result.data.get("commit"):
            anchors = []
            for changed in result.data.get("changed", []):
                identifier = changed["id"].removeprefix(run.PREFIX)
                anchors.append(f"{identifier}:{changed['to']}")
            keys = [self.land.key_of(log) for log in logs]
            with self.land.lock:
                self.has().add(Change(message, self.author, keys, anchors))
        return result.data

    def new(self, name, *options):
        message = self.land.message(self, ("new", name))
        text = () if "--text" in options else ("--text", f"{name} says {message}")
        result = self.shall("new", *text, *options, "-m", message)
        changed = result.data["changed"][0]
        identifier = changed["id"].removeprefix(run.PREFIX)
        self.land.bind(name, identifier, result)
        anchor = f"{identifier}:{changed['to']}"
        with self.land.lock:
            self.has().add(Change(message, self.author, [("req", identifier)], [anchor]))
        return result.data

    def modify(self, name, *options):
        return self.change("modify", self.land.ids[name], *options, logs=[name])

    def link(self, source, kind, target):
        ids = self.land.ids
        return self.change("link", ids[source], kind, ids[target], logs=[source])

    def unlink(self, source, kind, target):
        ids = self.land.ids
        return self.change("unlink", ids[source], kind, ids[target], logs=[source])

    def term(self, action, term, *options):
        return self.change("term", action, term, *options, logs=[term_key(term)])

    def init(self, origin):
        """A new repository that exchanges with the given origin."""
        self.at(self.land.root).shall("init", str(self.path))
        self.land.has[self.key()] = set()
        self.land.upstream[self.path] = origin
        self.sync(str(origin))

    def clone(self, origin):
        self.at(self.land.root).shall("clone", str(origin), str(self.path))
        self.land.adopt(self.path, origin)

    def origin_key(self):
        return (self.land.upstream[self.path], self.branch())

    def sync(self, *args, expect=0, change=None, why=None):
        """shall sync. change is what the decisions in args add to the model."""
        mine, theirs = self.key(), self.origin_key()
        before = set(self.land.has[theirs])
        result = self.shall("sync", *args, expect=expect, why=why)
        if result.code == 0:
            with self.land.lock:
                if change:
                    self.land.has[mine].add(change)
                self.land.has[mine] |= before
                self.land.has[theirs] |= self.land.has[mine]
        return result

    def predicted(self, theirs):
        """The logs that changed here and there since both had the same."""
        here, there = self.has(), self.land.has[theirs]
        ours = {key for change in here - there for key in change.logs}
        return ours & {key for change in there - here for key in change.logs}

    def exchange(self, choose=None, source=None):
        """sync, or merge the branch of source, and decide what is in conflict.

        choose(key, alone) returns "mine" or "theirs", for a requirement that is the only conflict
        also a list of field options that goes with "mine". Which conflicts there are is known
        beforehand.
        """
        theirs = source.key() if source else self.origin_key()
        command = ("plumbing", "merge", theirs[1]) if source else ("sync",)
        expected = self.predicted(theirs)
        brought = set(self.land.has[theirs])

        def call(*args, expect=0, change=None):
            why = DECIDING if change else None
            if not source:
                return self.sync(*args, expect=expect, change=change, why=why)
            result = self.shall(*command, *args, expect=expect, why=why)
            if result.code == 0:
                self.has().update(brought, [change] if change else [])
            return result

        result = call(expect=(0, 1))
        found = {("req", c["mine"]["id"].removeprefix(run.PREFIX)) for c in
                 result.data["conflicts"]}
        found |= {term_key(c["mine"]["term"]) for c in result.data["term-conflicts"]}
        if found != expected:
            text = [f"conflicts expected: {self.land.describe(expected)}"]
            text.append(f"reported: {self.land.describe(found)}")
            raise Violation("conflicts", [*text, str(result)])
        if not found:
            return result
        return self.decide(result, found, choose, call)

    def decide(self, result, found, choose, call):
        sides = collections.defaultdict(list)
        options = []
        for conflict in result.data["conflicts"]:
            identifier = conflict["mine"]["id"].removeprefix(run.PREFIX)
            sides[("req", identifier)] = identifier
        for conflict in result.data["term-conflicts"]:
            term = conflict["mine"]["term"]
            sides[term_key(term)] = term
        chosen = collections.defaultdict(list)
        # by logical name, the order of IDs differs from run to run
        for key in sorted(found, key=lambda k: self.land.describe([k])):
            side = choose(key, len(found) == 1)
            if isinstance(side, list):
                options, side = side, "mine"
            chosen[f"--{side}" + ("-term" if key[0] == "term" else "")].append(sides[key])
        args = []
        for option, values in sorted(chosen.items()):
            if option.endswith("-term"):
                args += [part for value in values for part in (option, value)]
            else:
                args += [option, ",".join(values)]
        message = self.land.message(self, ("decide",))
        change = Change(message, self.author, sorted(found))
        return call(*args, *options, "-m", message, change=change)


class Landscape:
    """Everything of one run of a scenario, all below one temporary directory."""

    def __init__(self, program, tmp, name, seed, rounds=5):
        self.tmp, self.name, self.seed, self.rounds = tmp, name, seed, rounds
        self.program = Path(program)
        self.root = tmp / "land"
        self.root.mkdir()
        self.env = run.make_environment(tmp)
        # so that hooks and a person who replays the journal find the program as "shall"
        (tmp / "bin").mkdir()
        (tmp / "bin" / "shall").symlink_to(self.program.absolute())
        self.env["PATH"] = f"{tmp / 'bin'}{os.pathsep}{self.env['PATH']}"
        self.probe = Probe(self.program, self.env)
        self.lock = threading.Lock()
        self.local = threading.local()
        self.journal = []
        self.recent = collections.deque(maxlen=6)
        self.ids = {}
        # (directory, branch) -> the changes it has to contain
        self.has = collections.defaultdict(set)
        self.upstream = {}
        # bare repositories in the order of their creation, partners first
        self.origins = []
        self.seen = {}
        self.notes = []
        self.variables = {}
        self.counter = 0
        self.checkpoints = 0

    def actor(self, name, path=None, env=None):
        return Actor(self, name, self.root / (path or name), env)

    def origin(self, name, listed=True):
        """A bare repository. Only listed ones are Shall repositories that get checked."""
        path = self.root / "hub" / name
        path.parent.mkdir(exist_ok=True)
        self.actor("setup", ".").git("init", "-q", "--bare", str(path))
        if listed:
            self.origins.append(path)
        return path

    def adopt(self, copy, origin):
        """A copy that Git or shall just made from an origin."""
        self.upstream[copy] = origin
        branch = self.actor("setup", copy).branch() or "main"
        self.has[copy, branch] = set(self.has[origin, branch])

    def message(self, actor, args):
        with self.lock:
            self.counter += 1
            return f"{actor.name}-{self.counter} {' '.join(map(str, args[:2]))}"

    def note(self, text, anchors=()):
        with self.lock:
            if (text, tuple(anchors)) not in self.notes:
                self.notes.append((text, tuple(anchors)))

    def why(self, argv):
        words = argv[1:3]
        word = words[1] if words[:1] == ["plumbing"] else (words[:1] or [""])[0]
        return (COMMANDS[word],) if word in COMMANDS else ()

    def bind(self, name, identifier, result):
        with self.lock:
            self.ids[name] = identifier
        variable = "id_" + name.replace("-", "_")
        lines = self.lines()
        # the journal has to get the ID from the output, so the command moves into $(...)
        lines[-2] = f"out=$({lines[-2]})"
        command = "printf '%s\\n' \"$out\" | grep -o 'req-[a-z]*' | head -n 1 | cut -c5-"
        lines.append(f"{variable}=$({command})")
        self.variables[identifier] = variable

    def remember(self, variable, value, actor, *command):
        """Give a value of this run a name in the journal, with the Git command that finds it."""
        where = self.quote(str(actor.path))
        self.lines().append(f"{variable}=$(git -C {where} {shlex.join(command)})")
        self.variables[value] = variable

    def key_of(self, log):
        return log if isinstance(log, tuple) else ("req", self.ids[log])

    def describe(self, keys):
        """Name logs by their logical names, for messages and for a stable order."""
        names = {("req", i): n for n, i in self.ids.items()}
        return sorted(names.get(key, f"{key[0]} {key[1][:8]}") for key in keys)

    def quote(self, text):
        """Quote for the shell, with the values of this run replaced by variables."""
        text = text.replace(str(self.root), "\0ROOT\0").replace(str(self.tmp), "\0TMP\0")
        found = [v for v in self.variables if v in text]
        if not found and "\0" not in text:
            return shlex.quote(text)
        for char in '\\"$`':
            text = text.replace(char, "\\" + char)
        for value in sorted(found, key=len, reverse=True):
            text = text.replace(value, "${" + self.variables[value] + "}")
        return '"' + text.replace("\0ROOT\0", "$ROOT").replace("\0TMP\0", "$TMP") + '"'

    def parallel_job(self):
        return getattr(self.local, "lines", None) is not None

    def lines(self):
        return self.local.lines if self.parallel_job() else self.journal

    def record(self, actor, cwd, argv, stdin, outcome, result=None):
        words = " ".join(self.quote(str(a)) for a in argv)
        if stdin is not None:
            words = f"printf %s {self.quote(stdin)} | {words}"
        prefix = "".join(f"{k}={self.quote(v)} " for k, v in sorted(actor.extra.items()))
        config = self.quote(actor.env["GIT_CONFIG_GLOBAL"])
        lines = self.lines()
        lines.append(f"cd {self.quote(str(cwd))}")
        lines.append(f"{prefix}GIT_CONFIG_GLOBAL={config} {words}")
        lines.append(f"# {outcome.splitlines()[0]}")
        if result:
            with self.lock:
                self.recent.append(f"{actor.name} in {cwd.relative_to(self.tmp)}\n{result}")

    def write_journal(self):
        fixed = ("GIT_CONFIG_NOSYSTEM", "LC_ALL", "TZ")
        head = [
            "#!/bin/sh",
            f"# scenario {self.name}, seed {self.seed}; the directories are those of the run",
            f"TMP={shlex.quote(str(self.tmp))}",
            'ROOT="$TMP/land"',
            'export PATH="$TMP/bin:$PATH" HOME="$TMP/home"',
            *(f"export {key}={shlex.quote(self.env[key])}" for key in fixed),
        ]
        (self.tmp / "journal.sh").write_text("\n".join([*head, *self.journal]) + "\n")

    def parallel(self, *jobs):
        """Start functions at the same moment, return what each raised, or None."""
        barrier = threading.Barrier(len(jobs))
        blocks = [[] for _ in jobs]
        errors = [None] * len(jobs)

        def work(number):
            self.local.lines = blocks[number]
            barrier.wait()
            try:
                jobs[number]()
            except Exception as error:  # handed to the caller, a thread would swallow it
                errors[number] = error

        threads = [threading.Thread(target=work, args=(n,)) for n in range(len(jobs))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for block in blocks:
            self.journal += ["(", *block, ") &"]
        self.journal.append("wait")
        return errors

    def checkpoint(self, *actors, converged=False, fetched=True, fresh=True):
        """Run all checks on the copies of the actors and on fresh clones of the origins."""
        self.checkpoints += 1
        self.lines().append(f"# checkpoint {self.checkpoints}")
        copies = {}
        for actor in actors:
            label = str(actor.path.relative_to(self.root))
            copies[label] = actor.path
            self.check_copy(label, actor.path, actor.key(), fetched)
        if fresh:
            where = self.root / f"fresh-{self.checkpoints}"
            where.mkdir()
            for origin in self.origins:
                target = where / origin.name
                result = self.probe.shall(where, "clone", str(origin), str(target), "--json")
                if result.code:
                    raise Violation("sound", f"clone of {origin.name} failed:\n{result}")
                key = (origin, "main")
                self.check_copy(f"clone of {origin.name}", target, key, True, origin.name)
                if converged and any(self.upstream.get(a.path) == origin for a in actors):
                    copies[f"clone of {origin.name}"] = target
        if converged:
            groups = collections.defaultdict(dict)
            for label, path in copies.items():
                upstream = self.upstream.get(path)
                if upstream is None:
                    upstream = self.root / "hub" / path.name
                groups[upstream][label] = path
            for group in groups.values():
                self.require("same everywhere", different(self.probe, group))
        if fresh:
            shutil.rmtree(where)

    def check_copy(self, label, path, key, fetched, memory=None):
        changes = self.has[key]
        anchors = {a for c in changes for a in c.anchors}
        entries = entry_ids(path)
        memory = (memory or path, key[1])
        for check, faults in (
            ("clean", unclean(self.probe, path)),
            ("sound", sound(self.probe, path, fetched)),
            ("nothing lost", lost(self.probe, path, changes)),
            ("anchors hold", unknown(self.probe, path, anchors)),
            ("only grows", shrunk(self.seen.get(memory, {}), entries)),
        ):
            self.require(check, [f"{label}: {f}" for f in faults])
        self.seen[memory] = entries

    def require(self, check, faults, anchors=None):
        if faults:
            raise Violation(check, faults, anchors)

    def converge(self, actors, choose=lambda key, alone: "mine"):
        """Everybody exchanges until all have the same."""
        for actor in actors:
            actor.exchange(choose)
        for actor in actors:
            actor.exchange(choose)
        self.checkpoint(*actors, converged=True)
