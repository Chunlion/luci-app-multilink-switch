"""Regression for nft snapshots whose producer exits non-zero after output.
The guard must reject the snapshot and preserve the last proven bytes.
"""
import unittest
import test_core


class PartialNftProducerFailure(test_core.Core):
    def replace_nft_with_partial_failure(self):
        path = self.bin / "nft"
        path.unlink()
        path.write_text(r"""#!/bin/sh
case "$*" in
  'list table inet fw4') exit 0 ;;
  '-s list table inet campus_dualwan')
    cat "$T/nft"
    exit 1
    ;;
  'list table inet campus_dualwan'|'list chain inet campus_dualwan cdw_forward')
    [ -s "$T/nft" ] ;;
  '-f '*)
    if grep -q '^table inet campus_dualwan' "$2"; then
      cp "$2" "$T/nft"
    else
      : > "$T/nft"
    fi
    ;;
esac
""")
        path.chmod(0o755)

    def test_partial_nft_snapshot_failure_preserves_live_bytes(self):
        self.cli("apply")
        previous_live = (self.t / "run/guard.live").read_bytes()
        self.replace_nft_with_partial_failure()

        self.cli("apply", ok=False)

        self.assertEqual((self.t / "run/guard.live").read_bytes(), previous_live)


if __name__ == "__main__":
    unittest.main()
