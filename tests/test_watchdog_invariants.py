"""Safety contracts for watchdog gaps and the promoted postcheck gate.

The postcheck contract is a normal passing invariant after the runtime gate was
added. The remaining expectedFailure cases capture unresolved gaps identified by
the characterization suite. Direct-disable restore is a normal passing
invariant. The foreign-rule test is already a passing invariant and must stay
that way.
"""
from __future__ import annotations

import shlex
import subprocess
import unittest

import test_core
from test_watchdog_characterization import WatchdogCharacterization


INIT = test_core.ROOT / "root/etc/init.d/campus-dualwan"


class WatchdogInvariantContracts(WatchdogCharacterization):
    def test_postcheck_drift_must_gate_authentication(self):
        """A failed postcheck must prevent both probe and credential submission."""
        self.change(auto_login="1")
        self.cli("apply")
        (self.t / "postfail").touch()
        (self.t / "check_rc").write_text("10")
        (self.t / "login_rc").write_text("14")

        self.run_steady_monitor_once()

        log = (self.t / "log").read_text()
        self.assertNotIn("auth check campus", log)
        self.assertNotIn("auth login campus", log)

    def test_direct_disable_then_init_start_must_restore_managed_state(self):
        """A disabled UCI flag must not leave takeover state active at boot."""
        self.cli("apply")
        self.change(enabled="0")

        process = self.init_start()

        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertFalse((self.t / "state").exists())
        self.assertFalse((self.t / "running").exists())
        self.assertEqual((self.t / "nft").read_text(), "")

    def test_usb_identity_change_must_isolate_only_f50_without_stale_guard(self):
        """An unrecognised USB l3_device isolates only the F50 egress."""
        self.change(mode4="campus")
        self.cli("apply")
        self.replace_uci_f50_device("eth9")

        self.run_steady_monitor_once()

        guard = (self.t / "nft").read_text() if (self.t / "nft").exists() else ""
        self.assertNotIn("eth1", guard)
        self.assertIn('oifname "eth9" counter drop', guard)
        self.assertIn("policy accept", guard)
        self.assertTrue((self.t / "run/identity_fault").exists())
        self.assertTrue((self.t / "run/quarantine").exists())
        self.assertIn("配置、接口或保护规则有变", (self.t / "run/auth").read_text())

    @unittest.expectedFailure
    def test_stale_owned_priority_rules_must_recover_safely(self):
        """Owned-looking leftovers should be reconciled, not strand boot."""
        self.cli("apply")
        (self.t / "running").unlink()
        (self.t / "foreign_rules").write_text(
            "2029: from all fwmark 0x1d00/0x1f00 6\n"
            "2030: from all fwmark 0x1e00/0x1f00 7\n"
        )

        result = self.cli("boot")

        # Once ownership and generation are proven, recovery should clear or
        # reconcile the stale owned rules and bring the managed service back.
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.t / "running").exists())

    def test_foreign_priority_rule_remains_blocked_without_mutation(self):
        """An unrelated priority rule must never be adopted or removed."""
        self.cli("apply")
        before_stock = self.stock.read_bytes()
        before_guard = (self.t / "nft").read_bytes()
        foreign = self.t / "foreign_rules"
        foreign.write_text("1350: from all lookup 90\n")
        before_foreign = foreign.read_bytes()
        before_digest = (self.t / "state/installed.sha").read_bytes()

        result = self.cli("boot", ok=False)

        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.t / "running").exists())
        self.assertEqual(self.stock.read_bytes(), before_stock)
        self.assertEqual((self.t / "nft").read_bytes(), before_guard)
        self.assertEqual(foreign.read_bytes(), before_foreign)
        self.assertEqual((self.t / "state/installed.sha").read_bytes(), before_digest)


if __name__ == "__main__":
    unittest.main()
