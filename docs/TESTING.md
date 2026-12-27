# 验证范围

自动测试使用虚构账号、接口和认证表单，不连接真实校园网或读取用户凭据。固件 SDK 构建、程序模拟测试不能替代 R3G 实机验证。

## GitHub Actions supply-chain pinning

The build workflow pins `actions/checkout`, `actions/cache`, and `actions/upload-artifact` to immutable commit SHAs rather than moving `v4` tags. This keeps CI behavior auditable and prevents a tag change from silently changing the build environment. Update a pin only after reviewing the action release and confirming both SDK matrix jobs pass.

## 自动、可选与现场验证边界

默认 GitHub Actions 会在 24.10.7 和 25.12.2 SDK 矩阵中运行 Python 合同/事务测试、shell/JavaScript 语法检查和两套 SDK 打包校验。部署目录中无扩展名的 shell 入口会按路径和 shebang 白名单执行 `bash -n`；rpcd 的 ucode 入口只在 runner 提供实际 `ucode` 编译器时做 ucode 语法检查，否则明确报告 **skipped**，不会交给 `node --check`。CI 还会显式调用 `tests/r3g_rpc_smoke.sh`；没有一次性 R3G rootfs 与可信静态 qemu-mipsel 时，入口会明确输出 **skipped** 并成功退出，而不是伪装成通过。配置 `CDW_R3G_ROOTFS` 和 `CDW_STATIC_QEMU_MIPSEL`（或直接传入两个路径）后才会执行 MIPS 用户态检查。

浏览器、ubus 和 Linux 网络命名空间测试属于可选验证，需要额外的 rootfs、Chromium/Playwright 或内核工具，未配置时按测试脚本的 skip 规则处理。它们与 SDK 构建、程序模拟一样，不能替代 R3G/F50 真实硬件和校园门户的现场验收；现场清单见下文。


## 当前自动测试

每个 GitHub Actions SDK 矩阵 job 都运行 `scripts/ci-test-summary.py`，从当前 checkout 动态发现并执行 `test_*.py` 与 `review_*.py`。日志会输出 `UNIT_TEST_SUITE`、`UNIT_TEST_SUMMARY`（`run`、`passed`、`skipped`、`failures`、`errors`）、每个 `UNIT_TEST_SKIP` 的 JSON 原因，以及可识别环境缺口的 `UNIT_TEST_OPTIONAL_CAPABILITY` 分类；`passed` 明确扣除 skip、失败和错误，不会把可选环境缺失算作通过。shell/JavaScript 脚本由同一步执行并输出 `SCRIPT_TEST_SUMMARY`，ucode 编译器与 R3G MIPS smoke 则输出 `OPTIONAL_CAPABILITY` 的 `executed` 或 `skipped` 状态。

测试集合会随每一轮新增用例变化，本文不硬编码旧 run ID 或测试数量；以目标提交对应的 Actions job summary 为准。默认测试使用虚构账号、接口、认证表单和隔离模拟服务，不连接真实校园网、F50 或 R3G。任何可选环境缺失都应按测试脚本明确标为 **skipped**，不能把跳过当成通过。

`tests/test_watchdog_invariants.py` 另外登记一个尚未满足的安全契约：同一代次的自有残留优先级规则必须能安全恢复。USB `l3_device` 身份变化已经提升为普通通过契约：watchdog 只在仍拥有保护表时用一次 nft 事务替换为 forwarding `policy drop` 隔离表，外部表绝不触碰，并在显式重新应用后清除标记。直接禁用后启动恢复托管状态、postcheck 漂移时禁止认证也都是普通通过契约。剩余 gap 使用 `unittest.expectedFailure`，只记录当前缺口，不修改运行时代码。`UNIT_TEST_SUMMARY` 会同时输出 `expected_failures` 与 `unexpected_successes`；预期失败不算 CI 失败，但一旦运行时改动令剩余契约意外通过，`unexpected_successes` 会使 CI 失败，提醒维护者把该用例审查后提升为普通通过测试。外部 1350 优先级规则的保护测试不是 expected failure，必须始终正常通过。

```sh
python3 scripts/ci-test-summary.py
```

tests/test_lifecycle.py 覆盖 IPK prerm 与 APK pre-deinstall 的同一恢复路径、staging（IPKG_INSTROOT）保护、init 脚本缺失、还原失败及残留托管状态。它验证的是 shell 契约和模拟文件，不等同于在实际 opkg/apk 数据库上升级或卸载；现场仍应先禁用并确认恢复，再进行包操作。

可选完整测试需要 Linux、Python 3.12+、bubblewrap、可用的非特权用户及网络命名空间、iproute2、util-linux、curl、Playwright 和 Chromium。将 `OPENWRT_ROOTFS` 指向官方 x86/64 rootfs 解压后的绝对路径。建议分别使用 24.10.7 和 25.12.2。

```sh
OPENWRT_ROOTFS=/path/to/rootfs CDW_BROWSER_TESTS=1 CDW_UBUS_TESTS=1 CDW_NETNS_TESTS=1 \
  python3 scripts/ci-test-summary.py
```

- 控制器使用固件 ash、awk、cmp 和 BusyBox flock，模拟 netifd、mwan3 和系统命令，检查禁用、重复应用、接口选择、网段重叠、外部修改和失败回滚。
- 认证测试覆盖本地真实 HTTP 表单请求、跳转、异常页面及拒绝重试。完整测试命令中的认证助手默认使用宿主机 shell。
- RPC 测试在只读 rootfs 和一次性 UCI 目录中运行，覆盖真实 ubus 调用、过期编辑、密码不回显、写锁和超时回滚。浏览器测试在 320、360、1080 像素宽度下验证 LuCI 表单和只读界面。
- 内核转发测试在独立网络命名空间中创建 LAN、校园网和 F50，使用固件 nft、真实 veth 和 TCP 连接验证固定出口保护、私有网关例外、IPv6 阻断与禁用还原。路由固定指向测试网段，mwan3 和 iptables 为模拟服务，不能据此推断主备切换速度或均衡比例。

可选 MIPS 用户态验证入口为 `tests/r3g_rpc_smoke.sh ROOTFS STATIC_QEMU_MIPSEL`；在 CI 中也可设置 `CDW_R3G_ROOTFS` 和 `CDW_STATIC_QEMU_MIPSEL` 后直接运行。缺少这些路径时入口会输出 `skipped` 并退出 0。它仅对包含本插件的离线测试根文件系统执行；路由操作为模拟，ucode 和 UCI 使用固件程序。

[历史 ImmortalWrt 25.12.2 虚拟机验收](VM-TESTS.md)记录的是当时的代码与安装包，不代表本次修改经过相同的端到端验收。

## LuCI 前端状态与超时语义

- 首次读取设置或状态超时会明确显示“读取超时/状态读取失败”，卡片显示“未知”；这不代表校园网或 F50 已断网，先刷新并以线路诊断和路由器实际状态为准。
- “刷新状态”只读，不覆盖正在编辑的表单。页面隐藏、失焦或请求正在处理时刷新会排队，避免并发覆盖。
- 保存并应用、认证请求超过前端等待时间时，提示“结果未知”，页面不会立即自动重放可能已到达路由器的请求；先刷新确认已保存的设置或认证状态，再决定是否重试。
- 页面卸载会停止轮询和事件监听。浏览器静态/模拟测试只能验证页面契约、可访问性和并发保护，不能证明真实 LuCI、rpcd、ubus 或路由器网络可用。

## 验证矩阵

| 验证层级 | 可确认内容 | 不能替代 |
| --- | --- | --- |
| Python shell/ucode/JavaScript 合同与故障注入 | 配置事务、回滚、认证边界、生命周期和页面静态契约 | 固件真实命令行为、R3G 性能与 USB 稳定性 |
| SDK 构建与包检查 | 24.10 IPK、25.12 APK 的文件布局、脚本语法和签名/哈希流程 | 目标设备安装后的 procd、opkg/apk 升级体验 |
| 可选 MIPS rootfs / 网络命名空间 / 浏览器 | 受控用户态、转发和页面集成场景 | MT7621 真机、F50 枚举、校园门户、运营商网络 |
| R3G + F50 现场 | 真实 USB、DHCP、mwan3、门户、IPv4/IPv6、重启和禁用恢复 | 不应由任何模拟或 SDK 结果替代 |

## Watchdog / monitor characterization（simulation）

**现场阻断项：** 当前模拟会同时切换 UCI 配置与 ubus 的 `l3_device`（例如 eth1 → usb0）。若活动保护表仍由插件拥有，watchdog 会在一次 nft 事务中替换为不引用任一 WAN 的 整个 forwarding hook 的 `policy drop` quarantine，并阻止认证；外部或未拥有的表只记录保护状态未确认且保持原字节不变。该模拟不等同于 R3G/F50 实机验证，不能据此承诺 USB 枚举稳定性、nft 事务行为或自动恢复时延。

`tests/test_watchdog_characterization.py` 在一次成功 `apply` 后注入运行时故障，并把 deterministic evidence 和 fail-closed 契约固定下来；它不修改运行时代码，也不把模拟结果当成 R3G/F50 现场验收：

- monitor 已完成首次 reconcile 后，mwan3 被停止时，`tick` 报告“配置、接口或保护规则有变”，但当前 steady-state monitor 不会再次调用 reconcile 或自动启动 mwan3。
- 已拥有的 nft 保护表被删除时，`tick` 会在设备身份仍匹配时重建它；postcheck 漂移会在 status 暴露“规则异常”，不会由 `tick` 静默重写 mwan3。steady-state `tick` 的 `ready` 门禁现在包含 postcheck，因此认证探测和自动登录会被阻止，并提示用户重新应用配置；这条安全契约已由普通测试覆盖。
- mwan3 停止后遗留的 2061/2062 owned-looking priority rules 会按当前 `routing_safe` 的 fail-closed 逻辑阻止 boot；同样，外部 1350 priority rule 也阻止 boot，且配置、guard、foreign-rule fixture 与托管 digest 均保持不变。
- 直接把 UCI `enabled` 改为 0 再走 init 的 `start_service` 时，入口会调用同一 guarded `apply` 恢复路径；有托管状态时恢复 mwan3、保护表和检测服务，无状态时不做配置变更，任何 ownership/外部修改失败都会保留备份、状态与 guard 并报告。
- 当前模拟中 USB device identity 改变时，UCI 与 ubus 的 `l3_device` 都会改为新设备；若仍拥有原保护表，`refresh_guard` 通过单次 nft 事务替换为不引用任一 WAN 的 整个 forwarding hook 的 `policy drop` quarantine，并阻止 status、queue_login、steady-state probe/login，重复 tick 不重写。外部修改或未拥有的表只写入“保护状态未确认”标记，保持外部 nft 字节不变；显式重新应用当前身份后恢复 active guard 并清除标记。网关路由短暂缺失时 guard 先去掉私有网关例外，路由回来后由 `tick` 刷新已拥有的 guard。

这些是当前模拟证据和已知边界，不能解读为 watchdog 已具备故障自愈、硬件可用性或主备切换时延保证。

## R3G 实机

实机验收建议在本地 LAN 下进行：

1. 插件未启用时核对现有网络不变，WAN 和 USB 各自拿到地址。
2. 选择校园网-only 和 F50-only，分别确认实际公网 IPv4。断开未选线路，不应影响选定出口；断开选定线路，不应自动使用另一条。
3. 选择校园优先/F50 优先，拔线验证回退，重新插回验证新连接恢复到首选线路。
4. 均衡模式建立多条新连接，查看两个接口流量；使用不同连接测试，不用单一测速判断均衡。
5. 在支持 IPv6 的线路上测试 IPv4 与 IPv6 不同出口。两条线路都有 IPv6 时，先确认前缀和 NAT66 配置；禁用 IPv6 外网时仅验证托管上联的 LAN 转发。
6. 登录已有效时不重复提交，过期后核对认证成功；错误密码应提示并延后重试。
7. 重启路由器，确认出站策略恢复。最后禁用插件，确认先前的 mwan3 配置恢复，本地 Wi-Fi 管理始终可用。
