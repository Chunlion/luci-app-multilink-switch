"""Regression coverage for the campus/F50 failover additions."""
import unittest
import shlex

import test_core


SCRIPT = test_core.ROOT / 'root/usr/libexec/campus-dualwan'
AUTH = test_core.ROOT / 'root/usr/libexec/campus-dualwan-auth'


class FeatureContracts(unittest.TestCase):
    def test_selective_conntrack_and_no_global_flush(self):
        source = SCRIPT.read_text()
        self.assertIn('conntrack -D -f "ipv$family" --mark', source)
        self.assertNotIn('conntrack -D -s "$ip"', source)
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
        for token in ('198.18.0.0/16', '2001:2::/64', 'cdw_fcamp%s', 'last_resort \'unreachable\'', 'campus_exception',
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
        fake = rendered[rendered.index("config policy 'cdw_fake4'"):rendered.index("config rule 'cdw_fake_r4'")]
        self.assertIn("list use_member 'cdw_fcamp4'", fake)
        self.assertIn("config member 'cdw_fcamp4'", rendered)
        self.assertIn("option last_resort 'unreachable'", fake)
        self.assertIn("dest_ip '172.18.3.3/32'", rendered)

    def test_fake_ip_drops_exhausted_f50_member_and_keeps_campus_fallback(self):
        self.change(mode4='f50', f50_quota_mb='1')
        self.write_stats(0, 0)
        self.cli('apply')
        self.write_stats(1048577, 0)
        self.cli('tick')
        rendered = self.stock.read_text()
        fake = rendered[rendered.index("config policy 'cdw_fake4'"):rendered.index("config rule 'cdw_fake_r4'")]
        self.assertNotIn("list use_member 'c4_f50'", fake)
        self.assertIn("list use_member 'cdw_fcamp4'", fake)

    def test_conntrack_switch_uses_marks_only(self):
        self.cli('apply')
        self.change(mode4='f50')
        self.cli('apply')
        calls = (self.t / 'conntrack').read_text()
        self.assertIn('-D -f ipv4 --mark', calls)
        self.assertNotIn(' -F', calls)

    def test_conntrack_switch_cleans_ipv4_and_ipv6_marks(self):
        (self.t/'masq6').write_text('1')
        self.change(mode6='balance')
        self.cli('apply')
        (self.t/'conntrack').write_text('')
        self.change(mode4='f50', mode6='campus')
        self.cli('apply')
        calls = (self.t / 'conntrack').read_text()
        self.assertIn('-D -f ipv4 --mark', calls)
        self.assertIn('-D -f ipv6 --mark', calls)
        self.assertNotIn(' -s ', calls)

    def test_missing_conntrack_is_a_status_hint(self):
        self.cli('apply')
        (self.bin / 'conntrack').unlink()
        self.change(mode4='f50')
        self.cli('apply')
        self.assertIn('未安装 conntrack', (self.t / 'run/detail').read_text())

    def test_dns_failover_default_leaves_user_fragment_untouched(self):
        fragment = self.enable_dns_fixture()
        fragment.write_text('server=192.0.2.53\n')
        self.cli('apply')
        self.assertEqual(fragment.read_text(), 'server=192.0.2.53\n')
        self.assertNotIn('# Managed by campus-dualwan.', fragment.read_text())
        self.change(dns_failover='1')
        (self.t/'mwrun/iface_state/f50').write_text('offline')
        self.cli('apply')
        self.assertEqual(fragment.read_text(), 'server=192.0.2.53\n')

    def test_dns_failover_only_writes_when_f50_gateway_is_offline_and_restores(self):
        fragment = self.enable_dns_fixture()
        (self.bin / 'ping').symlink_to(self.bin / 'mock')
        self.change(dns_failover='1')
        (self.t/'mwrun/iface_state/f50').write_text('offline')
        self.cli('apply')
        self.assertIn('# Managed by campus-dualwan.', fragment.read_text())
        self.assertEqual(fragment.stat().st_mode & 0o777, 0o644)
        reloads = (self.t/'log').read_text().count('dnsmasq')
        self.cli('apply')
        self.assertEqual((self.t/'log').read_text().count('dnsmasq'), reloads)
        (self.t/'run/dns.original').write_text('server=192.0.2.53\n')
        (self.t/'mwrun/iface_state/f50').write_text('online')
        self.cli('apply')
        self.assertEqual(fragment.read_text(), 'server=192.0.2.53\n')
        self.assertFalse((self.t / 'run/dns.original').exists())

    def test_default_quotas_match_campus_policy(self):
        config = (test_core.ROOT / 'root/etc/config/campus_dualwan').read_text()
        expected = {'campus_quota_mb':'30720', 'f50_quota_mb':'30720',
                    'quota_month_free_mb':'204800', 'quota_month_cap_mb':'409600'}
        for field, value in expected.items():
            self.assertRegex(config, rf"option {field} '{value}'")

    def test_mwan3_generated_names_are_unique_and_short(self):
        self.cli('apply')
        names = []
        for line in self.stock.read_text().splitlines():
            if line.startswith('config ') and len(line.split("'")[1]) > 0:
                names.append(line.split("'")[1])
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(len(name) <= 15 for name in names))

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
        self.assertFalse((self.t / 'hooks').exists())
        (self.t / 'mwrun/iface_state/campus').write_text('online')
        (self.t / 'check_rc').write_text('10')
        (self.t / 'login_rc').write_text('12')
        self.cli('tick')
        hooks = (self.t / 'hooks').read_text().splitlines() if (self.t / 'hooks').exists() else []
        self.assertNotIn('connected campus', hooks)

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
