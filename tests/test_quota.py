"""Quota contracts and runtime coverage."""
import unittest

import test_core
from test_new_features import FeatureContractsBase, FeatureRuntimeBase, source_text


class QuotaContracts(FeatureContractsBase):
    def test_quota_runtime_and_direction_contract(self):
        source = source_text()
        self.assertIn('QUOTA_RUNTIME=/tmp/campus-dualwan-quota', source)
        self.assertIn('quota_direction', source)
        self.assertIn('campus_month_used', source)
        self.assertIn('[ "$force" = 1 ]', source)
        self.assertNotIn('mv -f "$QUOTA_TMP" "$QUOTA" && sync', source)


class QuotaRuntime(FeatureRuntimeBase):
    def test_default_quotas_match_campus_policy(self):
        config = (test_core.ROOT / 'root/etc/config/campus_dualwan').read_text()
        expected = {'campus_quota_mb': '30720', 'f50_quota_mb': '30720',
                    'quota_month_free_mb': '204800', 'quota_month_cap_mb': '409600'}
        for field, value in expected.items():
            self.assertRegex(config, rf"option {field} '{value}'")

    def test_rx_only_quota_and_monthly_state(self):
        self.write_stats(100, 9000)
        self.cli('apply')
        self.write_stats(200, 19000)
        self.cli('tick')
        state = (self.t / 'quota-runtime').read_text()
        self.assertIn('campus_used=100', state)
        self.assertIn('campus_month_used=100', state)
        self.assertIn('month_used=200', state)


if __name__ == '__main__':
    unittest.main()
