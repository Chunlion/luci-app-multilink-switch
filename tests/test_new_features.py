"""Regression coverage for the campus/F50 failover additions."""
import shlex
import unittest

import test_core


SCRIPT = test_core.ROOT / 'root/usr/libexec/campus-dualwan'
LIBDIR = test_core.ROOT / 'root/usr/lib/campus-dualwan'
AUTH = test_core.ROOT / 'root/usr/libexec/campus-dualwan-auth'


def source_text():
    return '\n'.join([SCRIPT.read_text(), *(path.read_text() for path in sorted(LIBDIR.glob('*.sh')))])


class FeatureContractsBase(unittest.TestCase):
    """Shared base for module-specific source contracts."""


class FeatureRuntimeBase(test_core.Fixture):
    """Shared fake-router fixture for module-specific runtime tests."""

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


class FeatureContracts(FeatureContractsBase):
    def test_health_debounce_and_tls_gate_contract(self):
        source = source_text()
        auth = AUTH.read_text()
        for token in ('down_threshold', 'up_threshold', 'min_hold_sec', 'health_success', 'health_fail'):
            self.assertIn(token, source)
        self.assertIn('peer-verified HTTPS exchange is the only recovery evidence', auth)

    def test_quiet_hours_and_dual_stack_linkage_contract(self):
        source = source_text()
        for token in ('quiet_hours_active', 'campus_quiet_hours', 'quiet_days', 'quiet_start', 'quiet_end',
                      'QUOTA_TIME_UNTRUSTED', 'quiet_active', 'safe_remove_all "$RUN/login" "$RUN/auth_time" "$RUN/retry" "$RUN/backoff"',
                      'conntrack_flush_iface campus', 'dual_stack_link', 'mwan3 ifdown "$c6"', 'mwan3 ifup "$c6"'):
            self.assertIn(token, source)

    def test_rc14_backoff_and_fresh_cold_start_contract(self):
        source = source_text()
        for token in ('14:)', '14:30', '14:60', '14:120', '14:300', '14:600',
                      '[ "$fresh" != 1 ]', '[ "$fresh" = 1 ]', 'reconcile_failures', 'reconcile_delay=5',
                      'reconcile_delay=10', 'reconcile_delay=15'):
            self.assertIn(token, source)


class FeatureRuntime(FeatureRuntimeBase):
    def test_mwan3_generated_names_are_unique_and_short(self):
        self.cli('apply')
        names = []
        for line in self.stock.read_text().splitlines():
            if line.startswith('config ') and len(line.split("'")[1]) > 0:
                names.append(line.split("'")[1])
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(len(name) <= 15 for name in names))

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
        self.cli('tick')
        self.cli('tick')
        self.assertFalse((self.t / 'hooks').exists())
        (self.t / 'mwrun/iface_state/campus').write_text('online')
        (self.t / 'check_rc').write_text('10')
        (self.t / 'login_rc').write_text('12')
        self.cli('tick')
        hooks = (self.t / 'hooks').read_text().splitlines() if (self.t / 'hooks').exists() else []
        self.assertNotIn('connected campus', hooks)


if __name__ == '__main__':
    unittest.main()
