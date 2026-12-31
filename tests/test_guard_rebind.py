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
