"""LuCI view contract plus optional native rpcd and browser tests.
OPENWRT_ROOTFS=/path/to/unpacked/x86_64/rootfs python3 -m unittest discover -s tests
Optional browser tests: CDW_BROWSER_TESTS=1 (playwright + chromium).
The rootfs test runs offline, in its own namespace, with a stub route backend.
"""
import json
import os
import re
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import unittest

PROJ = Path(__file__).resolve().parents[1]
APP = PROJ / 'root/usr/libexec/rpcd/campus-dualwan'
VIEW = PROJ / 'root/www/luci-static/resources/view/campus-dualwan.js'
CONFIG = PROJ / 'root/etc/config/campus_dualwan'
ROOTFS = os.environ.get('OPENWRT_ROOTFS')
MODES = ['campus','f50','campus_first','f50_first','balance']
BASE = dict(enabled=True, auto_login=True, mode4='campus_first', mode6='disabled',
            campus_iface='campus', f50_iface='wwan', campus_v6='', f50_v6='',
            campus_weight=1, f50_weight=1, campus_quota_mb=0, f50_quota_mb=0,
            quota_auto_switch=True, quota_direction='rx', quota_month_free_mb=204800,
            quota_month_cap_mb=0, flush_conntrack_on_switch=True,
		    down_threshold=3, up_threshold=2, min_hold_sec=60, dns_failover=False, campus_allow_nets='172.18.3.3/32',
            campus_quiet_hours=False, quiet_days='0-4', quiet_start='23:00', quiet_end='06:00', dual_stack_link=True,
            interval=30, portal_ip='172.18.3.3', username='student',
            campus_name='校园网', f50_name='F50', device_rules=[])
BACKEND = """#!/bin/sh
case "$1" in
status) [ ! -e /tmp/status-fail ] || exit 7; echo '{"v4":"campus","v6":"blocked","auth":"未检测","detail":"fixture","updated":"now","password":"do-not-return","quota":{"date":"2026-12-28","campus_limit_mb":"0","f50_limit_mb":"0","campus_used_mb":"0.00","f50_used_mb":"0.00","campus_status":"使用中","f50_status":"使用中","auto_switch":"1"}}';;
        probe) echo '{"measured_at":"now","campus":{"ipv4":{"status":"online","device":"eth0","target":"223.5.5.5","latency_ms":3,"exit_ip":"203.0.113.10","measured_at":"now","detail":"measured successfully"},"ipv6":{"status":"unready","device":"","target":"2400:3200::1","latency_ms":null,"exit_ip":null,"measured_at":"now","detail":"no global IPv6 address"}},"f50":{"ipv4":{"status":"online","device":"eth1","target":"223.5.5.5","latency_ms":9,"exit_ip":"198.51.100.20","measured_at":"now","detail":"measured successfully"},"ipv6":{"status":"offline","device":"eth1","target":"2400:3200::1","latency_ms":null,"exit_ip":null,"measured_at":"now","detail":"ping failed"}}}';;
apply) [ ! -e /tmp/delay ] || sleep 1; [ ! -e /tmp/fail ];;
login) echo queued >/tmp/queued;;
*) exit 2;;
esac
"""


class ViewContract(unittest.TestCase):
    def test_translation_fallback_contract(self):
        view = VIEW.read_text()
        helper = re.search(
            r"function t\(message\) \{ return typeof _ === 'function' \? _\(message\) : message; \}",
            view,
        )
        self.assertIsNotNone(helper)
        self.assertIn("t('设置读取超时，请刷新重试。')", view)
        self.assertIn("t('状态暂时无法读取，请刷新页面后再试。')", view)
        for copy in (
            '多设备自由切换', '仅使用线路 A', '仅使用线路 B',
            '线路 A 优先，断线切到线路 B', '线路 B 优先，断线切到线路 A',
            '按权重分配新连接', '双线路管理设置', '出口策略',
            '线路接口', '线路 A 认证', '立即检查并认证', '撤销修改',
            '保存并应用', '清除已保存的密码', '线路 A 权重', '线路 B 权重',
            '线路显示名称', '低频设置。只影响本页面显示，不改变实际接口、出口策略或认证线路。',
            '按设备选择 IPv4 出口', '跟随全局策略',
            'IPv4 出口', 'IPv6 出口', '当前账号只能查看状态。', '测试线路延迟',
			'流量限额状态无效，已暂停自动限额切换。请检查路由器上的限额状态文件。',
        ):
            self.assertIn(f"t('{copy}')", view)
        node = shutil.which('node')
        if not node:
            self.skipTest('node unavailable for executable translation contract')
        script = """'use strict';
%s
delete global._;
if (t('timeout copy') !== 'timeout copy') process.exit(1);
global._ = value => 'translated:' + value;
if (t('status copy') !== 'translated:status copy') process.exit(2);
global._ = null;
if (t('unknown') !== 'unknown') process.exit(3);
""" % helper.group(0)
        subprocess.run([node, '-e', script], check=True)

    def test_visible_guidance_copy_uses_translation_helper(self):
        view = VIEW.read_text()
        translated = (
            '首次启用前请检查',
            '请保持从 LAN/Wi-Fi 管理路由器，首次不要走待切换的 WAN。',
            '在“网络 → 接口”确认两条线路对应不同的逻辑接口，且不要选择 LAN。',
            '先启用单线路并确认状态，再切换到主备或均衡。',
            'IPv6 双线需事先具备 NAT66 和各自默认路由，插件不会代开。',
            '这里选择两条上联接口，请使用 WAN 或 USB 上联，不要选择 LAN。',
            'IPv6 需要上联提供可用地址和默认路由。主备与均衡还需要两条线路各自具备可用的 NAT66 或前缀配置，插件不会代为开启。',
            '更换账号、认证地址或线路 A 接口时，请重新输入密码或清除旧密码。密码保存在路由器上，不会回显。线路 A HTTP 认证会明文传输密码，请使用可信网络或 HTTPS 管理路由器。',
            '两条线路都在线时，预计新连接比例为线路 A %s、线路 B %s。',
            '权重应为 1 到 100 的整数。',
            '有未保存的更改。请保存并应用，或撤销修改后再离开此页面。',
        )
        for copy in translated:
            self.assertIn(f"t('{copy}')", view)
        self.assertNotIn("el('summary', {}, '首次启用前检查')", view)
        self.assertNotIn("'两条线路都在线时，预计新连接比例为线路 A ' + pct", view)
        self.assertNotIn("'权重应为 1 到 100 的整数。';", view)


    def test_validation_and_submit_copy_uses_translation_helper(self):
        view = VIEW.read_text()
        translated = (
            '更换账号、线路 A 接口或认证地址后，请重新输入密码或清除已保存的密码。',
            '两条线路不能共用同一个接口。',
            '每条启用的 IPv4 和 IPv6 上联都需要独立的逻辑接口。',
            '请修正此字段。',
            '网络正在切换，暂时无法确认结果。请保持连接，系统会自动重试，不要重复应用。',
            '网络正在切换，暂时未收到路由器确认。请保持连接，系统会自动重试，不要重复应用。',
        )
        for copy in translated:
            self.assertIn(f"t('{copy}')", view)
        self.assertNotIn("invalid.validationMessage || '请修正此字段。'", view)
        self.assertNotIn("notify('保存并应用请求超时", view)
        self.assertNotIn("notify('未收到路由器确认；", view)

    def test_probe_ip_and_automatic_refresh_contract(self):
        view = VIEW.read_text()
        self.assertIn('exit_ip', view)
        self.assertIn("t('出口地址：')", view)
        self.assertIn('PROBE_REFRESH_MS = 15 * 60 * 1000', view)
        self.assertIn('setInterval(() => refreshProbe(false), PROBE_REFRESH_MS)', view)
        self.assertIn('refreshProbe(false);', view)
        self.assertIn('clearInterval(probeTimer)', view)
        self.assertIn("out.value.setAttribute('data-latency'", view)

    def test_disabling_dualwan_requires_confirmation(self):
        view = VIEW.read_text()
        self.assertIn("const disabling = (c.enabled === true || c.enabled === 1 || c.enabled === '1') && cfg.enabled === false;", view)
        self.assertIn("window.confirm(t('关闭双线路管理后，当前上网出口会立即改变，可能造成短暂断线。确认继续吗？'))", view)
        self.assertIn("notify(t('已取消关闭双线路管理。'), false)", view)

    def test_save_apply_action_phase_contract(self):
        view = VIEW.read_text()
        for phase in ('idle', 'authenticating', 'applying', 'verifying', 'success', 'failed', 'unknown'):
            self.assertIn("setActionPhase('%s')" % phase, view)
        self.assertIn("'data-cdw-action-phase': actionPhase", view)
        self.assertIn("verificationPending = true", view)
        self.assertIn("配置已提交，正在验证状态…", view)
        self.assertIn("已收到应用确认，状态刷新成功。", view)
        self.assertIn("网络正在切换，暂时无法读取状态。请保持连接，系统会自动重试。", view)
        self.assertIn("配置已提交，但状态仍未恢复。请稍后点击“刷新状态”，不要重复应用。", view)
        self.assertIn("网络正在切换，暂时无法确认结果。请保持连接，系统会自动重试，不要重复应用。", view)
        self.assertIn("网络正在切换，暂时未收到路由器确认。请保持连接，系统会自动重试，不要重复应用。", view)
        self.assertIn('VERIFY_RETRIES = 3', view)
        self.assertIn('function retryVerification()', view)
        self.assertIn('refreshButton.disabled = actionBusy || refreshPending', view)
        self.assertIn('probeButton.disabled = actionBusy || probePending', view)
        self.assertIn('refresh(true);', view)

    def test_scoped_acl_and_menu(self):
        acl = json.loads((PROJ/'root/usr/share/rpcd/acl.d/luci-app-campus-dualwan.json').read_text())
        rule = acl['luci-app-campus-dualwan']
        self.assertEqual(rule['read'], {'ubus':{'campus-dualwan':['status','probe','devices']}})
        self.assertEqual(rule['write'], {'ubus':{'campus-dualwan':['get','apply','login']}})
        menu = json.loads((PROJ/'root/usr/share/luci/menu.d/luci-app-campus-dualwan.json').read_text())
        self.assertIn('admin/network/campus-dualwan', menu)
        view = VIEW.read_text()
        self.assertIn('withTimeout(getConfig(), STATUS_TIMEOUT_MS).catch(error =>', view)
        self.assertIn('__timedOut: isTimeout(error)', view)
        self.assertIn('设置读取超时，请刷新重试', view)
        self.assertIn('controls.enabled.checked', view)
        self.assertIn("root.setAttribute('aria-busy'", view)
        self.assertIn('let activeCleanup = null;', view)
        self.assertIn("document.removeEventListener('visibilitychange'", view)
        self.assertIn("window.removeEventListener('focus'", view)
        self.assertIn("poll.remove(pollEntry)", view)
        self.assertIn('seenConnected', view)
        self.assertIn('function isLive(n)', view)
        self.assertIn('revision += 1;', view)
        self.assertIn('if (!isLive(n)) return;', view)
        self.assertIn('const actionRevision = revision;', view)
        self.assertIn('worker.then(() => releaseAction(n)', view)
        self.assertIn("root.querySelector('#' + id)", view)
        self.assertNotIn('document.getElementById(id)', view)
        self.assertIn('if (error.textContent !== message)', view)
        self.assertIn('function addPoll()', view)
        self.assertIn('unload() {', view)
        self.assertIn('if (!force && (busy || actionInFlight))', view)
        self.assertIn("root.setAttribute('aria-busy', actionBusy ? 'true' : 'false')", view)
        self.assertIn("id:'cdw-message'", view)
        self.assertIn("refresh(true);", view)
        self.assertIn('STATUS_TIMEOUT_MS', view)
        self.assertIn('ACTION_TIMEOUT_MS', view)
        self.assertIn('actionInFlight', view)
        self.assertIn('requestAction', view)
        self.assertIn('worker.then(() => releaseAction(n), () => releaseAction(n))', view)
        self.assertIn('withTimeout(getStatus()', view)
        self.assertIn('withTimeout(getConfig()', view)
        self.assertIn("error.code = 'timeout'", view)
        self.assertIn('结果未知', view)
        self.assertIn('needsRefresh', view)
        self.assertIn("visibilitychange", view)
        self.assertIn('lastStatusText', view)
        self.assertIn('setValidity', view)
        self.assertIn("class:'cdw-error', role:'alert', 'aria-live':'assertive', 'aria-atomic':'true'", view)
        self.assertIn("n.setAttribute('aria-describedby'", view)
        self.assertIn("'aria-invalid'", view)
        self.assertIn('focusInvalid(form)', view)
        self.assertIn("statusLine.setAttribute('role', 'status')", view)
        self.assertIn("statusMeta = el('small', {'class':'cdw-status-meta'})", view)
        self.assertIn("t(' · 上次线路 A 检测 ')", view)
        self.assertIn("t(' · 本页状态读取 ')", view)
        self.assertNotIn("t(' · 线路 A 检测 ')", view)
        self.assertNotIn("t(' · 状态刷新 ')", view)
        self.assertIn('页面显示已安装的策略和最近一次线路检查结果，单个连接的实际出口请查看线路诊断。读取暂时失败时，刷新页面或重新测试线路即可。', view)
        self.assertIn("q.campus_status === '状态无效'", view)
        self.assertIn('线路 A 已用 %s / %s MiB，线路 B 已用 %s / %s MiB。线路 A：%s，线路 B：%s。', view)
        self.assertNotIn("statusMeta = el('small', {'aria-hidden':'true'})", view)
        self.assertIn('IPv4 出口策略', view)
        self.assertIn('线路 A IPv4', view)
        self.assertIn("setAttribute('role', failed ? 'alert'", view)
        self.assertIn("el('details', {class:'cdw-onboarding'}", view)
        self.assertIn("t('首次启用前请检查')", view)
        self.assertIn("c[k] + t('（当前不可选）')", view)
        self.assertIn('LAN/Wi-Fi 管理路由器', view)
        self.assertIn('两条线路对应不同的逻辑接口', view)
        self.assertIn('先启用单线路并确认状态', view)
        self.assertIn('NAT66 和各自默认路由', view)
        self.assertIn('cdw-dirty-banner', view)
        self.assertIn("onBeforeUnload = ro ? null : event =>", view)
        self.assertIn("event.preventDefault();", view)
        self.assertIn("event.returnValue = '';", view)
        self.assertIn("window.addEventListener('beforeunload', onBeforeUnload)", view)
        self.assertIn("window.removeEventListener('beforeunload', onBeforeUnload)", view)
        self.assertIn('beforeUnloadAttached', view)
        self.assertIn('syncBeforeUnload();', view)
        self.assertIn('cdw-legend', view)
        self.assertIn('固定模式只使用选中的线路', view)
        self.assertNotIn('innerHTML', view)
        css = VIEW.with_suffix('.css').read_text()
        self.assertIn('--cdw-primary', css)
        self.assertIn('.cdw-dirty', css)

    def test_custom_line_name_contract(self):
        view = VIEW.read_text()
        for token in ('DEFAULT_LINE_NAMES', 'function lineText', 'campus_name', 'f50_name',
                      'cdw-name-settings', 'maxlength:\'32\'', '线路显示名称'):
            self.assertIn(token, view)
        rpc = APP.read_text()
        self.assertIn("'username','campus_name','f50_name'", rpc)
        self.assertIn("textok(v[k],32)", rpc)
        config = CONFIG.read_text()
        self.assertIn("option campus_name '校园网'", config)
        self.assertIn("option f50_name 'F50'", config)

    def test_legacy_config_boolean_and_quiet_defaults_fall_back_safely(self):
        rpc = APP.read_text()
        view = VIEW.read_text()
        config = CONFIG.read_text()
        common = (PROJ / 'root/usr/lib/campus-dualwan/common.sh').read_text()
        self.assertIn("let val=o[k] ?? defaults[k] ?? '';", rpc)
        for token in ("dns_failover:'0'", "campus_quiet_hours:'0'", "quiet_days:'0-4'",
                      "quiet_start:'23:00'", "quiet_end:'06:00'", "dual_stack_link:'1'"):
            self.assertIn(token, rpc)
        self.assertIn("k=='dns_failover' || k=='campus_quiet_hours'", rpc)
        self.assertIn("k=='quota_auto_switch' || k=='flush_conntrack_on_switch' || k=='dual_stack_link'", rpc)
        self.assertIn("c.dns_failover === true", view)
        self.assertIn("c.campus_quiet_hours === true", view)
        self.assertIn("c.dual_stack_link !== false", view)
        self.assertIn("option dns_failover '0'", config)
        self.assertIn('qmonth_free=0', common)
        self.assertIn('qmonth_cap=0', common)
        self.assertIn('dns_failover=0', common)

    def test_device_rule_contract(self):
        view = VIEW.read_text()
        for token in ('getDevices', 'device_rules', 'cdw-device-settings', 'cdw-device-rule-list',
                      'Wi-Fi MAC', '设备更换 DHCP 地址后仍会跟随', '跟随全局策略',
                      '当前没有可识别的 LAN 设备', '刷新设备', '未保存的规则已保留'):
            self.assertIn(token, view)
        rpc = APP.read_text()
        for token in ("'device_rules'", 'function devices()', 'function macAddress(s)', "assoclist '%J'", 'lc(station.mac)',
                      "foreach('dhcp','host'", 'ip neigh show dev br-lan', 'for (let mac in order)'):
            self.assertIn(token, rpc)
        config = CONFIG.read_text()
        self.assertIn("option device_rules ''", config)


@unittest.skipUnless(ROOTFS and shutil.which('bwrap'), 'set OPENWRT_ROOTFS to enable isolated rpcd tests')
class NativeRpc(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.t = Path(self.temp.name)
        (self.t/'config').mkdir()
        (self.t/'runtime'/'lock').mkdir(parents=True)
        self.conffile = self.t/'config'/'campus_dualwan'
        shutil.copyfile(CONFIG, self.conffile); self.conffile.chmod(0o600)
        (self.t/'config'/'network').write_text("config interface 'lan'\nconfig interface 'loopback'\nconfig interface 'campus'\nconfig interface 'wwan'\nconfig interface 'campus6'\nconfig interface 'wwan6'\n")
        (self.t/'rpcd').mkdir()
        shutil.copy2(APP, self.t/'rpcd'/'campus-dualwan')
        (self.t/'cli').write_text(BACKEND); (self.t/'cli').chmod(0o755)
        self.bw=['bwrap','--unshare-user','--uid','0','--gid','0','--ro-bind',ROOTFS,'/',
                 '--proc','/proc','--dev','/dev','--bind',str(self.t/'runtime'),'/tmp','--bind',str(self.t/'config'),'/etc/config',
                 '--tmpfs','/usr/libexec','--ro-bind',str(self.t/'rpcd'),'/usr/libexec/rpcd',
                 '--ro-bind',str(self.t/'cli'),'/usr/libexec/campus-dualwan']
    def tearDown(self):
        self.temp.cleanup()
    def call(self,op,body=None):
        cmd = self.bw + ['/usr/libexec/rpcd/campus-dualwan'] + (['list'] if op=='list' else ['call',op])
        return json.loads(subprocess.check_output(cmd,input=json.dumps(body or {}).encode(),timeout=8))
    def apply(self,action='keep',pw='',**kw):
        return self.call('apply',dict(config=dict(BASE,**kw),password_action=action,password=pw))
    def test_auth_roundtrip_redaction(self):
        self.assertEqual(sorted(self.call('list')), ['apply','get','login','probe','status'])
        (self.t/'runtime'/'status-fail').touch()
        status = self.call('status')
        self.assertFalse(status['ok'])
        self.assertIn('error', status)
        (self.t/'runtime'/'status-fail').unlink()
        self.assertEqual(self.call('get')['interfaces'], ['campus','campus6','wwan','wwan6'])
        pw="qw'\\ #$ 测试"
        self.assertTrue(self.apply('set',pw)['ok'])
        raw=subprocess.check_output(self.bw + ['uci','-q','get','campus_dualwan.main.password']).decode().rstrip('\n')
        self.assertEqual(raw,pw)
        got=self.call('get')
        self.assertNotIn('password',got['config']); self.assertTrue(got['config']['has_password'])
        self.assertNotIn(pw,json.dumps(got,ensure_ascii=False))
        self.assertNotIn('password',self.call('status'))
        self.assertTrue(self.apply(mode4='balance',campus_weight=3,mode6='f50',f50_v6='wwan6')['ok'])
        self.assertEqual(self.call('get')['config']['mode6'],'f50')
        self.assertTrue(self.call('get')['config']['has_password'])
        self.assertTrue(self.call('login')['ok']); self.assertTrue((self.t/'runtime'/'queued').is_file())
        self.assertTrue(self.apply('clear')['ok']); self.assertFalse(self.call('get')['config']['has_password'])
        self.assertTrue(self.apply(campus_name='宿舍宽带', f50_name='移动热点')['ok'])
        names=self.call('get')['config']
        self.assertEqual((names['campus_name'], names['f50_name']), ('宿舍宽带','移动热点'))
        self.assertEqual(stat.S_IMODE(self.conffile.stat().st_mode),0o600)
        self.assertFalse((self.t/'config'/'.campus-dualwan-stage').exists())
    def test_active_ipv6_validation_and_inactive_selections(self):
        for v in [dict(mode6='campus'), dict(mode6='f50',f50_v6='campus'),
                  dict(mode6='balance',campus_v6='campus6',f50_v6='campus6')]:
            self.assertFalse(self.apply(**v)['ok'])
        self.assertTrue(self.apply(mode6='campus',campus_v6='campus6',f50_v6='gone')['ok'])
        self.assertTrue(self.apply(enabled=False,campus_iface='removed')['ok'])

    def test_password_not_reused_for_another_account_portal_or_uplink(self):
        self.assertTrue(self.apply('set','fixture-only')['ok'])
        before=self.conffile.read_bytes()
        for opts in [dict(username='other'),dict(portal_ip='10.1.1.1'),
                     dict(campus_iface='wwan',f50_iface='campus')]:
            self.assertFalse(self.apply(**opts)['ok'])
            self.assertEqual(self.conffile.read_bytes(),before)
        self.assertTrue(self.apply('clear',portal_ip='10.1.1.1')['ok'])

    def test_stale_tab_rejected_and_noop_keeps_inode(self):
        old=self.call('get')['revision']
        saved=self.apply()
        self.assertTrue(saved['ok'])
        self.assertNotEqual(old,saved['revision'])
        body=dict(config=BASE,password_action='keep',password='',revision=old)
        self.assertFalse(self.call('apply',body)['ok'])
        body['revision']=saved['revision']
        self.assertEqual(self.call('apply',body)['revision'],saved['revision'])
        (self.t/'runtime'/'fail').touch()
        body['config']=dict(BASE,mode4='balance')
        failed=self.call('apply',body)
        self.assertFalse(failed['ok'])
        self.assertEqual(failed['revision'],self.call('get')['revision'])

    def test_reject_and_restore_exact_bytes(self):
        before=self.conffile.read_bytes()
        for opts in [dict(mode6='x'),dict(mode4='disabled'),dict(campus_weight=0),dict(interval=4),
                     dict(campus_iface='lan'),dict(f50_iface='campus'),dict(campus_iface='ghost'),
                     dict(portal_ip='127.0.0.1'),dict(username='a\nb'),dict(extra='x')]:
            self.assertFalse(self.apply(**opts)['ok'],opts)
        self.assertFalse(self.apply('set','one\x00two')['ok'])
        (self.t/'runtime'/'fail').touch()
        self.assertFalse(self.apply('set','never-echo')['ok'])
        self.assertEqual(self.conffile.read_bytes(),before)
        self.assertIsNone(self.call('get')['config'].get('password'))
        for opts in [dict(f50_name='x' * 33), dict(campus_name='线路\nA')]:
            self.assertFalse(self.apply(**opts)['ok'], opts)
        for opts in [dict(device_rules=[{'ip':'192.168.6.142','line':'campus'}, {'ip':'192.168.6.142','line':'f50'}]),
                     dict(device_rules=[{'ip':'127.0.0.1','line':'campus'}]),
                     dict(device_rules=[{'ip':'192.168.6.142','line':'balance'}]),
                     dict(device_rules=[{'mac':'aa:bb:cc:dd:ee:ff','line':'campus'}, {'mac':'AA:BB:CC:DD:EE:FF','line':'f50'}])]:
            self.assertFalse(self.apply(**opts)['ok'], opts)
    def test_mac_device_rule_roundtrip(self):
        mac='AA:BB:CC:DD:EE:FF'
        self.assertTrue(self.apply(device_rules=[{'mac':mac,'line':'f50'}])['ok'])
        self.assertEqual(self.call('get')['config']['device_rules'], [{'mac':mac.lower(),'line':'f50'}])
    @unittest.skipUnless(os.environ.get('CDW_UBUS_TESTS')=='1', 'requires sandbox permission for local AF_UNIX sockets')
    def test_real_ubus_dispatch(self):
        # User has a chosen login in the actual LuCI session; this independent test
        # checks rpcd discovers and dispatches the real executable (local ubus).
        cmd = """
        set -e
        mkdir -p /tmp/run/ubus
        socket=/tmp/run/ubus/ubus.sock
        ubusd -s "$socket" >/dev/null 2>&1 & u=$!
        trap 'kill $d $u 2>/dev/null || true' EXIT
        i=0
        while [ ! -S "$socket" ] && [ $i -lt 3 ]; do sleep 1; i=$((i+1)); done
        rpcd -s "$socket" -t 10 >/dev/null 2>&1 & d=$!
        i=0
        while [ $i -lt 8 ]; do
            ubus -s "$socket" list campus-dualwan 2>/dev/null | grep -q '^campus-dualwan$' && break
            sleep 1; i=$((i+1))
        done
        ubus -s "$socket" call campus-dualwan apply "$1" >/tmp/reply
        ubus -s "$socket" call campus-dualwan get
        """
        body=dict(config=BASE,password_action='keep',password='',revision=self.call('get')['revision'])
        reply=json.loads(subprocess.check_output(self.bw+['/bin/sh','-c',cmd,'test',json.dumps(body)],timeout=14))
        applied=json.loads((self.t/'runtime'/'reply').read_text())
        self.assertTrue(applied['ok'],applied)
        self.assertEqual(reply['revision'],applied['revision'])
        self.assertEqual(reply['config'],dict(BASE,has_password=False))

    def test_rpc_deadline_does_not_abandon_rollback(self):
        # Imitate rpcd exec.c: at the request deadline it kills only the
        # immediate plugin process. Its transaction must still hold the lock,
        # finish a failing backend apply, then restore exact original bytes.
        rt=self.t/'runtime'; old=self.conffile.read_bytes()
        (rt/'delay').touch(); (rt/'fail').touch()
        cmd=self.bw+['/bin/sh','-c','echo $$ >/tmp/direct-pid; exec /usr/libexec/rpcd/campus-dualwan call apply']
        with subprocess.Popen(cmd, stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as p:
            p.stdin.write(json.dumps(dict(config=BASE,password_action='set',password='disposable')).encode())
            p.stdin.close()
            until=time.monotonic()+3
            while self.conffile.read_bytes()==old and time.monotonic()<until: time.sleep(.015)
            self.assertNotEqual(self.conffile.read_bytes(),old)
            pid=int((rt/'direct-pid').read_text())
            self.assertIn(b'/usr/libexec/rpcd/campus-dualwan',Path('/proc',str(pid),'cmdline').read_bytes())
            os.kill(pid,signal.SIGKILL)
            self.assertFalse(self.apply()['ok'])
            until=time.monotonic()+4
            while (rt/'lock'/'campus-dualwan-rpc.lock').is_dir() and time.monotonic()<until: time.sleep(.02)
            self.assertEqual(self.conffile.read_bytes(),old)
            self.assertFalse((self.t/'config'/'.campus-dualwan-stage').exists())
            p.wait(timeout=5)
    def test_writer_lock(self):
        (self.t/'runtime'/'delay').touch()
        cmd=self.bw+['/usr/libexec/rpcd/campus-dualwan','call','apply']
        with subprocess.Popen(cmd, stdin=subprocess.PIPE,stdout=subprocess.PIPE) as p:
            p.stdin.write(json.dumps(dict(config=BASE,password_action='keep',password='')).encode())
            p.stdin.close(); t=time.monotonic()+3
            while not (self.t/'runtime'/'lock'/'campus-dualwan-rpc.lock').is_dir() and time.monotonic()<t: time.sleep(.02)
            self.assertFalse(self.apply()['ok'])
            self.assertNotIn('config', self.call('get'))
            reply=json.loads(p.stdout.read()); self.assertTrue(reply['ok'])
            p.wait(timeout=5)


    def test_disabled_action_exposes_reason_contract(self):
        view = VIEW.read_text()
        self.assertIn("id:'cdw-login-hint'", view)
        self.assertIn("loginButton.setAttribute('aria-describedby', 'cdw-message cdw-login-hint')", view)
        self.assertIn("t('请先保存当前配置。')", view)
        self.assertIn("t('请先启用双线路管理。')", view)
        self.assertIn("t('请先选择线路 A 和线路 B 两条上联接口。')", view)
        self.assertIn("t('线路 A 和线路 B 不能使用同一个接口。')", view)
        self.assertIn("t('当前只使用 线路 B。选择包含线路 A的出口策略并保存后，才能手动认证。')", view)

@unittest.skipUnless(os.environ.get('CDW_BROWSER_TESTS')=='1','set CDW_BROWSER_TESTS=1 with playwright + chromium')
class BrowserView(unittest.TestCase):
    def test_mobile_desktop_and_password_handling(self):
        from playwright.sync_api import sync_playwright
        css=VIEW.with_suffix('.css').read_text()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ.get('CHROMIUM_BIN') or shutil.which('chromium'),args=['--no-sandbox'])
            for width in [320,360,1080]:
                page=browser.new_page(viewport={'width':width,'height':750})
                page.set_content('<meta name="viewport" content="width=device-width">')
                if ROOTFS:
                    theme = Path(ROOTFS) / 'www/luci-static/bootstrap/cascade.css'
                    if theme.exists(): page.add_style_tag(content=theme.read_text())
                page.add_style_tag(content=css)
                page.evaluate("""() => {
                  window.calls=[];window.saved=null;window.ro=false;
                  window.view={extend:x=>x};window.L={hasViewPermission:()=>!window.ro,resource:()=> 'data:text/css,'};
                  window.poll={entries:[],add:cb=>{window.poll.entries.push(cb);cb();return cb;},remove:cb=>{window.poll.entries=window.poll.entries.filter(x=>x!==cb);}};window.rpc={declare:d=>async(...args)=>{
                    window.calls.push(d.method);
                    if(d.method==='get')return {config:window.fixture,revision:'initial',interfaces:['campus','wwan','campus6','wwan6']};
                    if(d.method==='status')return {v4:'线路 A',v6:'阻止外网',auth:'已认证',detail:'<not-html>',campus:'接口未就绪',f50:'已获取地址和默认路由',checked:'12:00'};
                    if(d.method==='apply'){window.saved=args;if(window.rejectApply)return {ok:false,message:'配置未应用'};}
                    return {ok:true,message:'已应用。',revision:'saved'};
                  }};
                }""")
                page.evaluate("(c)=>window.fixture=c",dict(BASE,has_password=True))
                page.evaluate("(s)=>window.app=Function(s)()",VIEW.read_text())
                page.evaluate("async()=>document.body.append(window.app.render(await window.app.load()))")
                self.assertEqual(page.locator('#cdw-password').input_value(),'')
                self.assertEqual(page.evaluate('window.poll.entries.length'),1)
                self.assertIn('已保存',page.locator('#cdw-password').get_attribute('placeholder'))
                self.assertIn('校园网', page.inner_text('.cdw'))
                self.assertIn('F50', page.inner_text('.cdw'))
                self.assertEqual(page.locator('not-html').count(),0)
                self.assertFalse(page.locator('#cdw-campus_weight').is_visible())
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),width)
                self.assertIn('接口未就绪',page.inner_text('.cdw'))
                self.assertTrue(page.is_disabled('#cdw-campus_v6'))
                status_before_login=page.evaluate("window.calls.filter(x=>x==='status').length")
                page.get_by_role('button', name='立即检查并认证').click()
                page.wait_for_function("(b)=>window.calls.filter(x=>x==='status').length>b", status_before_login)
                page.select_option('#cdw-f50_iface','campus')
                self.assertTrue(page.locator('#cdw-dirty-banner').is_visible())
                self.assertFalse(page.evaluate("document.querySelector('form').checkValidity()"))
                page.fill('#cdw-portal_ip','10.5.0.2')
                self.assertFalse(page.evaluate("document.querySelector('#cdw-password').checkValidity()"))
                page.get_by_text('撤销修改').click()
                self.assertEqual(page.input_value('#cdw-f50_iface'),'wwan')
                self.assertEqual(page.input_value('#cdw-portal_ip'),'172.18.3.3')
                page.select_option('#cdw-mode4','balance');page.select_option('#cdw-mode6','f50')
                self.assertFalse(page.evaluate("document.querySelector('form').checkValidity()"))
                page.select_option('#cdw-f50_v6','wwan6');page.fill('#cdw-campus_weight','3')
                self.assertTrue(page.locator('#cdw-campus_weight').is_visible())
                self.assertIn('校园网 75%', page.inner_text('.cdw'))
                page.get_by_text('刷新状态').click()
                self.assertEqual(page.input_value('#cdw-campus_weight'),'3')
                if os.environ.get('CDW_SCREENSHOT_DIR'):
                    dest=Path(os.environ['CDW_SCREENSHOT_DIR']);dest.mkdir(parents=True,exist_ok=True)
                    page.screenshot(path=str(dest/('luci-view-'+str(width)+'.png')),full_page=True)
                status_before_apply=page.evaluate("window.calls.filter(x=>x==='status').length")
                page.click('button[type=submit]')
                page.wait_for_function("(b)=>window.saved !== null && window.calls.filter(x=>x==='status').length>b", status_before_apply)
                initial=page.evaluate('window.saved');self.assertEqual(initial[1:],['keep','','initial'])
                self.assertEqual((initial[0]['mode4'],initial[0]['mode6']),('balance','f50'))
                page.fill('#cdw-password','new value'); page.click('button[type=submit]')
                page.wait_for_function("window.saved[1] === 'set'")
                self.assertEqual(page.locator('#cdw-password').input_value(),'')
                self.assertEqual(page.evaluate('window.saved[3]'),'saved')
                page.check('#cdw-forget');page.click('button[type=submit]')
                page.wait_for_function("window.saved[1] === 'clear'")
                page.select_option('#cdw-mode4','f50')
                page.click('button[type=submit]')
                self.assertTrue(page.get_by_text('立即检查并认证').is_disabled())
                page.select_option('#cdw-mode4','balance')
                page.evaluate('window.rejectApply=true');page.fill('#cdw-campus_weight','9');page.click('button[type=submit]')
                page.wait_for_function("document.querySelector('[role=alert]').textContent.includes('未应用')"); self.assertTrue(page.locator('button[type=submit]').is_enabled())
                page.evaluate("async()=>{document.body.replaceChildren();window.ro=true;calls.length=0;document.body.append(app.render(await app.load()));}")
                self.assertEqual(page.evaluate('calls').count('status'),2)
                self.assertEqual(page.evaluate('window.poll.entries.length'),1)
                self.assertEqual(page.locator('input').count(),0)
                page.evaluate('app.unload()')
                self.assertEqual(page.evaluate('window.poll.entries.length'),0)
                page.close()
            browser.close()
    def test_unload_ignores_late_status_and_apply_callbacks(self):
        from playwright.sync_api import sync_playwright
        css=VIEW.with_suffix('.css').read_text()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ.get('CHROMIUM_BIN') or shutil.which('chromium'),args=['--no-sandbox'])
            page=browser.new_page(viewport={'width':640,'height':750})
            page.set_content('<meta name="viewport" content="width=device-width">')
            page.add_style_tag(content=css)
            page.evaluate("""() => {
              window.calls=[];window.saved=null;window.ro=false;window.statusDeferred=false;
              window.applyDeferred=false;window.statusResolvers=[];window.applyResolvers=[];
              window.view={extend:x=>x};window.L={hasViewPermission:()=>!window.ro,resource:()=> 'data:text/css,'};
              window.poll={entries:[],add:cb=>{window.poll.entries.push(cb);cb();return cb;},
                remove:cb=>{window.poll.entries=window.poll.entries.filter(x=>x!==cb);}};
              window.rpc={declare:d=>async(...args)=>{
                window.calls.push(d.method);
                if(d.method==='get')return {config:window.fixture,revision:'initial',interfaces:['campus','wwan','campus6','wwan6']};
                if(d.method==='status'){
                  if(window.statusDeferred)return new Promise(resolve=>window.statusResolvers.push(resolve));
                  return {v4:'线路 A',v6:'阻止外网',auth:'已认证',detail:'当前',campus:'接口未就绪',f50:'已获取地址和默认路由'};
                }
                if(d.method==='apply'){
                  window.saved=args;
                  if(window.applyDeferred)return new Promise(resolve=>window.applyResolvers.push(resolve));
                }
                return {ok:true,message:'已应用。',revision:'saved'};
              }};
            }""")
            page.evaluate("(c)=>window.fixture=c",dict(BASE,has_password=False))
            page.evaluate("(s)=>window.app=Function(s)()",VIEW.read_text())
            page.evaluate("async()=>{window.appRoot=window.app.render(await window.app.load());document.body.append(window.appRoot)}")
            page.wait_for_timeout(10)
            page.wait_for_function("window.appRoot.querySelector('.cdw-footer [role=status]').textContent.includes('当前')")
            before=page.evaluate("window.appRoot.querySelector('.cdw-footer [role=status]').textContent")
            page.evaluate("window.statusDeferred=true")
            page.get_by_role('button', name='刷新状态').click()
            page.wait_for_function("window.statusResolvers.length === 1")
            status_calls=page.evaluate("window.calls.length")
            page.evaluate("""() => {
              document.body.replaceChildren();window.app.unload();
              window.statusResolvers.shift()({v4:'late',v6:'late',auth:'late',detail:'late'});
            }""")
            page.wait_for_timeout(0)
            self.assertEqual(page.evaluate("window.appRoot.querySelector('.cdw-footer [role=status]').textContent"),before)
            self.assertEqual(page.evaluate("window.calls.length"),status_calls)
            self.assertEqual(page.evaluate("window.poll.entries.length"),0)

            page.evaluate("async()=>{window.statusDeferred=false;window.appRoot=window.app.render(await window.app.load());document.body.append(window.appRoot)}")
            page.wait_for_timeout(10)
            page.fill('#cdw-interval','31')
            page.evaluate("window.applyDeferred=true")
            page.get_by_role('button', name='保存并应用').click()
            page.wait_for_function("window.applyResolvers.length === 1")
            busy_before=page.evaluate("window.appRoot.getAttribute('aria-busy')")
            apply_calls=page.evaluate("window.calls.length")
            page.evaluate("""() => {
              document.body.replaceChildren();window.app.unload();
              window.applyResolvers.shift()({ok:true,message:'late apply',revision:'late'});
            }""")
            page.wait_for_timeout(0)
            self.assertEqual(page.evaluate("window.appRoot.getAttribute('aria-busy')"),busy_before)
            self.assertNotIn('late apply',page.evaluate("window.appRoot.querySelector('#cdw-message').textContent"))
            self.assertEqual(page.evaluate("window.calls.length"),apply_calls)
            browser.close()

    def _new_browser_page_for_lifecycle(self, browser):
        page = browser.new_page(viewport={'width': 800, 'height': 750})
        page.set_content('<meta name="viewport" content="width=device-width">')
        page.add_style_tag(content=VIEW.with_suffix('.css').read_text())
        page.evaluate("""() => {
          window.calls=[]; window.saved=null; window.ro=false;
          window.delayStatus=false; window.resolveLate=null;
          window.view={extend:x=>x};
          window.L={hasViewPermission:()=>!window.ro,resource:()=> 'data:text/css,'};
          window.poll={
            entries:[],
            add:cb=>{window.poll.entries.push(cb);cb();return cb;},
            remove:cb=>{window.poll.entries=window.poll.entries.filter(x=>x!==cb);}
          };
          window.rpc={declare:d=>async(...args)=>{
            window.calls.push(d.method);
            if(d.method==='get')
              return {config:window.fixture,revision:'initial',interfaces:['campus','wwan','campus6','wwan6']};
            if(d.method==='status') {
              if (window.delayStatus)
                return new Promise(resolve=>{window.resolveLate=resolve;});
              return {v4:'线路 A',v6:'阻止外网',auth:'已认证',
                      detail:'fresh status',campus:'接口未就绪',
                      f50:'已获取地址和默认路由',checked:'12:00'};
            }
            if(d.method==='apply') {
              window.saved=args;
              return {ok:true,message:'已应用。',revision:'saved'};
            }
            return {ok:true,message:'已应用。',revision:'saved'};
          }};
        }""")
        page.evaluate("(c)=>window.fixture=c", dict(BASE,has_password=True))
        page.evaluate("(s)=>window.app=Function(s)()", VIEW.read_text())
        page.evaluate("async()=>document.body.append(window.app.render(await window.app.load()))")
        return page

    def test_status_timeout_and_late_result_are_not_visible(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.environ.get('CHROMIUM_BIN') or shutil.which('chromium'),
                args=['--no-sandbox'])
            page = self._new_browser_page_for_lifecycle(browser)
            page.evaluate("window.delayStatus=true")
            before = page.evaluate("window.calls.filter(x=>x==='status').length")
            page.get_by_role('button', name='刷新状态').click()
            page.wait_for_function("(b)=>window.calls.filter(x=>x==='status').length>b", before)
            page.wait_for_timeout(8200)
            self.assertIn('未知', page.locator('.cdw').inner_text())
            page.evaluate("""() => window.resolveLate({
                v4:'late status',v6:'late status',auth:'late status',
                detail:'late status',campus:'late status',f50:'late status'
            })""")
            page.wait_for_timeout(100)
            self.assertNotIn('late status', page.locator('.cdw').inner_text())
            page.close()
            browser.close()

    def test_late_status_cannot_mutate_after_unload(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.environ.get('CHROMIUM_BIN') or shutil.which('chromium'),
                args=['--no-sandbox'])
            page = self._new_browser_page_for_lifecycle(browser)
            page.evaluate("""() => {
                window.detachedStatus=document.querySelector('.cdw-note[role="status"]');
                window.delayStatus=true;
            }""")
            before = page.evaluate("window.calls.filter(x=>x==='status').length")
            page.get_by_role('button', name='刷新状态').click()
            page.wait_for_function("(b)=>window.calls.filter(x=>x==='status').length>b", before)
            page.wait_for_function("()=>window.resolveLate !== null")
            previous = page.evaluate("window.detachedStatus.textContent")
            page.evaluate("window.app.unload(); document.body.replaceChildren()")
            page.evaluate("""() => window.resolveLate({
                v4:'late-after-unload',v6:'late-after-unload',auth:'late-after-unload',
                detail:'late-after-unload',campus:'late-after-unload',f50:'late-after-unload'
            })""")
            page.wait_for_timeout(100)
            self.assertEqual(page.evaluate("window.detachedStatus.textContent"), previous)
            page.close()
            browser.close()

    def test_visibility_defers_refresh_without_duplicate_poll(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.environ.get('CHROMIUM_BIN') or shutil.which('chromium'),
                args=['--no-sandbox'])
            page = self._new_browser_page_for_lifecycle(browser)
            before = page.evaluate("window.calls.filter(x=>x==='status').length")
            page.evaluate("""() => {
                Object.defineProperty(document, 'hidden', {configurable:true, value:true});
                document.dispatchEvent(new Event('visibilitychange'));
                window.poll.entries[0]();
            }""")
            page.wait_for_timeout(100)
            self.assertEqual(page.evaluate("window.calls.filter(x=>x==='status').length"), before)
            page.evaluate("""() => {
                Object.defineProperty(document, 'hidden', {configurable:true, value:false});
                document.dispatchEvent(new Event('visibilitychange'));
            }""")
            page.wait_for_function("(b)=>window.calls.filter(x=>x==='status').length>b", before)
            self.assertEqual(page.evaluate("window.poll.entries.length"), 1)
            page.close()
            browser.close()

if __name__=='__main__': unittest.main()
