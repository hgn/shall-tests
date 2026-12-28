# Scenarios: Shall in a bigger system

The cases in `cases/` check one rule at a time in a small repository. The scenarios ask another
question: does everything still fit together when several people and agents work for a while, in
several repositories, at the same time? They are not about size. A few dozen requirements are enough,
their text has no meaning, and nothing is implemented from them.

```
./run-scenarios.py /path/to/shall                    all scenarios
./run-scenarios.py /path/to/shall team submodules    only some of them
./run-scenarios.py /path/to/shall team --seed 7      with another sequence of actions
./run-scenarios.py --list                            names and descriptions
```

## Reproducible

- **Scheduled scenarios** run one command after another. The seed decides who does what and when, so
  the same seed gives the same sequence. IDs and times differ in every run, so the scripts use names
  such as `brake-3`, never an ID.
- **Race scenarios** start commands at the same moment. Which one wins is up to the operating system,
  and that is the point. They run several rounds and only check what has to be true whoever wins.
- **Every command is recorded** in `journal.sh`, with its directory, its actor and its exit code. If a
  scenario fails, its directory is kept and the output names it, the seed and the violated rule.

## What always has to be true

These checks run after every phase of every scenario. Each one names the requirements it follows
from, and the program is never asked for more than they say.

| Check | Meaning |
|---|---|
| sound | `shall check --history` finds no error in any copy, nor in a fresh clone of the origin |
| nothing lost | Every change that a command reported as successful is in the log, exactly once |
| same everywhere | After everyone has exchanged changes, all copies list the same requirements, versions, fields, links and terms |
| only grows | Whatever a log contained at an earlier checkpoint, it still contains |
| clean | No uncommitted files, no lock files, no conflict markers |
| one commit | A successful write command makes one commit, a failed one changes nothing |
| anchors hold | An anchor that was valid once is never reported as unknown |

## The scenarios

The system is a small vehicle: a repository `vehicle` with the requirements of the whole system, and
four products, `brake`, `sensor`, `gateway` and `display`, each with its own requirements. `gateway`
also uses `sensor`, so that `vehicle` reaches `sensor` on two ways.

| Name | Kind | What happens | What could go wrong |
|---|---|---|---|
| `submodules` | scheduled | A software project includes all five repositories as Git submodules and has code with anchors. Products move on, the project follows later, one by one. An old state of the project is checked out and built again. | Wrong state is compared, old anchors become unknown, a new clone with submodules differs from the old one, relative addresses of partners, a fetch that succeeds and leaves a partner missing |
| `detached` | scheduled | Somebody writes and exchanges inside of a submodule, where no branch is checked out, then the project updates its submodules. | A change is reported as successful and then lost |
| `partners` | scheduled | `vehicle` and `gateway` use different states of `sensor`. Requirements that others build on are changed and retired. Two people move the same partner at the same time. | Diverging states go unnoticed, or the merge takes the older one |
| `team` | scheduled | Five people with their own copies create, change, link and retire requirements, exchange at different times, and decide conflicts for one side or the other. | Lost changes, copies that never become equal, decisions that come back |
| `structure` | scheduled | One person renames groups, labels and fields and removes terms, while others still use them in copies that are days old. | A merge that is invalid, or work that can no longer be sent |
| `crossing` | scheduled | Two changes that are fine alone but not together: links that form a cycle, a link to something just retired, a declaration removed on one side and used on the other, the same snapshot name twice. | An invalid state reaches the origin, or somebody cannot continue afterwards |
| `branches` | scheduled | Long-lived branches in their own worktrees are merged in both directions several times. A release is frozen as a snapshot and compared later. | Log entries twice or missing, a wrong common ancestor, a snapshot that changes |
| `agents` | race | Eight agents write in the same directory at the same time, while others read. | Lost changes, broken index, a reader that sees half a change or fails because of a write |
| `rush` | race | Eight copies call `shall sync` at the same moment, again and again, until everyone has everything. | Someone fails only because others were faster |
| `outage` | race | Commands are killed with SIGKILL at random moments, partners cannot be reached, a push is refused. Then work goes on. | A copy that needs repair by hand, a half-finished merge |

`shall` can only promise what a requirement says. If a scenario shows behavior that no requirement
covers, this is a gap: the scenario reports it as a `note` and does not fail, until the requirement
is decided.

## Limits

One scenario takes at most about a minute, all of them together a few minutes with `-j 4`. Whoever
wants to search longer runs more seeds:

```
./run-scenarios.py /path/to/shall --seeds 1-20
```
