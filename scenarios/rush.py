"""Many copies send their changes at the same moment."""

from scenarios import landscape

DESCRIPTION = "Eight copies call shall sync at the same moment, again and again."
KIND = "race"

# if the origin has changed again before the changes are sent, shall sync starts over
STARTS_OVER = "kxghnyxtnytgrwyn:f23f23f8273bc56b17bc7c13266f679c0bbc25c53e9afd87d701d42a645f7a0b"
COPIES = 8


def run(land, rng):
    origin = land.origin("brake")
    copies = [land.actor(f"copy-{n}") for n in range(1, COPIES + 1)]
    copies[0].init(origin)
    for copy in copies[1:]:
        copy.clone(origin)
    failures, example = [], None
    for number in range(1, land.rounds + 1):
        for n, copy in enumerate(copies, 1):
            copy.sync()
            copy.new(f"brake-{number}-{n}")
        results = {}
        jobs = [
            lambda c=c: results.__setitem__(c.name, c.sync(expect=None))
            for c in rng.sample(copies, len(copies))
        ]
        for error in land.parallel(*jobs):
            if error:
                raise error
        failed = [results[name] for name in sorted(results) if results[name].code]
        if failed:
            example = example or str(failed[0])
            failures.append(f"round {number}: {len(failed)} of {COPIES} copies failed")
        land.converge(copies)
    if failures:
        details = ["\n".join(failures), example]
        raise landscape.Violation("sync starts over", details, [STARTS_OVER])
