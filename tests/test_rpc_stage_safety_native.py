"""Optional OpenWrt-rootfs fixtures for stage traversal.

The static contracts run everywhere. These fixtures execute only when the
existing isolated rpcd harness is available and prove that a symlinked stage
directory cannot delete a file outside the managed tree.
"""
from __future__ import annotations

import os
import shutil
import unittest

from test_ui_rpc import NativeRpc, ROOTFS


@unittest.skipUnless(
    ROOTFS and shutil.which("bwrap"),
    "set OPENWRT_ROOTFS to enable isolated rpcd stage traversal tests",
)
class NativeRpcStageTraversal(NativeRpc):
    def test_stage_delta_symlink_cannot_delete_external_marker(self):
        # /tmp is the harness runtime bind, while /etc/config is the private
        # config bind. The absolute target is therefore visible inside bwrap.
        outside = self.t / "runtime" / "outside"
        outside.mkdir()
        marker = outside / "campus_dualwan"
        marker.write_text("do-not-delete", encoding="utf-8")

        stage = self.t / "config" / ".campus-dualwan-stage"
        stage.mkdir()
        (stage / "delta").symlink_to("/tmp/outside", target_is_directory=True)

        result = self.apply(mode4="balance")
        self.assertFalse(result.get("ok"), result)
        self.assertTrue(
            marker.exists(),
            "cleanStage followed STAGE/delta symlink and deleted a foreign marker",
        )
        self.assertEqual(marker.read_text(encoding="utf-8"), "do-not-delete")


if __name__ == "__main__":
    unittest.main()
