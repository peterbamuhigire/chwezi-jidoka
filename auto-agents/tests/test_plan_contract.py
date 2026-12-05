"""Tests for plan_contract: contract validation, evidence binding and completion readiness."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import plan_contract


class PlanContractTests(unittest.TestCase):
    """Validation of a plan contract against a temporary git repository."""
    def setUp(self):
        """Create a temporary repository with one committed source file."""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.name", "Plan Contract Test"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.email", "plan-contract@example.invalid"], check=True)
        (self.root / "src").mkdir()
        (self.root / "src" / "output.py").write_text("# output\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", "src/output.py"], check=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-qm", "fixture"], check=True)

    def tearDown(self):
        """Remove the temporary repository."""
        self.temp.cleanup()

    def contract(self):
        """Return a valid one-task contract that is still pending."""
        return {
            "schema_version": 1,
            "tasks": [
                {
                    "id": "TASK-01",
                    "title": "Implement bounded output",
                    "depends_on": [],
                    "scope": ["src/output.py"],
                    "acceptance": [
                        {
                            "id": "AC-001",
                            "description": "Output matches the documented result",
                            "commands": [["python", "-m", "unittest"]],
                            "cwd": ".",
                        }
                    ],
                    "state": "pending",
                    "evidence": [],
                }
            ],
        }

    def add_evidence(self, contract, result="PASS"):
        """Stage an evidence file and mark the task complete with evidence bound to HEAD."""
        evidence = self.root / "src" / "evidence.txt"
        evidence.write_text("criterion AC-001 passed\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", "src/evidence.txt"], check=True)
        head = subprocess.check_output(["git", "-C", str(self.root), "rev-parse", "HEAD"], text=True).strip()
        contract["tasks"][0]["state"] = "complete"
        contract["tasks"][0]["evidence"] = [
            {
                "criterion_id": "AC-001",
                "path": "src/evidence.txt",
                "tested_revision": head,
                "sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
                "command": ["python", "-m", "unittest"],
                "result": result,
            }
        ]

    def git(self, *args):
        """Run a git command in the fixture repository and return its trimmed output."""
        return subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True).stdout.strip()

    def test_rebased_tested_revision_counts_as_in_history(self):
        """A tested commit rebased into HEAD counts as in history; an unrelated commit does not."""
        # Project A, 19 Nov 2026: integrate rebased the slice; evidence still named the pre-rebase commit.
        main = self.git("branch", "--show-current")
        self.git("checkout", "-qb", "side")
        (self.root / "src" / "output.py").write_text("# output\nvalue = 1\n", encoding="utf-8")
        self.git("commit", "-qam", "slice change")
        tested = self.git("rev-parse", "HEAD")
        (self.root / "src" / "other.py").write_text("# unrelated\n", encoding="utf-8")
        self.git("add", "src/other.py"); self.git("commit", "-qm", "not carried over")
        stray = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", main)
        (self.root / "README.md").write_text("moved target\n", encoding="utf-8")
        self.git("add", "README.md"); self.git("commit", "-qm", "target moved")
        self.git("cherry-pick", tested)
        self.assertNotEqual(self.git("rev-parse", "HEAD"), tested)
        self.assertTrue(plan_contract._rebased_into_head(self.root, tested))
        self.assertFalse(plan_contract._rebased_into_head(self.root, stray))

    def test_evidence_digest_tolerates_only_crlf_checkout(self):
        """The evidence digest tolerates CRLF line endings and case, but not changed content."""
        # Project A, 19 Nov 2026: a core.autocrlf checkout stored CRLF; the digest came from LF content.
        lf = b"# Evidence\nresult: PASS\n"
        digest = hashlib.sha256(lf).hexdigest()
        self.assertTrue(plan_contract._evidence_digest_matches(lf, digest))
        self.assertTrue(plan_contract._evidence_digest_matches(lf.replace(b"\n", b"\r\n"), digest))
        self.assertTrue(plan_contract._evidence_digest_matches(lf, digest.upper()))
        self.assertFalse(plan_contract._evidence_digest_matches(b"# Evidence\r\nresult: FAIL\r\n", digest))
        self.assertFalse(plan_contract._evidence_digest_matches(b"# Evidence\nresult: FAIL\n", digest))

    def test_incomplete_valid_contract_is_not_completion_ready(self):
        """A valid but incomplete contract is not ready for completion."""
        result = plan_contract.completion_readiness(self.contract(), self.root)
        self.assertTrue(result["valid"])
        self.assertFalse(result["completion_ready"])
        self.assertFalse(result["independent_commit_verified"])

    def test_complete_contract_with_digest_bound_tracked_evidence(self):
        """A complete contract with tracked, digest-bound evidence is ready for completion."""
        contract = self.contract()
        self.add_evidence(contract)
        result = plan_contract.completion_readiness(contract, self.root)
        self.assertTrue(result["valid"], result["errors"])
        self.assertTrue(result["completion_ready"])
        self.assertTrue(result["ready_for_independent_verification"])
        self.assertFalse(result["semantic_acceptance_verified"])
        self.assertEqual(result["task_states"]["complete"], 1)

    def test_complete_without_evidence_is_rejected(self):
        """A task marked complete without evidence is rejected."""
        contract = self.contract()
        contract["tasks"][0]["state"] = "complete"
        result = plan_contract.validate_contract(contract, self.root)
        self.assertFalse(result["valid"])
        self.assertIn("complete without evidence", result["errors"][0])

    def test_unknown_dependency_is_rejected(self):
        """A dependency on an unknown task is rejected."""
        contract = self.contract()
        contract["tasks"][0]["depends_on"] = ["TASK-99"]
        self.assertIn("unknown dependencies", plan_contract.validate_contract(contract, self.root)["errors"][0])

    def test_deep_reverse_ordered_plan_and_cycle(self):
        """A deep reverse-ordered plan validates, and closing it into a cycle is rejected."""
        template = self.contract()["tasks"][0]
        tasks = [{**template, "id": f"T{i}",
                  "depends_on": [f"T{i+1}"] if i < 1099 else [],
                  "acceptance": [{**template["acceptance"][0], "id": f"AC{i}"}]}
                 for i in range(1100)]
        contract = {"schema_version": 1, "tasks": tasks}
        self.assertTrue(plan_contract.validate_contract(contract, self.root)["valid"])
        tasks[-1]["depends_on"] = ["T0"]
        self.assertIn("dependency cycle", plan_contract.validate_contract(contract, self.root)["errors"][0])

    def test_dependency_cycle_is_rejected(self):
        """A dependency cycle between two tasks is rejected."""
        contract = self.contract()
        first = contract["tasks"][0]
        second = {**first, "id": "TASK-02", "depends_on": ["TASK-01"], "acceptance": [{**first["acceptance"][0], "id": "AC-002"}]}
        first["depends_on"] = ["TASK-02"]
        contract["tasks"].append(second)
        self.assertIn("dependency cycle", plan_contract.validate_contract(contract, self.root)["errors"][0])

    def test_duplicate_task_or_criterion_id_is_rejected(self):
        """Duplicate task IDs and duplicate criterion IDs are rejected."""
        contract = self.contract()
        contract["tasks"].append(dict(contract["tasks"][0]))
        self.assertIn("duplicate task ID", plan_contract.validate_contract(contract, self.root)["errors"][0])

        contract = self.contract()
        second = {**contract["tasks"][0], "id": "TASK-02", "acceptance": [dict(contract["tasks"][0]["acceptance"][0])]}
        contract["tasks"].append(second)
        self.assertIn("duplicate criterion ID", plan_contract.validate_contract(contract, self.root)["errors"][0])

    def test_empty_acceptance_is_rejected(self):
        """A task with no acceptance criteria is rejected."""
        contract = self.contract()
        contract["tasks"][0]["acceptance"] = []
        self.assertIn("at least one criterion", plan_contract.validate_contract(contract, self.root)["errors"][0])

    def test_unsafe_scope_and_evidence_paths_are_rejected(self):
        """Scope and evidence paths that leave the repository are rejected."""
        contract = self.contract()
        contract["tasks"][0]["scope"] = ["../outside.py"]
        self.assertIn("stay within", plan_contract.validate_contract(contract, self.root)["errors"][0])
        contract = self.contract()
        self.add_evidence(contract)
        contract["tasks"][0]["evidence"][0]["path"] = "../outside.txt"
        self.assertIn("stay within", plan_contract.validate_contract(contract, self.root)["errors"][0])

    def test_untracked_evidence_and_digest_mismatch_are_rejected(self):
        """Untracked evidence and an evidence digest mismatch are rejected."""
        contract = self.contract()
        self.add_evidence(contract)
        evidence = self.root / "src" / "evidence.txt"
        subprocess.run(["git", "-C", str(self.root), "reset", "-q", "HEAD", "--", "src/evidence.txt"], check=True)
        self.assertIn("tracked worktree file", plan_contract.validate_contract(contract, self.root)["errors"][0])
        subprocess.run(["git", "-C", str(self.root), "add", "src/evidence.txt"], check=True)
        contract["tasks"][0]["evidence"][0]["sha256"] = "0" * 64
        self.assertIn("does not match", plan_contract.validate_contract(contract, self.root)["errors"][0])

    def test_complete_with_not_assessed_evidence_is_rejected(self):
        """Completion backed by NOT_ASSESSED evidence is rejected."""
        contract = self.contract()
        self.add_evidence(contract, result="NOT_ASSESSED")
        self.assertIn("not PASS", plan_contract.validate_contract(contract, self.root)["errors"][0])

    def test_complete_task_must_wait_for_dependency(self):
        """A task cannot progress before its dependencies are complete."""
        contract = self.contract()
        first = contract["tasks"][0]
        second = {**first, "id": "TASK-02", "depends_on": ["TASK-01"], "state": "running", "acceptance": [{**first["acceptance"][0], "id": "AC-002"}]}
        contract["tasks"].append(second)
        self.assertIn("before dependencies complete", plan_contract.validate_contract(contract, self.root)["errors"][0])

    def test_evidence_command_must_match_declared_command(self):
        """The evidence command must match a command the criterion declares."""
        contract = self.contract()
        self.add_evidence(contract)
        contract["tasks"][0]["evidence"][0]["command"] = ["python", "-m", "unittest", "extra"]
        self.assertIn("must match a command declared", plan_contract.validate_contract(contract, self.root)["errors"][0])

    def test_unknown_keys_are_rejected(self):
        """Unknown top-level keys are rejected."""
        contract = self.contract()
        contract["extra"] = True
        self.assertIn("unknown keys", plan_contract.validate_contract(contract, self.root)["errors"][0])

    def test_criterion_must_declare_exactly_one_command(self):
        """A criterion must declare exactly one command."""
        contract = self.contract()
        contract["tasks"][0]["acceptance"][0]["commands"].append(["python", "-m", "compileall"])
        self.assertIn("exactly one command", plan_contract.validate_contract(contract, self.root)["errors"][0])

    def test_tested_revision_must_be_available_ancestor_of_head(self):
        """The tested revision must be an ancestor of HEAD."""
        contract = self.contract()
        self.add_evidence(contract)
        tree = subprocess.check_output(["git", "-C", str(self.root), "write-tree"], text=True).strip()
        detached_commit = subprocess.check_output(
            ["git", "-C", str(self.root), "commit-tree", tree, "-m", "unrelated commit"],
            text=True,
        ).strip()
        contract["tasks"][0]["evidence"][0]["tested_revision"] = detached_commit
        self.assertIn("not an ancestor", plan_contract.validate_contract(contract, self.root)["errors"][0])

    def test_duplicate_json_keys_are_rejected(self):
        """Loading a contract with duplicate JSON keys raises ContractError."""
        contract_path = self.root / "contract.json"
        contract_path.write_text('{"schema_version": 1, "schema_version": 1, "tasks": []}', encoding="utf-8")
        with self.assertRaisesRegex(plan_contract.ContractError, "duplicate JSON key: schema_version"):
            plan_contract.load_contract(contract_path)


if __name__ == "__main__":
    unittest.main()
