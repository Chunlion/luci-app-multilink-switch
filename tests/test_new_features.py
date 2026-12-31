"""Regression coverage for the campus/F50 failover additions."""
import unittest
import shlex

import test_core


SCRIPT = test_core.ROOT / 'root/usr/libexec/campus-dualwan'
AUTH = test_core.ROOT / 'root/usr/libexec/campus-dualwan-auth'


class FeatureContracts(unittest.TestCase):
    def test_selective_conntrack_and_no_global_flush(self):
        source = SCRIPT.read_text()
        self.assertIn('conntrack -D -m mark --mark', source)
        self.assertIn('conntrack -D -s "$ip"', source)
        self.assertNotIn('conntrack -F', source)
        self.assertIn('flush_conntrack_on_switch', source)

    def test_health_debounce_and_tls_gate_contract(self):
        source = SCRIPT.read_text()
        auth = AUTH.read_text()
        for token in ('down_threshold', 'up_threshold', 'min_hold_sec', 'health_success', 'health_fail'):
            self.assertIn(token, source)
        self.assertIn('peer-verified HTTPS exchange is the only recovery evidence', auth)

    def test_fake_ip_dns_and_portal_fallback_contract(self):
        source = SCRIPT.read_text()
        for token in ('198.18.0.0/16', '2001:2::/64', 'cdw_fake_campus', 'campus_exception',
                      'DNS_FRAGMENT', 'dns_failover_apply', 'dns_failover_remove'):
            self.assertIn(token, source)

    def test_quota_runtime_and_direction_contract(self):
        source = SCRIPT.read_text()
        self.assertIn('QUOTA_RUNTIME=/tmp/campus-dualwan-quota', source)
        self.assertIn('quota_direction', source)
        self.assertIn('campus_month_used', source)
        self.assertIn('[ "$force" = 1 ]', source)
        self.assertNotIn('mv -f "$QUOTA_TMP" "$QUOTA" && sync', source)

    def test_usb_rebind_and_single_side_isolation_contract(self):
        source = SCRIPT.read_text()
        self.assertIn('usb_device_like', source)
        self.assertIn('iifname "%s" oifname "%s" counter drop', source)
        self.assertIn('policy accept', source)


class FeatureRuntime(test_core.Core):
    def enable_dns_fixture(self):
        fragment = self.t / 'dnsmasq.d/campus-dualwan.conf'
        fragment.parent.mkdir(parents=True, exist_ok=True)
        code = self.scr.read_text().replace(
            'DNS_FRAGMENT=/tmp/dnsmasq.d/campus-dualwan.conf',
            'DNS_FRAGMENT=' + shlex.quote(str(fragment)),
        )
        self.scr.write_text(code)
        (self.bin / 'dnsmasq').symlink_to(self.bin / 'mock')
        return fragment

    def write_stats(self, rx, tx):
        for dev in ('wan', 'eth1'):
            path = self.t / 'sys/class/net' / dev / 'statistics'
            (path / 'rx_bytes').write_text(str(rx))
            (path / 'tx_bytes').write_text(str(tx))

    def test_fake_ip_has_campus_fallback_and_portal_exception_in_f50_mode(self):
        self.change(mode4='f50')
        self.cli('apply')
        rendered = self.stock.read_text()
        self.assertIn("list use_member 'c4_f50'", rendered)
        self.assertIn("list use_member 'cdw_fake_campus4'", rendered)
        self.assertIn("dest_ip '172.18.3.3/32'", rendered)

    def test_conntrack_switch_uses_marks_only(self):
        self.cli('apply')
        self.change(mode4='f50')
        self.cli('apply')
        calls = (self.t / 'conntrack').read_text()
        self.assertIn('-D -m mark --mark', calls)
        self.assertNotIn(' -F', calls)

    def test_missing_conntrack_is_a_status_hint(self):
        self.cli('apply')
        (self.bin / 'conntrack').unlink()
        self.change(mode4='f50')
        self.cli('apply')
        self.assertIn('未安装 conntrack', (self.t / 'run/detail').read_text())

    def test_dns_failover_fragment_round_trips_original_content(self):
        fragment = self.enable_dns_fixture()
        fragment.write_text('server=192.0.2.53\n')
        self.cli('apply')
        self.assertIn('# Managed by campus-dualwan.', fragment.read_text())
        self.assertTrue((self.t / 'run/dns.original').exists())
        self.change(dns_failover='0')
        self.cli('apply')
        self.assertEqual(fragment.read_text(), 'server=192.0.2.53\n')
        self.assertFalse((self.t / 'run/dns.original').exists())

    def test_rx_only_quota_and_monthly_state(self):
        self.write_stats(100, 9000)
        self.cli('apply')
        self.write_stats(200, 19000)
        self.cli('tick')
        state = (self.t / 'quota-runtime').read_text()
        self.assertIn('campus_used=100', state)
        self.assertIn('campus_month_used=100', state)
        self.assertIn('month_used=200', state)

    def test_portal_is_immediately_published_offline(self):
        self.cli('apply')
        (self.t / 'mwrun/iface_state/campus').write_text('online')
        (self.t / 'check_rc').write_text('10')
        (self.t / 'login_rc').write_text('12')
        self.cli('tick')
        self.assertIn('disconnected campus', (self.t / 'hooks').read_text())

    def test_portal_is_offline_even_when_auto_login_is_disabled(self):
        self.change(auto_login='0')
        self.cli('apply')
        (self.t / 'mwrun/iface_state/campus').write_text('online')
        (self.t / 'check_rc').write_text('10')
        self.cli('tick')
        self.assertNotIn('auth login', (self.t / 'log').read_text())
        self.assertIn('disconnected campus', (self.t / 'hooks').read_text())

    def test_recovery_hold_starts_when_portal_publishes_offline(self):
        self.change(min_hold_sec='86400')
        self.cli('apply')
        (self.t / 'mwrun/iface_state/campus').write_text('offline')
        (self.t / 'check_rc').write_text('0')
        self.cli('tick'); self.cli('tick')
        (self.t / 'mwrun/iface_state/campus').write_text('online')
        (self.t / 'check_rc').write_text('10')
        (self.t / 'login_rc').write_text('12')
        self.cli('tick')
        hooks = (self.t / 'hooks').read_text().splitlines()
        self.assertEqual(hooks.count('connected campus'), 1)
        (self.t / 'mwrun/iface_state/campus').write_text('offline')
        (self.t / 'check_rc').write_text('0')
        self.cli('tick'); self.cli('tick')
        hooks = (self.t / 'hooks').read_text().splitlines()
        self.assertEqual(hooks.count('connected campus'), 1)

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
        code = self.scr.read_text().replace('local now next=0 gap ok=0', 'local now next=0 gap ok=1', 1).replace('        sleep 2\n', '        return 0\n', 1)
        self.scr.write_text(code)
        self.cli('run')
        self.assertIn('# active br-lan wan usb0', (self.t / 'nft').read_text())
        self.assertFalse((self.t / 'run/identity_fault').exists())


if __name__ == '__main__':
    unittest.main()
