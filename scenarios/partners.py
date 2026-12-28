"""Two repositories build on the same partner, at different states of it."""

from scenarios import landscape

DESCRIPTION = "vehicle and gateway use different states of sensor, two people move the partner."
KIND = "scheduled"

PARTNERS_READ_ONLY = (
    "xsggktjwthjtzwxx:e271d322486cc86fec0f6bf7ba57d5867d725698a1e425158d7d4cb2fbd164d8"
)
NEEDED_PARTNER = "rgvmtqrkjwgwnvhw:ba03cf890d6e08d6312cae99c0caadb542b372bb33c006713309907c59f4f157"
AFFECTED = (
    "jwhvzqrrpsyhghhh:8d8473e25774bf2be974ff51cdcb151db875f0fbbd36c71b202b7724301c7727",
    "grypkswppzyzwhzg:c9fab3c5b8bab2e63d4e6d3402107a3bfe98680df159514b4c2867e468483e3f",
    "nhgmjzkwzzvgtxhs:ec1ebac6aa9d0beb02db6d4fa461e85ada3776dfbb6006ebbc3bffbe377bbd39",
)
DIVERGING = (
    "twrhnwmjxhpkwghq:154cc84b47096f5554ddc9d4a5838c73edbddf6f36cff838301445dc3c483342",
    "sjhzhjyxtqsvsspk:a6c391b95c08a7b59e9841c34168d68fe5ff56e1b3b4846960113e736eba8377",
)
INACTIVE = ("tkjkqmkhqphvhwms:3b8bba50447b205195235192d37cea247890c7b3ec2d32d93c353728a873892d",)
LATER_WINS = "hhwhmxpvvshghmrk:a834bc8d751a0ccaa2b10d03e0626bef9f81c9b429d2e738a20de6639e45c2fd"
OUTDATED = (
    "kykpzqnwtwnjtzxw:e8ae7cd1f31534ecaeed88a56683b81e227ed38ead92d4f555b3feb29c658ae4",
    "sgmjsmyytszzwvgq:c9638667838f686b4d70d8f7edd93922788e4268620bd71d99e39dd5f6459569",
    "nyhgrzmksjrwgzjy:79a5f37524cf01749ab40e9413fdff8f42b08192d22efbaa25edc8d623936704",
)
USED, ROUNDS = 4, 3


def notices(actor, code):
    found = actor.shall("check").data.get("notices", [])
    return {i.removeprefix("req-") for n in found if n["code"] == code for i in n["ids"]}


def recorded(actor, partner):
    tables = actor.toml("shall.toml")["remote"]
    return next(t["commit"] for t in tables if t["name"] == partner)


class Sensor:
    """The partner, with the state it had at each of its commits."""

    def __init__(self, land, origin):
        self.land = land
        self.actor = land.actor("sara", "sensor")
        self.actor.init(origin)
        self.current = {}
        self.states = {}
        self.names = [f"sensor-{n}" for n in range(1, USED + 1)]
        for name in self.names:
            self.apply(name, self.actor.new(name))
        self.send()

    def apply(self, name, data):
        changed = data["changed"][0]
        self.current[name] = (changed["to"], changed["status"])

    def send(self):
        self.actor.sync()
        self.states[self.actor.head()] = dict(self.current)
        return self.actor.head()

    def move(self, rng, note):
        """Change one requirement that others build on and retire another, then send."""
        changed, retired = rng.sample(self.names, 2)
        self.apply(changed, self.actor.modify(changed, "--text", f"{changed} {note}"))
        status = "retired" if self.current[retired][1] != "retired" else "active"
        self.apply(retired, self.actor.modify(retired, "--status", status))
        return self.send()


def check_diverging(land, sensor, vehicle):
    """Reported for exactly the requirements that have two different versions."""
    direct = sensor.states[recorded(vehicle, "sensor")]
    through = vehicle.through_gateway
    expected = {land.ids[n] for n in sensor.names if direct[n][0] != through[n][0]}
    found = notices(vehicle, "diverging")
    if found != expected:
        both = [sorted(expected), sorted(found)]
        raise landscape.Violation(
            "diverging", f"expected and reported IDs differ: {both}", DIVERGING
        )


def check_outdated(land, sensor, vehicle, anchored):
    """Anchors of the partner are compared with the commit that vehicle records."""
    state = sensor.states[recorded(vehicle, "sensor")]
    anchors = {f"{land.ids[n]}:{v}": n for n, v in sorted(anchored.items())}
    result = vehicle.shall("outdated", *anchors, expect=(0, 1), why=OUTDATED)
    found = {
        anchors[e["anchor"].removeprefix("req-")]: set(e["results"])
        for e in result.data["outdated"]
    }
    expected = {}
    for name, version in anchored.items():
        results = {"changed"} if state[name][0] != version else set()
        results |= {"ended"} if state[name][1] in ("rejected", "retired") else set()
        if results:
            expected[name] = results
    if found != expected:
        details = f"expected {expected}, reported {found}"
        raise landscape.Violation("outdated", [details, str(result)], OUTDATED)


def run(land, rng):
    sensor_origin = land.origin("sensor")
    gateway_origin = land.origin("gateway")
    vehicle_origin = land.origin("vehicle")
    sensor = Sensor(land, sensor_origin)
    anchored = {n: sensor.current[n][0] for n in sensor.names}

    gina = land.actor("gina", "gateway")
    gina.init(gateway_origin)
    gina.change("remote", "add", "sensor", str(sensor_origin))
    for n, name in enumerate(sensor.names, 1):
        gina.new(f"gateway-{n}")
        gina.link(f"gateway-{n}", "depends-on", name)
    gina.sync()

    vera = land.actor("vera", "vera/vehicle")
    vera.init(vehicle_origin)
    vera.change("remote", "add", "sensor", str(sensor_origin))
    vera.change("remote", "add", "gateway", str(gateway_origin))
    for n, name in enumerate(sensor.names, 1):
        vera.new(f"vehicle-{n}")
        vera.link(f"vehicle-{n}", "depends-on", name)
    vera.link("vehicle-1", "refines", "gateway-1")
    vera.sync()
    veit = land.actor("veit", "veit/vehicle")
    veit.clone(vehicle_origin)
    vera.through_gateway = sensor.states[recorded(gina, "sensor")]
    veit.through_gateway = vera.through_gateway
    land.checkpoint(sensor.actor, gina, vera, veit)

    other = land.ids[rng.choice(sensor.names)]
    vera.shall("modify", other, "--text", "not ours", "-m", "x", expect=2, why=[PARTNERS_READ_ONLY])
    # sensor stays reachable through gateway, so only gateway is needed by a link
    vera.shall("remote", "remove", "gateway", expect=2, why=[NEEDED_PARTNER])

    for round_number in range(1, ROUNDS + 1):
        note = f"in round {round_number}"
        # vehicle follows sensor first, gateway later
        before = sensor.states[recorded(vera, "sensor")]
        sensor.move(rng, note)
        moved = vera.change("remote", "update", "sensor")
        state = sensor.states[recorded(vera, "sensor")]
        check_affected(land, sensor, moved, before, state)
        check_diverging(land, sensor, vera)
        check_outdated(land, sensor, vera, anchored)
        ended = {n for n in sensor.names if state[n][1] == "retired"}
        builders = {land.ids[f"vehicle-{sensor.names.index(n) + 1}"] for n in ended}
        if missing := builders - notices(vera, "inactive-target"):
            raise landscape.Violation("inactive target", f"not reported for {missing}", INACTIVE)
        vera.sync()
        gina.change("remote", "update", "sensor")
        gina.sync()
        vera.change("remote", "update", "gateway")
        vera.sync()
        vera.through_gateway = sensor.states[recorded(gina, "sensor")]
        veit.through_gateway = vera.through_gateway
        check_diverging(land, sensor, vera)

        # two people move the same partner, one of them further
        veit.sync()
        first, second = rng.sample((vera, veit), 2)
        sensor.move(rng, f"{note}, first")
        first.change("remote", "update", "sensor")
        later = sensor.move(rng, f"{note}, second")
        second.change("remote", "update", "sensor")
        for person in (first, second):
            person.modify(f"vehicle-{1 if person is vera else 2}", "--rationale", note)
        order = rng.sample((vera, veit), 2)
        for person in (*order, order[0]):
            person.sync()
        for person in order:
            if recorded(person, "sensor") != later:
                details = (
                    f"{person.name} records {recorded(person, 'sensor')}, both sides moved "
                    f"sensor, the later commit is {later}"
                )
                raise landscape.Violation("merge of partners", details, [LATER_WINS])
            check_diverging(land, sensor, person)
            check_outdated(land, sensor, person, anchored)
        land.checkpoint(sensor.actor, gina, vera, veit, converged=True)


def check_affected(land, sensor, data, before, after):
    """A partner that moves names what builds on the requirements it changed or ended."""
    hit = [
        n
        for n in sensor.names
        if before[n][0] != after[n][0]
        or (before[n][1] != after[n][1] and after[n][1] in ("rejected", "retired"))
    ]
    found = {
        i.removeprefix("req-")
        for notice in data.get("notices", [])
        if notice["code"] == "affected"
        for i in notice["ids"]
    }
    missing = {land.ids[f"vehicle-{sensor.names.index(n) + 1}"] for n in hit} - found
    if missing:
        details = f"not named as affected: {sorted(missing)}, notices: {data.get('notices')}"
        raise landscape.Violation("affected", details, AFFECTED)
