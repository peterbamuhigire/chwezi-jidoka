# Design decisions

This page gives the reasons behind JAD's main design choices. Each reason comes from the
original change log, written as releases were made, or from the code itself. Project names
in the original log are replaced with "Project A", "Project B" and so on.

## Why a fresh agent session for every slice

Each slice starts a new non-interactive session (`claude -p` or `codex exec`) with the same
fixed prompt and the plan. Nothing carries over except what is committed.

- **State is in the repository, not in a conversation.** The plan's durable handoff section
  and the commits are the only memory. A session that crashes, times out or hits a usage
  limit loses nothing that a new session needs, because everything needed was committed.
- **Bounded cost per step.** A long-running conversation grows its context on every turn.
  A fresh session starts small. In version 2.4.0 the original author measured start-up
  context with plugins loaded and with them off (36,216 against 30,050 tokens per request on
  one Claude Code setup), which led to the `skills: on-demand` default.
- **Recovery is the normal path.** Because every session starts from the repository, a
  resumed run after a crash, a reboot or a usage-limit wait uses the same code as an
  ordinary next slice. There is no special conversation to restore.
- **Simple timeouts.** One session has one time limit (`session_timeout_seconds`). A
  session that overruns is ended and its work, if any, is judged by the same rules.

## Why the runner, not the agent, owns verification

The agent's "done" is a claim. The runner turns it into a decision by running the owner's
commands itself, as supervised jobs, against the exact commit the agent made.

- **The agent may be wrong or optimistic.** The prompt says plainly that "a marker, test
  exit, or reviewer score alone does not prove user acceptance". The runner checks the
  commit's state, not the agent's report.
- **The checks are the owner's.** Gate commands live in `config.json`, which is part of the
  run's configuration digest. A change to them during an unfinished run blocks the run.
- **The candidate is fixed.** The runner records the commit as a pending candidate before
  the first gate command, saves progress after each command, and blocks if a gate changes
  `HEAD`, the branch or the tree. A pass therefore applies to one known revision.
- **Cheap checks often, expensive checks once.** `verify` runs after every slice;
  `final_verify` only on the completion candidate. The agent is told not to start a
  duplicate long final gate.
- **The contract guards intent, not truth.** When a plan contract is used, the runner
  fingerprints the approved task definitions so that an agent cannot quietly drop a
  criterion. The original documentation is explicit that this is drift detection, not proof
  that tests are good.

## Why blocks instead of endless retries

When the runner meets something it cannot settle on its own, it stops with a saved reason
and leaves the evidence in place.

- **A person can watch many runs.** This is the Jidoka idea: a machine that stops on a defect
  needs no one standing beside it. A runner that retries without limit needs constant
  watching, because nobody can tell a slow success from a loop.
- **Retries are bounded and specific.** Retries exist only where the cause is known and
  outside the agent's control: rate and usage limits (`max_rate_retries`), an unreachable
  API (`max_network_retries`), a push that failed without being rejected
  (`max_publish_retries`), and a moving target (`max_integration_attempts`). A failed gate gets
  `max_gate_failures` repair sessions with the failure output, then the run blocks.
- **Uncertain effects are not replayed.** A timeout does not prove that an effect failed.
  The runner never infers from an unchanged tree that no external effect happened, so an
  interrupted session or push needs a decision (`recover`, under a declared policy).
- **Blocks are tuned by evidence, not removed.** Several releases turned specific blocks
  into stops or automatic handling once a real incident showed that no defect was involved:
  - host sleep timing out a gate (2.5.6);
  - a gate or session cut short by the run budget rather than by its own limit (2.5.7, 2.5.9);
  - the owner pulling the run's own published commits (2.5.8, 2.6.1);
  - the owner finishing the plan by hand (2.5.5).
  In each case the narrower rule is tested, and the original block still applies outside it.

## Why a host-wide governor

From 2.6.0 every JAD run on a machine asks one shared governor before starting an agent
session or a verification job.

- **The incident.** The original author ran JAD in many repositories on one PC, some with
  parallel lanes. Each run limited only itself: `gate_slots` counted per repository, and
  nothing limited agent sessions. Concurrent runs started agent CLIs and large PHP and Node
  test suites together until the machine nearly overheated and ran short of memory.
- **One queue for the machine.** A per-repository limit cannot see other repositories. A
  shared host folder with kernel-locked, first-come-first-served tickets can, without a
  service or daemon.
- **Progress is guaranteed.** Memory alone never holds back a job that would be the only one
  running, or one that has waited `max_wait_seconds` with no other job of its kind running.
  Verification jobs go before new agent sessions, because gates finish slices.
- **Containment as well as admission.** Jobs run at below-normal priority so the desktop
  stays usable. On Windows a gate gets a job-object memory cap, so a runaway suite fails its
  own allocations instead of exhausting the PC. Recorded peaks replace guesses, so a small
  Python check stops reserving the memory a large PHP suite needs.
- **Waiting is charged to the run, not the job.** Admission happens before the job's timeout
  is fixed, so a wait for memory uses run budget and never shortens a job's own limit.

## Other choices

- **A separate worktree and branch.** The agent never edits the owner's checkout. Review
  happens on a normal branch (`auto-agents/<runner>`).
- **State in the Git common directory.** Run state is shared by all worktrees of the
  repository and is never committed.
- **Detached supervised jobs.** A job outlives the driver process, so closing a terminal or
  restarting the driver reattaches to the same job instead of starting a second copy.
- **No permissions granted by the runner.** JAD adds no permission, sandbox, model or billing
  flags. The owner chooses them in `runner_args`.
- **Standard library only.** The runner has no Python dependencies to install or audit.
