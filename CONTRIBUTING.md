# Contributing

This repository publishes the source of a tool that one developer built and runs for
his own projects. It is released so that people can study it, run it and adapt it.

- **Issues.** Bug reports are welcome. Please include the JAD version (2.6.1), your
  operating system, Python version, runner (Claude Code or Codex CLI) and the output of
  `python auto-agents/driver.py status`. Remove any private material from logs first.
- **Pull requests.** Small, focused changes with a test are easiest to review. Run
  `python -B -m unittest discover -s auto-agents/tests` from the repository root before
  you open one, and report the real counts.
- **Behaviour changes.** Explain the incident or measurement that shows the change is
  needed, as the entries in [docs/CHANGELOG.md](docs/CHANGELOG.md) do.
- **Manifest.** If you change a managed file in `auto-agents/`, regenerate the
  manifest with `python auto-agents/release.py --version <version>`.
- **Licence.** By contributing you agree that your contribution is licensed under
  GPL-3.0, the licence of this repository.

There is no promise of a response time. The owner decides what is merged.
