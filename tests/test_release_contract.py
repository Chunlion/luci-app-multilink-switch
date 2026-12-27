"""Static contracts for the guarded release workflow.

These checks deliberately inspect source text rather than dispatching a release.
They protect the human-gated release boundary without creating tags or releases.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / ".github/workflows/release.yml"
RUNBOOK = ROOT / "docs/RELEASE.md"


class ReleaseContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = RELEASE.read_text(encoding="utf-8")
        cls.runbook = RUNBOOK.read_text(encoding="utf-8")

    def test_manual_exact_tag_gate_and_no_automatic_tag_events(self):
        self.assertRegex(self.workflow, r"(?m)^on:\n\s+workflow_dispatch:\n")
        self.assertIn("default: v0.1.0-r3", self.workflow)
        self.assertIn('test "${REQUESTED_TAG}" = "v0.1.0-r3"', self.workflow)
        self.assertNotRegex(self.workflow, r"(?m)^\s+(push|pull_request):")
        self.assertIn("Only the pre-created v0.1.0-r3 tag is releaseable", self.workflow)

    def test_historical_tag_is_immutable_and_workflow_does_not_move_tags(self):
        self.assertIn("`v0.1.0`", self.runbook)
        self.assertIn("Historical package/tag", self.runbook)
        self.assertIn("Keep it immutable; do not overwrite or move it", self.runbook)
        self.assertIn("A release for ${EXPECTED_TAG} already exists; refusing to replace it.", self.workflow)
        self.assertNotRegex(self.workflow, r"(?m)^\s*git\s+(tag|push)\b")
        self.assertNotIn("git push", self.workflow)

    def test_only_draft_release_job_has_write_permission(self):
        self.assertRegex(self.workflow, r"(?m)^permissions:\n\s+contents: read\n")
        self.assertEqual(self.workflow.count("contents: write"), 1)
        draft = re.search(r"(?ms)^  draft-release:\n(.*?)(?=^\S|\Z)", self.workflow)
        self.assertIsNotNone(draft)
        self.assertIn("permissions:\n      contents: write", draft.group(1))
        for job in ("packages", "bundle"):
            block = re.search(
                rf"(?ms)^  {job}:\n(.*?)(?=^  [A-Za-z]|\Z)", self.workflow
            )
            self.assertIsNotNone(block, job)
            self.assertIn("contents: read", block.group(1))
        prepare = re.search(
            r"(?ms)^  prepare:\n(.*?)(?=^  [A-Za-z]|\Z)", self.workflow
        )
        self.assertIsNotNone(prepare)
        self.assertNotIn("contents: write", prepare.group(1))

    def test_both_sdk_builds_and_integrity_checks_are_pinned(self):
        for version in ("24.10.7", "25.12.2"):
            self.assertIn(version, self.workflow)
        self.assertIn("./scripts/build-package.sh", self.workflow)
        self.assertGreaterEqual(self.workflow.count("tests/check_buildinfo.py"), 2)
        self.assertGreaterEqual(self.workflow.count("--source-commit"), 2)
        self.assertGreaterEqual(self.workflow.count("--source-date-epoch"), 2)
        self.assertIn("RELEASE-MANIFEST", self.workflow)
        self.assertIn("SHA256SUMS", self.workflow)
        self.assertIn("sha256sum", self.workflow)
        self.assertIn("deterministic archive", self.workflow)
        self.assertIn("BUILDINFO", self.runbook)
        self.assertIn("package filename, size, and SHA-256", self.runbook)


if __name__ == "__main__":
    unittest.main()
