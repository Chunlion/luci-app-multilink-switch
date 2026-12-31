'use strict';
'require view';
'require rpc';
'require poll';

const api = (method, params) => rpc.declare({
	object: 'campus-dualwan', method: method, params: params || [], reject: true
});
const getConfig = api('get'), getStatus = api('status'), getProbe = api('probe'), getDevices = api('devices');
const applyConfig = api('apply', ['config', 'password_action', 'password', 'revision']), login = api('login');
const STATUS_TIMEOUT_MS = 8000, PROBE_TIMEOUT_MS = 30000, ACTION_TIMEOUT_MS = 15000,
	VERIFY_RETRY_MS = 2000, VERIFY_RETRIES = 3, PROBE_REFRESH_MS = 15 * 60 * 1000;
const VIEW_ASSET_VERSION = '0.1.0-r24';
const DEFAULT_LINE_NAMES = {campus:'校园网', f50:'F50'};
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

function lineText(message, names) {
	return String(message).replace(/线路 A/g, () => names.campus).replace(/线路 B/g, () => names.f50);
}
function isMac(value) {
	return typeof value === 'string' && /^[0-9a-f]{2}(?::[0-9a-f]{2}){5}$/i.test(value);
}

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
	if (!text || /未知|暂无数据/.test(text)) return 'unknown';
	if (/规则异常|接口身份异常|隔离|未连接|外网检测未通过|保护状态未确认/.test(text)) return 'error';
	if (/待查询|待更新|未检测|未启用|未托管|未选择|未获取|缺少|未就绪|等待|正在检测|不可用|尚未/.test(text)) return 'pending';
	return 'ok';
}
function probeTone(item) {
	if (!item || !item.status) return 'unknown';
	if (item.status === 'online') return 'ok';
	if (item.status === 'offline') return 'error';
	return 'pending';
}

return view.extend({
	load() {
		const canManage = L.hasViewPermission() === true;
		return Promise.all([canManage ? withTimeout(getConfig(), STATUS_TIMEOUT_MS).catch(error => ({__timedOut: isTimeout(error)})) : null,
			withTimeout(getStatus(), STATUS_TIMEOUT_MS).catch(() => null),
			canManage ? withTimeout(getDevices(), STATUS_TIMEOUT_MS).catch(() => null) : null]);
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
		const c = ro ? {} : Object.assign({campus_name:DEFAULT_LINE_NAMES.campus, f50_name:DEFAULT_LINE_NAMES.f50, device_rules:[]}, loaded.config);
		const lineNames = {campus:c.campus_name || DEFAULT_LINE_NAMES.campus, f50:c.f50_name || DEFAULT_LINE_NAMES.f50};
		const names = ro ? [] : loaded.interfaces.filter(s => typeof s === 'string');
		let deviceData = data[2];
		let deviceCatalog = !ro && deviceData && Array.isArray(deviceData.devices) ? deviceData.devices.filter(d => d && isMac(d.mac) && typeof d.ip === 'string' && typeof d.name === 'string') : [];
		const savedDeviceRules = !ro && Array.isArray(c.device_rules) ? c.device_rules.filter(r => r && (isMac(r.mac) || typeof r.ip === 'string') && (r.line === 'campus' || r.line === 'f50')) : [];
		const modes = [
			['campus', lineText(t('仅使用线路 A'), lineNames)], ['f50', lineText(t('仅使用线路 B'), lineNames)],
			['campus_first', lineText(t('线路 A 优先，断线切到线路 B'), lineNames)], ['f50_first', lineText(t('线路 B 优先，断线切到线路 A'), lineNames)],
			['balance', t('按权重分配新连接')]
		];
		const controls = {}, states = {};
		let busy = false, actionInFlight = false, dirty = false, revision = 0, savedRevision = loaded && loaded.revision;
		let verificationPending = false, applyResultUnknown = false, actionPhase = 'idle';
		const refreshButton = el('button',{class:'cbi-button cbi-button-neutral',type:'button'},t('刷新状态'));
		const probeButton = el('button',{class:'cbi-button cbi-button-action',type:'button'},t('测试线路延迟'));
		const onboarding = el('details', {class:'cdw-onboarding'},
			el('summary', {}, el('span',{},t('首次启用前请检查')), el('span',{class:'cdw-chevron','aria-hidden':'true'},'⌄')),
			el('ul', {},
				el('li', {}, t('请保持从 LAN/Wi-Fi 管理路由器，首次不要走待切换的 WAN。')),
				el('li', {}, t('在“网络 → 接口”确认两条线路对应不同的逻辑接口，且不要选择 LAN。')),
				el('li', {}, t('先启用单线路并确认状态，再切换到主备或均衡。')),
				el('li', {}, t('IPv6 双线需事先具备 NAT66 和各自默认路由，插件不会代开。'))));
		const stylesheet = el('link', {rel:'stylesheet', href:L.resource('view/campus-dualwan.css', '?v=' + VIEW_ASSET_VERSION)});
		document.head.appendChild(stylesheet);
		const root = el('div', {'class':'cdw', 'data-cdw-action-phase': actionPhase},
			el('header', {class:'cdw-header'},
				el('div', {class:'cdw-intro'},
				el('h1', {}, t('多设备自由切换')),
				el('p', {class:'cdw-lead'}, t('设备始终连接同一个 Wi-Fi。页面只切换上网出口，不会更改 Wi-Fi 名称和密码。'))),
				el('div',{class:'cdw-actions'},refreshButton,probeButton)),
			onboarding);
		const statusLine = el('p', {class:'cdw-note', role:'status', 'aria-live':'polite', 'aria-atomic':'true'});
		const statusText = el('span', {}), statusMeta = el('small', {'class':'cdw-status-meta'});
		statusLine.appendChild(statusText); statusLine.appendChild(statusMeta);
		const note = el('p', {id:'cdw-message', role:'status', 'aria-live':'polite', 'aria-atomic':'true', tabindex:'-1', class:'cdw-msg'});
		const dirtyBanner = el('div', {id:'cdw-dirty-banner', class:'cdw-dirty', role:'status', 'aria-live':'polite', 'aria-atomic':'true', hidden:'true'},
			t('有未保存的更改。请保存并应用，或撤销修改后再离开此页面。'));
		const strategyGrid = el('div', {class:'cdw-strategy-grid'}), strategyCards = {}, statusCards = {};
		for (const [k,label] of [['v4','IPv4 出口策略'],['v6','IPv6 出口策略']]) {
			states[k] = el('strong', {class:'cdw-policy-value'}, t('待更新'));
			const meta = el('small', {class:'cdw-card-meta'}, t('等待读取'));
			strategyCards[k] = el('div', {class:'cdw-policy-card', 'data-state':'unknown'},
				el('span', {class:'cdw-card-label'}, t(label)), states[k], meta);
			strategyCards[k].meta = meta; strategyGrid.appendChild(strategyCards[k]); statusCards[k] = strategyCards[k];
		}
		states.auth = el('span',{class:'cdw-badge','data-state':'unknown'},t('待更新')); statusCards.auth = states.auth;
		const probeMeta = el('p',{class:'cdw-note cdw-probe-meta',role:'status','aria-live':'polite'},t('页面打开后自动测试，每 15 分钟更新一次。'));
		const quotaSummary = el('p',{class:'cdw-note cdw-boundary',role:'status','aria-live':'polite'},t('流量限额状态等待读取。'));
		const lineGrid = el('div',{class:'cdw-line-grid'}), lineCards = {}, probeCards = {};
		function metric(role, family, label) {
			const value = el('strong',{class:'cdw-latency-value'},t('待更新'));
			const status = el('span',{class:'cdw-metric-status','data-state':'unknown'},t('等待测试'));
			const ip = el('small',{class:'cdw-exit-ip'},t('出口地址：待更新'));
			const card = el('div',{class:'cdw-metric','data-state':'unknown'},
				el('div',{class:'cdw-metric-head'},el('span',{},t(label)),status),value,ip);
			probeCards[role + '_' + family] = {card,value,ip,status}; return card;
		}
		function lineCard(role, label, auth) {
			const badge = el('span',{class:'cdw-badge','data-state':'unknown'},t('待更新'));
			const badges = el('div',{class:'cdw-line-badges'},badge);
			if (auth) badges.appendChild(states.auth);
			const card = el('article',{class:'cdw-line-card','data-state':'unknown'},
				el('div',{class:'cdw-line-card-head'},el('div',{},el('h3',{},t(label)),el('p',{class:'cdw-line-caption'},t('最近一次线路检查结果'))),badges),
				el('div',{class:'cdw-metric-grid'},metric(role,'ipv4',label + ' IPv4'),metric(role,'ipv6',label + ' IPv6')));
			states[role] = badge; lineCards[role] = {card,badge}; statusCards[role] = card; lineGrid.appendChild(card);
		}
		lineCard('campus',lineNames.campus,true); lineCard('f50',lineNames.f50,false);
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
				announceStatus(s && s.error ? t('状态读取失败：') + s.error : t('状态暂时无法读取，请刷新页面后再试。'));
				statusMeta.textContent = '';
				Object.keys(statusCards).forEach(k => {
					states[k].textContent = t('暂无数据');
					states[k].setAttribute('data-state', 'unknown');
					statusCards[k].setAttribute('data-state', 'unknown');
				});
				Object.values(lineCards).forEach(({badge}) => { badge.textContent=t('暂无数据'); badge.setAttribute('data-state','unknown'); });
				if (verificationPending) {
					if (verificationAttempts < VERIFY_RETRIES) {
						setActionPhase('verifying');
						notify(t('网络正在切换，暂时无法读取状态。请保持连接，系统会自动重试。'), false);
						retryVerification();
					} else {
						verificationPending = false;
						setActionPhase('unknown');
						notify(t(applyResultUnknown ? '网络切换结果仍未确认。请稍后点击“刷新状态”核对设置，不要重复应用。' : '配置已提交，但状态仍未恢复。请稍后点击“刷新状态”，不要重复应用。'), true);
					}
				}
				return;
			}
			for (const k of ['v4','v6','auth','campus','f50']) {
				const value = typeof s[k] === 'string' && lineText(s[k], lineNames) || t('暂无数据');
				states[k].textContent = value;
				states[k].setAttribute('data-state', stateTone(value));
				statusCards[k].setAttribute('data-state', stateTone(value));
				if (lineCards[k]) lineCards[k].badge.textContent = value;
			}
			announceStatus(typeof s.detail === 'string' && lineText(s.detail, lineNames) || t('状态已更新，单个连接的实际出口请查看线路诊断。'));
			statusMeta.textContent = [s.checked && lineText(t(' · 上次线路 A 检测 '), lineNames) + s.checked,s.updated && t(' · 本页状态读取 ') + s.updated]
				.filter(v => typeof v === 'string' && v).join('');
			const strategyMeta = typeof s.detail === 'string' && lineText(s.detail, lineNames) || t('已应用 · 仅管理 LAN 转发的新连接');
			for (const k of ['v4','v6']) strategyCards[k].meta.textContent = strategyMeta + (s.updated ? t(' · 读取时间 · ') + s.updated : '');
			if (verificationPending) {
				const resultUnknown = applyResultUnknown;
				verificationPending = false;
				applyResultUnknown = false;
				verificationAttempts = 0;
				if (verificationTimer) { clearTimeout(verificationTimer); verificationTimer = null; }
				if (resultUnknown) {
					setActionPhase('unknown');
					notify(t('网络已恢复，但保存结果仍未确认。请点击“刷新状态”核对设置。'), true);
				} else {
					setActionPhase('success');
					notify(t('已收到应用确认，状态刷新成功。'), false);
				}
			}
			const q = s.quota;
			if (!q) quotaSummary.textContent = t('流量限额状态等待读取。');
			else if (q.campus_status === '状态无效' || q.f50_status === '状态无效')
				quotaSummary.textContent = t('流量限额状态无效，已暂停自动限额切换。请检查路由器上的限额状态文件。');
			else quotaSummary.textContent = lineText(t('%s（路由器本地日期）线路 A 已用 %s / %s MiB，线路 B 已用 %s / %s MiB。线路 A：%s，线路 B：%s。'), lineNames)
				.replace('%s', q.date || t('今日')).replace('%s', q.campus_used_mb || '0')
				.replace('%s', q.campus_limit_mb === '0' ? t('不限额') : (q.campus_limit_mb || '0'))
				.replace('%s', q.f50_used_mb || '0').replace('%s', q.f50_limit_mb === '0' ? t('不限额') : (q.f50_limit_mb || '0'))
				.replace('%s', q.campus_status || t('未知')).replace('%s', q.f50_status || t('未知')) +
				(typeof q.month_used_mb === 'string' ? ' ' + lineText(t('本月累计 %s MiB / 上限 %s MiB，%s。统计方向：%s。'), lineNames)
					.replace('%s', q.month_used_mb).replace('%s', q.month_cap_mb === '0' ? t('不限额') : (q.month_cap_mb || '0'))
					.replace('%s', q.month_status || t('累计中')).replace('%s', q.direction === 'rxtx' ? t('收发合计') : t('仅下行')) : '');
		}
		function showProbe(p) {
			if (!p || p.ok === false) {
				probeMeta.textContent = p && p.error ? t('线路测试失败：') + p.error : t('线路测试失败，请稍后再试。');
				Object.values(probeCards).forEach(({card,value,ip,status}) => { value.textContent=t('暂无数据'); value.removeAttribute('data-latency'); ip.textContent=t('出口地址：暂无数据'); status.textContent=t('暂不可用'); status.setAttribute('data-state','unknown'); card.setAttribute('data-state','unknown'); });
				return;
			}
			for (const [key, role, family] of [['campus_ipv4','campus','ipv4'],['campus_ipv6','campus','ipv6'],['f50_ipv4','f50','ipv4'],['f50_ipv6','f50','ipv6']]) {
				const item = p[role] && p[role][family], out = probeCards[key];
				out.ip.textContent = t('出口地址：') + (item && item.exit_ip ? item.exit_ip : t('暂无地址'));
				out.status.textContent = item && item.status ? t(item.status === 'online' ? '在线' : item.status) : t('待更新');
				out.status.setAttribute('data-state', probeTone(item));
				out.value.removeAttribute('data-latency');
				if (!item || item.status !== 'online' || typeof item.latency_ms !== 'number') {
					out.value.textContent = item && item.status ? t(item.status) : t('待更新');
					out.card.setAttribute('data-state', probeTone(item) === 'error' ? 'error' : 'pending'); continue;
				}
				out.value.textContent = item.latency_ms + ' ms';
				out.value.setAttribute('data-latency', item.latency_ms < 50 ? 'fast' : item.latency_ms > 150 ? 'slow' : 'normal');
				out.card.setAttribute('data-state','ok');
			}
			probeMeta.textContent = t('线路测试完成 · ') + (p.measured_at || t('时间未知')) + t(' · 每 15 分钟自动更新');
		}
		let refreshPending = false, pendingRefresh = null, needsRefresh = false;
		let disposed = false, pollEntry = null, seenConnected = false, probePending = false, probeNeedsRefresh = false, probeTimer = null;
		let verificationTimer = null, verificationAttempts = 0;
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
			if (probeTimer) { clearInterval(probeTimer); probeTimer = null; }
			if (verificationTimer) { clearTimeout(verificationTimer); verificationTimer = null; }
			if (stylesheet.parentNode) stylesheet.parentNode.removeChild(stylesheet);
			if (activeCleanup === cleanup) activeCleanup = null;
		};
		async function refreshProbe(manual) {
			if (disposed || isDetached()) { cleanup(); return; }
			if (typeof document !== 'undefined' && document.hidden) { probeNeedsRefresh = true; return; }
			if (probePending) return;
			probePending = true; probeNeedsRefresh = false;
			if (manual) { probeButton.disabled = true; probeButton.textContent = t('测试中…'); }
			probeMeta.textContent = t('正在测试两条线路，请稍候。');
			try { showProbe(await withTimeout(getProbe(), PROBE_TIMEOUT_MS)); }
			catch (error) { showProbe({ok:false,error:isTimeout(error) ? t('线路测试超时。') : t('没有收到线路测试结果。')}); }
			finally {
				probePending = false;
				if (!disposed && manual) {
					probeButton.disabled = busy || actionInFlight;
					probeButton.textContent = t('测试线路延迟');
				}
			}
		}
		// A route switch can drop the management request while the backend keeps applying.
		function retryVerification() {
			if (disposed || !verificationPending || verificationAttempts >= VERIFY_RETRIES) return;
			if (verificationTimer) clearTimeout(verificationTimer);
			verificationAttempts += 1;
			verificationTimer = setTimeout(() => {
				verificationTimer = null;
				refreshWhenVisible();
			}, VERIFY_RETRY_MS);
		}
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
					refreshButton.disabled = busy || actionInFlight;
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
		onVisibilityChange = () => { refreshWhenVisible(); if (!document.hidden && probeNeedsRefresh) refreshProbe(false); };
		onFocus = () => refreshWhenVisible();
		document.addEventListener('visibilitychange', onVisibilityChange);
		window.addEventListener('focus', onFocus);
		activeCleanup = cleanup;
		refreshButton.addEventListener('click', () => refresh());
		probeButton.addEventListener('click', () => { if (!probeButton.disabled) refreshProbe(true); });
		show(data[1]);
		root.appendChild(block(t('当前线路状态'),
			el('p',{class:'cdw-section-intro'},t('这里集中显示当前安装的出口策略、两条线路状态、延迟和公网出口地址。')),
			strategyGrid,
			el('div',{class:'cdw-status-row'},statusLine,statusMeta),
			lineGrid,
			probeMeta,
			el('details',{class:'cdw-explanation'},el('summary',{},t('查看策略与测试说明'),el('span',{class:'cdw-chevron','aria-hidden':'true'},'⌄')),
				el('p',{},t('页面显示已安装的策略和最近一次线路检查结果，单个连接的实际出口请查看线路诊断。读取暂时失败时，刷新页面或重新测试线路即可。')),
				el('p',{},t('延迟测试只负责展示结果，不会改变主备或均衡规则。主备只为新连接选择可用线路，均衡按权重分配新连接。')))));
		probeTimer = setInterval(() => refreshProbe(false), PROBE_REFRESH_MS);
		refreshProbe(false);
		if (ro) { root.appendChild(el('p',{class:'cdw-readonly-note'},t('当前账号只能查看状态。'))); addPoll(); return root; }
		const form = el('form', {autocomplete:'off'});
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
		controls.quota_direction = sel('quota_direction',[['rx',t('仅统计下行（RX）')],['rxtx',t('收发合计（RX+TX）')]],c.quota_direction || 'rx');
		controls.quota_month_free_mb = input('quota_month_free_mb','number', c.quota_month_free_mb ?? 204800, {min:'0',max:'1048576',step:'1'});
		controls.quota_month_cap_mb = input('quota_month_cap_mb','number', c.quota_month_cap_mb ?? 409600, {min:'0',max:'1048576',step:'1'});
		controls.flush_conntrack_on_switch = input('flush_conntrack_on_switch','checkbox', c.flush_conntrack_on_switch !== false);
		controls.dns_failover = input('dns_failover','checkbox', c.dns_failover !== false);
		controls.down_threshold = input('down_threshold','number', c.down_threshold || 3, {min:'1',max:'10',step:'1'});
		controls.up_threshold = input('up_threshold','number', c.up_threshold || 2, {min:'1',max:'10',step:'1'});
		controls.min_hold_sec = input('min_hold_sec','number', c.min_hold_sec ?? 60, {min:'0',max:'86400',step:'1'});
		controls.campus_allow_nets = input('campus_allow_nets','text', c.campus_allow_nets ?? '172.18.3.3/32', {maxlength:'512',autocomplete:'off'});
		controls.campus_quiet_hours = input('campus_quiet_hours','checkbox', c.campus_quiet_hours === true);
		controls.quiet_days = input('quiet_days','text', c.quiet_days ?? '0-4', {maxlength:'32',pattern:'[0-6](-[0-6])?(,[0-6](-[0-6])?)*',autocomplete:'off'});
		controls.quiet_start = input('quiet_start','time', c.quiet_start ?? '23:00');
		controls.quiet_end = input('quiet_end','time', c.quiet_end ?? '06:00');
		controls.dual_stack_link = input('dual_stack_link','checkbox', c.dual_stack_link !== false);
		const ratio = el('p',{class:'cdw-note cdw-ratio'});
		const weights = el('div',{class:'cdw-grid'},
			field(lineText(t('线路 A 权重'), lineNames), controls.campus_weight), field(lineText(t('线路 B 权重'), lineNames), controls.f50_weight));
		const toggleRow = (n,title) => el('label',{class:'cdw-toggle', for:n.id},n,
			el('span',{class:'cdw-switch','aria-hidden':'true'}),el('span',{class:'cdw-toggle-label'},title));
		const box = el('fieldset', {class:'cdw-box', 'aria-labelledby':'cdw-settings-title'},
			el('div',{class:'cdw-box-head'},
				el('h2',{class:'cdw-legend',id:'cdw-settings-title'},t('双线路管理设置')),
				toggleRow(controls.enabled,t('启用双线路管理'))));
		box.appendChild(block(t('出口策略'),
			el('p',{class:'cdw-section-intro'},t('选择 IPv4 和 IPv6 的出口方式。')),
			el('div',{class:'cdw-grid'},
				field(t('IPv4 出口'),controls.mode4), field(t('IPv6 出口'),controls.mode6)),
			weights, ratio,
			el('details',{class:'cdw-inline-help'},el('summary',{},t('查看出口策略说明'),el('span',{class:'cdw-chevron','aria-hidden':'true'},'⌄')),
				el('p',{},t('固定模式只使用选中的线路。优先模式只为新连接切换到备用线路，均衡模式按权重分配新连接。已有连接不会迁移，切换公网地址后可能需要重新连接。')))));
		box.appendChild(block(t('每日流量限额'),
			toggleRow(controls.quota_auto_switch,t('达到限额后切换新连接')),
			el('div',{class:'cdw-grid'},field(lineText(t('线路 A 额度（MiB/日，0 不限）'), lineNames),controls.campus_quota_mb),field(lineText(t('线路 B 额度（MiB/日，0 不限）'), lineNames),controls.f50_quota_mb)),
			quotaSummary,
			el('details',{class:'cdw-inline-help'},el('summary',{},t('查看限额说明'),el('span',{class:'cdw-chevron','aria-hidden':'true'},'⌄')),
				el('p',{},t('限额按路由器本地日期统计每条线路的流量，默认只计下行。达到额度后只影响新连接，已有连接继续保持。要自动切换到另一条线路，请使用主备或均衡模式。')))));
		const protection = el('details',{class:'cdw-protection'},
			el('summary',{},t('月度流量与切换保护'),el('span',{class:'cdw-chevron','aria-hidden':'true'},'⌄')),
			el('div',{class:'cdw-grid'},field(t('流量统计方向'),controls.quota_direction),field(t('月度免计额度（MiB）'),controls.quota_month_free_mb),field(t('月度上限（MiB，0 不限）'),controls.quota_month_cap_mb)),
			toggleRow(controls.flush_conntrack_on_switch,t('切换时按出口选择性清理旧连接')),
			toggleRow(controls.dns_failover,t('启用双线 DNS 容灾')),
			el('div',{class:'cdw-grid'},field(t('连续失败后判定离线'),controls.down_threshold),field(t('连续成功后判定恢复'),controls.up_threshold),field(t('状态最短保持（秒）'),controls.min_hold_sec)),
			field(t('校园网认证及校内放行网段（逗号分隔，可清空）'),controls.campus_allow_nets),
			el('p',{class:'cdw-note'},t('固定线路 B 时，请确认这里包含上方的认证服务器地址；清空后不再额外放行校内网段，认证请求仍绑定线路 A。')),
			el('details',{class:'cdw-inline-help'},el('summary',{},t('查看切换保护说明'),el('span',{class:'cdw-chevron','aria-hidden':'true'},'⌄')),
			el('p',{},t('默认只统计下行。切换或链路离线时只清理对应 mwan3 出口标记的连接，缺少 conntrack 工具会保留连接并在状态中提示。连续失败 3 次才下线、连续成功 2 次才恢复，Portal 会立即触发认证。Fake-IP 在 F50 不可用时快速失败，DNS 容灾按开关接管。清空校内网段后不再额外放行校内地址，认证请求仍由线路 A 单独绑定。F50 USB 网卡改名时会先自动重新绑定，无法确认身份时只隔离 F50 单侧。'))));
		box.appendChild(protection);
		box.appendChild(el('details',{class:'cdw-protection'},
			el('summary',{},t('宿舍作息与双栈联动'),el('span',{class:'cdw-chevron','aria-hidden':'true'},'⌄')),
			toggleRow(controls.campus_quiet_hours,t('启用校园网静音/宵禁时段')),
			el('div',{class:'cdw-grid'},field(t('星期范围（0=周日，逗号分隔）'),controls.quiet_days),
				field(t('开始时间'),controls.quiet_start),field(t('结束时间'),controls.quiet_end)),
			toggleRow(controls.dual_stack_link,t('校园网 IPv4 离线时同步切换 IPv6')),
			el('p',{class:'cdw-note'},t('静音时段只在系统时间可信时生效。进入时段会停止校园网认证并切换到 F50，离开时段立即清除退避并恢复认证。'))));
		box.appendChild(block(t('线路接口'), el('p',{class:'cdw-section-intro'},t('这里选择两条上联接口，请使用 WAN 或 USB 上联，不要选择 LAN。')),
			el('div',{class:'cdw-grid'},field(lineText(t('线路 A IPv4 接口'), lineNames),mkIf('campus_iface',lineText(t('选择线路 A 接口'), lineNames))),
				field(lineText(t('线路 B IPv4 接口'), lineNames),mkIf('f50_iface',t('选择 USB 上联接口'))),
				field(lineText(t('线路 A IPv6 接口'), lineNames),mkIf('campus_v6',t('未指定'))),
				field(lineText(t('线路 B IPv6 接口'), lineNames),mkIf('f50_v6',t('未指定')))),
			el('details',{class:'cdw-inline-help'},el('summary',{},t('查看 IPv6 接口说明'),el('span',{class:'cdw-chevron','aria-hidden':'true'},'⌄')),
				el('p',{},t('IPv6 需要上联提供可用地址和默认路由。主备与均衡还需要两条线路各自具备可用的 NAT66 或前缀配置，插件不会代为开启。')))));
		controls.campus_name = input('campus_name','text',lineNames.campus,{maxlength:'32',autocomplete:'off'});
		controls.f50_name = input('f50_name','text',lineNames.f50,{maxlength:'32',autocomplete:'off'});
		box.appendChild(el('details',{class:'cdw-inline-help cdw-name-settings'},
			el('summary',{},t('线路显示名称'),el('span',{class:'cdw-chevron','aria-hidden':'true'},'⌄')),
			el('p',{},t('低频设置。只影响本页面显示，不改变实际接口、出口策略或认证线路。')),
			el('div',{class:'cdw-grid'},field(lineText(t('线路 A 名称'), lineNames),controls.campus_name,t('留空恢复默认名称。')),field(lineText(t('线路 B 名称'), lineNames),controls.f50_name,t('留空恢复默认名称。')))));
		const deviceRows = [];
		let deviceByMac = {}, deviceByIp = {}, savedByMac = {}, savedByIp = {};
		const deviceList = el('div',{class:'cdw-device-rule-list'});
		const refreshDevicesButton = el('button',{class:'cbi-button cbi-button-neutral',type:'button'},t('刷新设备'));
		const deviceDetails = el('details',{class:'cdw-inline-help cdw-device-settings'},
			el('summary',{},t('按设备选择 IPv4 出口'),el('span',{class:'cdw-chevron','aria-hidden':'true'},'⌄')),
			el('p',{},t('规则按 Wi-Fi MAC 识别设备，设备更换 DHCP 地址后仍会跟随。设备列表合并 Wi-Fi、租约、静态主机和 LAN 邻居，在线状态仅作参考。')),
			refreshDevicesButton,
			deviceList);
		const deviceLineChoices = [['',t('跟随全局策略')],['campus',lineNames.campus],['f50',lineNames.f50]];
		function addDeviceRow(rule) {
			const legacyIp = !rule.mac;
			const savedMac = rule.mac ? rule.mac.toLowerCase() : '';
			const current = savedMac ? deviceByMac[savedMac] : deviceByIp[rule.ip];
			const mac = savedMac || (current && current.mac) || '';
			const ip = (current && current.ip) || rule.ip || '';
			const line = sel('device-line-' + deviceRows.length, deviceLineChoices, rule.line || '');
			const identity = mac || ip;
			const row = el('div',{class:'cdw-device-rule'},
				el('div',{class:'cdw-device-rule-head'},
					el('strong',{},current ? current.name : t('已保存设备')),
					el('small',{},(current ? (current.online ? t('当前在线 · ') : t('当前离线 · ')) + ip + ' · ' + mac : t('当前未连接 · ') + (mac || ip)))),
				field(t('IPv4 出口'),line));
			deviceRows.push({identity,mac,ip,line,legacyIp,initialLine:rule.line || ''});
			deviceList.appendChild(row);
		}
		function rebuildDeviceList(rules) {
			deviceByMac = {}; deviceByIp = {}; savedByMac = {}; savedByIp = {}; deviceRows.length = 0;
			while (deviceList.firstChild) deviceList.removeChild(deviceList.firstChild);
			for (const device of deviceCatalog) {
				const mac = device.mac.toLowerCase();
				if (!deviceByMac[mac]) deviceByMac[mac] = Object.assign({}, device, {mac});
				if (!deviceByIp[device.ip]) deviceByIp[device.ip] = deviceByMac[mac];
			}
			for (const rule of (rules || [])) {
				if (rule.mac && !savedByMac[rule.mac.toLowerCase()]) savedByMac[rule.mac.toLowerCase()] = rule;
				if (rule.ip && !savedByIp[rule.ip]) savedByIp[rule.ip] = rule;
				addDeviceRow(rule);
			}
			for (const device of deviceCatalog)
				if (!savedByMac[device.mac.toLowerCase()] && !savedByIp[device.ip]) addDeviceRow({mac:device.mac.toLowerCase(),ip:device.ip,name:device.name,line:''});
			if (!deviceRows.length) deviceList.appendChild(el('p',{class:'cdw-note'},deviceData && deviceData.ok === false ?
				t('暂时无法读取连接设备，请刷新设备重试。') : t('当前没有可识别的 LAN 设备。设备接入后刷新设备即可选择。')));
		}
		rebuildDeviceList(savedDeviceRules);
		refreshDevicesButton.addEventListener('click', async () => {
			if (busy || actionInFlight) return;
			const keep = readForm(); refreshDevicesButton.disabled = true;
			const result = await withTimeout(getDevices(), STATUS_TIMEOUT_MS).catch(() => null);
			if (result && Array.isArray(result.devices)) { deviceData = result; deviceCatalog = result.devices.filter(d => d && isMac(d.mac) && typeof d.ip === 'string' && typeof d.name === 'string'); rebuildDeviceList(keep.device_rules); notify(t('设备列表已刷新，未保存的规则已保留。'),false); }
			else notify(t('设备列表刷新失败，未保存的规则已保留。'),true);
			refreshDevicesButton.disabled = busy || actionInFlight; sync();
		});
		box.appendChild(deviceDetails);
		controls.portal_ip = input('portal_ip','text',c.portal_ip ?? '172.18.3.3',{maxlength:'15',inputmode:'decimal'});
		controls.username = input('username','text',c.username,{maxlength:'128',autocomplete:'off'});
		controls.interval = input('interval','number',c.interval ?? 15,{min:'5',max:'3600',step:'1'});
		const pw = input('password','password','',{maxlength:'256',autocomplete:'new-password',
			placeholder:c.has_password ? t('已保存；留空不修改') : t('未设置')});
		const forget = input('forget','checkbox',false);
		const loginHint = el('small', {id:'cdw-login-hint', class:'cdw-note', role:'status', 'aria-live':'polite', hidden:'true'});
		const loginButton = el('button', {class:'cbi-button cbi-button-action',type:'button'},t('立即检查并认证'));
		loginButton.setAttribute('aria-describedby', 'cdw-message cdw-login-hint');
		box.appendChild(block(t('线路 A 认证'),
			el('p',{class:'cdw-section-intro'},t('认证请求只使用线路 A 上联。')),
			toggleRow(controls.auto_login,t('会话过期后自动重新登录')),
			el('div',{class:'cdw-grid'}, field(t('认证服务器地址（IPv4）'),controls.portal_ip),
				field(t('检查间隔（秒）'),controls.interval), field(t('线路 A 账号'),controls.username),field(t('密码'),pw)),
			toggleRow(forget,t('清除已保存的密码')),
			el('details',{class:'cdw-inline-help'},el('summary',{},t('查看认证与密码说明'),el('span',{class:'cdw-chevron','aria-hidden':'true'},'⌄')),
				el('p',{},t('更换账号、认证地址或线路 A 接口时，请重新输入密码或清除旧密码。密码保存在路由器上，不会回显。线路 A HTTP 认证会明文传输密码，请使用可信网络或 HTTPS 管理路由器。'))),loginHint,loginButton));
		const undo = el('button',{class:'cbi-button cbi-button-neutral',type:'button'},t('撤销修改'));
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
			const details = invalid.closest && invalid.closest('details');
			if (details) details.open = true;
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
			cfg.device_rules = deviceRows.filter(row => row.line.value).map(row => {
				// Keep an untouched legacy IP rule readable. Once its line is
				// changed, or for every new selection, persist the stable MAC.
				const identity = row.legacyIp && row.line.value === row.initialLine ? {ip:row.ip} : row.mac ? {mac:row.mac} : {ip:row.ip};
				return Object.assign(identity, {line:row.line.value});
			});
			return cfg;
		}
		function sameConfigValue(key, value, saved) {
			return key === 'device_rules' ? JSON.stringify(value || []) === JSON.stringify(saved || []) : value === saved;
		}
		function sync() {
			const actionBusy = busy || actionInFlight;
			box.disabled = actionBusy || ro;
			box.setAttribute('aria-disabled', box.disabled ? 'true' : 'false');
			root.setAttribute('aria-busy', actionBusy ? 'true' : 'false');
			refreshButton.disabled = actionBusy || refreshPending;
			probeButton.disabled = actionBusy || probePending;
			refreshDevicesButton.disabled = actionBusy;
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
				lineText(t('两条线路都在线时，预计新连接比例为线路 A %s、线路 B %s。'), lineNames).replace('%s', pct + '%').replace('%s', (100 - pct) + '%') : t('权重应为 1 到 100 的整数。');
			pw.disabled = forget.checked;
			if (forget.checked) pw.value = '';
			const cfg = readForm();
			dirty = forget.checked || !!pw.value || Object.keys(cfg).some(k => !sameConfigValue(k,cfg[k],c[k]));
			syncBeforeUnload();
			const changedTarget = ['username','campus_iface','portal_ip'].some(k => cfg[k] !== c[k]);
			setValidity(pw, c.has_password && changedTarget && !forget.checked && !pw.value ?
				t('更换账号、线路 A 接口或认证地址后，请重新输入密码或清除已保存的密码。') : '');
			setValidity(controls.f50_iface, enabled && cfg.f50_iface && cfg.f50_iface === cfg.campus_iface ?
				t('两条线路不能共用同一个接口。') : '');
			const used = [cfg.campus_iface, cfg.f50_iface];
			for (const v6 of [controls.campus_v6,controls.f50_v6]) {
				setValidity(v6, enabled && !v6.disabled && v6.value && used.includes(v6.value) ?
					t('每条启用的 IPv4 和 IPv6 上联都需要独立的逻辑接口。') : '');
				if (!v6.disabled) used.push(v6.value);
			}
			const interfacesReady = !!cfg.campus_iface && !!cfg.f50_iface && cfg.campus_iface !== cfg.f50_iface;
			const deviceUsesCampus = Array.isArray(cfg.device_rules) && cfg.device_rules.some(rule => rule && rule.line === 'campus');
			loginButton.disabled = actionBusy || verificationPending || dirty || !enabled || !interfacesReady || (cfg.mode4 === 'f50' && !wants6('campus') && !deviceUsesCampus);
			const loginReason = actionBusy ? t('认证请求进行中…') : verificationPending ? t('正在确认网络切换结果，请稍候。') : dirty ? t('请先保存当前配置。') : !enabled ? t('请先启用双线路管理。') : !cfg.campus_iface || !cfg.f50_iface ? t('请先选择线路 A 和线路 B 两条上联接口。') : !interfacesReady ? t('线路 A 和线路 B 不能使用同一个接口。') : (cfg.mode4 === 'f50' && !wants6('campus') && !deviceUsesCampus) ? t('当前只使用线路 B。选择包含线路 A 的出口策略，或为设备指定线路 A，再保存后才能手动认证。') : '';
			if (loginReason) { loginHint.textContent = loginReason; loginHint.removeAttribute('hidden'); } else { loginHint.textContent = ''; loginHint.setAttribute('hidden', 'true'); }
			undo.disabled = actionBusy || verificationPending || !dirty;
			save.disabled = actionBusy || verificationPending || (!dirty && !enabled);
			save.textContent = busy ? t('正在应用…') : dirty || !enabled ? t('保存并应用') : t('重新应用');
		}
		undo.addEventListener('click', () => {
			if (busy) return;
			for (const [k,n] of Object.entries(controls)) {
				if (n.type === 'checkbox') n.checked = c[k];
				else n.value = c[k];
			}
			for (const row of deviceRows) row.line.value = row.initialLine;
			forget.checked = false; pw.value = '';
			sync(); notify(t('已撤销未保存的修改。'),false);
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
				Object.assign(c,cfg); deviceRows.forEach(row => { row.initialLine = row.line.value; }); pw.value = ''; forget.checked = false; dirty = false;
				pw.placeholder = c.has_password ? t('已保存；留空不修改') : t('未设置');
				verificationPending = true;
				applyResultUnknown = false;
				verificationAttempts = 0;
				setActionPhase('verifying');
				notify(t('配置已提交，正在验证状态…'),false); busy = false; sync();
				refresh(true);
			} catch (error) {
				if (!isLive(actionRevision)) return;
				verificationPending = true;
				applyResultUnknown = true;
				verificationAttempts = 0;
				setActionPhase('verifying');
				if (isTimeout(error))
					notify(t('网络正在切换，暂时无法确认结果。请保持连接，系统会自动重试，不要重复应用。'), false);
				else notify(t('网络正在切换，暂时未收到路由器确认。请保持连接，系统会自动重试，不要重复应用。'), false);
				retryVerification();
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
