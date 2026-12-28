"""Characterization for partial nft output with a non-zero producer exit.

This is intentionally a red safety test on main: POSIX ash reports the exit
status of the final pipeline command, so nft -s list | private_write can
accept a partial snapshot when nft emits bytes and then fails. It must not
be merged until the implementation captures nft status explicitly.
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
    printf '# truncated-after-valid-prefix\n'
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

    def test_partial_nft_snapshot_failure_is_not_trusted(self):
        self.cli("apply")
        previous_live = (self.t / "run/guard.live").read_bytes()
        self.replace_nft_with_partial_failure()

        status = self.cli("status").stdout

        # Safety contract: a producer failure after partial output must leave
        # ownership unconfirmed and preserve the last proven live snapshot.
        self.assertIn("规则异常", status)
        self.assertEqual((self.t / "run/guard.live").read_bytes(), previous_live)


if __name__ == "__main__":
    unittest.main()
