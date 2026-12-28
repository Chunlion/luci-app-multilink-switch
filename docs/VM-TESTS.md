# 双线上网虚拟机验收

环境：官方 ImmortalWrt 25.12.2 x86/64（`r38135-0c4cd0f9920a`，Linux 6.12.103），QEMU TCG。使用官方源的 `mwan3 2.12.0-r3`、`iptables-nft`、`ip6tables-nft` 和 `ip-full`；两个 iptables 命令均返回 `v1.8.10 (nf_tables)`。SDK 编译的 APK 使用项目构建公钥安装。首次安装时插件未托管任何上联。

## 怎么复测

仅限一次性 Linux 路由虚拟机，不在真实路由器上模拟网络。虚拟机不接入外网。

1. 建 `line_a`、`line_b`、`wifi` 三个网络命名空间，各用一对 veth 连接路由器。前两个模拟不同运营商；第三个接 `br-lan`，模拟同一 Wi-Fi 上的双栈客户端。用两条不同 metric 的 IPv4/IPv6 默认路由，保留 `LAN → WAN` 转发，并在 WAN 区域预置 IPv4 NAT、IPv6 NAT66。不开流量分载。
2. 两个运营商命名空间各自拥有相同的测试地址 `198.51.100.7` 和 `2001:db8:ff::7`，8080 端口 `/id` 分别返回 `line_a` 或 `line_b`。在各自空间内应答跟踪地址的 ICMP。仅在线路 A 命名空间部署外网探测的 HTTPS 响应，使用仅限本次虚拟机信任的测试 CA；不用真实线路 A 账号或公网 DNS。
3. 改插件策略，等待跟踪器完成在线判定。每个探测都另起一个 curl 连接，**不以界面状态代替实际网络请求**：

   ```sh
   ip netns exec wifi curl -sS --max-time 3 http://198.51.100.7:8080/id
   ip netns exec wifi curl -sS --max-time 3 'http://[2001:db8:ff::7]:8080/id'
   ```

4. 主备测试时，只关闭线路 A 命名空间的 HTTPS 响应，让 IPv4 线路 A 验证失效，保留网线载波、线路 B 和两路 IPv6。恢复 HTTPS 后再测。均衡测试分别发起一组全新连接，禁用后将 `network`、`firewall`、`dhcp`、`mwan3` 配置 SHA-256 与启用前逐一比对。

这覆盖真实 netifd、fw4、conntrack、mwan3 和 LuCI RPC 所用的系统接口，不等同于 MT7621 真机、线路 B USB 稳定性、认证门户兼容性或运营商 IPv6-PD 实测。

## 实际观测

以下使用同一台双栈 LAN 客户端，观察两个模拟运营商返回的文本。主备与均衡测试的后端脚本 SHA-256 为 `e68f2601e15b6855dd5ba43b0f02d799302e44db091e1f30982c17f340596f29`。

| IPv4 策略 | IPv6 策略 | 测试 | 新 IPv4 连接 | 新 IPv6 连接 |
|---|---|---|---|---|
| 仅线路 B | 仅线路 A | 两线上线 | 线路 B | 线路 A |
| 仅线路 A | 仅线路 B | 交换选择 | 线路 A | 线路 B |
| 线路 A 优先 | 线路 B 优先 | 两线可用 | 线路 A | 线路 B |
| 线路 A 优先 | 线路 B 优先 | 只关线路 A HTTPS | 线路 B | 线路 B |
| 线路 A 优先 | 线路 B 优先 | 恢复线路 A HTTPS | 线路 A | 线路 B |
| 各 1 份 | 各 1 份 | 每个地址族 36 次 | 线路 A 19 / 线路 B 17 | 线路 A 20 / 线路 B 16 |

均衡结果是本次采样，不是每 36 次固定轮流分配，也不表示能叠加一条 TCP 连接的带宽。

关闭托管上联的 IPv6 转发后，IPv4 仍到线路 B，IPv6 连接失败。关闭插件返回成功，两种地址族均恢复到原本的线路 A 出口；`network`、`firewall`、`dhcp`、`mwan3` 四份配置的 SHA-256 均与启用前一致。

在后端 SHA-256 `d567505a23efa3f39de7048fdaaee7dc6ebe415247dbb77132931493bf9e0d34` 上，固定 IPv4 走 线路 B、IPv6 走线路 A，再让 线路 B 端 veth 掉线：新 IPv4 连接被阻止，没有偷走线路 A；IPv6 仍到线路 A，LAN 管理地址仍可达。

重新接通 线路 B 后恢复为 IPv4 走 线路 B、IPv6 走线路 A。另在测试副本中让安装后检查强制失败：内核规则已实际生成，程序返回失败、撤除临时转发保护、删除托管状态，四份配置均恢复到原 SHA-256。故障注入不在安装包中。

最终签名 APK（SHA-256 `5d07bd51130443790c80e4ce2bf1f52f50ed99131b9203a2c4000369b60cb249`）卸载旧包后重新安装验证：安装自动注册 `campus-dualwan` RPC 的四个方法，未经 `--allow-untrusted`；通过真实 `ubus call … apply` 启用，procd 启动，客户端的 IPv4 返回 `line_b`、IPv6 返回 `line_a`，与状态一致。通过同一 RPC 关闭后，四份配置再次通过校验。
