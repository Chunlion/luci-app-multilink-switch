"""Regression coverage for the campus/F50 failover additions."""
import os
import shlex
import subprocess
import unittest

import test_core


SCRIPT = test_core.ROOT / 'root/usr/libexec/campus-dualwan'
LIBDIR = test_core.ROOT / 'root/usr/lib/campus-dualwan'
AUTH = test_core.ROOT / 'root/usr/libexec/campus-dualwan-auth'
NETWORK = LIBDIR / 'network.sh'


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

    def test_quiet_hours_uses_posix_cross_midnight_comparison(self):
        source = source_text()
        body = source[source.index('quiet_hours_active() {'):source.index('guarded_login_inner() {')]
        self.assertNotIn('[[', body)
        self.assertIn('quiet_clock_minutes "$start"', body)
        self.assertIn('[ "$start_min" -lt "$end_min" ]', body)
        self.assertIn('[ "$start_min" -gt "$end_min" ]', body)
        self.assertIn('previous_day=$(((day + 6) % 7))', body)

    def test_quiet_hours_runtime_handles_cross_midnight_weekdays(self):
        script = r'''date() {
    case "$1" in
        +%w) printf '%s\n' "$CDW_TEST_DAY" ;;
        +%H:%M) printf '%s\n' "$CDW_TEST_CLOCK" ;;
    esac
}
. "$1"
campus_quiet_hours=1
quiet_days=0-4
quiet_start=23:00
quiet_end=06:00
quiet_hours_active
'''
        cases = (('5', '01:00', 0), ('0', '01:00', 1), ('0', '23:30', 0))
        for day, clock, expected in cases:
            with self.subTest(day=day, clock=clock):
                env = os.environ.copy()
                env.update(CDW_TEST_DAY=day, CDW_TEST_CLOCK=clock)
                env.pop('QUOTA_TIME_UNTRUSTED', None)
                result = subprocess.run(
                    ['/bin/sh', '-c', script, 'quiet-hours', str(NETWORK)],
                    env=env, text=True, capture_output=True, check=False,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertNotIn('redirection', result.stderr.lower())

    def test_run_artifact_whitelist_and_quiet_watch_contract(self):
        source = source_text()
        inventory = source[source.index('run_artifacts_safe() {'):source.index('rpc_guard_prepare() {')]
        for marker in ('quiet_active', 'probe.exit.tmp', 'probe.campus4.curl', 'probe.campus6.curl',
                       'probe.f504.curl', 'probe.f506.curl', 'probe.campus4.tmp', 'probe.campus6.tmp',
                       'probe.f504.tmp', 'probe.f506.tmp'):
            self.assertIn(marker, inventory)
        self.assertIn('*) return 1;;', inventory)
        watch = source[source.index('watch_f50_health() {'):source.index('dns_failover_remove() {')]
        self.assertIn('[ "$previous" != "$current" ]', watch)
        self.assertIn('dns_failover_apply', watch)
        tick = source[source.index('tick_inner() {'):source.index('tick() {')]
        self.assertLess(tick.index('watch_f50_health'), tick.index('if [ "$quiet_state" = 1 ]'))


class FeatureRuntime(FeatureRuntimeBase):
    def test_status_replaces_only_stale_f50_recovery_warnings(self):
        self.cli('apply')
        tracker = self.t / 'mwrun/iface_state/f50'
        detail = self.t / 'run/detail'
        for warning in ('F50 IPv4 接口恢复失败，已等待下一轮重试', 'F50 USB 网卡未恢复，已尝试重新授权设备'):
            with self.subTest(warning=warning):
                detail.write_text(warning + '\n')
                tracker.write_text('offline')
                self.assertIn('detail=' + warning, self.cli('status').stdout)
                tracker.write_text('online')
                self.assertIn('detail=F50 已恢复，外网检测通过', self.cli('status').stdout)
                (self.t / 'no-route').touch()
                self.assertIn('detail=' + warning, self.cli('status').stdout)
                (self.t / 'no-route').unlink()
                self.assertEqual(detail.read_text(), warning + '\n')
        detail.write_text('DNS 容灾片段未能随 F50 状态更新\n')
        self.assertIn('detail=DNS 容灾片段未能随 F50 状态更新', self.cli('status').stdout)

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
