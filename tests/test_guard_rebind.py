"""USB rebind and single-side guard isolation coverage."""
import unittest

import test_core
from test_new_features import FeatureContractsBase, FeatureRuntimeBase, source_text


class GuardRebindContracts(FeatureContractsBase):
    def test_usb_rebind_and_single_side_isolation_contract(self):
        source = source_text()
        self.assertIn('usb_device_like', source)
        self.assertIn('iifname "%s" oifname "%s" counter drop', source)
        self.assertIn('policy accept', source)

    def test_guard_file_has_sibling_chains_and_safe_fallbacks(self):
        source = source_text()
        guard = source[source.index('guard_file() {'):source.index('identity_fault_mark() {')]
        self.assertIn("printf ' }\\n'", guard)
        self.assertIn("chain cdw_quarantine", guard)
        self.assertIn('other=$fd4', guard)
        self.assertIn('other=$cd4', guard)
        self.assertNotIn('oifname ""', guard)
        self.assertLess(guard.index('ip daddr 198.18.0.0/16'), guard.index('gw=$(gateway4'))
        self.assertLess(guard.index('campus_allow_nets'), guard.index('gw=$(gateway4'))

    def test_quarantine_same_name_rebind_requires_usb_and_bind4(self):
        source = source_text()
        body = source[source.index('try_rebind_f50() {'):source.index('guard_identity_matches() {')]
        self.assertIn('[ "$newfd" = "$oldfd" ]', body)
        self.assertIn('[ "$state" = quarantine ]', body)
        self.assertIn('usb_device_like "$newfd"', body)
        self.assertIn('bind4 "$f4" f50', body)
        self.assertIn('safe_remove_all "$RUN/identity_fault" "$RUN/quarantine"', body)


class GuardRebindRuntime(FeatureRuntimeBase):
    def test_usb0_reenumeration_rebinds_without_lan_quarantine(self):
        self.change(mode4='campus')
        self.cli('apply')
        script = test_core.MOCK.replace(
            'network.f50.device|network.f6.device) echo eth1;;',
            'network.f50.device|network.f6.device) echo usb0;;',
        ).replace(
            'network.interface.f50|network.interface.f6) echo eth1;;',
            'network.interface.f50|network.interface.f6) echo usb0;;',
        )
        for name in ('uci', 'ubus'):
            path = self.bin / name
            if path.is_symlink():
                path.unlink()
            path.write_text(script)
            path.chmod(0o755)
        code = self.scr.read_text().replace(
            'local now next=0 gap ok=0', 'local now next=0 gap ok=1', 1
        ).replace('        sleep 2\n', '        return 0\n', 1)
        self.scr.write_text(code)
        self.cli('run')
        self.assertIn('# active br-lan wan usb0', (self.t / 'nft').read_text())
        self.assertFalse((self.t / 'run/identity_fault').exists())


if __name__ == '__main__':
    unittest.main()
