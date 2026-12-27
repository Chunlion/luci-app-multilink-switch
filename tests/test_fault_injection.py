"""Deterministic transaction fault injection against the isolated Core fixture.

These tests deliberately fail one mocked operation, then verify that the
public CLI either restores the exact previous transaction or leaves an
explicitly owned backup for a later retry. No router services are touched.
"""
import unittest

import test_core


class FaultInjection(test_core.Core):
    transient_names = (
        "guard.new",
        "guard.live.new",
        "batch",
        "state.new",
        "next.sha",
    )

    def replace_stub(self, name, script):
        path = self.bin / name
        if path.is_symlink() or path.exists():
            path.unlink()
        path.write_text(script)
        path.chmod(0o755)

    def assert_transient_state_clean(self):
        for name in self.transient_names:
            self.assertFalse((self.t / name).exists(), name)
        self.assertFalse((self.t / "state" / "next.sha").exists())
        self.assertFalse((self.t / "state.new").exists())

    def changing_apply(self):
        self.original_stock = self.stock.read_bytes()
        self.cli("apply")
        previous_config = self.stock.read_bytes()
        previous_guard = (self.t / "nft").read_bytes()
        self.change(mode4="f50_first")
        return previous_config, previous_guard

    def mwan_once(self, operation):
        return f"""#!/bin/sh
case "$1" in
  running) [ -f "$T/running" ] ;;
  stop)
    if [ -f "$T/fail-{operation}-once" ]; then
      rm -f "$T/fail-{operation}-once"
      exit 1
    fi
    rm -f "$T/running"
    ;;
  start)
    if [ -f "$T/fail-start-once" ]; then
      rm -f "$T/fail-start-once"
      exit 1
    fi
    touch "$T/running"
    ;;
esac
"""

    def nft_once_on_active_apply(self):
        # The transition guard must install successfully. Fail the next nft -f
        # (the candidate guard), so rollback has to install the old guard.
        return r"""#!/bin/sh
case "$*" in
  'list table inet fw4') exit 0 ;;
  '-s list table inet campus_dualwan') sed '/^delete table/d' "$T/nft" ;;
  'list table inet campus_dualwan'|'list chain inet campus_dualwan cdw_forward') [ -s "$T/nft" ] ;;
  '-f '*)
    if [ -f "$T/fail-nft-once" ]; then
      if [ ! -f "$T/fail-nft-seen" ]; then
        : >"$T/fail-nft-seen"
      else
        rm -f "$T/fail-nft-once" "$T/fail-nft-seen"
        exit 1
      fi
    fi
    if grep -q '^table inet campus_dualwan' "$2"; then
      cp "$2" "$T/nft"
    else
      : >"$T/nft"
    fi
    ;;
esac
"""

    def test_mwan_stop_failure_rolls_back_and_retry_is_clean(self):
        previous, guard = self.changing_apply()
        self.replace_stub("mwaninit", self.mwan_once("stop"))
        (self.t / "fail-stop-once").touch()

        self.cli("apply", False)

        self.assertEqual(self.stock.read_bytes(), previous)
        self.assertEqual((self.t / "nft").read_bytes(), guard)
        self.assert_transient_state_clean()

        # The one-shot fault has been consumed; an identical retry must be
        # allowed to complete and stop must restore the original stock file.
        self.cli("apply")
        self.cli("stop")
        self.assertEqual(self.stock.read_bytes(), self.original_stock)
        self.assertFalse((self.t / "state").exists())

    def test_mwan_start_failure_rolls_back_and_retry_is_clean(self):
        previous, guard = self.changing_apply()
        self.replace_stub("mwaninit", self.mwan_once("start"))
        (self.t / "fail-start-once").touch()

        self.cli("apply", False)

        self.assertEqual(self.stock.read_bytes(), previous)
        self.assertEqual((self.t / "nft").read_bytes(), guard)
        self.assert_transient_state_clean()
        self.cli("apply")
        self.cli("stop")
        self.assertEqual(self.stock.read_bytes(), self.original_stock)
        self.assertFalse((self.t / "state").exists())

    def test_nft_apply_failure_restores_guard_and_retry_is_clean(self):
        previous, guard = self.changing_apply()
        self.replace_stub("nft", self.nft_once_on_active_apply())
        (self.t / "fail-nft-once").touch()

        self.cli("apply", False)

        self.assertEqual(self.stock.read_bytes(), previous)
        self.assertEqual((self.t / "nft").read_bytes(), guard)
        self.assert_transient_state_clean()
        self.cli("apply")
        self.cli("stop")
        self.assertEqual(self.stock.read_bytes(), self.original_stock)
        self.assertFalse((self.t / "state").exists())

    def test_postcheck_failure_restores_config_and_retry_is_clean(self):
        previous, guard = self.changing_apply()
        (self.t / "postfail").touch()

        self.cli("apply", False)

        self.assertEqual(self.stock.read_bytes(), previous)
        self.assertEqual((self.t / "nft").read_bytes(), guard)
        self.assert_transient_state_clean()

        (self.t / "postfail").unlink()
        self.cli("apply")
        self.cli("stop")
        self.assertEqual(self.stock.read_bytes(), self.original_stock)
        self.assertFalse((self.t / "state").exists())

    def nft_once_on_live_snapshot(self):
        return r"""#!/bin/sh
case "$*" in
  'list table inet fw4') exit 0 ;;
  '-s list table inet campus_dualwan')
    count=$(cat "$T/live-count" 2>/dev/null || echo 0)
    count=$((count + 1))
    printf '%s\n' "$count" >"$T/live-count"
    if [ -f "$T/fail-live-once" ] && [ "$count" -ge 3 ]; then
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

    def test_guard_live_snapshot_failure_rolls_back_and_retry_is_clean(self):
        previous, _ = self.changing_apply()
        previous_nft = (self.t / "nft").read_bytes()
        previous_run_guard = (self.t / "run/guard").read_bytes()
        self.replace_stub("nft", self.nft_once_on_live_snapshot())
        (self.t / "fail-live-once").touch()

        self.cli("apply", False)

        # The candidate was never committed without a live snapshot. Recovery
        # reinstalls the previously proven guard and keeps the transaction
        # retryable instead of leaving a half-owned table behind.
        self.assertEqual(self.stock.read_bytes(), previous)
        self.assertEqual((self.t / "nft").read_bytes(), previous_nft)
        self.assertEqual((self.t / "run/guard").read_bytes(), previous_run_guard)
        self.assertFalse((self.t / "run/identity_fault").exists())
        self.assert_transient_state_clean()

        self.cli("apply")
        self.cli("stop")
        self.assertEqual(self.stock.read_bytes(), self.original_stock)
        self.assertFalse((self.t / "state").exists())

    def test_unchanged_guard_snapshot_failure_preserves_state(self):
        self.cli("apply")
        previous = self.stock.read_bytes()
        guard = (self.t / "nft").read_bytes()
        saved = (self.t / "run/guard").read_bytes()

        self.replace_stub("nft", r"""#!/bin/sh
case "$*" in
  'list table inet fw4') exit 0 ;;
  'list table inet campus_dualwan') [ -s "$T/nft" ] ;;
  '-s list table inet campus_dualwan') exit 1 ;;
  *) exit 0 ;;
esac
""")
        self.cli("apply", False)

        # The unchanged fast path fails its ownership proof before writing.
        self.assertEqual(self.stock.read_bytes(), previous)
        self.assertEqual((self.t / "nft").read_bytes(), guard)
        self.assertEqual((self.t / "run/guard").read_bytes(), saved)
        self.assertFalse((self.t / "run/identity_fault").exists())
        self.assert_transient_state_clean()

    def test_foreign_nft_table_rejects_apply_without_mutation(self):
        self.cli("apply")
        previous_config = self.stock.read_bytes()
        owned_guard = (self.t / "nft").read_bytes()
        (self.t / "nft").write_bytes(owned_guard + b"# external owner edit\n")
        self.change(mode4="f50_first")

        self.cli("apply", False)

        self.assertEqual(self.stock.read_bytes(), previous_config)
        self.assertEqual((self.t / "nft").read_bytes(), owned_guard + b"# external owner edit\n")
        self.assert_transient_state_clean()

        # Restore the fixture's owned table so this test can exercise the
        # public stop path and leave no managed state behind.
        (self.t / "nft").write_bytes(owned_guard)
        self.cli("stop")
        self.assertFalse((self.t / "state").exists())


    def nft_live_and_restore_fail(self):
        return r"""#!/bin/sh
case "$*" in
  'list table inet fw4') exit 0 ;;
  '-s list table inet campus_dualwan')
    count=$(cat "$T/live-count" 2>/dev/null || echo 0)
    count=$((count + 1))
    printf '%s\n' "$count" >"$T/live-count"
    if [ -f "$T/fail-live-restore" ] && [ "$count" -ge 3 ]; then
      rm -f "$T/fail-live-restore"
      : >"$T/live-failed"
      exit 1
    fi
    sed '/^delete table/d' "$T/nft"
    ;;
  'list table inet campus_dualwan'|'list chain inet campus_dualwan cdw_forward') [ -s "$T/nft" ] ;;
  '-f '*)
    case "$2" in
      *guard.restore)
        if [ -f "$T/live-failed" ]; then
          : >"$T/restore-failed"
          exit 1
        fi
        ;;
    esac
    if grep -q '^table inet campus_dualwan' "$2"; then
      cp "$2" "$T/nft"
    else
      : >"$T/nft"
    fi
    ;;
esac
"""
    
    def test_guard_snapshot_and_restore_failure_stays_unconfirmed(self):
        previous, _ = self.changing_apply()
        previous_nft = (self.t / "nft").read_bytes()
        previous_run_guard = (self.t / "run/guard").read_bytes()
        previous_run_live = (self.t / "run/guard.live").read_bytes()
        foreign_rules = b"900: from all lookup 90\n"
        foreign_tables = b"100.64.0.0/10 dev tailscale0 table 90\n"
        (self.t / "foreign_rules").write_bytes(foreign_rules)
        (self.t / "foreign_tables").write_bytes(foreign_tables)
        self.replace_stub("nft", self.nft_live_and_restore_fail())
        (self.t / "fail-live-restore").touch()

        self.cli("apply", False)

        # A failed live snapshot and a failed recovery must leave the previous
        # owned guard, backup and foreign fixtures untouched, while refusing
        # to report health or proceed to authentication.
        self.assertTrue((self.t / "restore-failed").exists())
        self.assertEqual(self.stock.read_bytes(), previous)
        self.assertEqual((self.t / "nft").read_bytes(), previous_nft)
        self.assertEqual((self.t / "run/guard").read_bytes(), previous_run_guard)
        self.assertEqual((self.t / "run/guard.live").read_bytes(), previous_run_live)
        self.assertTrue((self.t / "run/identity_fault").exists())
        status = self.cli("status").stdout
        self.assertIn("保护状态未确认", status)
        self.assertNotIn("已隔离", status)
        self.cli("tick")
        log = (self.t / "log").read_text()
        self.assertNotIn("auth check campus", log)
        self.assertNotIn("auth login campus", log)
        self.assertEqual((self.t / "foreign_rules").read_bytes(), foreign_rules)
        self.assertEqual((self.t / "foreign_tables").read_bytes(), foreign_tables)
        self.assertTrue((self.t / "state").exists())


if __name__ == "__main__":
    unittest.main()
