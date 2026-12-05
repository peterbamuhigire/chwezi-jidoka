# Jidoka Automated Development (JAD)

JAD is a small Python program that runs an AI coding agent (Claude Code or the Codex CLI)
through a written plan without a person at the keyboard. You give it a committed plan and
a list of check commands. It starts one fresh agent session per slice of work, lets the
agent commit, then runs your checks itself. A slice that passes is accepted. A slice that
fails goes back to the next session with the failure output. When something is wrong that
the runner cannot settle on its own, it stops and says why.

Version: **2.6.1**. Licence: **GPL-3.0-only**. Author: **Peter Bamuhigire, Chwezi Core Systems**.

This repository is the source of the runner studied in the paper. Private project names,
private paths and private service names have been removed, and explanatory comments and
docstrings have been added. Behaviour is unchanged: a script compared the syntax trees of
the published and original files with docstrings removed, and the only differences are the
listed sanitisation edits. AI coding tools helped write the runner and this edition under
the owner's direction; the owner reviewed and is responsible for the result.

## The idea

*Jidoka* is the Toyota practice of building machines that stop themselves when they detect
a defect, so that one person can watch many machines and is only called when a line stops.
JAD applies the same rule to agent-driven development:

- **A plan in, verified commits out.** The input is a Markdown plan committed to the
  repository. The output is a branch of commits, each of which passed the owner's checks.
- **The runner owns verification.** The agent says when it thinks it is done. The runner
  decides, by running the configured commands against the exact commit.
- **Stop the line.** A changed plan, a rewritten history, an uncommitted change, a used-up
  failure budget or an unsafe replay ends the run as `blocked`, with a reason. It does not
  retry forever.

## The loop

```mermaid
flowchart TD
    A[check: validate config, plan, tools] --> B[start or run]
    B --> C{pending candidate?}
    C -- no --> D[admit through host governor]
    D --> E[fresh agent session in the runner worktree<br/>prompt: plan, one bounded slice, commit]
    E --> F{one new clean commit?}
    F -- no --> X[blocked: reason saved]
    F -- yes --> G[record pending candidate]
    C -- yes --> H
    G --> H[run each verify command as a supervised job]
    H -- a command fails --> R{failures < max_gate_failures?}
    R -- yes --> E2[next session gets the failure tail as feedback] --> E
    R -- no --> X
    H -- all pass --> I{plan says STATUS: DONE?}
    I -- yes --> J[run final_verify] -- pass --> K[optional integrate and push] --> DONE[done]
    I -- no --> K2[optional integrate and push] --> L[move checkpoint to this commit] --> M{budget, STOP?}
    M -- continue --> C
    M -- out of time or sessions, or STOP --> S[stopped]
```

The same loop as text:

1. `check` validates the configuration, the plan (and contract, if any) and the tools.
2. The runner creates or reuses a Git worktree on branch `auto-agents/<runner>`.
3. It asks the host memory governor for a slot, then starts one agent session with a fixed
   prompt: read the plan, do one bounded slice, commit it, update the handoff section.
4. It checks that the session left exactly a new, clean commit on the right branch.
5. It runs every `verify` command against that commit as a supervised job with a receipt.
6. On failure, the next session gets the last 1500 characters of the failing output.
   After `max_gate_failures` failures on one candidate, the run blocks.
7. On success it moves its checkpoint, optionally integrates and pushes, and goes round again.
8. When the plan's first line is `STATUS: DONE` and the gates and `final_verify` pass, the run ends `done`.

## Requirements

- Python 3 (only the standard library is used). The tests here ran on Python 3.13.7 on
  Windows 11. `register-resume.ps1` checks for Python 3.9 or later. Other versions and
  platforms are `NOT_ASSESSED` in this edition, though the code has POSIX paths and the
  original change log records macOS and Linux work.
- Git, with worktree support (tested with 2.51).
- One agent CLI on `PATH`: `claude` (Claude Code) or `codex` (Codex CLI), already logged in.
  JAD does not install, log in or pay for these tools.
- A repository with checks that can run unattended (unit tests, linters, type checks).
- Windows only, optional: PowerShell 5.1 for `run.ps1`, `run.cmd` and `register-resume.ps1`.

## Quick start (about 10 minutes, on a toy repository)

The `examples/toy-project/` folder holds a ready plan, contract and config. The steps below
were checked up to `check` without an agent. Running the agent itself was **not** tested
for this publication.

```bash
# 1. Copy the toy project somewhere outside this repository and make it a Git repository.
cp -r examples/toy-project ~/jad-toy && cd ~/jad-toy
git init -b main

# 2. Copy the runner beside the example config. Keep the example config.json.
cp /path/to/chwezi-jidoka/auto-agents/*.py auto-agents/

# 3. Commit everything. The plan and contract must be committed and clean.
git add -A && git commit -m "Toy project and JAD runner"

# 4. Check readiness. No agent is started and no tokens are used.
python auto-agents/driver.py check
```

`check` should end with a `READY:` line. If it prints `BLOCKED:` the message names the
problem. Then:

```bash
# 5. Give the agent permission to edit and commit (see "Agent permissions" below),
#    by adding your chosen flags to runner_args in auto-agents/config.json, and commit.

# 6. Run in the foreground for a first try, or start detached and watch.
python auto-agents/driver.py run
#   or
python auto-agents/driver.py start
python auto-agents/driver.py watch
```

The agent works in `../jad-toy-autorun` on branch `auto-agents/claude` (the example sets
`worktree_root`). Your own checkout is not edited. With `publish: false` nothing is pushed;
review the branch and merge it yourself.

### Agent permissions

JAD adds no permission, sandbox, model or billing flags of its own. A non-interactive agent
session that is not allowed to edit files or run `git commit` ends without a commit, and the
run blocks. You choose the flags and put them in `runner_args` or `runner_args_by_runner`,
for example Claude Code's `--permission-mode` or `--allowedTools`, or Codex's `--sandbox`.
Read your tool's own documentation and grant the least that lets the plan be done. A
worktree and a prompt are not security boundaries.

Codex on Windows: a linked worktree keeps its Git metadata inside the main checkout's
`.git`, which Codex's `workspace-write` sandbox kept read-only in the original author's test
(codex-cli 0.171.0, 21 Nov 2026). The agent's `git commit` then failed and the run blocked
with "agent left uncommitted changes". The original installation used
`"--sandbox", "danger-full-access"` in `runner_args_by_runner.codex` on machines where the
owner accepted that risk. The runner never adds it.

## Commands

All commands run from the repository root as `python auto-agents/driver.py <command>`.
Add `--lane <name>` to act on one lane (see `docs/ARCHITECTURE.md`).

| Command | What it does |
|---|---|
| `check` | Validates config, plan, contract and executables, and prints `RESEARCH:`, `MEMORY:` and `READY:` lines. Starts nothing. |
| `start` | Runs `check`, then launches `driver.py run` as a detached process and returns. Its output goes to `launcher.log` in the state directory. |
| `run` | Runs in the foreground: starts a new run or continues an unfinished one. |
| `resume` | Continues only an existing unfinished run. With no run, or a run already `done`, `stopped` or `blocked`, it does nothing. It never clears `STOP` or `CANCEL`. |
| `recover` | A deliberate operator action after a block or stop. It renews the `max_hours` budget, applies `recovery_policy` and `verification_replay_safe`, and only then clears `STOP`/`CANCEL`. |
| `status` | Prints one snapshot of the run state. |
| `watch` | Refreshes the snapshot every `--interval` seconds (default 5); `--once` prints one. Closing it does not stop the run. |
| `stop` | Writes a `STOP` file. The current job finishes; the run stops at the next boundary. |
| `cancel` | Writes `STOP` and `CANCEL`. The running job is asked to end and is left for inspection. |
| `host` | Prints host memory and every JAD job holding a host slot, across all repositories. Also clears stale records. |

On Windows, `auto-agents/run.ps1` (or `run.cmd`) wraps these: with no arguments it checks,
starts and watches. `run.ps1 -Action Help` lists its options. It has no `host` action.

Exit status: `0` on success, `2` with a `BLOCKED:` message on a configuration, state or
Git problem.

## Configuration reference

Configuration lives in `auto-agents/config.json`. A lane file `auto-agents/lanes/<lane>.json`
holds only the keys that differ. `driver.config()` validates every key below and fills in no
defaults; each default is the value the code uses at the point of use (`cfg.get(key, default)`).
"Digest" means the key is part of the run's configuration digest: changing it during an
unfinished run blocks the run. `worktree_root` and `memory` are left out of the digest.

### Required keys

| Key | Type | Meaning |
|---|---|---|
| `runner` | `"claude"` or `"codex"` | Which agent CLI to start. |
| `plan` | string, relative path, no `..` | The committed Markdown plan. |
| `verify` | non-empty list of non-empty string lists | Slice gate: each inner list is one command, run in the worktree after every slice. |
| `session_timeout_seconds` | finite number > 0 | Longest time for one agent session. |
| `max_hours` | finite number > 0 | Run budget. The deadline is saved and survives restarts; only `recover` renews it. |
| `max_sessions` | integer > 0 | Most agent sessions in one run. |
| `publish` | boolean | `true` pushes each verified commit with a normal (never forced) `git push`. |
| `remote` | non-empty string, not starting with `-` | Remote to push to and fetch from. |
| `target_branch` | non-empty string, not starting with `-` | Branch to push to and integrate onto. |

### Optional keys

| Key | Type | Default | Meaning |
|---|---|---|---|
| `final_verify` | list of command lists | `[]` | Extra checks run only on a `STATUS: DONE` candidate. |
| `plan_contract` | string, relative path, no `..` | none | Committed JSON contract checked by `plan_contract.py`. See `docs/WRITING-A-PLAN.md`. |
| `login_mode` | `"plan"` or `"inherit"` | `"plan"` | `plan` removes `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` from the agent's environment, so the CLI uses its own login rather than an API key. Other variables are unchanged. |
| `runner_args` | list of strings | `[]` | Arguments added after the runner's own ones. |
| `runner_args_by_runner` | object: `claude`/`codex` to string lists | `{}` | Per-runner arguments; when the current runner has an entry it replaces `runner_args`. |
| `max_gate_failures` | integer ≥ 1 | 3 | Failed gates allowed on one candidate before the run blocks. |
| `max_rate_retries` | integer ≥ 0 | 3 | Waits allowed after provider rate or usage limits. |
| `initial_backoff_seconds` | finite number > 0 | 60 | First wait after a rate limit; doubles each time. |
| `max_backoff_seconds` | finite number > 0 | 3600 | Longest rate-limit wait. |
| `usage_wait_seconds` | finite number > 0 | 18000 | Longest wait after a usage limit. When the provider's message gives a reset time, the wait is that time plus 120 s, capped here. Not a claim about any provider's real reset time. |
| `verification_timeout_seconds` | finite number > 0 | `max_hours` × 3600 for gates; 3600 for integration checks | Time limit per verification job, also cut to the budget left. |
| `skills` | `"on-demand"` or `"preload"` | `"on-demand"` | `on-demand` starts each session with the host's plugins switched off (Claude: `--settings <file>`; Codex: `-p chwezi-runner-on-demand`) and tells the agent to use `find_skill.py`. See "Skills directory". |
| `subagents` | `"economy"` or `"inherit"` | `"economy"` | `economy` gives Claude `--agents <file>` defining a read-only `Explore` subagent on the `haiku` model. Codex is unaffected. |
| `recovery_policy` | `"manual"` or `"local-only"` | `"manual"` | `local-only` lets a fresh session reconcile partial local edits after an interrupted or timed-out session. It does not prove that no external effect happened. |
| `verification_replay_safe` | boolean | `false` | `true` declares the gate commands safe to repeat after an interruption or host sleep. |
| `max_recovery_attempts` | integer ≥ 0 | 2 | Automatic replays or reconcile sessions allowed. |
| `worktree_root` | non-empty string | none (worktree under `.git/auto-agents/worktrees/<runner>`) | Folder for the runner worktree, absolute or relative to the repository. Set it for Claude Code, which refuses edits under `.git`. Not in the digest. |
| `network_retry_seconds` | finite number > 0 | 300 | Wait after a session fails because the model API was unreachable. |
| `max_network_retries` | integer ≥ 0 | 24 | Such waits allowed; the count resets after each accepted slice. |
| `publish_retry_seconds` | finite number > 0 | 300 | Wait after a push fails without being rejected (for example, no network). |
| `max_publish_retries` | integer ≥ 0 | 72 | Such waits allowed. |
| `integrate` | boolean; needs `publish: true` | `false` | Rebase verified commits onto a moved target before pushing, and fast-forward before new sessions. Used with lanes. |
| `integration_commands` | list of command lists | `[]` | Commands run after a clean rebase (for example, regenerate files and commit). Must leave a clean tree. |
| `integration_verify` | list of command lists | `[]` | Quick check that can replace the full gate after a clean, non-overlapping rebase. |
| `max_integration_attempts` | integer ≥ 1 | 6 | Integration attempts per slice. |
| `gate_slots` | integer ≥ 1 | none (no cap) | Most full gates at once across all lanes of the repository. |
| `gate_slot_poll_seconds` | finite number > 0 | 10 | Poll interval while waiting for a gate slot. |
| `memory` | object | see below | Host memory governor settings, checked by `governor.validate()`. Not in the digest. |

Two keys are read but not validated by `driver.config()`: `integration_slots` (default 1 when
`gate_slots` is set; 0 removes the cap) and `integration_overlap_ignore` (list of `fnmatch`
patterns, default `[]`). A `lane` key in either file is refused; choose lanes with `--lane`.

### `memory` keys (`governor.validate()`)

Unknown keys are refused. Defaults are worked out from the machine. "usable" is total RAM
minus `reserve_mb`.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `enabled` | boolean | `true` | `false` turns admission off for this repository. The environment variable `JIDOKA_GOVERNOR=off` turns it off for the process. |
| `reserve_mb` | integer > 0 | max(1024, RAM / 10) | Memory kept free for the desktop and the OS. |
| `agent_mb` | integer > 0 | 1024 | Expected size of an agent session before any peak is recorded. |
| `gate_mb` | integer > 0 | 2560 | Expected size of a verification job before any peak is recorded. |
| `max_agents` | integer > 0 | max(1, min(6, usable / `agent_mb`)) | Agent sessions at once on the host, across every JAD run. |
| `max_gates` | integer > 0 | max(1, min(max(1, CPUs / 4), usable / `gate_mb`)) | Verification and integration jobs at once on the host. |
| `gate_limit_mb` | integer ≥ 0 | max(8192, 2 × `gate_mb`, 2 × largest recorded gate peak) | Memory cap per verification job (Windows job object). `0` means no cap. |
| `agent_limit_mb` | integer ≥ 0 | 0 | Memory cap per agent session. Off by default, because a killed session loses its work. |
| `priority` | `"normal"`, `"below_normal"` or `"idle"` | `"below_normal"` | Process priority for every process in a job. |
| `settle_seconds` | number ≥ 0 | 20 | Minimum gap between two job launches on the host. |
| `poll_seconds` | number > 0 | 15 | Poll interval while waiting for admission. |
| `max_wait_seconds` | number ≥ 0 | 900 | After this wait, memory alone no longer holds back a job when no other job of its kind is running. |

A host-wide `settings.json` in the host folder (`JIDOKA_HOST_DIR`, else
`%LOCALAPPDATA%\Jidoka\host` on Windows or `~/.local/state/jidoka/host` elsewhere) overrides
`enabled`, `reserve_mb`, `max_agents`, `max_gates`, `priority`, `settle_seconds`,
`poll_seconds` and `max_wait_seconds` for every repository.

### Skills directory (optional)

In `skills: on-demand` mode the prompt tells the agent it may run
`python <runner folder>/find_skill.py "<task words>"` to find one `SKILL.md` file. The
finder looks for these engine folders under one root: `development-engine`,
`writing-engine`, `engine-agents` (or `skills-engine-agents`), `accounting-engine` and
`knowledge-bank` (see `find_skill.ENGINES`). The root is `--engines-root`, else the
`CHWEZI_ENGINES_ROOT` environment variable, else the parent folder of the repository. If
none of those folders exist, the finder reports no matches and the agent works without it.
To use your own skills, put them under one of those folder names with a `skills/<name>/SKILL.md`
layout and set `CHWEZI_ENGINES_ROOT`, or set `skills` to `preload` to leave the host's
plugins as they are.

## Safety notes, limits and known gaps

- **Not a sandbox.** The agent runs with whatever permissions you give its CLI. The worktree
  keeps edits off your checkout, but the agent can still run commands on your machine.
- **Checks prove only what they check.** A passing gate means your commands passed on that
  commit. The agent may be able to edit tests or the plan; review the diff.
- **The plan contract is structural.** `plan_contract.py` checks shape, paths, digests and
  that approved definitions did not change. It does not prove a criterion is true.
- **External effects are not tracked.** The runner cannot tell from Git whether an agent
  sent an email or changed a database. `recovery_policy: local-only` is a declaration, not proof.
- **Publishing is off by default** and never forces a push.
- **Recovery after power loss** needs a person or the optional Windows logon task
  (`register-resume.ps1`, preview first, never installed automatically). Resuming before
  login is not supported.
- **Host sleep** is measured (gaps over 30 s), and the deadline is extended by it. Real
  Modern Standby cycles were not reproduced in the tests.
- **Untested here:** live agent runs, real power cuts, post-reboot authentication, real quota
  exhaustion and reset, multi-hour runs, live multi-repository memory pressure, and platforms
  other than Windows 11. All are `NOT_ASSESSED` for this edition.
- **Provider wording.** Rate and usage limits are recognised from the CLI's output text
  (`execution.provider_limit`). A provider that changes its wording may not be recognised.
- **Logs can hold sensitive material.** Prompts and job output are stored under
  `.git/auto-agents`. Treat them like the project's source.
- One run per lane per repository. Do not run another orchestrator on the same worktree or
  shared test resources.

## Guided code tour

Read in this order. Every function has a docstring.

1. `auto-agents/driver.py`: command line, `config()` validation, how the agent command is
   built (`agent_command`, `managed_args`, `skill_args`, `subagent_args`), `preflight()` for
   `check`, and `run()`, which hands over to `execution.execute`.
2. `auto-agents/execution.py`: the run itself. Start at `execute()`, then `Execution.setup`
   (worktree, saved state, owner-intent checks), `Execution.loop` (sessions, budgets, waits),
   `Execution.verify` (gates and `final_verify`), `Execution.integrate` (rebase and push),
   `Execution.job` (every external command), `deliberate_recovery` and `render`/`watch`.
3. `auto-agents/durable.py`: detached jobs that outlive the driver. Job folders, receipts,
   kernel leases, atomic writes, the active-time clock and Windows job objects.
4. `auto-agents/governor.py`: host-wide admission, memory caps and peak records.
5. `auto-agents/plan_contract.py`: contract validation, completion readiness and the
   definition digest.
6. `auto-agents/find_skill.py`: the optional skill finder.
7. `auto-agents/upgrade.py`, `release.py`, `propagate.py`: install and update copies
   using `manifest.json` hashes.
8. `auto-agents/tests/`: 13 test modules using throwaway Git repositories and fake agents.

`docs/ARCHITECTURE.md` explains the state files and the slice state machine.

## Running the tests

```bash
python -B -m unittest discover -s auto-agents/tests
```

On Windows 11 with Python 3.13.7 this edition ran 189 tests: 188 passed and 1 was skipped
(a macOS-only boot-identity test). The suite takes several minutes because it starts real subprocesses.

## Documentation

- `docs/ARCHITECTURE.md`: modules, state files, jobs and receipts, the slice state machine,
  lanes and gate slots, the governor.
- `docs/WRITING-A-PLAN.md`: how to write a plan and an optional contract.
- `docs/OPERATING.md`: running, watching, what each block means, and recovery.
- `docs/DESIGN-DECISIONS.md`: why the runner works this way.
- `docs/CHANGELOG.md`: releases 2.0 to 2.6.1.
- `auto-agents/PLAN-TEMPLATE.md`: the plan template.
- `examples/toy-project/`: a complete example input.

## Research

The runner is the outcome of a study of how best to automate software development with
coding agents: *Jidoka Automated Development (JAD): How Best to Automate Agentic Software
Development* (Peter Bamuhigire, Chwezi Core Systems, preprint v2.0, 6 December 2026).

What the field record showed, for content-free metrics pooled from five development PCs
to 5 December 2026:

| Measure | Value |
|---|---|
| Slices accepted by the runner | 3,132, in nine repositories |
| Verification runs rejected by the gate | 3.8% of 3,666 |
| Blocks (the line stopped with a recorded reason) | 198, of which 92 (46%) came from the plan |
| Operator recoveries | 110, or 0.035 per accepted slice |
| Cost lost to expired prompt caches | 0.07% for runner sessions, 17.4% for interactive sessions |

These are observations from one developer's repositories, not a controlled comparison.
Cost per task-matched accepted task, operator time and escaped defects were not measured.
The paper also lists fourteen changes that would make the runner more effective; none of
them has been tested yet, and several are good first contributions (see
[CONTRIBUTING.md](CONTRIBUTING.md)).

To cite the software, use [CITATION.cff](CITATION.cff).

## Licence

GNU General Public License v3.0 only (GPL-3.0-only). See `LICENSE`.

## Author

Peter Bamuhigire, Chwezi Core Systems. See `CITATION.cff` for how to cite this software.
