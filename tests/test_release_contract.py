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

    def test_manual_dispatch_must_run_from_main(self):
        self.assertIn("DISPATCH_EVENT: ${{ github.event_name }}", self.workflow)
        self.assertIn("DISPATCH_REF: ${{ github.ref }}", self.workflow)
        self.assertIn('test "${DISPATCH_EVENT}" = "workflow_dispatch"', self.workflow)
        self.assertIn('test "${DISPATCH_REF}" = "refs/heads/main"', self.workflow)
        self.assertIn("Release dispatch must run from refs/heads/main", self.workflow)

    def test_release_actions_are_pinned_to_verified_node24_commits(self):
        expected = {
            "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1 (Node24)",
            "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2 (Node24)",
            "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333 # v8.0.2 (Node24)",
        }
        for action in expected:
            self.assertIn(action, self.workflow)
        for stale in (
            "actions/checkout@11d5960a326750d5838078e36cf38b85af677262",
            "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02",
            "actions/download-artifact@d3f86a106a0bac45b974a628896c90dbdf5c8093",
        ):
            self.assertNotIn(stale, self.workflow)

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


    def test_every_job_has_a_bounded_timeout(self):
        jobs_root = re.split(r"(?m)^jobs:\\s*$", self.workflow, maxsplit=1)
        self.assertEqual(len(jobs_root), 2, "workflow must declare jobs")
        jobs = re.findall(
            r"(?ms)^  ([A-Za-z0-9_-]+):\\n(.*?)(?=^  [A-Za-z0-9_-]+:\\n|\\Z)",
            jobs_root[1],
        )
        self.assertGreaterEqual(len(jobs), 1)
        for name, block in jobs:
            self.assertRegex(
                block,
                r"(?m)^    timeout-minutes:\\s+[1-9][0-9]*\\s*$",
                msg=f"job {name} must have timeout-minutes",
            )

    def test_every_external_action_uses_a_full_commit_sha(self):
        refs = re.findall(r"(?m)^\s*-\s+uses:\s*([^\s#]+)", self.workflow)
        self.assertGreaterEqual(len(refs), 1)
        for ref in refs:
            self.assertRegex(ref, r"^[^@\s]+@[0-9a-f]{40}$", msg=ref)

    def test_release_manifest_fields_are_packaged_with_checksums(self):
        for field in ("format", "release_tag", "source_commit", "sdk_versions"):
            self.assertRegex(
                self.workflow,
                rf"(?m)^\s*{field}=",
                msg=f"RELEASE-MANIFEST missing {field}",
            )
        archive = re.search(
            r"(?ms)GZIP=-n tar .*? -C bundle .*",
            self.workflow,
        )
        self.assertIsNotNone(archive)
        self.assertIn("RELEASE-MANIFEST", archive.group(0))
        self.assertIn("SHA256SUMS", archive.group(0))


if __name__ == "__main__":
    unittest.main()
