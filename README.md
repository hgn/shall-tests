# shall-tests: test cases for every implementation of Shall

These cases check whether a program behaves as the
[requirements](https://github.com/hgn/shall-requirements) of `shall` demand. They do not depend on a
programming language and only use the command line and the files of a repository.

```
./run.py /path/to/shall                 all cases
./run.py /path/to/shall cases/terms     only some of them
./run.py --anchors                      the anchors of all cases, for shall outdated
```

**The requirements are the only source.** A case never defines a rule, it only applies one and names
its anchor. If a case and a requirement contradict each other, the case is wrong. An implementation
that disagrees with a case reports it and does not change it.

When requirements change, `shall outdated` names the cases to look at again:

```
cd requirements && ../run.py --anchors | shall outdated -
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

`in` starts at the directory of the case, which is the parent of `work`. The paths of `write`,
`remove` and `file` start at the directory of `in`. None of them can leave the directory of the
case.

`stdout` is meant for `git`. The text output of `shall` is for people and may change, so a case uses
it only where a requirement defines the exact output.

## Environment

Every case runs with the same settings, no matter who runs it: the Git user is `Test
<test@example.org>`, the first branch is `main`, Git may use local paths as remotes, the locale is
`C.UTF-8` and the time zone UTC. The settings of the user and variables such as `GIT_DIR` or
`SHALL_AGENT` have no effect. There is no terminal, and a step may take 30 seconds.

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

## License

Everything here is under the [BSD Zero Clause License](LICENSE).
