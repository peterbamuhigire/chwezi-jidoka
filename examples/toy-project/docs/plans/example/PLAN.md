# Toy project: slugify

STATUS line: none yet. The agent writes `STATUS: DONE` as the first line of this file
only when every acceptance criterion below has passing evidence.

## Outcome and authority

- Desired outcome: `toy.text.slugify(title)` turns a short ASCII title into a URL slug,
  and the README shows how to call it.
- Accountable acceptance owner: the repository owner.
- In scope: `toy/text.py`, a new `tests/test_slugify.py`, and a "Usage" section in `README.md`.
- Exclusions: no new dependencies; do not touch `auto-agents/`.
- Constraints: standard library only; no network access; no external effects.

## Acceptance and verification

| Criterion ID | Observable acceptance result | Exact command and working directory, or evidence oracle | State/result |
|---|---|---|---|
| AC-001 | `slugify("Hello, World!")` is `"hello-world"`; runs of spaces, hyphens and underscores become one hyphen; other punctuation is dropped | `python -B -m unittest tests.test_slugify` in `.` | pending |
| AC-002 | `slugify("")` and `slugify("!!!")` return `""` | `python -B -m unittest tests.test_slugify.EmptyTitleTests` in `.` | pending |
| AC-003 | README "Usage" shows one call and its printed result | Oracle: reviewer runs the example and sees the same slug | pending |

The runner's slice gate is `python -B -m unittest discover -s tests -t .` (see
`auto-agents/config.json`). It must pass after every slice.

## Changes to approved intent

Do not remove or weaken a criterion. Record any proposed change here with its reason and
leave it for the owner.

## Ordered work

| Task ID | Outcome and owned scope | Depends on | Acceptance IDs | State |
|---|---|---|---|---|
| TASK-001 | Implement `slugify` in `toy/text.py`; add `tests/test_slugify.py` with a class `EmptyTitleTests` | none | AC-001, AC-002 | pending |
| TASK-002 | Add a "Usage" section to `README.md` | TASK-001 | AC-003 | pending |

## Replay and recovery

Every step is local and safe to repeat. There are no external effects.

## Durable handoff

- Current phase and task IDs: TASK-001
- Completed outcomes and evidence paths: none
- Next ready task IDs: TASK-001
- Blockers/decisions: none
- Failed or NOT_ASSESSED checks: none
- External effects: none
