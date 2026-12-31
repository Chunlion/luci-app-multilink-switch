"""Always-on status read safety contracts.

The controller already has a strict regular-artifact primitive and a RUN
inventory.  Status must use that proof before it opens any state marker.  The
runtime checks below are deliberately marked expectedFailure while the
characterization gap is open: this keeps the contract in every CI run without
turning the safety signal into an optional test.  The native alias fixture is
opt-in because it needs an OpenWrt rootfs and bubblewrap.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import unittest

import test_core


SCRIPT = Path(__file__).resolve().parents[1] / "root/usr/libexec/campus-dualwan"
LIBDIR = SCRIPT.parent.parent / "lib/campus-dualwan"


def controller_source() -> str:
    return "\n".join(
        [SCRIPT.read_text(encoding="utf-8")]
        + [path.read_text(encoding="utf-8") for path in sorted(LIBDIR.glob("*.sh"))]
    )
RUN_ARTIFACTS = (
    "detail",
    "auth",
    "auth_time",
    "identity_fault",
    "quarantine",
    "guard",
    "guard.live",
)
RUN_ARTIFACTS_WITH_TRANSIENTS = RUN_ARTIFACTS + (
    "detail.tmp",
    "auth.tmp",
    "identity_fault.tmp",
)


def _function_body(source: str, name: str, next_name: str) -> str:
    start = source.index(f"{name}() {{")
    end = source.find(f"\n{next_name}()", start)
    if end < 0:
        match = re.search(r"\n[A-Za-z_][A-Za-z0-9_]*\(\)", source[start + 1:])
        end = start + 1 + match.start() if match else len(source)
    return source[start:end]


def _status_dispatch(source: str) -> str:
    match = re.search(r"(?m)^\s*status\)\s*(.*?)\s*;;", source)
    if not match:
        raise AssertionError("status dispatch is missing")
    return match.group(1)


def _status_has_artifact_proof(source: str) -> bool:
    status = _function_body(source, "status_json", "reconcile")
    dispatch = _status_dispatch(source)
    # Either form is valid: the entrypoint can run prep before status_json, or
    # status_json can prove the inventory itself before opening state files.
    return (
        "prep" in dispatch
        or "run_artifacts_safe" in dispatch
        or "run_artifacts_safe" in status
    )


def _pair_is_proven(source: str, body: str) -> bool:
    direct = all(
        re.search(rf"regular_artifact\s+[^\n]*\$RUN/{re.escape(path)}", body)
        for path in ("guard", "guard.live")
    )
    delegated = "run_artifacts_safe" in body
    return bool(direct or delegated)


class StatusReadSafetyContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = controller_source()
        cls.inventory = _function_body(cls.source, "run_artifacts_safe", "name")

    def test_run_inventory_covers_every_status_artifact(self):
        """The strict RUN inventory must include every status-read marker."""
        for name in RUN_ARTIFACTS_WITH_TRANSIENTS:
            self.assertIn(name, self.inventory)

    def test_status_entrypoint_proves_run_before_any_read(self):
        """status must fail closed when a pre-existing RUN alias is present."""
        self.assertTrue(
            _status_has_artifact_proof(self.source),
            "status must run prep/run_artifacts_safe before reading RUN markers",
        )

    def test_guard_owned_proves_guard_and_live_before_cmp(self):
        """A guard/live alias must never be followed by the ownership cmp."""
        body = _function_body(self.source, "guard_owned", "guard_set")
        self.assertTrue(
            _pair_is_proven(self.source, body),
            "guard_owned must validate guard and guard.live as regular single-link files",
        )

    def test_guard_identity_proves_guard_before_grep(self):
        """Identity matching must not grep a symlink, hardlink, or dangling alias."""
        body = _function_body(self.source, "guard_identity_matches", "refresh_guard")
        self.assertTrue(
            _pair_is_proven(self.source, body),
            "guard_identity_matches must validate the guard pair before grep",
        )

    def test_status_marker_reads_are_behind_the_same_proof(self):
        """detail/auth/fault reads must share the fail-closed artifact proof."""
        status = _function_body(self.source, "status_json", "reconcile")
        reads = [
            path
            for path in RUN_ARTIFACTS
            if re.search(rf"(?:cat|grep[^\n]*)[^\n]*\$RUN/{re.escape(path)}", status)
        ]
        self.assertTrue(reads, "status should have explicit reads for its state markers")
        self.assertTrue(
            _status_has_artifact_proof(self.source),
            f"status reads {reads} without a strict RUN artifact proof",
        )

    def test_isolation_claim_requires_validated_quarantine_and_live_pair(self):
        """The isolated label needs a trusted marker and a trusted live snapshot."""
        status = _function_body(self.source, "status_json", "reconcile")
        self.assertIn("guard_owned", status)
        self.assertRegex(status, r"grep[^\n]*cdw_quarantine[^\n]*\$RUN/guard\.live")
        self.assertRegex(status, r"grep[^\n]*policy accept[^\n]*\$RUN/guard\.live")
        quarantine_proven = re.search(
            r"regular_artifact[^\n]*\$RUN/quarantine", status
        ) or _status_has_artifact_proof(self.source)
        self.assertTrue(
            quarantine_proven,
            "isolation branch must prove all marker files before reporting isolated",
        )


@unittest.skipUnless(
    os.environ.get("OPENWRT_ROOTFS") and shutil.which("bwrap"),
    "set OPENWRT_ROOTFS and install bwrap to enable the native alias fixture",
)
class NativeStatusAliasFixture(unittest.TestCase):
    """Optional firmware fixture for symlink, hardlink, and dangling aliases."""

    def setUp(self):
        self.core = test_core.Core("test_status_alias_fixture")
        self.core.setUp()
        self.addCleanup(self.core.doCleanups)

    def _alias(self, target: Path, outside: Path, kind: str):
        if target.exists() or target.is_symlink():
            target.unlink()
        if kind == "symlink":
            target.symlink_to(outside)
        elif kind == "hardlink":
            os.link(outside, target)
        else:
            target.symlink_to(outside.with_name(outside.name + ".missing"))

    def test_status_rejects_all_state_aliases(self):
        """No alias may leak content or produce a healthy/isolated status."""
        failures = []
        for name in RUN_ARTIFACTS:
            for kind in ("symlink", "hardlink", "dangling"):
                self.core.cli("apply")
                target = self.core.t / "run" / name
                outside = self.core.t / f"outside-{name.replace('.', '-')}-{kind}"
                if name in ("guard", "guard.live") and target.exists():
                    outside.write_bytes(target.read_bytes())
                else:
                    outside.write_text(f"EXTERNAL_{name}_{kind}")
                self._alias(target, outside, kind)
                result = self.core.cli("status")
                if (
                    f"EXTERNAL_{name}_{kind}" in result.stdout
                    or "v4=线路 A" in result.stdout
                    or "接口身份异常，已隔离" in result.stdout
                ):
                    failures.append(f"{name}:{kind}: {result.stdout!r}")
                if target.exists() or target.is_symlink():
                    target.unlink()
        self.assertEqual([], failures)
