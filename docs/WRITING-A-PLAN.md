# Writing a plan

A JAD run is only as good as its plan. This page explains what the runner reads from the
plan, what it ignores, and how to add an optional JSON contract. The full template is
`auto-agents/PLAN-TEMPLATE.md`; a filled-in example is
`examples/toy-project/docs/plans/example/`.

## What the runner reads

The runner treats the plan as text for the agent. It reads only the **first line**:

| First line | What happens |
|---|---|
| `STATUS: DONE` | The runner treats the current commit as a completion candidate. If a contract is configured it must be completion-ready, or the run blocks. The candidate then runs the `verify` gate and `final_verify`; if both pass, the run ends `done`. |
| starts with `STATUS: BLOCKED` | The run blocks, and the whole line is saved as the reason. |
| anything else | The runner starts the next agent session. |

Everything else in the plan is for the agent. Each session's prompt tells it to read
`AGENTS.md` and `CLAUDE.md` if present, then the plan; to do one bounded ready slice; to
run targeted checks; to update the durable handoff section; and to commit. It also tells
the agent not to push, switch branches, reset, merge or expand permissions
(`Execution.prompt`).

The plan must be committed and clean in your checkout before a run starts, and must stay
unchanged in your checkout while the run is going. The agent edits its own copy in the
runner worktree. Plan reads tolerate non-UTF-8 bytes (`errors='replace'`), but ask agents
to write UTF-8.

## Sections of a good plan

The template has six sections. Their purpose:

1. **Outcome and authority.** What the user should get, who accepts it, what is in and out
   of scope, which files the agent may write, and which external effects are allowed.
   Give the agent enough to say no to work that is outside the plan.
2. **Acceptance and verification.** One row per criterion, with a stable ID (`AC-001`), an
   observable result and one exact command with its working directory, or an evidence
   oracle when no command can decide it. Cover the normal, empty, error, denied, boundary
   and interrupted states that apply; leave out the rest with a reason.
3. **Changes to approved intent.** The agent may update states and evidence. It may not
   remove scope, dependencies, criteria or checks to turn a failure into a pass. Proposed
   changes are recorded here for the owner.
4. **Ordered work.** Tasks with stable IDs (`TASK-001`), owned paths, dependencies and the
   criteria each one satisfies. Valid states are `pending`, `running`, `blocked` and `complete`.
5. **Replay and recovery.** For each external effect: safe to repeat, idempotent under a
   named key, reconciled by reading the destination, or manual. A timeout does not prove an
   effect failed.
6. **Durable handoff.** A short, current summary so a fresh session can continue without any
   conversation history: current task, finished outcomes with evidence paths, next ready
   tasks, blockers, failed or `NOT_ASSESSED` checks, external effects.

Keep slices small enough to finish and commit inside `session_timeout_seconds`. A session
that ends without a commit blocks the run.

## Choosing the gate commands

The plan's criteria are for the agent. The runner's own checks are in `config.json`:

- `verify` runs after **every** slice. Make it fast and broad enough to catch breakage:
  unit tests, a linter, a type check.
- `final_verify` runs only on a `STATUS: DONE` candidate. Put slow, full checks here.

Every command is a list of arguments, run in the worktree without a shell. Make sure each
one can run unattended, with test data and services isolated from other runs.

## The optional plan contract

Set `plan_contract` in `config.json` to a committed JSON file. `plan_contract.py` validates
it before a run, before each session and at each completion candidate. You can run the same
check yourself:

```bash
python auto-agents/plan_contract.py docs/plans/example/contract.json --root .
```

### Shape

```json
{
  "schema_version": 1,
  "tasks": [
    {
      "id": "TASK-001",
      "title": "Implement slugify",
      "depends_on": [],
      "scope": ["toy/text.py", "tests/test_slugify.py"],
      "acceptance": [
        {
          "id": "AC-001",
          "description": "Titles become lower-case hyphenated slugs",
          "commands": [["python", "-B", "-m", "unittest", "tests.test_slugify"]],
          "cwd": "."
        }
      ],
      "state": "pending",
      "evidence": []
    }
  ]
}
```

### Rules checked by `validate_contract`

- The top level has exactly `schema_version` (the integer `1`) and a non-empty `tasks` list.
  Duplicate JSON keys anywhere are refused (`load_contract`).
- Each task has exactly `id`, `title`, `depends_on`, `scope`, `acceptance`, `state` and `evidence`.
- IDs start with an upper-case letter and have 2 to 32 characters from `A-Z`, `0-9`, `_` and
  `-`. Task and criterion IDs must be unique.
- `scope` names at least one path. Paths use forward slashes, stay inside the worktree, and
  have no `..`, drive letter or absolute form.
- `depends_on` names known tasks, without duplicates, self-reference or cycles. A task that
  is `running` or `complete` needs all its dependencies `complete`.
- Each criterion has `id`, `description` and **exactly one** of:
  - `commands`: a list holding exactly one command (split separate checks into separate
    criteria), plus `cwd`, an existing directory (`.` for the root); or
  - `evidence_oracle`: a sentence describing how a reviewer decides.
- Each evidence item has `criterion_id`, `path`, `tested_revision`, `sha256`, `command` and
  `result`:
  - `criterion_id` must belong to the same task, once per criterion;
  - `path` must be a tracked file in the repository;
  - `sha256` must match the file (the CRLF-to-LF form is also accepted);
  - `tested_revision` must be a commit that is an ancestor of `HEAD`, or whose patch was
    rebased into `HEAD` (matched by `git patch-id`);
  - `command` must match the criterion's declared command when it has one;
  - `result` is `PASS`, `FAIL` or `NOT_ASSESSED`.
- A `complete` task needs a `PASS` evidence item for every one of its criteria.

### What the contract adds, and what it does not

At run start the runner saves a **definition digest** (`definition_digest`): a SHA-256 of
every task with `state` and `evidence` removed and lists sorted. If a session changes any
definition (ID, title, dependency, scope, criterion or oracle), the run blocks. Reordering
tasks or criteria does not count as a change. The agent may update `state` and `evidence`.

If the plan says `STATUS: DONE` while contract tasks are incomplete, the run blocks. If a
candidate leaves the contract invalid, that counts as one gate failure, and the errors go to
the next session to repair.

The validation result is structural. It checks shape, paths, digests and ancestry. It does
**not** run the criterion commands and does not prove that any criterion is true. The
runner's own gates are the `verify` and `final_verify` commands in `config.json`.

## Common mistakes

- Writing `STATUS: DONE` on the first line of a new plan. The runner will try to finish at once.
- Leaving the plan uncommitted, or editing it in your checkout during a run. Both block.
- Gate commands that need a shell feature (pipes, `&&`). Wrap them in a script.
- A worktree under `.git` with Claude Code. Set `worktree_root`.
- Criteria that need a person to judge, written as commands. Use `evidence_oracle`.
