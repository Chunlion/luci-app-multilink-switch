"""Characterization contracts for the rpcd transaction lock path.

The lock is a disposable directory under /var/lock.  These tests ensure an
unexpected file, directory symlink, or dangling symlink cannot make the
transaction follow a path outside the lock root.  The static contract runs in
every CI job; the native fixture runs when an OpenWrt rootfs is supplied.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from test_ui_rpc import APP, BACKEND, BASE, CONFIG, ROOTFS


class LockPathContract(unittest.TestCase):
    def test_apply_guards_lock_with_lstat_before_unlink_or_rmdir(self):
        """Lock cleanup must no-follow and reject non-directories first.

        This is deliberately source-level so the invariant remains checked on
        runners without ucode/libuci.  A future implementation may use a
        helper, but it must lstat the LOCK path and reject a non-directory
        before either path operation can follow a symlink.
        """
        code = APP.read_text()
        unlink = code.find("fs.unlink(LOCK+'/pid')")
        rmdir = code.find("fs.rmdir(LOCK)")
        self.assertGreaterEqual(unlink, 0, "LOCK pid cleanup disappeared")
        self.assertGreaterEqual(rmdir, 0, "LOCK directory cleanup disappeared")
        self.assertLess(unlink, rmdir, "LOCK cleanup order changed unexpectedly")

        lock_stat = code.find("fs.lstat(LOCK)")
        self.assertGreaterEqual(
            lock_stat,
            0,
            "LOCK must be inspected with lstat before cleanup",
        )
        self.assertLess(lock_stat, unlink)
        self.assertLess(lock_stat, rmdir)

        guard = code[lock_stat:rmdir + len("fs.rmdir(LOCK)")]
        self.assertRegex(
            guard,
            r"""\.type\s*(!=|!==)\s*[\'"]dir[\'"]""",
            "LOCK lstat must reject non-directory entries before cleanup",
        )


@unittest.skipUnless(
    ROOTFS and shutil.which("bwrap"),
    "set OPENWRT_ROOTFS to enable native rpcd lock-path characterization",
)
class NativeLockPath(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.t = Path(self.temp.name)
        (self.t / "config").mkdir()
        (self.t / "runtime" / "lock").mkdir(parents=True)
        self.conffile = self.t / "config" / "campus_dualwan"
        shutil.copyfile(CONFIG, self.conffile)
        self.conffile.chmod(0o600)
        (self.t / "config" / "network").write_text(
            "config interface 'lan'\n"
            "config interface 'loopback'\n"
            "config interface 'campus'\n"
            "config interface 'wwan'\n"
            "config interface 'campus6'\n"
            "config interface 'wwan6'\n"
        )
        (self.t / "rpcd").mkdir()
        shutil.copy2(APP, self.t / "rpcd" / "campus-dualwan")
        (self.t / "cli").write_text(BACKEND)
        (self.t / "cli").chmod(0o755)
        self.bw = [
            "bwrap", "--unshare-user", "--uid", "0", "--gid", "0",
            "--ro-bind", ROOTFS, "/",
            "--proc", "/proc", "--dev", "/dev",
            "--bind", str(self.t / "runtime"), "/tmp",
            "--bind", str(self.t / "config"), "/etc/config",
            "--tmpfs", "/usr/libexec",
            "--ro-bind", str(self.t / "rpcd"), "/usr/libexec/rpcd",
            "--ro-bind", str(self.t / "cli"), "/usr/libexec/campus-dualwan",
        ]

    def tearDown(self):
        self.temp.cleanup()

    def transaction(self):
        cmd = self.bw + ["/usr/libexec/rpcd/campus-dualwan", "transaction"]
        body = dict(config=BASE, password_action="keep", password="")
        raw = subprocess.check_output(
            cmd, input=json.dumps(body).encode(), timeout=8
        )
        return json.loads(raw)

    def _reset_lock(self, lock):
        if lock.is_symlink() or lock.exists():
            lock.unlink()

    def test_apply_rejects_lock_symlink_regular_and_dangling_without_external_mutation(self):
        lock = self.t / "runtime" / "lock" / "campus-dualwan-rpc.lock"
        outside = self.t / "runtime" / "external"
        outside.mkdir()
        marker = outside / "marker"
        pid = outside / "pid"
        marker_bytes = b"external-marker\n"
        pid_bytes = b"external-pid\n"
        marker.write_bytes(marker_bytes)
        pid.write_bytes(pid_bytes)

        cases = ("directory-symlink", "regular-file", "dangling-symlink")
        for case in cases:
            with self.subTest(case=case):
                self._reset_lock(lock)
                if case == "directory-symlink":
                    lock.symlink_to(Path("..") / "external", target_is_directory=True)
                elif case == "regular-file":
                    lock.write_bytes(b"lock-file-must-survive\n")
                else:
                    lock.symlink_to(Path("..") / "external-missing", target_is_directory=True)

                before_link = os.readlink(lock) if lock.is_symlink() else None
                before_lock = None if before_link else lock.read_bytes()
                reply = self.transaction()

                self.assertFalse(reply.get("ok"), reply)
                self.assertEqual(marker.read_bytes(), marker_bytes)
                self.assertEqual(pid.read_bytes(), pid_bytes)
                if before_link is not None:
                    self.assertTrue(lock.is_symlink())
                    self.assertEqual(os.readlink(lock), before_link)
                else:
                    self.assertEqual(lock.read_bytes(), before_lock)

        self.assertEqual(marker.read_bytes(), marker_bytes)
        self.assertEqual(pid.read_bytes(), pid_bytes)


if __name__ == "__main__":
    unittest.main()
