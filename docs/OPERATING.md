# Operating JAD

This page covers starting, watching, stopping and recovering a run, and what each block
means. Run every command from the repository root. Add `--lane <name>` to act on a lane.

## Before the first run

1. Commit the runner folder `auto-agents/` at the repository root. The driver refuses to run
   from anywhere else ("Driver must be installed at the repository root").
2. Commit a plan (see `WRITING-A-PLAN.md`) and, if you use one, its contract.
3. Edit `auto-agents/config.json`: runner, plan, gate commands, limits, and the agent's
   permission flags in `runner_args`. Set `worktree_root` when using Claude Code.
4. Run `python auto-agents/driver.py check`. It validates everything and starts nothing.

Isolate test databases and other services between repositories and lanes. Do not point a
second orchestrator at the same worktree.

## Starting and watching

| Goal | Command |
|---|---|
| Start in the background | `python auto-agents/driver.py start` (runs `check` first, then returns) |
| Start in the foreground | `python auto-agents/driver.py run` |
| Watch | `python auto-agents/driver.py watch` (Ctrl+C closes only the watch) |
| One snapshot | `python auto-agents/driver.py status` or `watch --once` |
| See every JAD job on the host | `python auto-agents/driver.py host` |
| Windows, all in one | `auto-agents\run.ps1` or `auto-agents\run.cmd` |

`start` confirms only that the process launched. Read `status` and `launcher.log` (in the
state directory, `<git common dir>/auto-agents/`) to see whether the run is working.

The watch shows the plan and worktree, the run state and reason, the current operation and
gate, the job heartbeat, recent output, retry and wait reasons, the budget left, task counts
from the contract if there is one, and the first lines of the host view. A heartbeat proves
that a job is alive, not that it is making progress.

`run` on a finished run (`done`, `stopped` or `blocked`) starts a new run with a new budget.
It continues on the same branch from the last verified checkpoint. It refuses if the old run
left an unresolved operation, or if a `STOP` file is present.

## Stopping

| Command | Effect |
|---|---|
| `stop` | Writes `STOP`. The current job finishes. The run stops at its next boundary and stays stopped. |
| `cancel` | Writes `STOP` and `CANCEL`. The running job is asked to end and is left for inspection. |

`STOP` survives restarts. `resume` never clears it. Use `recover`, which clears it after its
checks, or delete the file yourself once you have decided to continue.

## End states

| State | What it means | Typical next step |
|---|---|---|
| `done` | The plan said `STATUS: DONE` and the candidate passed `verify` and `final_verify`. Or the owner finished the plan on the target branch while the run was stopped or blocked (`closed_by: owner`). | Review and merge the branch. |
| `stopped` | `STOP`, the time budget, the session limit, or a job withheld because the budget ran out while it waited. | `recover` to renew the budget, or start a new run. |
| `blocked` | Something the runner will not settle on its own. The reason is in `status`. | Read the reason, inspect, fix, then `recover` or start a new run. |

## What the blocks mean

The reasons below are the literal messages from `execution.py` and `driver.py`, grouped.

**Configuration and owner intent**

- *Configuration changed during an unfinished run* / *Verification configuration changed
  with an unresolved operation.* You edited a digest key in `config.json`. Restore it, let
  the run finish or reconcile, then change it between runs. `worktree_root` and `memory`
  are not part of the digest.
- *Commit the plan before starting* / *Commit the plan changes before starting* / *Commit the
  plan contract…* The plan or contract is missing from `HEAD` or has uncommitted edits.
- *The owner checkout plan changed* / *Owner plan or contract changed during this run.* Your
  checkout's plan or contract differs from the one the run started with, and the change is
  not just the run's own published work. Decide whether the new intent applies; if it does,
  start a new run once the old one is reconciled.
- *Plan contract changed approved task definitions.* A session changed a task's ID, title,
  dependencies, scope or criteria. Review the change; the owner decides.
- *STATUS: DONE conflicts with incomplete plan-contract tasks or evidence.* The agent claimed
  completion too early.
- *Invalid plan contract: …* / *Invalid owner plan contract: …* The listed structural errors.
  Inside a run, an invalid contract at a candidate first counts as a gate failure and is sent
  back for repair.

**The agent's session**

- *agent made no commit.* The session ended without committing. Often the agent lacked
  permission to edit or commit, or the slice was too big for `session_timeout_seconds`.
- *agent left uncommitted changes.* The session ended with files changed but not committed.
  On Windows with Codex, see the sandbox note under "Agent permissions" in the root README.
- *agent changed the driver branch* / *agent rewrote branch history.* The agent switched
  branches, reset or rebased. The runner forbids this outside integration.
- *agent timed_out / failed / cancelled; inspect job log and reconcile worktree.* Read
  `jobs/<id>/output.log`. Under `recovery_policy: local-only` a timed-out or interrupted
  session is first given to a reconcile session, up to `max_recovery_attempts`.
- A first plan line starting `STATUS: BLOCKED`: the agent said it cannot continue. The
  reason is that line.

**Verification**

- *verification failure limit reached.* One candidate failed `max_gate_failures` times.
- *verification timed_out; replay requires a safe verification contract.* A gate was
  interrupted or timed out and `verification_replay_safe` is false.
- *verification changed HEAD or branch, or worktree is dirty* / *verification modified
  worktree.* A gate command wrote files. Gates must not change the tree; write output elsewhere.
- *Verification executable is unavailable: …* The first word of a gate command is not on `PATH`.
- *Host boot changed or is unknown; earlier gate evidence needs safe replay.* The machine
  restarted during a gate and replay is not declared safe.

**Worktree and records**

- *Driver worktree has uncommitted changes without a recovery record*, *unverified commit
  without matching recovery record*, *recovery record does not match worktree HEAD*,
  *Verification checkpoint missing for existing worktree*, *Existing driver branch has no
  verification checkpoint*, *Unexpected driver worktree*. The worktree and the saved records
  disagree. Inspect with `git -C <worktree> status` and `git log`; do not reset to make
  the message go away.
- *A driver is already running for this repository.* Another driver holds `run.mutex`.
- *Updater acquired the repository lock.* `upgrade.py` is running.

**Integration and publishing**

- *integration attempts exhausted for this slice*, *push rejected too often for this slice*.
  The target kept moving or kept conflicting.
- *integration session dropped or renamed lane commits*, *integration session did not rebase
  onto the fetched upstream*. The conflict-resolving session did not follow the rules.
- *push failed or interrupted; inspect remote ref and receipt.* Check what the remote holds
  before doing anything.

## Recovery

### What `resume` does

`resume` continues an unfinished run only. It reattaches to a job that is still running, or
reads the receipt of one that ended. It does not renew the budget, does not clear `STOP` or
`CANCEL`, and does nothing for a run that is already `done`, `stopped` or `blocked`. It is safe
to call repeatedly, which is why the optional scheduled task calls it.

### What `recover` does

`recover` is a deliberate operator action after you have inspected the run. It refuses when:

- there is no saved run, or the run is already complete;
- the configuration differs from the saved one;
- the saved job is still active;
- a push was interrupted and the remote branch is not an ancestor of the candidate;
- an interrupted gate is to be replayed but `verification_replay_safe` is false;
- interrupted agent edits are to be reconciled but the saved `recovery_policy` is not `local-only`;
- the worktree's branch or history changed.

Otherwise it renews the `max_hours` budget, writes an operator-recovery event, and only then
removes `STOP` and `CANCEL`. A gate stopped by the budget is rerun; an agent session cut by
the budget gets a reconcile session.

### Recovery rules

- Never delete receipts, reset the branch or replay a job just to get a green result.
- The runner cannot tell from Git whether an external effect (a message, a payment, a remote
  write) happened. If you are not sure, keep the run blocked and check the destination system.
- `recovery_policy: local-only` is a declaration that interrupted work is local and safe to
  inspect and repeat. It is not a sandbox. Do not switch to it to get past a block.
- `verification_replay_safe: true` covers the gate commands only, not agent actions or pushes.
- `usage_wait_seconds` is how long the runner waits before probing again. It is not evidence
  that the provider's limit has reset.
- Lock files are kernel leases. Do not delete a lock file to force a restart.

### Moving the worktree

`worktree_root` is not part of the digest. To move an unfinished run's worktree, stop it,
run `git worktree move <old> <new>`, update `worktree_root`, then `recover`.

## Optional: Windows logon resume

`auto-agents/register-resume.ps1` can create a current-user scheduled task that runs
`driver.py resume` at logon and every five minutes. Nothing is installed unless you ask.

```powershell
./auto-agents/register-resume.ps1            # preview only
./auto-agents/register-resume.ps1 -Apply     # create or update the task
./auto-agents/register-resume.ps1 -Remove    # preview removal
./auto-agents/register-resume.ps1 -Remove -Apply
```

The task name is a hash of the repository path and the user's SID. The script refuses to
replace or remove a task it does not own. The task runs with the user's limited token, a
hidden window and no Task Scheduler time limit; `max_hours` still applies. Each run writes
`scheduler-resume.stdout.log` and `scheduler-resume.stderr.log` in the state directory,
replacing the previous pair. It does not run before login and cannot supply credentials or
network access the user does not have. Real registration, logon and power-loss behaviour
were not tested for this edition (`NOT_ASSESSED`).

## Updating a copy of the runner

`manifest.json` lists every managed file with a SHA-256 of its text (line endings normalised).
From the runner folder:

```bash
python release.py --version <version> [--add <new file>] [--drop <removed file>]   # regenerate the manifest
python upgrade.py --source <trusted auto-agents folder>          # preview an install into this copy
python upgrade.py --source <trusted auto-agents folder> --apply
python propagate.py <repo root> [<repo root> ...] [--apply]       # the same for several repositories
```

The updater keeps local edits, refuses occupied paths and running runs, and leaves an update
journal if it is interrupted. Hashes detect drift; they are not signatures. Keep
`config.json`, plans and runtime state project-owned.
