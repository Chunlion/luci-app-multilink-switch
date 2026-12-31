"""DNS failover, Fake-IP fallback and selective conntrack coverage."""
import unittest

from test_new_features import FeatureContractsBase, FeatureRuntimeBase, source_text


class DnsConntrackContracts(FeatureContractsBase):
    def test_selective_conntrack_and_no_global_flush(self):
        source = source_text()
        self.assertIn('conntrack -D -f "ipv$family" --mark', source)
        self.assertNotIn('conntrack -D -s "$ip"', source)
        self.assertNotIn('conntrack -F', source)
        self.assertIn('flush_conntrack_on_switch', source)

    def test_fake_ip_dns_and_portal_fallback_contract(self):
        source = source_text()
        for token in ('198.18.0.0/16', '2001:2::/64', "last_resort 'unreachable'", 'campus_exception',
                      'DNS_FRAGMENT', 'dns_failover_apply', 'dns_failover_remove'):
            self.assertIn(token, source)

    def test_probe_exit_ip_avoids_mwan_side_effect_for_unmanaged_interfaces(self):
        source = source_text()
        body = source[source.index('probe_exit_ip() {'):source.index('probe_result() {')]
        self.assertIn('mwan3.$iface.enabled', body)
        self.assertIn('mwan3 use "$iface"', body)
        self.assertIn('--output "$tmp"', body)
        self.assertIn('curl -q --noproxy', body)
        self.assertIn('--interface "if!$device"', body)

    def test_probe_worker_isolates_curl_and_result_temporaries(self):
        source = source_text()
        body = source[source.index('probe_worker() {'):source.index('probe_field() {')]
        self.assertIn('curl_file=${file}.curl', body)
        self.assertIn('result_file=${file}.tmp', body)
        self.assertIn('safe_remove_all "$curl_file" "$result_file"', body)
        self.assertIn('PROBE_TMP_FILE=$curl_file', body)
        self.assertIn('private_write "$result_file" && safe_replace "$result_file" "$file"', body)
        self.assertIn('safe_remove "$curl_file"', body)


class DnsConntrackRuntime(FeatureRuntimeBase):
    def test_fake_ip_has_campus_fallback_and_portal_exception_in_f50_mode(self):
        self.change(mode4='f50')
        self.cli('apply')
        rendered = self.stock.read_text()
        self.assertIn("list use_member 'c4_f50'", rendered)
        fake = rendered[rendered.index("config policy 'cdw_fake4'"):rendered.index("config rule 'cdw_fake_r4'")]
        self.assertNotIn("list use_member 'cdw_fcamp4'", fake)
        self.assertNotIn("config member 'cdw_fcamp4'", rendered)
        self.assertIn("option last_resort 'unreachable'", fake)
        self.assertIn("dest_ip '172.18.3.3/32'", rendered)

    def test_fake_ip_fails_fast_when_f50_is_exhausted(self):
        self.change(mode4='f50', f50_quota_mb='1')
        self.write_stats(0, 0)
        self.cli('apply')
        self.write_stats(1048577, 0)
        self.cli('tick')
        rendered = self.stock.read_text()
        fake = rendered[rendered.index("config policy 'cdw_fake4'"):rendered.index("config rule 'cdw_fake_r4'")]
        self.assertNotIn("list use_member 'c4_f50'", fake)
        self.assertNotIn("list use_member 'cdw_fcamp4'", fake)
        self.assertIn("option last_resort 'unreachable'", fake)

    def test_conntrack_switch_uses_marks_only(self):
        self.cli('apply')
        self.change(mode4='f50')
        self.cli('apply')
        calls = (self.t / 'conntrack').read_text()
        self.assertIn('-D -f ipv4 --mark', calls)
        self.assertNotIn(' -F', calls)

    def test_conntrack_switch_cleans_ipv4_and_ipv6_marks(self):
        (self.t / 'masq6').write_text('1')
        self.change(mode6='balance')
        self.cli('apply')
        (self.t / 'conntrack').write_text('')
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
        (self.t / 'mwrun/iface_state/f50').write_text('offline')
        self.cli('apply')
        self.assertEqual(fragment.read_text(), 'server=192.0.2.53\n')

    def test_dns_failover_only_writes_when_f50_gateway_is_offline_and_restores(self):
        fragment = self.enable_dns_fixture()
        (self.bin / 'ping').symlink_to(self.bin / 'mock')
        self.change(dns_failover='1')
        (self.t / 'mwrun/iface_state/f50').write_text('offline')
        self.cli('apply')
        self.assertIn('# Managed by campus-dualwan.', fragment.read_text())
        self.assertEqual(fragment.stat().st_mode & 0o777, 0o644)
        reloads = (self.t / 'log').read_text().count('dnsmasq')
        self.cli('apply')
        self.assertEqual((self.t / 'log').read_text().count('dnsmasq'), reloads)
        (self.t / 'run/dns.original').write_text('server=192.0.2.53\n')
        (self.t / 'mwrun/iface_state/f50').write_text('online')
        self.cli('apply')
        self.assertEqual(fragment.read_text(), 'server=192.0.2.53\n')
        self.assertFalse((self.t / 'run/dns.original').exists())


if __name__ == '__main__':
    unittest.main()
