# Changes

The release history of the runner, 2.0 to 2.6.1, is in `../docs/CHANGELOG.md`.

To release a change to a copy of the runner: apply the code and its tests together, run
`python -B -m unittest discover -s auto-agents/tests` from the repository root, then run
`python release.py --version <version>` in this folder (add `--add <file>` for new managed
files and `--drop <file>` for removed ones) so `manifest.json` matches. Record unrun checks as
`NOT_ASSESSED`.
