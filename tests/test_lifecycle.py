"""Simulation tests for package remove/upgrade lifecycle hooks.

The package hook is exercised against a temporary fake init script.  This never
touches a router or the host /etc tree, but verifies the same pre-deinstall
contract used by opkg and apk.
"""
import os
import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
MAKEFILE = ROOT / "Makefile"


def hook_body():
    text = MAKEFILE.read_text()
    match = re.search(
        r"define Package/luci-app-campus-dualwan/prerm\n(.*?)\nendef",
        text,
        re.S,
    )
    if not match:
        raise AssertionError("lifecycle prerm hook is missing")
    return match.group(1)


class LifecycleHook(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        (self.root / "etc/init.d").mkdir(parents=True)
        (self.root / "etc/config").mkdir()
        self.state = self.root / "etc/campus-dualwan-state"
        self.external = self.root / "etc/config/mwan3"
        self.external.write_text("external mwan3 configuration\\n")
        self.hook = self.root / "prerm"
        # Make expands $$ to a shell $.  Avoid executing the Makefile itself:
        # this is the same body package-pack writes into prerm-pkg.
        body = hook_body().replace("$" + "$", "$")
        body = body.replace("/etc/init.d/campus-dualwan", str(self.root / "etc/init.d/campus-dualwan"))
        body = body.replace("/etc/campus-dualwan-state", str(self.state))
        self.hook.write_text(body)
        self.hook.chmod(0o755)
        self.init = self.root / "etc/init.d/campus-dualwan"
        self.init.write_text(
            "#!/bin/sh\n"
            "printf invoked >" + str(self.root / "called") + "\n"
            "[ ! -e " + str(self.root / "fail") + " ] || exit 1\n"
            "[ -e " + str(self.root / "leave") + " ] || rm -rf " + str(self.state) + "\n"
        )
        self.init.chmod(0o755)

    def run_hook(self, argument="remove", staging=""):
        env = os.environ.copy()
        env["IPKG_INSTROOT"] = staging
        return subprocess.run(
            ["sh", str(self.hook), argument],
            env=env,
            text=True,
            capture_output=True,
            timeout=5,
        )

    def test_remove_stops_before_successful_deletion(self):
        self.state.mkdir()
        before = self.external.read_bytes()
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.state.exists())
        self.assertTrue((self.root / "called").exists())
        self.assertEqual(self.external.read_bytes(), before)

    def test_upgrade_uses_the_same_restore_gate(self):
        self.state.mkdir()
        result = self.run_hook("upgrade")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.state.exists())

    def test_restore_failure_aborts_and_preserves_state_and_external_mwan3(self):
        self.state.mkdir()
        (self.state / "original").write_text("backup\\n")
        (self.root / "fail").touch()
        before = self.external.read_bytes()
        result = self.run_hook()
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.state.exists())
        self.assertEqual((self.state / "original").read_text(), "backup\\n")
        self.assertEqual(self.external.read_bytes(), before)

    def test_successful_stop_that_leaves_state_aborts(self):
        self.state.mkdir()
        (self.root / "leave").touch()
        result = self.run_hook()
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.state.exists())

    def test_missing_init_script_is_safe_only_without_managed_state(self):
        self.state.mkdir()
        self.init.unlink()
        result = self.run_hook()
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.state.exists())

        self.state.rmdir()
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unknown_argument_is_a_noop_and_preserves_managed_state(self):
        self.state.mkdir()
        result = self.run_hook("configure")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.state.exists())
        self.assertFalse((self.root / "called").exists())

    def test_repeated_remove_and_upgrade_are_idempotent(self):
        self.state.mkdir()
        first_remove = self.run_hook("remove")
        second_remove = self.run_hook("remove")
        self.assertEqual(first_remove.returncode, 0, first_remove.stderr)
        self.assertEqual(second_remove.returncode, 0, second_remove.stderr)
        self.assertFalse(self.state.exists())

        self.state.mkdir()
        first_upgrade = self.run_hook("upgrade")
        second_upgrade = self.run_hook("upgrade")
        self.assertEqual(first_upgrade.returncode, 0, first_upgrade.stderr)
        self.assertEqual(second_upgrade.returncode, 0, second_upgrade.stderr)
        self.assertFalse(self.state.exists())

    def test_sdk_staging_does_not_touch_live_service(self):
        self.state.mkdir()
        result = self.run_hook(staging=str(self.root / "staging"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.state.exists())
        self.assertFalse((self.root / "called").exists())

    def test_makefile_does_not_delegate_restore_to_postrm(self):
        text = MAKEFILE.read_text()
        body = hook_body()
        self.assertIn("/etc/init.d/campus-dualwan stop", body)
        self.assertIn("IPKG_INSTROOT", body)
        self.assertRegex(body, r"exit 1")
        self.assertNotIn("define Package/luci-app-campus-dualwan/postrm", text)


if __name__ == "__main__":
    unittest.main()
