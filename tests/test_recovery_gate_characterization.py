"""Recovery ownership gate contracts for the watchdog and UI commands.

These tests intentionally exercise malformed takeover backups after a successful
apply.  They are characterization contracts: the runtime must refuse to report
a healthy/managed generation or authenticate unless the full backup proof is
valid.  Every case gets a fresh Core fixture and records the stock config,
guard, and state bytes before the read/repair attempts.
"""
import os
import subprocess

import test_core


class RecoveryOwnershipGateCharacterization(test_core.Core):
    """Fail closed when the takeover backup proof is incomplete or corrupt."""

    def tree_snapshot(self, path):
        if path.is_symlink():
            return ("symlink", os.readlink(path))
        if path.is_dir():
            children = []
            for child in sorted(path.iterdir(), key=lambda value: value.name):
                children.append((child.name, self.tree_snapshot(child)))
            return ("dir", tuple(children))
        if path.exists():
            return ("file", path.read_bytes())
        return ("missing",)

    def owned_snapshot(self):
        return {
            "stock": self.stock.read_bytes(),
            "guard": (self.t / "nft").read_bytes(),
            "state": self.tree_snapshot(self.t / "state"),
        }

    def assert_owned_snapshot(self, before):
        self.assertEqual(self.stock.read_bytes(), before["stock"])
        self.assertEqual((self.t / "nft").read_bytes(), before["guard"])
        self.assertEqual(self.tree_snapshot(self.t / "state"), before["state"])

    def break_backup_proof(self, kind):
        self.cli("apply")
        state = self.t / "state"
        if kind == "missing-original":
            (state / "original").unlink()
        elif kind == "altered-original":
            (state / "original").write_bytes(b"external original\n")
        elif kind == "invalid-was-running":
            (state / "was_running").write_bytes(b"2\n")
        elif kind == "installed-digest-mismatch":
            (state / "installed.sha").write_bytes(
                b"0" * 64 + b"\n"
            )
        else:
            raise AssertionError("unknown recovery proof fixture: " + kind)

    def ready_probe(self):
        """Call the script's ready() function without entering its CLI case."""
        code = self.scr.read_text()
        marker = 'case "${1-}" in'
        self.assertIn(marker, code)
        # The executable dispatch is deliberately skipped; all function
        # definitions remain byte-for-byte those under test.
        probe = self.t / "ready-probe"
        probe.write_text(
            code.replace(marker, "if false; then\n" + marker, 1)
            + "\nfi\nprep\noptions\nready\n"
        )
        probe.chmod(0o755)
        return subprocess.run(
            [str(probe)],
            env=self.env,
            text=True,
            capture_output=True,
            timeout=10,
        )

    def replace_uci_f50_device(self, device):
        """Simulate a USB identity change in both UCI and ubus fixture layers."""
        script = test_core.MOCK.replace(
            "network.f50.device|network.f6.device) echo eth1;;",
            f"network.f50.device|network.f6.device) echo {device};;",
        ).replace(
            "network.interface.f50|network.interface.f6) echo eth1;;",
            f"network.interface.f50|network.interface.f6) echo {device};;",
        )
        for name in ("uci", "ubus"):
            path = self.bin / name
            if path.is_symlink():
                path.unlink()
            path.write_text(script)
            path.chmod(0o755)

    def test_invalid_backup_prevents_tick_identity_guard_mutation(self):
        self.break_backup_proof("missing-original")
        self.replace_uci_f50_device("eth9")
        before = self.owned_snapshot()

        self.cli("tick")

        # Recovery proof is checked before refresh_guard, so a malformed
        # generation cannot rewrite the live guard or enter quarantine.
        self.assert_owned_snapshot(before)
        self.assertFalse((self.t / "run/identity_fault").exists())
        self.assertFalse((self.t / "run/quarantine").exists())
        self.assertNotIn("auth check campus", (self.t / "log").read_text())

    def assert_recovery_gate(self, kind):
        self.break_backup_proof(kind)
        before = self.owned_snapshot()

        ready = self.ready_probe()
        self.assertNotEqual(
            ready.returncode,
            0,
            "%s: ready() accepted an invalid backup proof" % kind,
        )

        status = self.cli("status")
        self.assertIn("v4=规则异常", status.stdout)
        self.assertNotIn("v4=线路 A", status.stdout)
        self.assertNotIn("v4=线路 B", status.stdout)
        self.assertNotIn("外网检测通过", status.stdout)

        # A captive portal must not be probed or submitted credentials while
        # the restore proof is invalid.
        (self.t / "check_rc").write_text("10")
        (self.t / "login_rc").write_text("14")
        self.cli("tick")
        log = (self.t / "log").read_text()
        self.assertNotIn("auth check campus", log)
        self.assertNotIn("auth login campus", log)

        # The explicit login queue uses the same ready() gate.
        self.cli("login", False)

        # Neither observation nor a rejected repair may touch takeover bytes.
        self.assert_owned_snapshot(before)
        self.cli("stop", False)
        self.assert_owned_snapshot(before)
        self.cli("apply", False)
        self.assert_owned_snapshot(before)

    def test_missing_original_blocks_ready_status_tick_login_and_restore(self):
        self.assert_recovery_gate("missing-original")

    def test_altered_original_blocks_ready_status_tick_login_and_restore(self):
        self.assert_recovery_gate("altered-original")

    def test_invalid_was_running_blocks_ready_status_tick_login_and_restore(self):
        self.assert_recovery_gate("invalid-was-running")

    def test_installed_digest_mismatch_blocks_ready_status_tick_login_and_restore(self):
        self.assert_recovery_gate("installed-digest-mismatch")


if __name__ == "__main__":
    import unittest

    unittest.main()
