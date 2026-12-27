# 验证范围

自动测试使用虚构账号、接口和认证表单，不连接真实校园网，也不读取用户凭据。固件 SDK 构建和程序模拟测试不能替代 R3G、F50、校园门户或 IPv6-PD 的实机验收。

## 自动、可选与现场验证

### 默认 CI

CI 默认在 24.10.7 和 25.12.2 两套 SDK 矩阵中运行：

- Python 合同、事务和回归测试（`tests/test_*.py` 与 `tests/review_*.py`）；
- `root`、`scripts` 和 `tests` 下 shell 的 `bash -n` 语法检查，以及 JavaScript 的 `node --check`；
- 固件 SDK 打包和包内容校验；
- 显式调用 `tests/r3g_rpc_smoke.sh`。该检查需要离线 R3G rootfs 和静态 `qemu-mipsel`，CI 未配置这两个变量时会报告清楚的 `skipped`，不会伪装成通过。

默认 CI 结果只代表上述自动检查在对应 runner 上的结果，不代表真实设备、校园门户或两条物理线路已经验收。不要在文档中把某次历史运行的固定通过数量当作当前提交的保证。

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
python3 -m unittest discover -s tests -p 'review_*.py'
```

### 可选固件、浏览器和内核测试

以下测试需要额外环境，未配置时按测试自身的 skip 规则处理。完整测试通常需要 Linux、Python 3.12+、bubblewrap、可用的非特权用户及网络命名空间、iproute2、util-linux、curl、Playwright 和 Chromium。将 `OPENWRT_ROOTFS` 指向官方 x86/64 rootfs 解压后的绝对路径，建议分别使用 24.10.7 和 25.12.2。

```sh
OPENWRT_ROOTFS=/path/to/rootfs CDW_BROWSER_TESTS=1 CDW_UBUS_TESTS=1 CDW_NETNS_TESTS=1 \
  python3 -m unittest discover -s tests -p 'test_*.py'
```

- 控制器使用固件 ash、awk、cmp 和 BusyBox flock，模拟 netifd、mwan3 和系统命令，检查禁用、重复应用、接口选择、网段重叠、外部修改和失败回滚。
- 认证测试覆盖本地 HTTP 表单请求、跳转、异常页面及拒绝重试；完整测试命令中的认证助手默认使用宿主机 shell。
- RPC 测试可在只读 rootfs 和一次性 UCI 目录中运行，覆盖 ubus 调用、过期编辑、密码不回显、写锁和超时回滚。
- 浏览器测试可在 320、360 和 1080 像素宽度检查 LuCI 表单与只读界面；未配置 Chromium 时不应把未执行误报成通过。
- 内核转发测试在独立网络命名空间中创建 LAN、校园网和 F50，使用固件 nft、真实 veth 和 TCP 连接验证固定出口保护、私有网关例外、IPv6 阻断与禁用还原。路由固定指向测试网段，mwan3 和 iptables 为模拟服务，不能据此推断主备切换速度或均衡比例。

可选 MIPS 用户态验证入口：`tests/r3g_rpc_smoke.sh ROOTFS STATIC_QEMU_MIPSEL`。它只对已安装插件的离线测试根文件系统执行；ucode 和 UCI 使用固件程序，路由操作仍是模拟。

## R3G 实机

实机验收建议在本地 LAN 下进行：

1. 插件未启用时核对现有网络不变，WAN 和 USB 各自拿到地址。
2. 选择校园网-only 和 F50-only，分别确认实际公网 IPv4。断开未选线路，不应影响选定出口；断开选定线路，不应自动使用另一条。
3. 选择校园优先/F50 优先，拔线验证回退，重新插回验证新连接恢复到首选线路。
4. 均衡模式建立多条新连接，查看两个接口流量；使用不同连接测试，不用单一测速判断均衡。
5. 在支持 IPv6 的线路上测试 IPv4 与 IPv6 不同出口。两条线路都有 IPv6 时，先确认前缀和 NAT66 配置；禁用 IPv6 外网时仅验证托管上联的 LAN 转发。
6. 登录已有效时不重复提交，过期后核对认证成功；错误密码应提示并延后重试。
7. 重启路由器，确认出站策略恢复。最后禁用插件，确认先前的 mwan3 配置恢复，本地 Wi-Fi 管理始终可用。