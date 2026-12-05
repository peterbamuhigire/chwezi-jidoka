# Architecture

This page describes how JAD 2.6.1 is built. Every statement here can be checked in the code
under `auto-agents/`. Function names are given so you can find the place.

## Modules

| File | Role |
|---|---|
| `driver.py` | Command line. Loads and validates `config.json` (`config`), builds the agent command (`agent_command`, `managed_args`, `skill_args`, `subagent_args`), runs `check` (`preflight`), finds the state directory (`status_path`) and hands a run to `execution.execute`. |
| `execution.py` | The run. Class `Execution` holds one run's state and does setup, the session loop, verification, integration and publishing. Also `deliberate_recovery` (the `recover` command), `render` and `watch`. |
| `durable.py` | Detached jobs. Every agent session, gate command and push runs as a job with its own folder, a supervisor process, a receipt and a kernel lease. Also atomic JSON writes, the boot identity and the active-time clock. |
| `governor.py` | Host-wide admission control for agent sessions and verification jobs, memory caps, priority and recorded memory peaks. |
| `plan_contract.py` | Validates the optional JSON plan contract, checks completion readiness and computes the definition digest. Can also run on its own: `python auto-agents/plan_contract.py <contract.json> --root .`. |
| `find_skill.py` | Optional ranked search for a `SKILL.md` file, used by agents in `skills: on-demand` mode. |
| `upgrade.py`, `release.py`, `propagate.py` | Install and update copies of the runner. `release.py` regenerates `manifest.json` hashes; `upgrade.py` installs from a trusted source folder; `propagate.py` runs `upgrade.py` for several repositories. |
| `run.ps1`, `run.cmd` | Windows launcher: check, start and watch in one command. |
| `register-resume.ps1` | Optional Windows scheduled task that runs `driver.py resume` at logon and every five minutes. Preview by default. |

`driver.run` passes the driver module's globals to `execute` as a namespace called `api`.
`execution.py` reaches `Stop`, `git`, `call` and `ROOT` through it, which is how the tests
replace them.

## Where state lives

Run state is kept in the repository's Git common directory, so it is shared by every
worktree and never committed:

```
<git common dir>/auto-agents/            state for the default run
<git common dir>/auto-agents/lanes/<l>/  state for lane <l>
```

| File or folder | Contents |
|---|---|
| `run-<runner>.json` | The run journal: state, reason, deadline, session count, saved configuration digest, saved plan and contract blobs, the current operation and more. |
| `status.json` | A copy of the journal, read by `status` and `watch`. |
| `pending-<runner>.json` | The candidate commit being verified: head, index of the next gate command, failure count, feedback for the next session, integration record. |
| `verified-<runner>.json` | The checkpoint: the last commit that passed every gate. |
| `events.jsonl` | Append-only audit trail. Written, never read back for decisions. |
| `jobs/<id>/` | One folder per job (see below). |
| `run.mutex`, `run.lock` | The run lock, so only one driver acts on a run. |
| `STOP`, `CANCEL` | Operator markers written by `stop` and `cancel`. |
| `launcher.log` | Output of a run started with `start`. |
| `worktrees/<runner>` | The default worktree, used only when `worktree_root` is not set. |
| `skills-on-demand.claude.json`, `subagents-economy.claude.json` | Generated Claude settings and agent files. |
| `gate-slots/`, `integration-slots/`, `publish-turn/` | In the repository-level folder only: slot locks and queue tickets shared by all lanes. |

Writes go through `durable.write_json`: write a temporary file, flush, `fsync`, then
`os.replace`. On Windows a replace that hits a sharing violation (for example, antivirus) is
retried for about 8 seconds.

## Jobs, receipts and the journal

Anything that runs outside the driver process is a job (`Execution.job`, `durable.py`).
A job folder `jobs/<id>/` holds:

| File | Contents |
|---|---|
| `spec.json` | Job identity: id, argv, working directory, timeout, input, login mode and a digest of all of these. |
| `limits.json` | Governor grant: priority and memory cap. Kept outside the identity, so it can change without changing the job. |
| `stdin.txt` | The prompt or input sent to the command. |
| `result.json` | The receipt: state `running`, `passed`, `failed`, `cancelled` or `timed_out`, exit code, heartbeat, `peak_memory_mb`, `memory_cap_hit`, `keep_awake`, `suspended_seconds`. |
| `output.log` | Combined standard output and error. |
| `supervisor.log` | The supervisor's own diagnostics. |
| `job.mutex` | Kernel lease held by the supervisor while the job runs. |
| `CANCEL` | Written to ask the supervisor to end the job. |

The order of events is fixed:

1. The driver writes the job's intent (the operation) into the journal.
2. It writes `spec.json` and starts a detached supervisor (`durable.detached`).
3. The supervisor takes the lease, starts the command, and rewrites the receipt with a
   heartbeat every 0.25 seconds.
4. When the command ends, the supervisor writes the final receipt and releases the lease.

Because the operation is saved before the job starts, a driver that dies and restarts finds
the same job again and reattaches to it instead of starting a second copy. A receipt still
marked `running` with nobody holding the lease is reported as `interrupted`, never as a
pass. On Windows the supervisor puts the command in a kill-on-close job object, so closing
the supervisor ends every child process.

A job's timeout is measured in active time (`durable.ActiveClock`). A gap of more than 30
seconds between ticks is treated as host sleep and recorded as `suspended_seconds`. The run
deadline is then extended by that amount (`Execution.credit_suspension`).

## The slice state machine

The journal's `state` field takes these values:

| State | Meaning |
|---|---|
| `starting` | Setup is in progress. |
| `agent` | An agent session is running. |
| `verifying` | A gate or `final_verify` command is running. |
| `integrating` | A rebase onto the moved target, or an integration check, is running. |
| `publishing` | A push is running. |
| `waiting_memory` | Waiting for host governor admission. |
| `waiting_gate` | Waiting for a gate slot, an integration slot or the publish turn. |
| `waiting` | Waiting after a rate or usage limit, a network failure or a failed push. |
| `repairing` | A gate failed or the contract is invalid; the next session gets the feedback. |
| `recovering` | Set by `recover`. |
| `done` | Finished: the plan says `STATUS: DONE` and every gate passed, or the owner finished the plan (`closed_by: owner`). |
| `stopped` | Ended by `STOP`, the time budget, the session limit or a launch withheld. |
| `blocked` | Ended by a problem the runner will not settle on its own. The reason is saved. |

One slice moves like this:

```
no pending record
  -> agent session commits one new clean commit
  -> pending {head, gate index 0}
  -> gate command 0 passes -> index 1 -> ... -> all gate commands pass
  -> (plan says STATUS: DONE) final_verify passes -> done
  -> (integrate) rebase onto target, quick or full re-check
  -> (publish) push
  -> checkpoint moves to head, pending deleted (event "accepted")
```

The gate index is saved after each command, so a restart continues from the command that
had not yet passed. A failed command increases the failure count and stores the last 1500
characters of output as feedback. The next session starts with that feedback in its
prompt. At `max_gate_failures` the run blocks.

Before and after each operation the runner checks owner intent (`Execution.owner_intent`).
The plan and contract in your checkout must be committed, clean and unchanged since the run
started. Two exceptions follow your checkout without blocking:
`Execution.owner_follows_run` accepts a changed blob when your checkout only pulled the
run's own published commits, or when your extra commits leave the plan exactly as it was at
the merge base with the run.

## Lanes and gate slots

A lane is a separate run of the same repository with its own plan, state folder, worktree
and branch `auto-agents/lane-<lane>-<runner>`. Its file `auto-agents/lanes/<lane>.json`
holds only the keys that differ, usually `plan`. Every command takes `--lane <lane>`.
Two runs of the same lane are refused by the run lock.

Lanes share three kinds of slot, kept in the repository-level state folder:

- **Gate slots** (`gate_slots`): the most full gates that run at once across all lanes.
- **Integration slots** (`integration_slots`, default 1): the most quick integration checks at once.
- **The publish turn**: one lane at a time rebases, runs its quick check and pushes, so the
  target cannot move under a check that just passed.

Each waiter holds a ticket file in `queue/`, and slots are taken in ticket order, first come,
first served (`Execution.gate_slot`, `older_tickets`). A slot is a kernel lease on
`slot-N.mutex`, released by the operating system if the process dies. A ticket whose owner
has gone is cleared.

With `integrate: true`, a lane fast-forwards to the published target before a new session.
Before each push it fetches and, if the target moved, rebases its verified commits. A
conflict goes to the next agent session, which may rebase only onto the fetched revision and
must keep every lane commit. `integration_verify` replaces the full gate only when the rebase
was clean, no integration command committed anything outside `integration_overlap_ignore`,
and the incoming changes touch none of the lane's files.

## The host governor

`governor.py` limits all JAD runs on one machine, across every repository. Its folder is
`JIDOKA_HOST_DIR`, else `%LOCALAPPDATA%\Jidoka\host` on Windows or `~/.local/state/jidoka/host`
elsewhere. It holds `settings.json`, `admission.lock`, `last-admission`, `peaks.json`,
per-pool queues `agents/queue/` and `gates/queue/`, and `jobs/<id>.json` records with
runner and worker markers.

`Execution.admit` asks for admission before each agent job (`agent` pool) and each
verification or integration job (`gate` pool). Pushes skip it. A job is admitted when all of
these hold, under the host-wide `admission.lock`:

1. No earlier ticket of its pool is waiting.
2. Fewer than `max_agents` (or `max_gates`) jobs of that kind are running on the host.
3. For an agent session: no verification job is waiting for memory while gate slots are free.
4. Available memory minus the job's expected size stays at or above `reserve_mb`, and no
   JAD job started within `settle_seconds`.

Memory alone never holds back a job that would be the only JAD job running, or one that has
waited `max_wait_seconds` while no other job of its kind runs. While waiting the run is in
`waiting_memory`; `STOP` or the budget ends the wait with nothing launched.

A running job counts while its runner holds `<id>.runner.mutex` or its supervisor holds
`<id>.worker.mutex`, so a job reattached after a driver restart still counts. Each job's
peak memory goes to its receipt and to `peaks.json`. The next estimate for the same
repository and kind is 1.2 times the largest of its last 10 peaks, with a floor of 256 MB.
On Windows a gate runs under a job-object memory cap (`gate_limit_mb`); a job that fails at
the cap gets a `[jidoka]` line in its log explaining why.
