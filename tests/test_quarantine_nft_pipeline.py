"""Quarantine-specific producer failure regression.

The ownership probe must succeed first, then a quarantine nft apply whose
snapshot producer emits bytes and exits non-zero must fail closed while keeping
the previous proven guard.live bytes.
"""
import test_core


class QuarantineNftProducerFailure(test_core.Core):
    def _replace_for_identity_change(self):
        ubus = self.bin / "ubus"
        ubus.unlink()
        ubus.write_text(r"""#!/bin/sh
case "$2" in
  network.interface.lan) echo br-lan ;;
  network.interface.campus|network.interface.c6) echo eth9 ;;
  network.interface.f50|network.interface.f6) echo eth1 ;;
  network.device) echo true ;;
esac
""")
        ubus.chmod(0o755)

        nft = self.bin / "nft"
        nft.unlink()
        nft.write_text(r"""#!/bin/sh
case "$*" in
  'list table inet fw4') exit 0 ;;
  '-s list table inet campus_dualwan')
    cat "$T/nft"
    [ ! -f "$T/quarantine_apply" ] && exit 0
    exit 1
    ;;
  'list table inet campus_dualwan'|'list chain inet campus_dualwan cdw_forward')
    [ -s "$T/nft" ] ;;
  '-f '*)
    # This replacement is installed only after the initial apply, so the first
    # nft transaction is the quarantine transaction. Mark that transaction
    # directly instead of depending on batch formatting details.
    touch "$T/quarantine_apply"
    if grep -q '^table inet campus_dualwan' "$2"; then
      cp "$2" "$T/nft"
    else
      : > "$T/nft"
    fi
    ;;
esac
""")
        nft.chmod(0o755)

    def test_quarantine_snapshot_failure_preserves_live_bytes(self):
        self.cli("apply")
        previous_live = (self.t / "run/guard.live").read_bytes()
        self._replace_for_identity_change()

        self.cli("tick")
        self.assertTrue((self.t / "run/identity_fault").exists())
        self.assertEqual((self.t / "run/guard.live").read_bytes(), previous_live)
        self.assertTrue((self.t / "quarantine_apply").exists())


if __name__ == "__main__":
    import unittest
    unittest.main()
