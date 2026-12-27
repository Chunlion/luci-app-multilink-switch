"""LuCI view contract plus optional native rpcd and browser tests.
OPENWRT_ROOTFS=/path/to/unpacked/x86_64/rootfs python3 -m unittest discover -s tests
Optional browser tests: CDW_BROWSER_TESTS=1 (playwright + chromium).
The rootfs test runs offline, in its own namespace, with a stub route backend.
"""
import json
import os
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
def _find_chromium():
    candidate = os.environ.get('CHROMIUM_BIN')
    if candidate:
        return candidate if Path(candidate).is_file() else shutil.which(candidate)
    for name in ('chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable'):
        found = shutil.which(name)
        if found:
            return found
    return None

BROWSER_BIN = _find_chromium()
try:
    import importlib.util
    _PLAYWRIGHT_AVAILABLE = importlib.util.find_spec('playwright') is not None
except (ImportError, ValueError):
    _PLAYWRIGHT_AVAILABLE = False
_BROWSER_TESTS_ENABLED = os.environ.get('CDW_BROWSER_TESTS') == '1' and bool(BROWSER_BIN) and _PLAYWRIGHT_AVAILABLE
_BROWSER_SKIP_REASON = (
    'set CDW_BROWSER_TESTS=1 and install Playwright plus Chromium'
    if os.environ.get('CDW_BROWSER_TESTS') != '1'
    else 'CDW_BROWSER_TESTS=1 requires an installed Playwright package and Chromium executable'
)
MODES = ['campus','f50','campus_first','f50_first','balance']
BASE = dict(enabled=True, auto_login=True, mode4='campus_first', mode6='disabled',
            campus_iface='campus', f50_iface='wwan', campus_v6='', f50_v6='',
            campus_weight=1, f50_weight=1, interval=30, portal_ip='172.18.3.3', username='student')
BACKEND = """#!/bin/sh
case "$1" in
status) [ ! -e /tmp/status-fail ] || exit 7; echo '{"v4":"campus","v6":"blocked","auth":"未检测","detail":"fixture","updated":"now","password":"do-not-return"}';;
apply) [ ! -e /tmp/delay ] || sleep 1; [ ! -e /tmp/fail ];;
login) echo queued >/tmp/queued;;
*) exit 2;;
esac
"""


class ViewContract(unittest.TestCase):
    def test_scoped_acl_and_menu(self):
        acl = json.loads((PROJ/'root/usr/share/rpcd/acl.d/luci-app-campus-dualwan.json').read_text())
        rule = acl['luci-app-campus-dualwan']
        self.assertEqual(rule['read'], {'ubus':{'campus-dualwan':['status']}})
        self.assertEqual(rule['write'], {'ubus':{'campus-dualwan':['get','apply','login']}})
        menu = json.loads((PROJ/'root/usr/share/luci/menu.d/luci-app-campus-dualwan.json').read_text())
        self.assertIn('admin/network/campus-dualwan', menu)
        view = VIEW.read_text()
        self.assertIn('withTimeout(getConfig(), STATUS_TIMEOUT_MS).catch(error =>', view)
        self.assertIn('__timedOut: isTimeout(error)', view)
        self.assertIn('设置读取超时，请刷新重试', view)
        self.assertIn('controls.enabled.checked', view)
        self.assertIn("root.setAttribute('aria-busy'", view)
        self.assertIn("id:'cdw-message'", view)
        self.assertIn("await refresh(true)", view)
        self.assertIn('STATUS_TIMEOUT_MS', view)
        self.assertIn('ACTION_TIMEOUT_MS', view)
        self.assertIn('actionInFlight', view)
        self.assertIn('requestAction', view)
        self.assertIn('worker.then(releaseAction, releaseAction)', view)
        self.assertIn('withTimeout(getStatus()', view)
        self.assertIn('withTimeout(getConfig()', view)
        self.assertIn("error.code = 'timeout'", view)
        self.assertIn('结果未知', view)
        self.assertIn('needsRefresh', view)
        self.assertIn("visibilitychange", view)
        self.assertIn('lastStatusText', view)
        self.assertIn('setValidity', view)
        self.assertIn("'aria-invalid'", view)
        self.assertIn('focusInvalid(form)', view)
        self.assertIn("statusLine.setAttribute('role', 'status')", view)
        self.assertIn('IPv4 已安装策略', view)
        self.assertIn('校园网 IPv4 健康', view)
        self.assertIn("setAttribute('role', failed ? 'alert'", view)
        self.assertIn('cdw-dirty-banner', view)
        self.assertIn('cdw-legend', view)
        self.assertIn('固定模式不会自动回退', view)
        self.assertNotIn('innerHTML', view)
        css = VIEW.with_suffix('.css').read_text()
        self.assertIn('var(--primary-color', css)
        self.assertIn('.cdw-dirty', css)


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
        self.assertEqual(sorted(self.call('list')), ['apply','get','login','status'])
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
        for opts in [dict(mode6='x'),dict(mode4='disabled'),dict(campus_weight=0),dict(interval=20),
                     dict(campus_iface='lan'),dict(f50_iface='campus'),dict(campus_iface='ghost'),
                     dict(portal_ip='127.0.0.1'),dict(username='a\nb'),dict(extra='x')]:
            self.assertFalse(self.apply(**opts)['ok'],opts)
        self.assertFalse(self.apply('set','one\x00two')['ok'])
        (self.t/'runtime'/'fail').touch()
        self.assertFalse(self.apply('set','never-echo')['ok'])
        self.assertEqual(self.conffile.read_bytes(),before)
        self.assertIsNone(self.call('get')['config'].get('password'))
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


@unittest.skipUnless(_BROWSER_TESTS_ENABLED, _BROWSER_SKIP_REASON)
class BrowserView(unittest.TestCase):
    def test_mobile_desktop_and_password_handling(self):
        from playwright.sync_api import sync_playwright
        css=VIEW.with_suffix('.css').read_text()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=BROWSER_BIN,args=['--no-sandbox'])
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
                  window.poll={add:()=>{}};window.rpc={declare:d=>async(...args)=>{
                    window.calls.push(d.method);
                    if(d.method==='get')return {config:window.fixture,revision:'initial',interfaces:['campus','wwan','campus6','wwan6']};
                    if(d.method==='status')return {v4:'校园网',v6:'阻止外网',auth:'已认证',detail:'<not-html>',campus:'接口未就绪',f50:'已获取地址和默认路由',checked:'12:00'};
                    if(d.method==='apply'){window.saved=args;if(window.rejectApply)return {ok:false,message:'配置未应用'};}
                    return {ok:true,message:'已应用。',revision:'saved'};
                  }};
                }""")
                page.evaluate("(c)=>window.fixture=c",dict(BASE,has_password=True))
                page.evaluate("(s)=>window.app=Function(s)()",VIEW.read_text())
                page.evaluate("async()=>document.body.append(window.app.render(await window.app.load()))")
                self.assertEqual(page.locator('#cdw-password').input_value(),'')
                self.assertIn('已保存',page.locator('#cdw-password').get_attribute('placeholder'))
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
                page.get_by_text('撤销编辑').click()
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
                self.assertEqual(page.evaluate('calls'),['status'])
                self.assertEqual(page.locator('input').count(),0)
                page.close()
            browser.close()
    def test_delayed_action_timeout_blocks_duplicates_until_late_settle(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=BROWSER_BIN, args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 900, 'height': 700})
            try:
                page.set_content('<meta name="viewport" content="width=device-width"><body></body>')
                page.evaluate("""() => {
                    const nativeSetTimeout = window.setTimeout.bind(window);
                    window.setTimeout = (fn, ms, ...args) =>
                        nativeSetTimeout(fn, ms === 15000 ? 25 : ms, ...args);
                    window.calls = [];
                    window.loginCalls = 0;
                    window.resolveLogin = null;
                    window.view = {extend: x => x};
                    window.L = {hasViewPermission: () => true, resource: () => 'data:text/css,'};
                    window.poll = {add: () => {}};
                    window.rpc = {declare: d => async (...args) => {
                        window.calls.push({method: d.method, args: args});
                        if (d.method === 'get')
                            return {config: window.fixture, revision: 'initial',
                                    interfaces: ['campus', 'wwan', 'campus6', 'wwan6']};
                        if (d.method === 'status')
                            return {v4: 'campus', v6: 'blocked', auth: '未检测',
                                    detail: 'fixture', checked: 'now'};
                        if (d.method === 'login') {
                            window.loginCalls += 1;
                            return new Promise(resolve => {
                                window.resolveLogin = () =>
                                    resolve({ok: true, message: '晚到的认证结果'});
                            });
                        }
                        return {ok: true, message: '已应用。', revision: 'saved'};
                    }};
                }""")
                page.evaluate("(c) => window.fixture = c", dict(BASE, has_password=False))
                page.evaluate("(s) => window.app = Function(s)()", VIEW.read_text())
                page.evaluate("async () => document.body.append(await window.app.render(await window.app.load()))")
                status_before = page.evaluate(
                    "window.calls.filter(c => c.method === 'status').length")
                page.get_by_role('button', name='立即检查并认证').click()
                page.wait_for_function("window.loginCalls === 1")
                page.wait_for_function(
                    "document.querySelector('#cdw-message').textContent.includes('超时')")
                self.assertTrue(page.locator('button.cbi-button-action').is_disabled())
                page.evaluate("""() => {
                    document.querySelector('button.cbi-button-action')
                        .dispatchEvent(new MouseEvent('click', {bubbles: true}));
                }""")
                page.wait_for_timeout(35)
                self.assertEqual(page.evaluate("window.loginCalls"), 1)
                page.evaluate("window.resolveLogin()")
                page.wait_for_function(
                    f"window.calls.filter(c => c.method === 'status').length === {status_before + 1}")
                self.assertTrue(page.locator('button.cbi-button-action').is_enabled())
                self.assertEqual(page.evaluate("window.loginCalls"), 1)
            finally:
                page.close()
                browser.close()

    def test_hidden_to_visible_refreshes_once(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=BROWSER_BIN, args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 900, 'height': 700})
            try:
                page.set_content('<meta name="viewport" content="width=device-width"><body></body>')
                page.evaluate("""() => {
                    window.calls = [];
                    window.hiddenState = false;
                    Object.defineProperty(document, 'hidden', {
                        configurable: true, get: () => window.hiddenState
                    });
                    window.view = {extend: x => x};
                    window.L = {hasViewPermission: () => true, resource: () => 'data:text/css,'};
                    window.poll = {
                        added: [],
                        add(fn) { this.added.push(fn); }
                    };
                    window.rpc = {declare: d => async (...args) => {
                        window.calls.push({method: d.method, args: args});
                        if (d.method === 'get')
                            return {config: window.fixture, revision: 'initial',
                                    interfaces: ['campus', 'wwan', 'campus6', 'wwan6']};
                        if (d.method === 'status')
                            return {v4: 'campus', v6: 'blocked', auth: '未检测',
                                    detail: 'fixture', checked: 'now'};
                        return {ok: true, message: '已应用。', revision: 'saved'};
                    }};
                }""")
                page.evaluate("(c) => window.fixture = c", dict(BASE, has_password=False))
                page.evaluate("(s) => window.app = Function(s)()", VIEW.read_text())
                page.evaluate("async () => document.body.append(await window.app.render(await window.app.load()))")
                baseline = page.evaluate(
                    "window.calls.filter(c => c.method === 'status').length")
                page.evaluate("""() => {
                    window.hiddenState = true;
                    window.poll.added[0](true);
                }""")
                self.assertEqual(
                    page.evaluate("window.calls.filter(c => c.method === 'status').length"),
                    baseline)
                page.evaluate("""() => {
                    window.hiddenState = false;
                    document.dispatchEvent(new Event('visibilitychange'));
                }""")
                page.wait_for_function(
                    f"window.calls.filter(c => c.method === 'status').length === {baseline + 1}")
                page.wait_for_timeout(30)
                page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
                page.wait_for_timeout(30)
                self.assertEqual(
                    page.evaluate("window.calls.filter(c => c.method === 'status').length"),
                    baseline + 1)
            finally:
                page.close()
                browser.close()

    def test_view_remount_cleans_visibility_listeners_and_poll(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=BROWSER_BIN, args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 900, 'height': 700})
            try:
                page.set_content('<meta name="viewport" content="width=device-width"><body></body>')
                page.evaluate("""() => {
                    window.activeListeners = [];
                    const originalDocumentAdd = document.addEventListener.bind(document);
                    const originalDocumentRemove = document.removeEventListener.bind(document);
                    const originalWindowAdd = window.addEventListener.bind(window);
                    const originalWindowRemove = window.removeEventListener.bind(window);
                    document.addEventListener = (type, fn, ...args) => {
                        window.activeListeners.push({target: 'document', type, fn});
                        return originalDocumentAdd(type, fn, ...args);
                    };
                    document.removeEventListener = (type, fn, ...args) => {
                        window.activeListeners = window.activeListeners.filter(
                            x => !(x.target === 'document' && x.type === type && x.fn === fn));
                        return originalDocumentRemove(type, fn, ...args);
                    };
                    window.addEventListener = (type, fn, ...args) => {
                        window.activeListeners.push({target: 'window', type, fn});
                        return originalWindowAdd(type, fn, ...args);
                    };
                    window.removeEventListener = (type, fn, ...args) => {
                        window.activeListeners = window.activeListeners.filter(
                            x => !(x.target === 'window' && x.type === type && x.fn === fn));
                        return originalWindowRemove(type, fn, ...args);
                    };
                    window.poll = {
                        active: [],
                        add(fn) { this.active.push(fn); },
                        remove(fn) {
                            this.active = this.active.filter(candidate => candidate !== fn);
                        }
                    };
                    window.view = {extend: x => x};
                    window.L = {hasViewPermission: () => true, resource: () => 'data:text/css,'};
                    window.rpc = {declare: d => async (...args) => {
                        if (d.method === 'get')
                            return {config: window.fixture, revision: 'initial',
                                    interfaces: ['campus', 'wwan', 'campus6', 'wwan6']};
                        if (d.method === 'status')
                            return {v4: 'campus', v6: 'blocked', auth: '未检测',
                                    detail: 'fixture', checked: 'now'};
                        return {ok: true, message: '已应用。', revision: 'saved'};
                    }};
                }""")
                page.evaluate("(c) => window.fixture = c", dict(BASE, has_password=False))
                page.evaluate("(s) => window.app = Function(s)()", VIEW.read_text())
                page.evaluate("""async () => {
                    const data = [
                        {config: window.fixture, revision: 'initial',
                         interfaces: ['campus', 'wwan', 'campus6', 'wwan6']},
                        {v4: 'campus', v6: 'blocked', auth: '未检测',
                         detail: 'fixture', checked: 'now'}
                    ];
                    document.body.append(window.app.render(data));
                    window.firstMount = document.body.firstElementChild;
                    const cleanup = window.app.destroy || window.app.unmount || window.app.cleanup;
                    if (typeof cleanup === 'function') cleanup.call(window.app);
                    document.body.replaceChildren();
                    document.body.append(window.app.render(data));
                }""")
                self.assertTrue(
                    page.evaluate("typeof window.app.destroy === 'function' || "
                                  "typeof window.app.unmount === 'function' || "
                                  "typeof window.app.cleanup === 'function'"),
                    'view must expose a cleanup hook for repeated LuCI mounts')
                self.assertEqual(page.evaluate("window.activeListeners.length"), 2)
                self.assertEqual(page.evaluate("window.poll.active.length"), 1)
            finally:
                page.close()
                browser.close()

    def test_config_timeout_renders_actionable_chinese_message(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=BROWSER_BIN, args=['--no-sandbox'])
            page = browser.new_page(viewport={'width': 900, 'height': 700})
            try:
                page.set_content('<meta name="viewport" content="width=device-width"><body></body>')
                page.evaluate("""() => {
                    const nativeSetTimeout = window.setTimeout.bind(window);
                    window.setTimeout = (fn, ms, ...args) =>
                        nativeSetTimeout(fn, ms === 8000 ? 20 : ms, ...args);
                    window.view = {extend: x => x};
                    window.L = {hasViewPermission: () => true, resource: () => 'data:text/css,'};
                    window.poll = {add: () => {}};
                    window.rpc = {declare: d => async (...args) => {
                        if (d.method === 'get') return new Promise(() => {});
                        if (d.method === 'status')
                            return {v4: 'campus', v6: 'blocked', auth: '未检测',
                                    detail: 'fixture', checked: 'now'};
                        return {ok: true};
                    }};
                }""")
                page.evaluate("(s) => window.app = Function(s)()", VIEW.read_text())
                text = page.evaluate("""async () => {
                    const node = window.app.render(await window.app.load());
                    return node.textContent;
                }""")
                self.assertEqual(text, '设置读取超时，请刷新重试。')
            finally:
                page.close()
                browser.close()

if __name__=='__main__': unittest.main()
