# Changelog

Releases of the runner from 2.0 to 2.6.1. Sources: the original change log and the release
table kept for the research study. Project names are replaced with "Project A", "Project B"
and so on. Dates are 2026.

## Gaps in the record

- **2.0.0 and 2.1.x:** no entries exist in either source. Their contents are `NOT_ASSESSED`.
  The release table notes that 2.2.0 was ported onto a copy at 2.1.1.
- **2.0.1 to 2.3.4:** the release table gives only a title for each release; the change log
  groups 2.3.0 to 2.3.4 in one entry.
- **2.3.5** appears twice in the release table (18 and 19 November). The second row is the
  commit that added the single publish turn; its version number was corrected to 2.3.7 in
  the next release.

## 2.6.1 (29 Nov)

An owner commit the run lacks no longer blocks when it leaves the plan alone. The owner
checkout took a runner upgrade during an unfinished run, so its `HEAD` held commits the run
lacked, and the run blocked every few minutes although the plan was byte-identical to the
merge base. `Execution.owner_follows_run` now also follows the owner checkout when the plan
(or contract) blob at the owner `HEAD` equals the blob at the merge base with the run.
Owner commits that change the plan still block. Windows: 189 tests, 188 passed, 1 skipped.

## 2.6.0 (29 Nov)

Host-wide memory governor. Several runs across repositories started agent sessions and test
suites together until the PC nearly overheated. New `governor.py`: first-come, first-served
admission per pool, host limits on agent sessions and gates, a memory reserve, launch spacing,
below-normal priority, a Windows memory cap for gates, recorded peaks and estimates from them.
New `memory` config object, `driver.py host`, a `MEMORY:` line in `check`. 21 new tests.

## 2.5.9 (28 Nov)

An agent session cut short by the run budget stops the run instead of blocking it, under
`recovery_policy: local-only`. `recover` then starts a reconcile session. New event
`budget_cut_session`.

## 2.5.8 (27 Nov)

Pulling the run's own published work into the owner checkout no longer blocks the run.
When the owner `HEAD` is an ancestor of the worktree `HEAD`, the new plan blob is accepted
and an `owner_checkout_followed` event is written.

## 2.5.7 (27 Nov)

A gate cut short by the run budget stops the run instead of blocking it, when
`verification_replay_safe` is true. In Project B a gate was launched with 138 seconds left
of its 5,400-second limit, timed out and blocked; the run then sat idle for about six hours.
`recover` now reruns such a gate. New event `budget_cut_gate`.

## 2.5.6 (26 Nov)

Host sleep no longer times out or blocks a run. A laptop slept for over two hours during a
gate and an agent session. Job timeouts now count active time only (`durable.ActiveClock`;
gaps over 30 s are sleep), Windows asks the system not to idle-sleep during a job, the run
deadline is extended by recorded sleep, and a gate timed out across sleep is replayed when
replay is declared safe.

## 2.5.5 (25 Nov)

A run whose plan the owner finished closes as `done`. A blocked run stayed blocked after the
owner finished the last task on the target branch. Now `resume`, `run` or `start` marks it
`done` with `closed_by: owner` when the owner plan says `STATUS: DONE`, the contract is ready,
and every runner commit is already merged.

## 2.5.4 (21 Nov)

Released two fixes that had changed managed files without a release: a README note on the
Codex-on-Windows sandbox, and `register-resume.ps1` accepting a task principal without its
domain.

## 2.5.3 (21 Nov)

The runner is named Jidoka (JAD). Naming only; file names, keys and state are unchanged.

## 2.5.2 (20 Nov)

Regenerating generated files keeps the quick integration check. A lane in Project C passed six
full gates on one slice without publishing, because each rebuild of generated files counted as
new lane work. Rebuilt files matched by `integration_overlap_ignore` no longer force the full gate.

## 2.5.1 (20 Nov)

A `RESEARCH:` information line in `check`, reporting the local metrics-collection setup. In
this public edition the line is optional and generic (`JIDOKA_RESEARCH_REPO`).

## 2.5.0 (20 Nov)

New key `subagents` (default `economy`): Claude sessions get an `Explore` subagent limited to
read-only tools on the cheapest model class. Before this, Explore ran on the session's model.

## 2.4.1 (19 Nov)

The prompt names the skill finder by absolute path, because a worktree branch may not yet
contain the file.

## 2.4.0 (19 Nov)

New key `skills` (default `on-demand`): sessions start without the host's plugin skill
catalogues and use `find_skill.py` when a skill is needed. Measured start-up context fell from
36,216 to 30,050 tokens per request on one Claude Code setup.

## 2.3.10 (19 Nov)

Plan reads tolerate non-UTF-8 bytes. An agent wrote the plan in a legacy Windows encoding and
the run stopped. The prompt now asks for UTF-8.

## 2.3.9 (19 Nov)

Integration keeps contract evidence valid: a `tested_revision` whose patch was rebased into
`HEAD` is accepted. Contract feedback can start its own repair session.

## 2.3.8 (19 Nov)

Evidence digests also match the CRLF-to-LF form of a file, for `core.autocrlf` checkouts.

## 2.3.7 (19 Nov)

One publish turn per repository: rebase, quick check and push happen while holding it.

## 2.3.6 (18 Nov)

Files whose only difference is line endings are restored instead of blocking. A heartbeat
write denied by Windows (for example, antivirus) is no longer fatal.

## 2.3.5 (18 Nov)

If an interrupted session left the plan contract invalid, the next session gets the errors to
repair instead of the run blocking.

## 2.3.0 to 2.3.4 (17 to 18 Nov)

- `worktree_root` moves the worktree out of `.git`, because Claude Code refuses edits there.
- Network retries and publish retries.
- No console window for jobs on Windows; receipt sharing retry widened to about 8 s (2.3.1).
- 2.3.2 combined a macOS lane fix with the Windows fixes.
- Gate slots served first come, first served (2.3.3); `integration_overlap_ignore` (2.3.4).

## 2.2.0 to 2.2.5 (17 Nov)

- 2.2.0: parallel lanes.
- 2.2.1: `STOP` before a prepared job launches stops cleanly.
- 2.2.2: recognise Claude Code's usage-limit wording.
- 2.2.3: integration quick checks get their own slot pool.
- 2.2.4: accept a lane commit that the moved target already superseded.
- 2.2.5: a lane commit whose identical patch is upstream counts as superseded.

## 2.0.1 (15 Nov)

macOS restart detection: boot identity from `kern.bootsessionuuid`, falling back to
`kern.boottime`.
