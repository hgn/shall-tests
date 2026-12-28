# shall-tests: test cases for every implementation of Shall

These cases check whether a program behaves as the
[requirements](https://github.com/hgn/shall-requirements) of `shall` demand. They do not depend on a
programming language and only use the command line and the files of a repository.

```
./run.py /path/to/shall                 all cases
./run.py /path/to/shall cases/terms     only some of them
./run.py --anchors                      the anchors of all cases, for shall outdated
./run.py --coverage /path/to/shall      the active requirements that no case names
```

**The requirements are the only source.** A case never defines a rule, it only applies one and names
its anchor. If a case and a requirement contradict each other, the case is wrong. An implementation
that disagrees with a case reports it and does not change it.

When requirements change, `shall outdated` names the cases to look at again:

```
cd requirements && (../run.py --anchors; ../run-scenarios.py --anchors) | shall outdated -
```

Longer stories with several people, agents and repositories are in [scenarios](scenarios/README.md):

```
./run-scenarios.py /path/to/shall
```

## A case

A case is a TOML file. It has a `description`, the anchors it `checks`, and steps that run one after
another. It starts in an empty directory called `work` and ends with the first step that differs.

```toml
description = "A changed requirement is reported with the reason"
checks = ["<id>:<version>"]

[[step]]
shall = "init"

[[step]]
shall = "new --text one -m first --json"
json = '{ "changed": [ { "id": "<id A>", "to": "<hash V>" } ] }'

[[step]]
shall = "outdated {A}:{V} --json"
exit = 0
```

Every step has exactly one of these keys:

| Key | Meaning |
|---|---|
| `shall` | Run the program with these arguments, quoted as in a shell |
| `git` | Run Git, to prepare a state or to look at it |
| `write` | Write the file with the text in `content`, or add it at the end with `append = true` |
| `remove` | Remove the file or directory |
| `file` | Look at a file. TOML and JSON are compared by their values with `json` |

These keys can be added:

| Key | Meaning |
|---|---|
| `exit` | The exit code, 0 if it is not given |
| `json` | What the output, or the file, has to contain |
| `stdout` | The exact output, for `git` and for commands without JSON |
| `text` | The exact content of a `file`, with its last line break |
| `absent` | `absent = true` means that there is nothing at the path of `file` |
| `stdin` | The input |
| `in` | The directory, `work` if it is not given. It is created if necessary |
| `env` | Additional environment variables |
| `interrupt` | `"INT"` or `"TERM"`: interrupt a `shall` command with this signal |
| `schema` | The ID of a requirement: the output is a JSON object that fits its attached schema |
| `contains` | A list of texts that all occur in the output |
| `lacks` | A list of texts of which none occurs in the output |
| `terminal` | `terminal = true`: the output goes to a terminal |
| `locked` | `locked = true`: another writer holds the lock of the repository at first |
| `answers` | A list of answers, typed one by one when the program waits for input |
| `editor` | A list of what the editor does, one table for each time it is started |
| `kept` | `kept = true`: the file of the editor is kept, and the output names its path |
| `sort` | Names of IDs, such as `["A", "B"]`, that get their values in ascending order |

`in` starts at the directory of the case, which is the parent of `work`. The paths of `write`,
`remove` and `file` start at the directory of `in`. None of them can leave the directory of the
case.

`schema`, `contains`, `lacks`, `terminal`, `locked` and the keys of dialogs are only for `shall`
steps, and so is `sort`.

`schema` reads the schema from `requirements/`, not from the program. The requirement has to be in
`checks`. The runner knows only the keywords of JSON Schema that the schemas use, and a schema with
another one makes the case invalid.

`contains` and `lacks` are for text output of which a requirement fixes a part. A case never tests
wording that no requirement defines. Names such as `{A:8}` are replaced, placeholders such as
`<date>` are not.

With `terminal`, only the standard output is a terminal, 80 columns wide, which passes the bytes on
unchanged. The input stays as it is and there is no terminal to ask questions on.

With `locked`, the runner holds an exclusive `flock` on `shall.lock` in the Git directory that all
worktrees share, and creates the file if it is missing. The command must still be running after one
second, and until then `HEAD` and `git status` must stay as they were. Then the runner releases the
lock, and the command has to end as the other keys say.

`stdout` is meant for `git`. The text output of `shall` is for people and may change, so a case uses
it only where a requirement defines the exact output.

## Dialogs

With `answers`, the input, the output and the controlling terminal of the program are one terminal,
and `SHALL_AGENT` is not set unless `env` sets it. Whenever the program waits for input, the runner
types the next answer and Enter. Prompts are not defined, so the program counts as waiting when it
has written nothing for a moment and all its processes are asleep. The step fails if answers are
left over, or if the program still waits after the last one. `answers = []` says that it never asks.
An answer can also be a table such as `{ shall = "modify {A} --text z -m m" }`: the runner then runs
this command while the program waits, and it has to succeed. The answers `"\u0003"` and `"\u0004"`
are the keys Ctrl-C and Ctrl-D, typed without Enter. The terminal turns them into an interrupt and
into the end of the input, as it does for a person.

`GIT_EDITOR` is a small program of the runner. It does what the next table of `editor` says, with
these keys, all optional:

- `conflict`: texts that each are between conflict markers in the file.
- `contains`: texts that are somewhere in the file.
- `resolve`: the text that replaces every block from `<<<<<<<` to `>>>>>>>`, markers included.
- `append`: a line added at the end, which the editor removes again when it is started next.
- `exit`: the exit code of the editor.

An empty table leaves the file as it is, with its markers. The file must be outside of the
repository. `exit`, `contains`, `lacks` and `env` work as usual, the other keys about input and
output cannot be used.

IDs are random. A case that needs to know their order gives both requirements the same content,
names them in `sort` in the step that binds the second one, and tells them apart only afterwards.

## Interrupted commands

A step with `interrupt` checks that a write command, whenever a signal arrives, either completes its
change or leaves the repository as a failed command does. It cannot have `exit` or any key about the
output, the terminal or the lock.
Before the step, the repository must have a commit and nothing uncommitted.

The runner keeps a copy of the directory of the case and measures the command once without a signal.
This run must end with 0 and move `HEAD`. Then it runs the command 40 times, each time from the
copy, which it puts back at the same place, so that the paths of remotes stay valid. The signal goes
to the whole process group, as from a terminal, after a delay. The delays are spread evenly from 0
to a bit more than the measured time. After each run:

- `HEAD` is where it was, or a descendant of it. After the exit code 0 it has moved.
- `git status --porcelain --untracked-files=all` shows nothing.
- No Git repository in the case has a `*.lock` file, except an empty `shall.lock` used with `flock`.
- `shall check` succeeds.

Nothing else is said about the exit code, since a signal can arrive before a program is prepared for
it or after its commit. A step that passes does not prove that there is no moment at which an
interruption does harm, it only did not hit one. The case goes on with the result of the run without
a signal.

## Environment

Every case runs with the same settings, no matter who runs it: the Git user is `Test
<test@example.org>`, the first branch is `main`, Git may use local paths as remotes, the locale is
`C.UTF-8` and the time zone UTC. Git starts no maintenance of its own, whose lock would look like
one that the program left. The settings of the user and variables such as `GIT_DIR` or `SHALL_AGENT`
have no effect. There is no terminal, and a command may take 30 seconds.

## Comparing JSON

- Keys that the case does not name are ignored, since programs may output more.
- Lists have to be equal in length and order. Only the order of the findings in `errors` and
  `notices` is free.
- Some values are different in every run. A placeholder says what is allowed there:

| Placeholder | Meaning |
|---|---|
| `"<id A>"`, `"<hash V>"`, `"<commit C>"` | A value of this form. It gets the name, and has to be the same wherever the name is used again |
| `"<id>"`, `"<hash>"`, `"<commit>"`, `"<date>"`, `"<text>"` | Any value of this form. A text is not empty |
| `"<list>"` | Any list that is not empty |
| `"<absent>"` | The key must not be there |

In JSON a placeholder is always the whole string, in `stdout` it can be a part of the output. A name
starts with a capital letter, followed by letters and digits. `{A}` in a later step stands for the
value with this name, also as a part of a string, and `{A:8}` for its first 8 characters. Messages
are never compared, since the requirements do not define their wording.

`shall` puts `req-` in front of every ID of a requirement that it outputs, and takes an ID with or
without it. The files of a repository hold the ID alone. So `<id>` and `<id A>` demand the prefix,
while the name `A` stands for the ID without it:

- What `shall` outputs is written `req-{A}`, `req-{A}:{V}` or `req-{A:8}`.
- Arguments and the input are `{A}`, as `shall` takes both forms. A filter is the exception, it
  compares with the form of the JSON: `req.id == "req-{A}"`.
- Files, their paths and the output of `git` have `{A}`.
- `lacks = ["{A}"]` rules out both forms.
- An anchor that `shall outdated` reports as unknown is expected as it was given.

The anchors in `checks` are input and have no prefix.

## License

Everything here is under the [BSD Zero Clause License](LICENSE).
