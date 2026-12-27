# 验证范围

自动测试使用虚构账号、接口和认证表单，不连接真实校园网或读取用户凭据。固件 SDK 构建、程序模拟测试不能替代 R3G 实机验证。

## GitHub Actions supply-chain pinning

The build workflow pins `actions/checkout`, `actions/cache`, and `actions/upload-artifact` to immutable commit SHAs rather than moving `v4` tags. This keeps CI behavior auditable and prevents a tag change from silently changing the build environment. Update a pin only after reviewing the action release and confirming both SDK matrix jobs pass.

## 自动、可选与现场验证边界

默认 GitHub Actions 会在 24.10.7 和 25.12.2 SDK 矩阵中运行 Python 合同/事务测试、shell/JavaScript 语法检查和两套 SDK 打包校验。部署目录中无扩展名的 shell 入口会按路径和 shebang 白名单执行 `bash -n`；rpcd 的 ucode 入口只在 runner 提供实际 `ucode` 编译器时做 ucode 语法检查，否则明确报告 **skipped**，不会交给 `node --check`。CI 还会显式调用 `tests/r3g_rpc_smoke.sh`；没有一次性 R3G rootfs 与可信静态 qemu-mipsel 时，入口会明确输出 **skipped** 并成功退出，而不是伪装成通过。配置 `CDW_R3G_ROOTFS` 和 `CDW_STATIC_QEMU_MIPSEL`（或直接传入两个路径）后才会执行 MIPS 用户态检查。

浏览器、ubus 和 Linux 网络命名空间测试属于可选验证，需要额外的 rootfs、Chromium/Playwright 或内核工具，未配置时按测试脚本的 skip 规则处理。它们与 SDK 构建、程序模拟一样，不能替代 R3G/F50 真实硬件和校园门户的现场验收；现场清单见下文。


## 当前 CI 证据（动态摘要）

每个 GitHub Actions SDK 矩阵 job 都运行 `scripts/ci-test-summary.py`，从当前 checkout 动态发现并执行 `test_*.py` 与 `review_*.py`。它在日志中输出 `UNIT_TEST_SUITE`（按 pattern）、`UNIT_TEST_SUMMARY`（`run`、`passed`、`skipped`、`failures`、`errors`）以及每个 `UNIT_TEST_SKIP` 的 JSON 原因；对能识别的环境缺口还输出 `UNIT_TEST_OPTIONAL_CAPABILITY` 分类。`passed` 明确扣除了 skip、失败和错误，不会把未配置的可选环境算作通过。shell/JavaScript 脚本则由同一步执行，并输出 `SCRIPT_TEST_SUMMARY` 的实际文件数量。ucode 编译器与 R3G MIPS smoke 另外输出 `OPTIONAL_CAPABILITY` 的 `executed` 或 `skipped` 状态。

这里不固定写测试总数、通过数或某一次 Actions run ID，因为测试集合和可选环境会变化。审阅结果应以目标提交对应的 Actions 日志和上述摘要为准。当前模拟覆盖 mwan3 stop/start、nft apply、postcheck 失败回滚、外部 nft 表拒绝、失败后重试、临时状态清理以及生命周期钩子；未连接真实校园网、F50 或 R3G 硬件。

默认测试使用本机 shell 和隔离的模拟服务。另有固件用户态、浏览器及 Linux 内核转发测试，未配置对应环境时自动跳过；`UNIT_TEST_SKIP` 会保留跳过原因。独立中断恢复测试仍需单独运行。

```sh
python3 scripts/ci-test-summary.py
```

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

## Watchdog / monitor characterization（simulation）

`tests/test_watchdog_characterization.py` 在一次成功 `apply` 后注入运行时故障，并把当前行为记录为 deterministic evidence；它不修改运行时代码，也不把模拟结果当成 R3G/F50 现场验收：

- monitor 已完成首次 reconcile 后，mwan3 被停止时，`tick` 报告“配置、接口或保护规则有变”，但当前 steady-state monitor 不会再次调用 reconcile 或自动启动 mwan3。
- 已拥有的 nft 保护表被删除时，`tick` 会在设备身份仍匹配时重建它；postcheck 漂移只会在 status 暴露“规则异常”，不会由 `tick` 静默重写 mwan3。
- mwan3 停止后遗留的 2061/2062 owned-looking priority rules 会按当前 `routing_safe` 的 fail-closed 逻辑阻止 boot；同样，外部 1350 priority rule 也阻止 boot，且配置与 guard 均保持不变。
- 直接把 UCI `enabled` 改为 0 再走 init 的 `start_service` 时，入口会提前返回，托管备份和运行状态仍在；显式 `apply/stop` 事务仍是恢复路径。这是已记录的当前 gap，不是期望行为声明。
- 当前模拟中 USB device identity 改变时，`tick` 仍会沿用旧 guard 并继续普通探测，未迁移到新设备也未显式告警；这是已记录的 fail-open gap。网关路由短暂缺失时 guard 先去掉私有网关例外，路由回来后由 `tick` 刷新已拥有的 guard。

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
