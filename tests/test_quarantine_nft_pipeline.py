"""Regression that reaches quarantine_identity before a failed snapshot.

The guard ownership probe must succeed, the quarantine transaction must run,
and a producer that emits bytes then exits non-zero must preserve guard.live.
"""
import test_core


class QuarantineNftProducerFailure(test_core.Core):
    def _replace_nft_after_apply(self):
        path = self.bin / "nft"
        path.unlink()
        path.write_text(r"""#!/bin/sh
case "$*" in
  'list table inet fw4') exit 0 ;;
  '-s list table inet campus_dualwan')
    cat "$T/nft"
    [ -f "$T/quarantine_apply" ] && exit 1
    exit 0
    ;;
  'list table inet campus_dualwan'|'list chain inet campus_dualwan cdw_forward')
    [ -s "$T/nft" ] ;;
  '-f '*)
    touch "$T/quarantine_apply"
    exit 0
    ;;
esac
""")
        path.chmod(0o755)

    def test_quarantine_snapshot_failure_preserves_live_bytes(self):
        self.cli("apply")
        previous_live = (self.t / "run/guard.live").read_bytes()
        guard = self.t / "run/guard"
        self.assertIn("# active br-lan wan eth1", guard.read_text())
        guard.write_text(guard.read_text().replace(
            "# active br-lan wan eth1",
            "# active br-lan stale-device eth1",
        ))
        self._replace_nft_after_apply()

        self.cli("tick")

        self.assertTrue((self.t / "quarantine_apply").exists())
        self.assertTrue((self.t / "run/identity_fault").exists())
        self.assertEqual((self.t / "run/guard.live").read_bytes(), previous_live)


if __name__ == "__main__":
    import unittest
    unittest.main()
