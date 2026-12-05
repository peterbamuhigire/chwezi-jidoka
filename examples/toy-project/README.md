# Toy project (example input for JAD)

This folder is a complete example of what Jidoka Automated Development (JAD) takes as
input: a small Python project, a committed plan, a plan contract and a runner
configuration. It has **not** been run against a live agent as part of this publication;
it is here so a reader can see every input file together.

| File | Role |
|---|---|
| `docs/plans/example/PLAN.md` | The owner-approved plan the agent reads. |
| `docs/plans/example/contract.json` | Optional plan contract: task IDs, scope, acceptance criteria, state and evidence. |
| `auto-agents/config.json` | Runner configuration. Copy the rest of `auto-agents/` from the repository root next to it. |
| `toy/text.py`, `tests/test_text.py` | The code and the starting test the slice gate runs. |

To try it, copy this folder to a new location, make it a Git repository, copy the tool
files from the repository's `auto-agents/` folder beside `config.json` (keep this
`config.json`), commit everything, then run `python auto-agents/driver.py check`.
The main [README](../../README.md) has the full quick start.

TASK-002 in the plan asks the agent to add a "Usage" section to this file.
