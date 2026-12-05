# auto-agents: the JAD runner

This folder is the Jidoka Automated Development (JAD) runner, version 2.6.1. Copy it to the
root of a repository and keep the folder name `auto-agents`: the code, the state directory
(`<git common dir>/auto-agents`) and the branch names (`auto-agents/<runner>`) all use it.

Start with `python auto-agents/driver.py check` from the repository root.

Documentation is kept at the top of this repository:

- `../README.md`: what JAD is, quick start, commands, configuration reference, limits, code tour.
- `../docs/ARCHITECTURE.md`: modules, state files, jobs and receipts, the slice state machine.
- `../docs/WRITING-A-PLAN.md`: plans and the optional contract (see also `PLAN-TEMPLATE.md`).
- `../docs/OPERATING.md`: running, watching, blocks and recovery (see also `RECOVERY.md`).
- `../docs/DESIGN-DECISIONS.md` and `../docs/CHANGELOG.md`.

Files here: `config.json` (a generic example configuration), `lanes/example.json` (a generic
lane overlay), `PLAN-TEMPLATE.md`, the Python modules, `run.ps1`/`run.cmd` (Windows
launcher), `register-resume.ps1` (optional Windows logon resume task), `manifest.json`
(hashes used by `upgrade.py`) and `tests/`.
