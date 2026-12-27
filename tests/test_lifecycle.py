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


import shutil
import test_core


class LifecycleStateIntegrity(test_core.Core):
    """Fail-closed contracts for state paths and transaction artifacts.

    These cases run the real script against the isolated Core fixture. They do
    not touch a router, and they intentionally keep a red test when the
    implementation silently accepts a malformed state path.
    """

    @staticmethod
    def remove_path(path):
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)

    @staticmethod
    def snapshot(path):
        if path.is_symlink():
            return ("symlink", os.readlink(path))
        if path.is_dir():
            children = []
            for child in sorted(path.rglob("*"), key=lambda value: value.as_posix()):
                children.append(
                    (child.relative_to(path).as_posix(), LifecycleStateIntegrity.snapshot(child))
                )
            return ("dir", tuple(children))
        if path.exists():
            return ("file", path.read_bytes())
        return ("missing",)

    def snapshot_owned_paths(self, extra=()):
        paths = (
            self.stock,
            self.t / "nft",
            self.t / "run/guard",
            self.t / "run/guard.live",
            self.t / "running",
            self.t / "autostart",
            self.t / "service",
            self.t / "state",
            *extra,
        )
        return {str(path): self.snapshot(path) for path in paths}

    def assert_snapshot_unchanged(self, before):
        self.assertEqual(
            self.snapshot_owned_paths(tuple(pathlib.Path(path) for path in before)),
            before,
        )

    def replace_state_with_symlink(self, kind):
        state = self.t / "state"
        self.remove_path(state)
        if kind == "directory":
            target = self.t / "state-link-target"
            target.mkdir()
            (target / "sentinel").write_bytes(b"directory target\n")
            state.symlink_to(target)
            return target
        if kind == "file":
            target = self.t / "state-link-target"
            target.write_bytes(b"file target\n")
            state.symlink_to(target)
            return target
        target = self.t / "missing-state-link-target"
        self.remove_path(target)
        state.symlink_to(target)
        return target

    def assert_stop_rejects_state_link(self, kind):
        self.cli("apply")
        target = self.replace_state_with_symlink(kind)
        before = self.snapshot_owned_paths((target,))
        self.cli("stop", False)
        self.assert_snapshot_unchanged(before)
        self.assertTrue((self.t / "state").is_symlink())

    def test_stop_rejects_state_symlink_to_directory(self):
        self.assert_stop_rejects_state_link("directory")

    def test_stop_rejects_state_symlink_to_file(self):
        self.assert_stop_rejects_state_link("file")

    def test_stop_rejects_dangling_state_symlink(self):
        self.assert_stop_rejects_state_link("dangling")

    def assert_stop_rejects_missing_artifact(self, name):
        self.cli("apply")
        artifact = self.t / "state" / name
        self.assertTrue(artifact.is_file())
        self.remove_path(artifact)
        before = self.snapshot_owned_paths()
        self.cli("stop", False)
        self.assert_snapshot_unchanged(before)
        self.assertTrue((self.t / "state").is_dir())

    def test_stop_rejects_missing_original_backup(self):
        self.assert_stop_rejects_missing_artifact("original")

    def test_stop_rejects_missing_running_marker(self):
        self.assert_stop_rejects_missing_artifact("was_running")

    def test_stop_rejects_missing_installed_digest(self):
        self.assert_stop_rejects_missing_artifact("installed.sha")

    def test_stop_rejects_symlinked_original_backup(self):
        self.cli("apply")
        original = self.t / "state" / "original"
        external = self.t / "external-original"
        external.write_bytes(original.read_bytes())
        original.unlink()
        original.symlink_to(external)
        before = self.snapshot_owned_paths((external,))
        self.cli("stop", False)
        self.assert_snapshot_unchanged(before)
        self.assertTrue(original.is_symlink())

    def assert_apply_rejects_state_new(self, kind):
        state_new = self.t / "state.new"
        external = self.t / "external-state-new"
        if kind == "symlink":
            external.mkdir()
            (external / "sentinel").write_bytes(b"external state-new\n")
            state_new.symlink_to(external)
        else:
            state_new.mkdir()
            (state_new / "original").write_bytes(b"partial state\n")

        before = self.snapshot_owned_paths((state_new, external))
        self.cli("apply", False)
        self.assert_snapshot_unchanged(before)
        self.assertFalse((self.t / "state").exists())
        self.assertFalse((self.t / "state").is_symlink())

    def test_apply_rejects_state_new_symlink(self):
        self.assert_apply_rejects_state_new("symlink")

    def test_apply_rejects_partial_state_new_directory(self):
        self.assert_apply_rejects_state_new("partial")


    def assert_stop_rejects_artifact_alias(self, name, kind):
        self.cli("apply")
        artifact = self.t / "state" / name
        payload = artifact.read_bytes()
        external = None
        if kind == "symlink":
            external = self.t / ("external-" + name + "-symlink")
            external.write_bytes(payload)
            artifact.unlink()
            artifact.symlink_to(external)
        elif kind == "hardlink":
            external = self.t / ("external-" + name + "-hardlink")
            external.write_bytes(payload)
            artifact.unlink()
            os.link(external, artifact)
        elif kind == "directory":
            artifact.unlink()
            artifact.mkdir()
            (artifact / "sentinel").write_bytes(b"non-regular artifact\n")
        else:
            raise AssertionError("unknown artifact kind: " + kind)

        before = self.snapshot_owned_paths((external,) if external else ())
        self.cli("stop", False)
        self.assert_snapshot_unchanged(before)
        if external is not None:
            self.assertEqual(external.read_bytes(), payload)
        if kind == "directory":
            self.assertTrue(artifact.is_dir())

    def test_stop_rejects_symlinked_installed_digest(self):
        self.assert_stop_rejects_artifact_alias("installed.sha", "symlink")

    def test_stop_rejects_hardlinked_installed_digest(self):
        self.assert_stop_rejects_artifact_alias("installed.sha", "hardlink")

    def test_stop_rejects_symlinked_running_marker(self):
        self.assert_stop_rejects_artifact_alias("was_running", "symlink")

    def test_stop_rejects_hardlinked_running_marker(self):
        self.assert_stop_rejects_artifact_alias("was_running", "hardlink")

    def test_stop_rejects_nonregular_installed_digest(self):
        self.assert_stop_rejects_artifact_alias("installed.sha", "directory")

    def test_stop_rejects_nonregular_running_marker(self):
        self.assert_stop_rejects_artifact_alias("was_running", "directory")


    def assert_stop_rejects_next_digest_alias(self, kind):
        self.cli("apply")
        artifact = self.t / "state" / "next.sha"
        artifact.write_bytes((self.t / "state" / "installed.sha").read_bytes())
        payload = artifact.read_bytes()
        external = None
        if kind == "symlink":
            external = self.t / "external-next-sha-symlink"
            external.write_bytes(payload)
            artifact.unlink()
            artifact.symlink_to(external)
        elif kind == "hardlink":
            external = self.t / "external-next-sha-hardlink"
            external.write_bytes(payload)
            artifact.unlink()
            os.link(external, artifact)
        elif kind == "directory":
            artifact.unlink()
            artifact.mkdir()
            (artifact / "sentinel").write_bytes(b"non-regular next digest\n")
        else:
            raise AssertionError("unknown artifact kind: " + kind)

        before = self.snapshot_owned_paths((external,) if external else ())
        self.cli("stop", False)
        self.assert_snapshot_unchanged(before)
        if external is not None:
            self.assertEqual(external.read_bytes(), payload)
        if kind == "directory":
            self.assertTrue(artifact.is_dir())

    def test_stop_rejects_symlinked_next_digest(self):
        self.assert_stop_rejects_next_digest_alias("symlink")

    def test_stop_rejects_hardlinked_next_digest(self):
        self.assert_stop_rejects_next_digest_alias("hardlink")

    def test_stop_rejects_nonregular_next_digest(self):
        self.assert_stop_rejects_next_digest_alias("directory")

    def test_stop_propagates_foreign_state_cleanup_failure(self):
        original = self.stock.read_bytes()
        self.cli("apply")
        sentinel = self.t / "state" / "foreign-sentinel"
        sentinel.write_bytes(b"keep this unknown entry\\n")

        result = self.cli("stop", False)

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.stock.read_bytes(), original)
        self.assertTrue(sentinel.is_file())
        self.assertEqual(sentinel.read_bytes(), b"keep this unknown entry\\n")
        self.assertTrue((self.t / "state" / "original").is_file())
        self.assertTrue((self.t / "state" / "was_running").is_file())
        self.assertTrue((self.t / "state" / "installed.sha").is_file())
        self.assertTrue((self.t / "state").is_dir())
        self.assertEqual((self.t / "nft").read_bytes(), b"")
        self.assertFalse((self.t / "running").exists())



if __name__ == "__main__":
    unittest.main()
