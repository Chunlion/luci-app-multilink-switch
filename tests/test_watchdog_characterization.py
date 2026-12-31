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
        """Simulate a USB identity change at both UCI and ubus layers.

        device() resolves the live l3_device from ubus first, so changing only
        network.f50.device would leave this fixture on eth1 and make the
        characterization a false positive.
        """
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

    def test_monitor_reconciles_a_mwan_stop(self):
        self.cli("apply")
        before = self.stock.read_bytes()
        (self.t / "running").unlink()

        self.run_steady_monitor_once()

        # A stopped mwan3 instance is rechecked through the existing guarded
        # reconcile path, which restores the managed service without touching
        # the saved stock configuration.
        self.assertTrue((self.t / "running").exists())
        self.assertEqual(self.stock.read_bytes(), before)
        self.assertNotIn("配置、接口或保护规则有变", (self.t / "run/auth").read_text())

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

        # postcheck reports the drift without rewriting the managed mwan3
        # config. The runtime gate handles authentication separately below.
        self.assertTrue((self.t / "postfail").exists())
        self.assertEqual(self.stock.read_bytes(), before)
        self.assertIn("规则异常", self.cli("status").stdout)

    def test_postcheck_drift_gates_steady_auth(self):
        # A postcheck failure is a runtime health failure. The monitor still
        # reports the drift, but must not probe or submit credentials until
        # the user reapplies the managed configuration.
        self.change(auto_login="1")
        self.cli("apply")
        (self.t / "postfail").touch()
        (self.t / "check_rc").write_text("10")
        (self.t / "login_rc").write_text("14")

        self.run_steady_monitor_once()

        log = (self.t / "log").read_text()
        self.assertNotIn("auth check campus", log)
        self.assertNotIn("auth login campus", log)
        self.assertIn("规则异常", self.cli("status").stdout)
        self.assertEqual(
            (self.t / "run/auth").read_text(),
            "配置、接口或保护规则有变，请检查后重新应用\n",
        )

    def test_boot_rejects_stale_owned_rules_after_mwan_stop(self):
        self.cli("apply")
        before = self.stock.read_bytes()
        guard = (self.t / "nft").read_bytes()
        (self.t / "running").unlink()
        # These are the plugin's own priority rules left behind by a crash.
        foreign = self.t / "foreign_rules"
        foreign.write_text(
            "2029: from all fwmark 0x1d00/0x1f00 6\n"
            "2030: from all fwmark 0x1e00/0x1f00 7\n"
        )
        foreign_before = foreign.read_bytes()
        digest_before = (self.t / "state/installed.sha").read_bytes()

        self.cli("boot", False)

        # Current routing_safe requires mwan3 to be running before it accepts
        # 2029/2030, so boot fails closed and leaves every takeover artifact
        # untouched, including the pre-existing priority-rule fixture.
        self.assertFalse((self.t / "running").exists())
        self.assertEqual(self.stock.read_bytes(), before)
        self.assertEqual((self.t / "nft").read_bytes(), guard)
        self.assertEqual(foreign.read_bytes(), foreign_before)
        self.assertEqual((self.t / "state/installed.sha").read_bytes(), digest_before)

    def test_boot_rejects_foreign_priority_rule_without_mutation(self):
        self.cli("apply")
        before = self.stock.read_bytes()
        guard = (self.t / "nft").read_bytes()
        foreign = self.t / "foreign_rules"
        foreign.write_text(
            "1350: from all lookup 90\n"
        )
        foreign_before = foreign.read_bytes()
        digest_before = (self.t / "state/installed.sha").read_bytes()

        self.cli("boot", False)

        self.assertTrue((self.t / "running").exists())
        self.assertEqual(self.stock.read_bytes(), before)
        self.assertEqual((self.t / "nft").read_bytes(), guard)
        self.assertEqual(foreign.read_bytes(), foreign_before)
        self.assertEqual((self.t / "state/installed.sha").read_bytes(), digest_before)

    def init_start(self):
        """Run the packaged init entry with controller/state paths isolated."""
        init = self.t / "init-campus-dualwan"
        code = INIT.read_text().replace(
            "/usr/libexec/campus-dualwan", str(self.scr)
        ).replace("/etc/campus-dualwan-state", str(self.t / "state"))
        init.write_text(code)
        init.chmod(0o755)
        return subprocess.run(
            ["/bin/sh", "-c", f". {shlex.quote(str(init))}; start_service"],
            env=self.env,
            text=True,
            capture_output=True,
            timeout=5,
        )

    def test_direct_disable_then_init_start_restores_managed_state(self):
        self.cli("apply")
        self.change(enabled="0")

        # A committed direct disable must take the same guarded restore path as
        # an explicit apply, rather than leaving the previous takeover active.
        p = self.init_start()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse((self.t / "state").exists())
        self.assertFalse((self.t / "running").exists())
        self.assertEqual((self.t / "nft").read_text(), "")

    def test_direct_disable_then_monitor_iteration_restores_managed_state(self):
        self.cli("apply")
        self.change(enabled="0")

        # A running monitor must use the same guarded apply path when a
        # committed direct disable is observed between polls.
        self.run_steady_monitor_once()
        self.assertFalse((self.t / "state").exists())
        self.assertFalse((self.t / "running").exists())
        self.assertEqual((self.t / "nft").read_text(), "")

    def test_usb_device_identity_change_enters_owned_quarantine(self):
        self.change(mode4="campus")
        self.cli("apply")

        # Status detects the new identity before the next monitor tick and no
        # longer reports the stale eth1 guard as healthy.
        self.replace_uci_f50_device("eth9")
        self.assertIn("接口身份异常", self.cli("status").stdout)

        self.run_steady_monitor_once()

        guard = (self.t / "nft").read_text()
        self.assertIn("cdw_quarantine", guard)
        self.assertIn("policy accept", guard)
        self.assertIn('oifname "eth9" counter drop', guard)
        self.assertNotIn("eth1", guard)
        self.assertTrue((self.t / "run/identity_fault").exists())
        self.assertTrue((self.t / "run/quarantine").exists())
        self.assertNotIn("auth check campus", (self.t / "log").read_text())
        self.cli("login", ok=False)
        self.assertNotIn("auth login campus", (self.t / "log").read_text())

    def test_usb_quarantine_is_idempotent_and_reapply_recovers(self):
        self.change(mode4="campus")
        self.cli("apply")
        self.replace_uci_f50_device("eth9")
        self.run_steady_monitor_once()

        before = (self.t / "nft").read_bytes()
        self.cli("tick")
        self.assertEqual((self.t / "nft").read_bytes(), before)

        # An explicit apply with the now-current identity replaces the
        # quarantine table and clears both fault markers.
        self.cli("apply")
        self.assertFalse((self.t / "run/identity_fault").exists())
        self.assertFalse((self.t / "run/quarantine").exists())
        restored = (self.t / "nft").read_text()
        self.assertIn("# active br-lan wan eth9", restored)
        self.assertNotIn("cdw_quarantine", restored)

    def test_quarantine_marker_without_owned_live_table_is_not_reported_as_isolated(self):
        self.change(mode4="campus")
        self.cli("apply")
        self.replace_uci_f50_device("eth9")
        self.run_steady_monitor_once()
        self.assertIn("单侧隔离", self.cli("status").stdout)

        # Simulate an external rewrite after the marker was published. The
        # marker must not make status claim isolation when ownership is gone.
        (self.t / "nft").write_text("table inet campus_dualwan { chain external { } }\n")
        status = self.cli("status").stdout
        self.assertIn("保护状态未确认", status)
        self.assertNotIn("接口身份异常，已隔离", status)

    def test_quarantine_marker_without_live_table_is_not_reported_as_isolated(self):
        self.change(mode4="campus")
        self.cli("apply")
        self.replace_uci_f50_device("eth9")
        self.run_steady_monitor_once()
        self.assertIn("单侧隔离", self.cli("status").stdout)

        (self.t / "nft").unlink()
        status = self.cli("status").stdout
        self.assertIn("保护状态未确认", status)
        self.assertNotIn("接口身份异常，已隔离", status)

    def test_disabled_tick_does_not_quarantine_or_touch_guard(self):
        self.change(mode4="campus")
        self.cli("apply")
        before = (self.t / "nft").read_bytes()
        self.replace_uci_f50_device("eth9")
        self.change(enabled="0")

        self.cli("tick")

        self.assertEqual((self.t / "nft").read_bytes(), before)
        self.assertFalse((self.t / "run/identity_fault").exists())
        self.assertFalse((self.t / "run/quarantine").exists())
        self.assertNotIn("auth check campus", (self.t / "log").read_text())

    def test_usb_identity_change_preserves_foreign_table(self):
        self.change(mode4="campus")
        self.cli("apply")
        self.replace_uci_f50_device("eth9")
        foreign = self.t / "nft"
        foreign.write_text("table inet campus_dualwan { chain external { } }\\n")
        before = foreign.read_bytes()

        self.run_steady_monitor_once()

        self.assertEqual(foreign.read_bytes(), before)
        self.assertTrue((self.t / "run/identity_fault").exists())
        self.assertFalse((self.t / "run/quarantine").exists())
        self.assertIn("保护状态未确认", self.cli("status").stdout)
        self.assertNotIn("auth check campus", (self.t / "log").read_text())

    def test_gateway_route_loss_and_return_refreshes_owned_guard(self):
        self.change(mode4="campus")
        (self.t / "no-route").touch()
        self.cli("apply")
        guard = (self.t / "nft").read_text()
        self.assertNotIn('oifname ""', guard)
        self.assertIn("policy accept", guard)

        (self.t / "no-route").unlink()
        self.run_steady_monitor_once()

        self.assertIn("ip daddr != 192.168.0.1", (self.t / "nft").read_text())
        self.assertNotIn("规则异常", self.cli("status").stdout)

    def test_f50_route_loss_requests_dhcp_recovery(self):
        self.cli("apply")
        (self.t / "no-route").touch()
        (self.t / "carrier").write_text("true\n")

        self.run_steady_monitor_once()

        log = (self.t / "log").read_text()
        self.assertIn("ifdown f50", log)
        self.assertIn("ifup f50", log)
        self.assertTrue((self.t / "run/f50_recover").exists())

    def replace_nft_live_failure(self):
        script = r"""#!/bin/sh
case "$*" in
  'list table inet fw4') exit 0 ;;
  '-s list table inet campus_dualwan')
    count=$(cat "$T/live-count" 2>/dev/null || echo 0)
    count=$((count + 1))
    printf '%s\n' "$count" >"$T/live-count"
    if [ -f "$T/fail-live-once" ] && [ "$count" -ge 2 ]; then
      rm -f "$T/fail-live-once"
      exit 1
    fi
    sed '/^delete table/d' "$T/nft"
    ;;
  'list table inet campus_dualwan'|'list chain inet campus_dualwan cdw_forward') [ -s "$T/nft" ] ;;
  '-f '*)
    if grep -q '^table inet campus_dualwan' "$2"; then
      cp "$2" "$T/nft"
    else
      : >"$T/nft"
    fi
    ;;
esac
"""
        path = self.bin / "nft"
        if path.is_symlink():
            path.unlink()
        path.write_text(script)
        path.chmod(0o755)

    def test_refresh_guard_snapshot_failure_restores_previous_guard(self):
        self.change(mode4="campus")
        (self.t / "no-route").touch()
        self.cli("apply")
        previous_nft = (self.t / "nft").read_bytes()
        previous_guard = (self.t / "run/guard").read_bytes()

        (self.t / "no-route").unlink()
        self.replace_nft_live_failure()
        (self.t / "fail-live-once").touch()
        self.run_steady_monitor_once()

        # refresh_guard must not strand the candidate table when its live
        # snapshot fails. The previously proven nft and guard files remain
        # byte-identical, and authentication is fail-closed for this tick.
        self.assertEqual((self.t / "nft").read_bytes(), previous_nft)
        self.assertEqual((self.t / "run/guard").read_bytes(), previous_guard)
        self.assertIn("配置、接口或保护规则有变", (self.t / "run/auth").read_text())
        self.assertFalse((self.t / "run/identity_fault").exists())

        # The one-shot fault is consumed, so a subsequent tick can safely
        # commit the refreshed guard without starting a second service loop.
        self.cli("tick")
        self.assertIn("ip daddr != 192.168.0.1", (self.t / "nft").read_text())


    def replace_nft_quarantine_snapshot_failure(self):
        script = r"""#!/bin/sh
case "$*" in
  'list table inet fw4') exit 0 ;;
  '-s list table inet campus_dualwan')
    count=$(cat "$T/quarantine-live-count" 2>/dev/null || echo 0)
    count=$((count + 1))
    printf '%s\n' "$count" >"$T/quarantine-live-count"
    if [ -f "$T/fail-quarantine-live" ] && [ "$count" -ge 2 ]; then
      rm -f "$T/fail-quarantine-live"
      : >"$T/quarantine-live-failed"
      exit 1
    fi
    sed '/^delete table/d' "$T/nft"
    ;;
  'list table inet campus_dualwan'|'list chain inet campus_dualwan cdw_forward') [ -s "$T/nft" ] ;;
  '-f '*)
    if grep -q '^table inet campus_dualwan' "$2"; then
      cp "$2" "$T/nft"
    else
      : >"$T/nft"
    fi
    ;;
esac
"""
        path = self.bin / "nft"
        if path.is_symlink():
            path.unlink()
        path.write_text(script)
        path.chmod(0o755)

    def test_quarantine_snapshot_failure_stays_unconfirmed(self):
        self.change(mode4="campus")
        self.cli("apply")
        previous_live = (self.t / "run/guard.live").read_bytes()
        foreign_rules = b"900: from all lookup 90\n"
        foreign_tables = b"100.64.0.0/10 dev tailscale0 table 90\n"
        (self.t / "foreign_rules").write_bytes(foreign_rules)
        (self.t / "foreign_tables").write_bytes(foreign_tables)
        self.replace_uci_f50_device("eth9")
        self.replace_nft_quarantine_snapshot_failure()
        (self.t / "fail-quarantine-live").touch()

        self.run_steady_monitor_once()

        # The quarantine transaction may block forwarding, but without a live
        # snapshot it must not publish the quarantine marker or claim success.
        self.assertTrue((self.t / "quarantine-live-failed").exists())
        self.assertTrue((self.t / "run/identity_fault").exists())
        self.assertFalse((self.t / "run/quarantine").exists())
        self.assertEqual((self.t / "run/guard.live").read_bytes(), previous_live)
        status = self.cli("status").stdout
        self.assertIn("保护状态未确认", status)
        self.assertNotIn("接口身份异常，已隔离", status)
        self.assertNotIn("auth check campus", (self.t / "log").read_text())
        self.assertEqual((self.t / "foreign_rules").read_bytes(), foreign_rules)
        self.assertEqual((self.t / "foreign_tables").read_bytes(), foreign_tables)

        before = (self.t / "nft").read_bytes()
        self.cli("tick")
        self.assertEqual((self.t / "nft").read_bytes(), before)
        self.assertNotIn("auth check campus", (self.t / "log").read_text())


    def init_start_probed(self):
        """Run init with a probe so skipped controller calls are observable."""
        calls = self.t / "init-controller-calls"
        controller = self.t / "init-controller-proxy"
        controller.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' \"$*\" >> " + shlex.quote(str(calls)) + "\n"
            "exec " + shlex.quote(str(self.scr)) + " \"$@\"\n"
        )
        controller.chmod(0o755)
        init = self.t / "init-campus-dualwan-probed"
        code = INIT.read_text().replace(
            "/usr/libexec/campus-dualwan", str(controller)
        ).replace("/etc/campus-dualwan-state", str(self.t / "state"))
        init.write_text(code)
        init.chmod(0o755)
        result = subprocess.run(
            ["/bin/sh", "-c", f". {shlex.quote(str(init))}; start_service"],
            env=self.env,
            text=True,
            capture_output=True,
            timeout=5,
        )
        return result, calls

    def clear_state_artifact_paths(self):
        import shutil
        for path in (self.t / "state", self.t / "state.new"):
            if path.is_symlink() or path.is_file():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path)

    def make_state_artifact(self, kind):
        self.clear_state_artifact_paths()
        state = self.t / "state"
        state_new = self.t / "state.new"
        if kind == "state-file":
            state.write_bytes(b"not a state directory\n")
        elif kind == "state-dangling-symlink":
            state.symlink_to(self.t / "missing-state-target")
        elif kind == "state-empty-directory":
            state.mkdir()
        elif kind == "state-new-file":
            state_new.write_bytes(b"unfinished state transaction\n")
        elif kind == "state-new-partial-directory":
            state_new.mkdir()
            (state_new / "original").write_bytes(b"partial\n")
        elif kind == "state-new-symlink":
            target = self.t / "state-new-target"
            target.mkdir()
            (target / "sentinel").write_bytes(b"external\n")
            state_new.symlink_to(target)
        else:
            raise AssertionError("unknown state artifact " + kind)

    def assert_init_rejects_malformed_state(self, kind):
        self.make_state_artifact(kind)
        result, calls = self.init_start_probed()
        self.assertTrue(
            calls.is_file(),
            f"disabled init silently ignored malformed {kind}",
        )
        self.assertNotEqual(
            result.returncode,
            0,
            f"malformed {kind} must fail closed: {result.stdout}{result.stderr}",
        )

    def test_direct_disable_init_noop_requires_no_state_artifact(self):
        self.change(enabled="0")
        self.clear_state_artifact_paths()
        result, calls = self.init_start_probed()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(calls.exists())

    def test_direct_disable_init_rejects_any_malformed_state_artifact(self):
        self.change(enabled="0")
        for kind in (
            "state-file",
            "state-dangling-symlink",
            "state-empty-directory",
            "state-new-file",
            "state-new-partial-directory",
            "state-new-symlink",
        ):
            with self.subTest(kind=kind):
                self.assert_init_rejects_malformed_state(kind)

    def assert_disabled_status_warns_for_artifact(self, kind):
        self.change(enabled="0")
        self.make_state_artifact(kind)
        status = self.cli("status").stdout
        detail = next(
            (line[len("detail="):] for line in status.splitlines()
             if line.startswith("detail=")),
            "",
        )
        self.assertTrue(detail, f"status omitted detail for malformed {kind}: {status}")
        self.assertNotEqual(
            detail,
            "未更改线路",
            f"disabled status hid malformed {kind}: {status}",
        )

    def test_disabled_status_warns_for_any_state_artifact(self):
        for kind in (
            "state-file",
            "state-dangling-symlink",
            "state-empty-directory",
            "state-new-file",
            "state-new-partial-directory",
            "state-new-symlink",
        ):
            with self.subTest(kind=kind):
                self.assert_disabled_status_warns_for_artifact(kind)
                self.clear_state_artifact_paths()


if __name__ == "__main__":
    unittest.main()
