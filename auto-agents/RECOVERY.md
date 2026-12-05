# Recovery and logon resume

Recovery, the meaning of each block, the difference between `resume` and `recover`, and the
optional Windows logon resume task (`register-resume.ps1`) are described in
`../docs/OPERATING.md`.

In short:

- `resume` continues an unfinished run only. It never renews the budget and never clears
  `STOP` or `CANCEL`. The optional scheduled task calls only `resume`.
- `recover` is a deliberate operator action. It checks the saved configuration, the job, the
  branch and the declared `recovery_policy` and `verification_replay_safe`, renews the
  `max_hours` budget, and only then clears `STOP` and `CANCEL`.
- `register-resume.ps1` previews by default; `-Apply` creates the task; `-Remove -Apply`
  removes a task it owns. It does not run before login.
- Never delete receipts or lock files, reset the branch, or replay a job just to get a green
  result. The runner cannot tell from Git whether an external effect happened.
