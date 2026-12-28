'use strict';
'require view';
'require rpc';
'require poll';

const api = (method, params) => rpc.declare({
	object: 'campus-dualwan', method: method, params: params || [], reject: true
});
const getConfig = api('get'), getStatus = api('status'), getProbe = api('probe');
const applyConfig = api('apply', ['config', 'password_action', 'password', 'revision']), login = api('login');
const STATUS_TIMEOUT_MS = 8000, PROBE_TIMEOUT_MS = 15000, ACTION_TIMEOUT_MS = 15000;
let activeCleanup = null;
function withTimeout(promise, timeoutMs) {
	let timer;
	const timeout = new Promise((resolve, reject) => {
		timer = setTimeout(() => {
			const error = new Error('request timeout');
			error.code = 'timeout';
			reject(error);
		}, timeoutMs);
	});
	return Promise.race([promise, timeout]).finally(() => clearTimeout(timer));
}
function isTimeout(error) { return !!error && error.code === 'timeout'; }
// LuCI normally supplies _, but keep standalone/browser fixtures and older themes safe.
function t(message) { return typeof _ === 'function' ? _(message) : message; }

const modes = [
	['campus', t('只走校园网')], ['f50', t('只走 F50')],
	['campus_first', t('校园网优先，断网切 F50')], ['f50_first', t('F50 优先，断网切校园网')],
	['balance', t('按权重均衡分配新连接')]
];

function el(tag, attrs, ...children) {
	const n = document.createElement(tag);
	Object.keys(attrs || {}).forEach(k => n.setAttribute(k, attrs[k]));
	children.forEach(c => {
		if (c != null) n.appendChild(c.nodeType ? c : document.createTextNode(String(c)));
	});
	return n;
}
function sel(id, choices, value) {
	const n = el('select', { id: 'cdw-' + id });
	for (const c of choices) n.appendChild(el('option', {value: c[0]}, c[1]));
	n.value = value || '';
	return n;
}
function field(name, n, hint) {
	const hintId = hint ? n.id + '-hint' : null;
	if (hintId) n.setAttribute('aria-describedby', hintId);
	return el('div', {class:'cdw-field'}, el('label', {for:n.id}, name), n,
		hint ? el('small', {id:hintId}, hint) : null);
}
function input(id, type, value, attrs) {
	const n = el('input', Object.assign({type: type, id:'cdw-' + id}, attrs || {}));
	if (type === 'checkbox') n.checked = value === true || value === '1' || value === 1;
	else n.value = value == null ? '' : String(value);
	return n;
}
function block(title, ...children) {
	return el('section', {class:'cdw-block'}, el('h3', {}, title), ...children);
}
function stateTone(value) {
	const text = String(value || '');
	if (!text || text === '未知') return 'unknown';
	if (/规则异常|接口身份异常|已隔离|未连接|外网检测未通过|保护状态未确认/.test(text)) return 'error';
	if (/待查询|未检测|未启用|未托管|未选择|未获取|缺少|未就绪|等待|正在检测|不可用|尚未/.test(text)) return 'pending';
	return 'ok';
}

return view.extend({
	load() {
		return Promise.all([L.hasViewPermission() === true ? withTimeout(getConfig(), STATUS_TIMEOUT_MS).catch(error => ({__timedOut: isTimeout(error)})) : null, withTimeout(getStatus(), STATUS_TIMEOUT_MS).catch(() => null)]);
	},
	handleSaveApply: null, handleSave: null, handleReset: null,
	unload() {
		if (activeCleanup) activeCleanup();
	},

	render(data) {
		if (activeCleanup) activeCleanup();
		const loaded = data[0];
		const ro = L.hasViewPermission() !== true;
		if (!ro && (!loaded || !loaded.config || !Array.isArray(loaded.interfaces)))
			return el('p', {class:'alert-message error'}, loaded && loaded.__timedOut ? t('设置读取超时，请刷新重试。') : (loaded && loaded.message) || t('未能读取双线路设置。请确认插件和 rpcd 已加载。'));
		const c = ro ? {} : loaded.config, names = ro ? [] : loaded.interfaces.filter(s => typeof s === 'string');
		const controls = {}, states = {};
		let busy = false, actionInFlight = false, dirty = false, revision = 0, savedRevision = loaded && loaded.revision;
		let verificationPending = false, actionPhase = 'idle';
		const onboarding = el('details', {class:'cdw-onboarding'},
			el('summary', {}, t('首次启用前检查')),
			el('ul', {},
				el('li', {}, t('请保持从 LAN/Wi-Fi 管理路由器，首次不要走待切换的 WAN。')),
				el('li', {}, t('在“网络 → 接口”确认校园网与 F50 是两条不同的逻辑上联，且不要选择 LAN。')),
				el('li', {}, t('先启用单线路并确认状态，再切换到主备或均衡。')),
				el('li', {}, t('IPv6 双线需事先具备 NAT66 和各自默认路由，插件不会代开。'))));
		const root = el('div', {'class':'cdw', 'data-cdw-action-phase': actionPhase},
			el('link', {rel:'stylesheet', href:L.resource('view/campus-dualwan.css')}),
			el('div', {class:'cdw-intro'},
				el('h1', {}, t('校园网与 F50')),
				el('p', {class:'cdw-lead'}, t('设备始终连同一个 Wi-Fi。这里切换的是上网出口，不会修改 Wi-Fi 名称和密码。'))),
			onboarding);
		const statusLine = el('p', {class:'cdw-note', role:'status', 'aria-live':'polite', 'aria-atomic':'true'});
		const statusText = el('span', {}), statusMeta = el('small', {'class':'cdw-status-meta'});
		statusLine.appendChild(statusText); statusLine.appendChild(statusMeta);
		const note = el('p', {id:'cdw-message', role:'status', 'aria-live':'polite', 'aria-atomic':'true', tabindex:'-1', class:'cdw-msg'});
		const dirtyBanner = el('div', {id:'cdw-dirty-banner', class:'cdw-dirty', role:'status', 'aria-live':'polite', 'aria-atomic':'true', hidden:'true'},
			t('有未保存的更改。请保存并应用，或撤销编辑后再离开此页面。'));
		const grid = el('div', {class:'cdw-grid cdw-status-primary'}), links = el('div', {class:'cdw-grid cdw-status-links'}), statusCards = {};
		for (const [k,label] of [['v4','IPv4 已安装策略'],['v6','IPv6 已安装策略'],['auth','校园网认证'],
			['campus','校园网 IPv4 健康'],['f50','F50 IPv4 健康']]) {
			states[k] = el('strong', {}, t('待查询'));
			statusCards[k] = el('div', {class:'cdw-stat', 'data-state':'unknown'}, el('small', {}, t(label)), states[k]);
			(k === 'campus' || k === 'f50' ? links : grid).appendChild(statusCards[k]);
		}
		const refreshButton = el('button',{class:'cbi-button cbi-button-neutral',type:'button'},t('刷新状态'));
		const probeButton = el('button',{class:'cbi-button cbi-button-action',type:'button'},t('测量双线路延迟'));
		const probeMeta = el('p',{class:'cdw-note',role:'status','aria-live':'polite'});
		const quotaSummary = el('p',{class:'cdw-note cdw-boundary',role:'status','aria-live':'polite'},t('流量限额状态等待读取。'));
		const probeGrid = el('div',{class:'cdw-grid cdw-latency'}), probeCards = {};
		for (const [key,label] of [['campus_ipv4','校园网 IPv4'],['campus_ipv6','校园网 IPv6'],['f50_ipv4','F50 IPv4'],['f50_ipv6','F50 IPv6']]) {
			const value = el('strong',{},t('未测量'));
			const card = el('div',{class:'cdw-stat','data-state':'unknown'},el('small',{},t(label)),value);
			probeCards[key] = {card,value}; probeGrid.appendChild(card);
		}
		let lastStatusText = '';
		function announceStatus(message) {
			if (message !== lastStatusText) {
				statusText.textContent = message;
				lastStatusText = message;
			}
		}
		function show(s) {
			const failed = !s || s.ok === false || typeof s.v4 !== 'string' || typeof s.v6 !== 'string';
			statusLine.setAttribute('role', 'status');
			statusLine.setAttribute('aria-live', 'polite');
			if (failed) {
				announceStatus(s && s.error ? t('状态读取失败：') + s.error + t('（不代表线路断网）') : t('状态读取失败，不代表线路断网。'));
				statusMeta.textContent = '';
				Object.keys(states).forEach(k => {
					states[k].textContent = t('未知');
					statusCards[k].setAttribute('data-state', 'unknown');
				});
				if (verificationPending) {
					verificationPending = false;
					setActionPhase('unknown');
					notify(t('配置已提交，但状态验证失败。请点击“刷新状态”确认，或重试应用。'), true);
				}
				return;
			}
			Object.keys(states).forEach(k => {
				const value = typeof s[k] === 'string' && s[k] || t('未知');
				states[k].textContent = value;
				statusCards[k].setAttribute('data-state', stateTone(value));
			});
			announceStatus(typeof s.detail === 'string' && s.detail || t('已读取状态；实际单连接出口请以线路诊断为准。'));
			statusMeta.textContent = [s.checked && t(' · 上次校园网检测 ') + s.checked,s.updated && t(' · 本页状态读取 ') + s.updated]
				.filter(v => typeof v === 'string' && v).join('');
			if (verificationPending) {
				verificationPending = false;
				setActionPhase('success');
				notify(t('已收到应用确认，状态刷新成功。'), false);
			}
			const q = s.quota;
			if (!q) quotaSummary.textContent = t('流量限额状态等待读取。');
			else if (q.campus_status === '状态无效' || q.f50_status === '状态无效')
				quotaSummary.textContent = t('流量限额状态无效，已暂停自动限额切换。请检查路由器上的限额状态文件。');
			else quotaSummary.textContent = t('%s（路由器本地日期）校园网已用 %s / %s MiB，F50 已用 %s / %s MiB。校园网：%s，F50：%s。')
				.replace('%s', q.date || t('今日')).replace('%s', q.campus_used_mb || '0')
				.replace('%s', q.campus_limit_mb === '0' ? t('不限额') : (q.campus_limit_mb || '0'))
				.replace('%s', q.f50_used_mb || '0').replace('%s', q.f50_limit_mb === '0' ? t('不限额') : (q.f50_limit_mb || '0'))
				.replace('%s', q.campus_status || t('未知')).replace('%s', q.f50_status || t('未知'));
		}
		function showProbe(p) {
			if (!p || p.ok === false) {
				probeMeta.textContent = p && p.error ? t('延迟测量失败：') + p.error : t('延迟测量失败，请稍后重试。');
				Object.values(probeCards).forEach(({card,value}) => { value.textContent=t('未知'); card.setAttribute('data-state','unknown'); });
				return;
			}
			for (const [key, role, family] of [['campus_ipv4','campus','ipv4'],['campus_ipv6','campus','ipv6'],['f50_ipv4','f50','ipv4'],['f50_ipv6','f50','ipv6']]) {
				const item = p[role] && p[role][family], out = probeCards[key];
				if (!item || item.status !== 'online' || typeof item.latency_ms !== 'number') {
					out.value.textContent = item && item.status ? t(item.status) : t('未就绪');
					out.card.setAttribute('data-state', item && item.status === 'offline' ? 'error' : 'pending'); continue;
				}
				out.value.textContent = item.latency_ms + ' ms'; out.card.setAttribute('data-state','ok');
			}
			probeMeta.textContent = t('已完成线路测量，时间：') + (p.measured_at || t('未知'));
		}
		let refreshPending = false, pendingRefresh = null, needsRefresh = false;
		let disposed = false, pollEntry = null, seenConnected = false;
		let onVisibilityChange = null, onFocus = null, onBeforeUnload = null;
		let beforeUnloadAttached = false;
		onBeforeUnload = ro ? null : event => {
			if (!dirty) return;
			event.preventDefault();
			event.returnValue = '';
		};
		function syncBeforeUnload() {
			if (!onBeforeUnload) return;
			if (dirty && !beforeUnloadAttached) {
				window.addEventListener('beforeunload', onBeforeUnload);
				beforeUnloadAttached = true;
			} else if (!dirty && beforeUnloadAttached) {
				window.removeEventListener('beforeunload', onBeforeUnload);
				beforeUnloadAttached = false;
			}
		}
		function isDetached() {
			if (!pollEntry && !seenConnected) return false;
			if (typeof root.isConnected !== 'boolean' || root.isConnected) {
				if (root.isConnected) seenConnected = true;
				return false;
			}
			return seenConnected;
		}
		function isLive(n) {
			if (disposed || n !== revision) return false;
			if (isDetached()) {
				cleanup();
				return false;
			}
			return true;
		}
		const cleanup = () => {
			if (disposed) return;
			disposed = true;
			revision += 1;
			needsRefresh = false;
			refreshPending = false;
			pendingRefresh = null;
			if (onVisibilityChange) document.removeEventListener('visibilitychange', onVisibilityChange);
			if (onFocus) window.removeEventListener('focus', onFocus);
			if (beforeUnloadAttached) {
				window.removeEventListener('beforeunload', onBeforeUnload);
				beforeUnloadAttached = false;
			}
			if (pollEntry) {
				if (typeof poll.remove === 'function') poll.remove(pollEntry);
				pollEntry = null;
			}
			if (activeCleanup === cleanup) activeCleanup = null;
		};
		function refresh(force) {
			if (disposed || isDetached()) {
				cleanup();
				return Promise.resolve();
			}
			if (typeof document !== 'undefined' && document.hidden) {
				needsRefresh = true;
				return Promise.resolve();
			}
			if (!force && (busy || actionInFlight)) {
				needsRefresh = true;
				return Promise.resolve();
			}
			if (refreshPending) {
				needsRefresh = true;
				return pendingRefresh || Promise.resolve();
			}
			needsRefresh = false;
			const n = ++revision;
			refreshPending = true;
			refreshButton.disabled = true;
			const request = withTimeout(getStatus(), STATUS_TIMEOUT_MS).then(s => { if (isLive(n)) show(s); })
				.catch(() => { if (isLive(n)) show(null); })
				.finally(() => {
					if (!isLive(n)) return;
					refreshPending = false;
					pendingRefresh = null;
					refreshButton.disabled = false;
					if (needsRefresh && !busy && !actionInFlight && !(typeof document !== 'undefined' && document.hidden)) {
						needsRefresh = false;
						refresh(true);
					}
				});
			pendingRefresh = request;
			return request;
		}
		function addPoll() {
			// LuCI may invoke the callback synchronously before render() returns.
			// Seed the handle so cleanup can remove a late registration safely.
			pollEntry = refresh;
			const entry = poll.add(refresh, 10);
			pollEntry = entry || refresh;
			if (disposed && typeof poll.remove === 'function') {
				poll.remove(pollEntry);
				pollEntry = null;
			}
		}
		const refreshWhenVisible = () => {
			if (disposed || isDetached()) {
				cleanup();
				return;
			}
			if (document.hidden || busy || actionInFlight || refreshPending) {
				needsRefresh = true;
				return;
			}
			if (needsRefresh) {
				needsRefresh = false;
				refresh(true);
			}
		};
		onVisibilityChange = () => refreshWhenVisible();
		onFocus = () => refreshWhenVisible();
		document.addEventListener('visibilitychange', onVisibilityChange);
		window.addEventListener('focus', onFocus);
		activeCleanup = cleanup;
		refreshButton.addEventListener('click', () => refresh());
		probeButton.addEventListener('click', async () => {
			if (probeButton.disabled || disposed) return;
			probeButton.disabled = true; probeButton.textContent = t('测量中…'); probeMeta.textContent = t('正在分别绑定两条上联测量，请稍候。');
			try { showProbe(await withTimeout(getProbe(), PROBE_TIMEOUT_MS)); }
			catch (error) { showProbe({ok:false,error:isTimeout(error) ? t('延迟测量超时。') : t('未收到延迟测量结果。')}); }
			finally { if (!disposed) { probeButton.disabled = false; probeButton.textContent = t('测量双线路延迟'); } }
		});
		show(data[1]);
		root.appendChild(block(t('当前线路与状态'),
			el('p',{class:'cdw-section-intro'},t('IPv4 和 IPv6 卡片显示已安装策略当前选中的出口；线路卡片显示接口、地址、默认路由和外网健康判定。')),
			grid, links, el('div',{class:'cdw-footer'},probeButton), probeGrid, probeMeta,
			el('p',{class:'cdw-note cdw-boundary', role:'note'},t('延迟测量只用于显示，不会擅自改变主备或均衡规则。主备按线路健康切换，均衡按权重分配新连接。')),
			el('p',{class:'cdw-note', role:'note'},t('策略卡表示已安装的出口规则；健康卡和认证卡表示当前探测状态，两者不等同于单个连接的实际出口。 检测记录时间不等于当前线路健康；读取失败不代表线路断网。')),
			el('div',{class:'cdw-footer'},refreshButton,statusLine)));
		if (ro) { root.appendChild(el('p',{},t('当前账号仅可查看状态。'))); addPoll(); return root; }
		const form = el('form', {autocomplete:'off'});
		const box = el('fieldset', {class:'cdw-box'}, el('legend', {class:'cdw-legend'}, t('双线路管理设置')));
		['enabled','auto_login'].forEach(k => { controls[k] = input(k,'checkbox',c[k]); });
		controls.mode4 = sel('mode4',modes,c.mode4);
		controls.mode6 = sel('mode6',[['disabled',t('阻止受管 LAN 使用 IPv6 外网')]].concat(modes),c.mode6);
		const mkIf = (k, empty) => {
			let list = names.map(name => [name,name]);
			if (c[k] && names.indexOf(c[k]) < 0) list.push([c[k], c[k] + t('（当前不可选）')]);
			return (controls[k] = sel(k,[['',empty]].concat(list),c[k]));
		};
		controls.campus_weight = input('campus_weight','number', c.campus_weight || 1, {min:'1',max:'100',step:'1'});
		controls.f50_weight = input('f50_weight','number', c.f50_weight || 1, {min:'1',max:'100',step:'1'});
		controls.campus_quota_mb = input('campus_quota_mb','number', c.campus_quota_mb || 0, {min:'0',max:'1048576',step:'1'});
		controls.f50_quota_mb = input('f50_quota_mb','number', c.f50_quota_mb || 0, {min:'0',max:'1048576',step:'1'});
		controls.quota_auto_switch = input('quota_auto_switch','checkbox', c.quota_auto_switch !== false);
		const ratio = el('p',{class:'cdw-note cdw-ratio'});
		const weights = el('div',{class:'cdw-grid'},
			field(t('校园网权重'), controls.campus_weight), field(t('F50 权重'), controls.f50_weight));
		const toggleRow = (n,title) => el('label',{class:'cdw-toggle', for:n.id},n,title);
		box.appendChild(block(t('出口策略'),
			el('p',{class:'cdw-section-intro'},t('先选择 IPv4 和 IPv6 的出口方式，再决定是否启用自动认证。')),
			toggleRow(controls.enabled,t('启用双线路管理')),
			el('div',{class:'cdw-grid'},
				field(t('IPv4 出口'),controls.mode4,t('固定模式不会自动回退；优先模式只为新连接切换到备用线路；均衡按权重分配新连接，已有连接不会迁移。')),
				field(t('IPv6 出口'),controls.mode6,t('禁用表示阻止受管 LAN 使用 IPv6 外网；其余模式与 IPv4 相同。'))),
			weights, ratio, el('p',{class:'cdw-note'},t('按连接分配，不会叠加单次下载的带宽。切换公网 IP 后，已有连接可能需要重连；选用 F50 会消耗其流量。'))));
		box.appendChild(block(t('每日流量限额'),
			toggleRow(controls.quota_auto_switch,t('达到限额后自动切换新连接')),
			el('div',{class:'cdw-grid'},field(t('校园网额度（MiB/日，0 不限）'),controls.campus_quota_mb),field(t('F50 额度（MiB/日，0 不限）'),controls.f50_quota_mb)),
			el('p',{class:'cdw-note'},t('按路由器本地自然日统计每条上联的收发流量。达到额度后只切换新连接，已有连接继续保持；固定模式也会按限额阻止超额线路，因此需要主备或均衡才能自动换到另一条线路。断电前未写入的极少量流量无法精确恢复。状态文件损坏时会停止自动限额切换并提示状态无效。'),quotaSummary)));
		box.appendChild(block(t('线路接口'), el('p',{class:'cdw-note'},t('选网络 → 接口里已有的上联网口，不要选 LAN。IPv6 单线需要可用的 LAN 委派前缀或已配置 NAT66；IPv6 主备与均衡要求两条上联已有 NAT66 及各自默认路由。插件不会替你打开 NAT66。')),
			el('div',{class:'cdw-grid'},field(t('校园网 IPv4 接口'),mkIf('campus_iface',t('选择校园网接口'))),
				field(t('F50 IPv4 接口'),mkIf('f50_iface',t('选择 USB 上联接口'))),
				field(t('校园网 IPv6 接口'),mkIf('campus_v6',t('未指定'))),
				field(t('F50 IPv6 接口'),mkIf('f50_v6',t('未指定'))))));
		controls.portal_ip = input('portal_ip','text',c.portal_ip || '172.18.3.3',{maxlength:'15',inputmode:'decimal'});
		controls.username = input('username','text',c.username,{maxlength:'128',autocomplete:'off'});
		controls.interval = input('interval','number',c.interval || 30,{min:'30',max:'3600',step:'1'});
		const pw = input('password','password','',{maxlength:'256',autocomplete:'new-password',
			placeholder:c.has_password ? t('已保存；留空不修改') : t('未设置')});
		const forget = input('forget','checkbox',false);
		const loginHint = el('small', {id:'cdw-login-hint', class:'cdw-note', role:'status', 'aria-live':'polite', hidden:'true'});
		const loginButton = el('button', {class:'cbi-button cbi-button-action',type:'button'},t('立即检查并认证'));
		loginButton.setAttribute('aria-describedby', 'cdw-message cdw-login-hint');
		box.appendChild(block(t('校园网认证'),
			el('p',{class:'cdw-section-intro'},t('认证请求只绑定校园网上联；未使用校园网的策略不会触发自动认证。')),
			toggleRow(controls.auto_login,t('确认会话过期时，使用保存的账号重新登录')),
			el('div',{class:'cdw-grid'}, field(t('认证服务器 IPv4'),controls.portal_ip),
				field(t('自动检查间隔（秒）'),controls.interval), field(t('校园网账号'),controls.username),field(t('密码'),pw)),
			toggleRow(forget,t('清除已保存的密码')), el('p',{class:'cdw-note'},
				t('更换账号、认证地址或校园网接口时，请重输或清除密码。密码保存在路由器上，不会回显。请在可信网络或 HTTPS 下管理路由器。校园网 HTTP 认证会明文传输密码。')),loginHint,loginButton));
		const undo = el('button',{class:'cbi-button cbi-button-neutral',type:'button'},t('撤销编辑'));
		const save = el('button',{class:'cbi-button cbi-button-positive',type:'submit'},t('保存并应用'));
		box.appendChild(el('div',{class:'cdw-footer'}, save, undo));
		form.appendChild(box); root.appendChild(dirtyBanner); root.appendChild(form); root.appendChild(note);
		function setActionPhase(phase) {
			actionPhase = phase;
			root.setAttribute('data-cdw-action-phase', phase);
		}
		function notify(t, failed) {
			note.textContent = t;
			note.className = failed ? 'cdw-msg alert-message warning' : 'cdw-msg';
			note.setAttribute('role', failed ? 'alert' : 'status');
			note.setAttribute('aria-live', failed ? 'assertive' : 'polite');
			if (failed) note.focus();
		}
		function setValidity(n, message, custom) {
			if (custom !== false) n.setCustomValidity(message || '');
			n.setAttribute('aria-invalid', message ? 'true' : 'false');
			const id = n.id + '-error';
			let error = root.querySelector('#' + id);
			if (message) {
				if (!error) {
					error = el('small', {id:id, class:'cdw-error', role:'alert', 'aria-live':'assertive', 'aria-atomic':'true'});
					n.parentNode.appendChild(error);
				}
				if (error.textContent !== message) error.textContent = message;
				const described = (n.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean).filter(v => v !== id);
				described.push(id); n.setAttribute('aria-describedby', described.join(' '));
			} else {
				if (error) error.remove();
				const described = (n.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean).filter(v => v && v !== id);
				n.setAttribute('aria-describedby', described.join(' '));
			}
		}
		function focusInvalid(form) {
			const invalid = form.querySelector(':invalid');
			if (!invalid) return true;
			setValidity(invalid, invalid.validationMessage || t('请修正此字段。'), false);
			invalid.focus();
			return false;
		}
		const wants6 = role => {
			const mode = controls.mode6.value;
			return mode !== 'disabled' && (mode === role || (mode !== 'campus' && mode !== 'f50'));
		};
		function readForm() {
			const cfg = {};
			for (const [k,n] of Object.entries(controls)) {
				cfg[k] = n.type === 'checkbox' ? n.checked : n.type === 'number' ? Number(n.value) : n.value;
				if (n.disabled && n.type === 'number') cfg[k] = c[k];
			}
			return cfg;
		}
		function sync() {
			box.disabled = busy || actionInFlight || ro;
			root.setAttribute('aria-busy', busy || actionInFlight ? 'true' : 'false');
			dirtyBanner.hidden = !dirty;
			dirtyBanner.setAttribute('aria-hidden', dirty ? 'false' : 'true');
			const enabled = controls.enabled.checked;
			const balancing = [controls.mode4.value, controls.mode6.value].includes('balance');
			weights.hidden = ratio.hidden = !balancing;
			weights.setAttribute('aria-hidden', balancing ? 'false' : 'true');
			for (const role of ['campus','f50']) {
				const weight = controls[role + '_weight'], v6 = controls[role + '_v6'];
				weight.disabled = !balancing;
				weight.required = balancing;
				controls[role + '_iface'].required = enabled;
				v6.disabled = !wants6(role);
				v6.required = enabled && !v6.disabled;
			}
			const a = Number(controls.campus_weight.value), b = Number(controls.f50_weight.value);
			const pct = Math.round(100 * a / (a + b));
			ratio.textContent = controls.campus_weight.validity.valid && controls.f50_weight.validity.valid ?
				t('两条线路都在线时，预计新连接比例为校园网 %s、F50 %s。').replace('%s', pct + '%').replace('%s', (100 - pct) + '%') : t('权重应为 1 到 100 的整数。');
			pw.disabled = forget.checked;
			if (forget.checked) pw.value = '';
			const cfg = readForm();
			dirty = forget.checked || !!pw.value || Object.keys(cfg).some(k => cfg[k] !== c[k]);
			syncBeforeUnload();
			const changedTarget = ['username','campus_iface','portal_ip'].some(k => cfg[k] !== c[k]);
			setValidity(pw, c.has_password && changedTarget && !forget.checked && !pw.value ?
				t('更换账号、校园网接口或认证地址后，请重新输入密码或清除已保存的密码。') : '');
			setValidity(controls.f50_iface, enabled && cfg.f50_iface && cfg.f50_iface === cfg.campus_iface ?
				t('校园网与 F50 不能共用同一个接口。') : '');
			const used = [cfg.campus_iface, cfg.f50_iface];
			for (const v6 of [controls.campus_v6,controls.f50_v6]) {
				setValidity(v6, enabled && !v6.disabled && v6.value && used.includes(v6.value) ?
					t('每条启用的 IPv4 和 IPv6 上联都需要独立的逻辑接口。') : '');
				if (!v6.disabled) used.push(v6.value);
			}
			const interfacesReady = !!cfg.campus_iface && !!cfg.f50_iface && cfg.campus_iface !== cfg.f50_iface;
			loginButton.disabled = actionInFlight || dirty || !enabled || !interfacesReady || (cfg.mode4 === 'f50' && !wants6('campus'));
			const loginReason = actionInFlight ? t('认证请求进行中…') : dirty ? t('请先保存当前配置。') : !enabled ? t('请先启用双线路管理。') : !cfg.campus_iface || !cfg.f50_iface ? t('请先选择校园网和 F50 两条上联接口。') : !interfacesReady ? t('校园网和 F50 不能使用同一个接口。') : (cfg.mode4 === 'f50' && !wants6('campus')) ? t('当前只使用 F50。选择包含校园网的出口策略并保存后，才能手动认证。') : '';
			if (loginReason) { loginHint.textContent = loginReason; loginHint.removeAttribute('hidden'); } else { loginHint.textContent = ''; loginHint.setAttribute('hidden', 'true'); }
			undo.disabled = actionInFlight || !dirty;
			save.disabled = actionInFlight || (!dirty && !enabled);
			save.textContent = busy ? t('处理中…') : dirty || !enabled ? t('保存并应用') : t('重新应用');
		}
		undo.addEventListener('click', () => {
			if (busy) return;
			for (const [k,n] of Object.entries(controls)) {
				if (n.type === 'checkbox') n.checked = c[k];
				else n.value = c[k];
			}
			forget.checked = false; pw.value = '';
			sync(); notify(t('已撤销未保存的编辑。'),false);
		});
		controls.interval.required = controls.portal_ip.required = true;
		const changed = () => { notify('',false); sync(); };
		form.addEventListener('change', changed); form.addEventListener('input', changed);
		function requestAction(fn) {
			const n = revision;
			const worker = Promise.resolve().then(fn);
			worker.then(() => releaseAction(n), () => releaseAction(n));
			let timer;
			const timeout = new Promise((resolve, reject) => {
				timer = setTimeout(() => {
					const error = new Error('action request timeout');
					error.code = 'timeout';
					reject(error);
				}, ACTION_TIMEOUT_MS);
			});
			return Promise.race([worker, timeout]).finally(() => clearTimeout(timer));
		}
		function releaseAction(n) {
			if (!isLive(n)) return;
			actionInFlight = false;
			needsRefresh = true;
			sync();
			refreshWhenVisible();
		}
		loginButton.addEventListener('click', async () => {
			if (ro || busy || actionInFlight || loginButton.disabled) return;
			actionInFlight = true; busy = true; setActionPhase('authenticating'); loginButton.textContent = t('认证请求中…'); sync();
			const actionRevision = revision;
			try {
				const res = await requestAction(login);
				if (!isLive(actionRevision)) return;
				notify(res.message || t('请查看认证状态。'), !res.ok);
				busy = false; setActionPhase('idle'); sync();
			} catch (error) {
				if (!isLive(actionRevision)) return;
				if (isTimeout(error))
					notify(t('认证请求超时，结果未知。请刷新状态，不要立即重复认证。'), true);
				else notify(t('未收到认证请求的结果，请先核对状态。'), true);
				setActionPhase('unknown');
			} finally {
				if (!isLive(actionRevision)) return;
				loginButton.textContent = t('立即检查并认证'); busy = false; sync();
			}
		});
		form.addEventListener('submit', async e => {
			e.preventDefault(); if (busy || ro || actionInFlight || save.disabled) return;
			if (!focusInvalid(form)) return;
			const cfg = readForm();
			const action = forget.checked ? 'clear' : pw.value ? 'set' : 'keep';
			const disabling = (c.enabled === true || c.enabled === 1 || c.enabled === '1') && cfg.enabled === false;
			if (disabling && typeof window !== 'undefined' && typeof window.confirm === 'function' &&
				!window.confirm(t('关闭双线路管理后，当前上网出口会立即改变，可能造成短暂断线。确认继续吗？'))) {
				notify(t('已取消关闭双线路管理。'), false);
				return;
			}
			actionInFlight = true; busy = true; setActionPhase('applying'); sync();
			const actionRevision = revision;
			try {
				const res = await requestAction(() => applyConfig(cfg, action, pw.value, savedRevision));
				if (!isLive(actionRevision)) return;
				if (res && typeof res.revision === 'string') savedRevision = res.revision;
				if (!res || !res.ok) { setActionPhase('failed'); notify((res && res.message) || t('保存失败，未确认应用。'),true); return; }
				if (action !== 'keep') c.has_password = action === 'set';
				Object.assign(c,cfg); pw.value = ''; forget.checked = false; dirty = false;
				pw.placeholder = c.has_password ? t('已保存；留空不修改') : t('未设置');
				verificationPending = true;
				setActionPhase('verifying');
				notify(t('配置已提交，正在验证状态…'),false); busy = false; sync();
				refresh(true);
			} catch (error) {
				if (!isLive(actionRevision)) return;
				verificationPending = false;
				setActionPhase('unknown');
				if (isTimeout(error))
					notify(t('保存并应用请求超时，结果未知。请点击“刷新状态”验证，或重试应用。'), true);
				else notify(t('未收到路由器确认；请刷新页面核对设置，或重试应用。'), true);
			}
			finally {
				if (!isLive(actionRevision)) return;
				busy = false; sync();
			}
		});
		sync();
		addPoll();
		return root;
	}
});
