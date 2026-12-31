"""Always-on security contracts for rpcd staging and controller temp files.

These tests intentionally stay independent of an OpenWrt rootfs. The
production paths are writable by rpcd/controller processes, so a symlink,
hardlink, FIFO, or foreign directory must be rejected before any unlink,
rename, redirection, or copy. A future implementation may choose its helper
names, but it must expose the checks in the source and propagate failures.
"""
from __future__ import annotations

import re
from pathlib import Path
import unittest


PROJ = Path(__file__).resolve().parents[1]
RPCD = PROJ / "root/usr/libexec/rpcd/campus-dualwan"
CONTROLLER = PROJ / "root/usr/libexec/campus-dualwan"
LIBDIR = PROJ / "root/usr/lib/campus-dualwan"


def controller_source() -> str:
    return "\n".join(
        [CONTROLLER.read_text(encoding="utf-8")]
        + [path.read_text(encoding="utf-8") for path in sorted(LIBDIR.glob("*.sh"))]
    )


def _ucode_function(source: str, name: str) -> str:
    """Return a ucode function through the next top-level function."""
    start_match = re.search(rf"(?m)^function {re.escape(name)}\s*\(", source)
    if not start_match:
        raise AssertionError(f"missing ucode function {name}()")
    tail = source[start_match.end() :]
    next_match = re.search(r"(?m)^function [A-Za-z_][A-Za-z0-9_]*\s*\(", tail)
    return tail[: next_match.start()] if next_match else tail


def _shell_function(source: str, name: str) -> str:
    """Return a shell function through the next top-level function."""
    start_match = re.search(
        rf"(?m)^{re.escape(name)}\(\)\s*\{{", source
    )
    if not start_match:
        raise AssertionError(f"missing shell function {name}()")
    tail = source[start_match.end() :]
    next_match = re.search(r"(?m)^[A-Za-z_][A-Za-z0-9_]*\(\)\s*\{", tail)
    return tail[: next_match.start()] if next_match else tail


class RpcStageSafetyContract(unittest.TestCase):
    def test_clean_stage_no_follow_checks_and_failure_propagation(self):
        source = RPCD.read_text(encoding="utf-8")
        clean = _ucode_function(source, "cleanStage")
        stage = _ucode_function(source, "stage")

        # Every destructive path (STAGE, delta, and the four known artifacts)
        # must be inspected with lstat or an equivalent no-follow helper. The
        # implementation must distinguish directories from regular files and
        # reject multi-link artifacts before unlink/rmdir.
        self.assertRegex(
            clean,
            r"(?:fs\.lstat|(?:safe|secure|validate)[A-Za-z_]*\s*\()",
            "cleanStage must no-follow validate the stage root before cleanup",
        )
        self.assertRegex(clean, r"STAGE.{0,160}delta|delta.{0,160}STAGE")
        self.assertRegex(clean, r"(?:type\s*(?:==|!=)\s*['\"]dir['\"]|isDir|directory)")
        self.assertRegex(clean, r"(?:type\s*(?:==|!=)\s*['\"]file['\"]|isFile|regular)")
        self.assertRegex(clean + source, r"\b(?:nlink|links)\b")
        self.assertRegex(clean, r"fs\.unlink")
        self.assertRegex(clean, r"fs\.rmdir")
        self.assertRegex(
            clean,
            r"(?:return\s+(?:false|null)|die\s*\(|throw\s+)",
            "unsafe or failed cleanup must fail closed",
        )

        # stage() may not ignore an unsafe cleanup result and continue to
        # mkdir/write. A no-op call followed by mkdir is the current bug.
        self.assertRegex(
            stage,
            r"(?:if\s*\(\s*!?\s*cleanStage\s*\(|"
            r"cleanStage\s*\(\s*\)\s*\|\||"
            r"!\s*cleanStage\s*\(\s*\))",
            "stage must propagate a cleanStage failure",
        )

    def test_stage_mkdir_is_guarded_against_symlink_or_non_directory(self):
        source = RPCD.read_text(encoding="utf-8")
        stage = _ucode_function(source, "stage")

        # A pre-existing STAGE or STAGE/delta path must be validated before
        # mkdir/cursor writes. This catches a symlink to a foreign directory,
        # a FIFO, and a regular-file collision without requiring OpenWrt.
        self.assertRegex(
            stage,
            r"(?:fs\.lstat|(?:safe|secure|validate)[A-Za-z_]*\s*\(|cleanStage\s*\()",
            "stage must validate STAGE and delta with no-follow semantics",
        )
        checked = _ucode_function(source, "cleanStage") if "cleanStage()" in stage else stage
        self.assertRegex(
            checked,
            r"(?:type\s*(?:==|!=)\s*['\"]dir['\"]|isDir|directory)",
        )
        self.assertRegex(
            stage,
            r"(?:return\s+false|die\s*\(|throw\s+)",
            "a malformed stage path must stop before writing",
        )

    def test_rpcd_stage_cleanup_checks_all_known_artifacts(self):
        source = RPCD.read_text(encoding="utf-8")
        clean = _ucode_function(source, "cleanStage")
        for expression in (
            "STAGE+'/delta/'+CFG",
            "STAGE+'/previous'",
            "STAGE+'/'+CFG",
        ):
            self.assertIn(
                expression,
                clean,
                f"cleanStage must explicitly account for {expression}",
            )
        # The check must cover both root and delta, not merely one marker.
        self.assertGreaterEqual(clean.count("STAGE"), 4)
        self.assertGreaterEqual(clean.count("fs."), 3)


class ControllerRunTempSafetyContract(unittest.TestCase):
    def test_run_root_rejects_symlink_and_non_directory(self):
        source = controller_source()
        prep = _shell_function(source, "prep")

        self.assertRegex(prep, r"\[\s*-d\s+['\"]?\$RUN['\"]?\s*\]")
        self.assertRegex(prep, r"\[\s*!\s+-L\s+['\"]?\$RUN['\"]?\s*\]")
        self.assertRegex(
            prep,
            r"(?:return\s+[1-9]|exit\s+[1-9]|\|\|\s*return)",
            "prep must fail closed instead of chmod/mkdir-following RUN",
        )

    def test_run_temp_writers_use_no_follow_and_single_link_checks(self):
        source = controller_source()

        # regular_artifact already documents the desired post-write proof:
        # regular, non-symlink, single-link. It must also be applied to RUN
        # temporary files, not only to STATE recovery artifacts.
        self.assertRegex(source, r"stat\s+-c ['\"]%h['\"]")
        self.assertRegex(source, r"regular_artifact\s+['\"]?\$RUN/")
        self.assertRegex(source, r"(?:-L ['\"]?\$RUN/|lstat.*\$RUN/)")

        # These writers currently use shell redirections/cp/mv and therefore
        # must each call the common secure writer or perform an equivalent
        # lstat/no-follow check before exposing the result.
        for name in (
            "note",
            "authstate",
            "identity_fault_mark",
            "quarantine_mark",
            "guard_set",
            "quarantine_identity",
        ):
            body = _shell_function(source, name)
            self.assertRegex(
                body,
                r"(?:regular_artifact|lstat|safe|secure|noclobber|O_EXCL)",
                f"{name} writes RUN state without a no-follow proof",
            )

    def test_run_temp_names_are_not_directly_followed(self):
        source = controller_source()
        # Keep the inventory explicit so a later temp file cannot silently
        # bypass the secure writer. The marker names are all currently used
        # before rename/copy into the published RUN state.
        for marker in (
            "detail.tmp",
            "auth.tmp",
            "identity_fault.tmp",
            "quarantine.tmp",
            "guard.new",
            "guard.live.new",
            "guard.rollback",
            "guard.live.rollback",
            "guard.restore",
            "batch",
            "transition",
            "active.guard",
        ):
            self.assertIn(
                f"$RUN/{marker}",
                source,
                f"RUN temp marker {marker} disappeared from the safety inventory",
            )
        self.assertRegex(
            source,
            r"(?:secure|safe|private|exclusive)[A-Za-z_]*\s*\(",
            "RUN temp creation must go through a named secure helper",
        )


if __name__ == "__main__":
    unittest.main()
