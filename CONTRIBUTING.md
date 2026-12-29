# Contributing

A new case is welcome, above all one that finds a bug. [README.md](README.md) explains the format.

- **The requirements decide what is right**, not a program. Find the
  [requirement](https://github.com/hgn/shall-requirements) first and name it in `checks`. If there is
  none, or if it can be read in two ways, please [open an
  issue](https://github.com/hgn/shall-requirements/issues) there instead of writing a case.
- **A case checks one thing**, and its `description` says which. Only compare what the requirement
  fixes, not the wording of a message.
- **`./run.py --coverage /path/to/shall`** lists the requirements that no case names yet. That is a
  good place to start.
- **A program fails a case?** Then one of them is wrong. If you think it is the case, open an issue
  here with the ID of the requirement.

Before you send a pull request, run the case against a program such as
[shall-go](https://github.com/hgn/shall-go). It should pass, or fail because of a real bug. In the
second case, please say so.

Changes to `run.py` and `run-scenarios.py` need a test in `run-test.py` or `test-scenarios.py`.

Please commit with `git commit -s`. With this line you confirm the [Developer Certificate of
Origin](https://developercertificate.org): you wrote the change or may pass it on, under the
[license](LICENSE) of this repository.
