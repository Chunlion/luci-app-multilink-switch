"""Always-on RPC contracts for fail-closed staging.

These are source contracts, not OpenWrt runtime tests. They deliberately turn
red while the implementation still conflates a failed ucode lstat() with an
absent path, or opens a private staging file without exclusive creation.
"""

from __future__ import annotations

import re
from pathlib import Path
import unittest


PROJ = Path(__file__).resolve().parents[1]
RPCD = PROJ / "root/usr/libexec/rpcd/campus-dualwan"


def _ucode_function(source: str, name: str) -> str:
    match = re.search(rf"(?m)^function {re.escape(name)}\s*\(", source)
    if not match:
        raise AssertionError(f"missing ucode function {name}()")
    tail = source[match.end() :]
    next_match = re.search(
        r"(?m)^function [A-Za-z_][A-Za-z0-9_]*\s*\(", tail
    )
    return tail[: next_match.start()] if next_match else tail


class RpcStageErrorContract(unittest.TestCase):
    def test_clean_stage_never_maps_lstat_null_to_absent_success(self):
        source = RPCD.read_text(encoding="utf-8")
        clean = _ucode_function(source, "cleanStage")

        # Keep the root probe explicit: a null lstat result may represent an
        # I/O/permission failure and cannot be the successful "nothing to do"
        # path. The current fail-open root guard is intentionally red.
        root_probe = re.search(
            r"(?m)^\s*let\s+root\s*=\s*fs\.lstat\(\s*STAGE\s*\)\s*;",
            clean,
        )
        self.assertIsNotNone(root_probe, "cleanStage must lstat STAGE")
        root_tail = clean[root_probe.end() :]
        root_type = re.search(r"if\s*\(\s*root\.type", root_tail)
        self.assertIsNotNone(root_type, "root must be checked before cleanup")
        root_guard = root_tail[: root_type.start()]
        self.assertRegex(
            root_guard,
            r"if\s*\(\s*(?:!root|root\s*===?\s*null)\s*\)",
            "lstat(STAGE)==null must have an explicit branch",
        )
        self.assertRegex(
            root_guard,
            r"fs\.error\(\)",
            "cleanStage must inspect fs.error() immediately after lstat null",
        )
        self.assertRegex(
            root_guard,
            r"No such file or directory",
            "only a confirmed ENOENT may mean the stage is absent",
        )
        self.assertRegex(
            root_guard,
            r"return\s+false",
            "non-ENOENT lstat failures must fail closed",
        )
        self.assertNotRegex(
            root_guard,
            r"if\s*\(\s*(?:!root|root\s*===?\s*null)\s*\)"
            r"\s*(?:\{\s*)?return\s+true",
        )

    def test_clean_stage_checks_each_lstat_result_before_using_it(self):
        source = RPCD.read_text(encoding="utf-8")
        clean = _ucode_function(source, "cleanStage")

        # No if(value && ...) shortcut may turn a null lstat result into
        # "absent". Each probe needs an explicit failure path first.
        probes = ("delta", "deltaCfg", "previous", "current")
        for name in probes:
            probe = re.search(
                rf"(?m)^\s*let\s+{name}\s*=\s*fs\.lstat\(",
                clean,
            )
            self.assertIsNotNone(probe, f"cleanStage must lstat {name}")
            tail = clean[probe.end() : probe.end() + 240]
            self.assertRegex(
                tail,
                rf"if\s*\(\s*!{name}\s*\)",
                f"{name} lstat null must have an explicit branch",
            )
            self.assertRegex(
                tail,
                r"fs\.error\(\)",
                f"{name} lstat null must inspect fs.error() before continuing",
            )
            self.assertRegex(
                tail,
                r"return\s+false",
                f"{name} lstat errors must fail closed",
            )
            self.assertNotRegex(
                tail,
                rf"if\s*\(\s*{name}\s*&&",
                f"{name} lstat null must not be treated as absent",
            )

    def test_stage_propagates_clean_stage_failure_before_writing(self):
        source = RPCD.read_text(encoding="utf-8")
        stage = _ucode_function(source, "stage")

        call = re.search(r"cleanStage\s*\(\s*\)", stage)
        self.assertIsNotNone(call, "stage must invoke cleanStage")
        first_write = re.search(r"fs\.mkdir\(\s*STAGE", stage)
        self.assertIsNotNone(first_write, "stage must create STAGE")
        self.assertLess(call.start(), first_write.start())
        guarded = stage[max(0, call.start() - 64) : first_write.start()]
        self.assertRegex(
            guarded,
            r"if\s*\(\s*!\s*cleanStage\s*\(\s*\)\s*\)"
            r"\s*return\s+(?:false|null|0)",
            "stage must return failure when cleanStage fails",
        )

    def test_write_private_uses_exclusive_creation(self):
        source = RPCD.read_text(encoding="utf-8")
        writer = _ucode_function(source, "writePrivate")

        # w alone follows an existing symlink/race. Require the ucode
        # exclusive-create flag (x, commonly wx/xw) in this function.
        mode = re.search(
            r"fs\.open\(\s*path\s*,\s*(['\"])([^'\"]+)\1",
            writer,
        )
        self.assertIsNotNone(mode, "writePrivate must open its target explicitly")
        self.assertIn(
            "x",
            mode.group(2),
            "writePrivate must use exclusive/no-follow creation semantics",
        )


if __name__ == "__main__":
    unittest.main()
