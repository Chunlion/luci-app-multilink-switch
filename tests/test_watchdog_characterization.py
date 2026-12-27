"""Deterministic watchdog/monitor characterization against the isolated Core fixture.

These tests deliberately model runtime faults after a successful apply. They record
what the current watchdog does (including fail-closed gaps) without changing the
runtime implementation or claiming router/hardware coverage.
"""
import pathlib
import shlex
import subprocess
import unittest

import test_core


INIT = test_core.ROOT / "root/etc/init.d/campus-dualwan"


class WatchdogCharacterization(test_core.Core):
    def run_steady_monitor_once(self):
        """Run one monitor iteration as if its initial reconcile already passed.

        A real procd service keeps ok=1 after its initial boot reconcile. Replacing
        the final sleep with a return makes that steady-state iteration finite and
        deterministic while still executing run_service and tick.
        """
        code = self.scr.read_text()
        self.assertIn("local now next=0 gap ok=0", code)
        self.assertIn("        sleep 2\n", code)
        code = code.replace(
            "local now next=0 gap ok=0",
            "local now next=0 gap ok=1",
            1,
        ).replace("        sleep 2\n", "        return 0\n", 1)
        self.scr.write_text(code)
        return self.cli("run")

    def replace_uci_f50_device(self, device):
        """Simulate a USB netifd device identity change after apply."""
        path = self.bin / "uci"
        if path.is_symlink():
            path.unlink()
        script = test_core.MOCK.replace(
            "network.f50.device|network.f6.device) echo eth1;;",
            f"network.f50.device|network.f6.device) echo {device};;",
        )
        path.write_text(script)
        path.chmod(0o755)

    def test_monitor_tick_does_not_reconcile_a_mwan_stop(self):
        self.cli("apply")
        before = self.stock.read_bytes()
        (self.t / "running").unlink()

        self.run_steady_monitor_once()

        # Current steady-state monitor calls tick only. It reports the broken
        # generation but does not run apply_locked/restart mwan3.
        self.assertFalse((self.t / "running").exists())
        self.assertEqual(self.stock.read_bytes(), before)
        self.assertIn("配置、接口或保护规则有变", (self.t / "run/auth").read_text())

    def test_deleted_owned_guard_is_recreated_by_tick(self):
        self.cli("apply")
        (self.t / "nft").unlink()

        self.run_steady_monitor_once()

        # refresh_guard may recreate a missing table when the private guard file
        # still matches the active LAN/uplink identities.
        self.assertTrue((self.t / "nft").exists())
        self.assertIn("table inet campus_dualwan", (self.t / "nft").read_text())
        self.assertNotIn("规则异常", self.cli("status").stdout)

    def test_postcheck_drift_is_reported_not_rewritten_by_tick(self):
        self.cli("apply")
        before = self.stock.read_bytes()
        (self.t / "postfail").touch()

        self.run_steady_monitor_once()

        # The probe path does not run postcheck or re-render mwan3. Status
        # exposes the drift while the managed config remains byte-for-byte.
        self.assertTrue((self.t / "postfail").exists())
        self.assertEqual(self.stock.read_bytes(), before)
        self.assertIn("规则异常", self.cli("status").stdout)

    def test_boot_rejects_stale_owned_rules_after_mwan_stop(self):
        self.cli("apply")
        before = self.stock.read_bytes()
        guard = (self.t / "nft").read_bytes()
        (self.t / "running").unlink()
        # These are the plugin's own priority rules left behind by a crash.
        (self.t / "foreign_rules").write_text(
            "2061: from all fwmark 0x3d00/0x3f00 6\n"
            "2062: from all fwmark 0x3e00/0x3f00 7\n"
        )

        self.cli("boot", False)

        # Current routing_safe requires mwan3 to be running before it accepts
        # 2061/2062, so boot fails closed and leaves the takeover untouched.
        self.assertFalse((self.t / "running").exists())
        self.assertEqual(self.stock.read_bytes(), before)
        self.assertEqual((self.t / "nft").read_bytes(), guard)

    def test_boot_rejects_foreign_priority_rule_without_mutation(self):
        self.cli("apply")
        before = self.stock.read_bytes()
        guard = (self.t / "nft").read_bytes()
        (self.t / "foreign_rules").write_text(
            "1350: from all lookup 90\n"
        )

        self.cli("boot", False)

        self.assertTrue((self.t / "running").exists())
        self.assertEqual(self.stock.read_bytes(), before)
        self.assertEqual((self.t / "nft").read_bytes(), guard)

    def test_direct_disable_then_init_start_leaves_managed_state(self):
        self.cli("apply")
        self.change(enabled="0")

        # /etc/init.d/campus-dualwan start_service intentionally returns before
        # invoking the controller when UCI is already disabled. This models a
        # direct UCI edit followed by a boot/start event, not the explicit LuCI
        # apply/stop transaction.
        p = subprocess.run(
            ["/bin/sh", "-c", f". {shlex.quote(str(INIT))}; start_service"],
            env=self.env,
            text=True,
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((self.t / "state").exists())
        self.assertTrue((self.t / "running").exists())

    def test_usb_device_identity_change_is_not_reconciled_currently(self):
        self.change(mode4="campus")
        self.cli("apply")
        before = (self.t / "nft").read_bytes()

        # netifd now reports a new USB device. Current behavior leaves the
        # existing guard in place and still runs the normal probe. This is
        # characterization evidence for a fail-open gap, not a desired result.
        self.replace_uci_f50_device("eth9")
        self.run_steady_monitor_once()

        self.assertEqual((self.t / "nft").read_bytes(), before)
        self.assertIn("eth1", (self.t / "nft").read_text())
        self.assertNotIn("eth9", (self.t / "nft").read_text())
        self.assertEqual(
            (self.t / "run/auth").read_text(),
            "外网未验证，请检查校园网连接\\n",
        )

    def test_gateway_route_loss_and_return_refreshes_owned_guard(self):
        self.change(mode4="campus")
        (self.t / "no-route").touch()
        self.cli("apply")
        self.assertNotIn("ip daddr", (self.t / "nft").read_text())

        (self.t / "no-route").unlink()
        self.run_steady_monitor_once()

        self.assertIn("ip daddr != 192.168.0.1", (self.t / "nft").read_text())
        self.assertNotIn("规则异常", self.cli("status").stdout)


if __name__ == "__main__":
    unittest.main()
