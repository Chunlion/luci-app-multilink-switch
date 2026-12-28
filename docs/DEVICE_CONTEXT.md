# Cuty 的设备环境与实际部署目标

更新时间：2026-12-28（北京时间）。这份文档记录本项目的实际使用场景和历史确认过的设备信息，方便后续开发、调试和验收。历史配置不是当前设备的实时快照；未经重新读取硬件的项目标记为待确认。

## 1. 设备与接线

| 设备 / 链路 | 已知信息 | 用途 |
| --- | --- | --- |
| 小米路由器 3G（R3G V1） | MediaTek MT7621，MIPS 小端，标称 256 MB RAM，USB 3.0；板型 `xiaomi,mi-router-3g` | 唯一的 LAN/Wi-Fi 接入路由器，在其 OpenWrt/ImmortalWrt 系统安装本插件 |
| 校园网有线口 | 合工大宣城校区，网线接 R3G 的物理 WAN；需要门户认证 | 校园网出口 |
| 中兴 ZTE F50 | USB 网络共享接 R3G；过去使用过 ECM/RNDIS，并排查过 NCM；F50 负责蜂窝上网 | 蜂窝网络出口，可独立用于 IPv4 或 IPv6 |
| 手机、电脑等客户端 | 始终接 R3G 的现有 Wi-Fi（或 LAN） | 不换 SSID、不重新连接 Wi-Fi，即可切换上网出口 |

```text
校园网墙上网口 ── 网线 ── R3G 物理 WAN（DSA: wan）
                                   │
F50 蜂窝网络 ───── USB 网卡 ─────── R3G
                                   │
                             br-lan / 原有 Wi-Fi
                                   │
                             手机 / 电脑等设备
```

F50 的 USB 网卡在不同 USB 模式或固件上可能显示 `eth1`、`usb0` 等；物理设备名和 UCI 逻辑接口名不是一回事。插件应使用用户选择的、已经在 netifd 中配置好的逻辑接口，不能按 `eth1` 或 `wan` 写死。F50 未插入时可能没有 USB 网卡设备，不应把物理 WAN 误认为 F50。

## 2. 固件与架构

### R3G：此前确认过的系统输出

| 项目 | 历史确认值 |
| --- | --- |
| 固件 | ImmortalWrt 24.10.2 |
| revision | `r33247-467867283bb9` |
| 内核 | Linux `6.6.93` |
| target | `ramips/mt7621` |
| architecture | `mipsel_24kc` |
| 包管理 | `opkg`（支持 `all`、`noarch`、`mipsel_24kc`） |

以上来自 2026-07-09 的实际 `cat /etc/openwrt_release`、`uname -a`、`opkg print-architecture` 输出；此前 6 月也使用过 BleachWrt mini 24.10.5（非官方内核 5.10.256），不是后来的 ImmortalWrt 系统。

2026-09-05 用户重新刷过 R3G。后来 USB 排障时的板载网络设备为 `br-lan`、`eth0`、`lan1`、`lan2`、`wan`，说明已采用 DSA；F50 USB 网卡成功枚举后曾出现 `eth1`。不要继续套用旧版 swconfig 的 `eth0.1`/`eth0.2` 布局。

用户补充 2026-11 月使用在线升级至当时设备可用的最新版本。若为官方 ImmortalWrt 最新稳定版，版本应为 **25.12.2**，包管理器为 APK。这是根据升级时间和[官方发布目录](https://downloads.immortalwrt.org/releases/25.12.2/targets/ramips/mt7621/)推断的，尚未读取本次实际固件输出，不能视为已确认。

因此构建同时支持 25.12.2 签名 APK（主目标）与 24.10.7 IPK（兼容目标）；不内置或替换 USB 网卡驱动，不要求用户为插件单独刷机。

### F50：历史运行情况

- F50 曾通过 USB 网络共享为 R3G 提供互联网，曾使用 `cdc_ether` 并排查 `rndis_host`、`cdc_ncm` 的兼容性与 USB 枚举。硬件模式和实际驱动随当前 F50 配置确定。
- F50 曾运行 Android 13（arm64-v8a）和猫猫 TProxy / Mihomo，作为独立代理网关；本插件只控制 R3G 的上联网路，不应改动 F50 上的代理、订阅、透明代理规则或其他服务。
- 过去曾出现 USB 未枚举、连上但无法取得正确 DHCP 路由、以及 USB 断流。故障处理需区分 USB 物理层、DHCP、实际外网连通性和校园认证状态，而不是简单以网卡存在判断线路在线。

## 3. 历史网络地址与接口

| 项目 | 历史配置 / 当前状态 |
| --- | --- |
| R3G LAN 网段 | `192.168.6.0/24` |
| R3G LAN 管理地址 | `192.168.6.1` |
| F50 管理网段 | `192.168.0.0/24` |
| F50 管理地址 | `192.168.0.1` |
| R3G 在 F50 一侧的地址 | 曾为 `192.168.0.178`，由当前 DHCP/静态配置决定，不固定 |
| 校园网物理设备 | DSA 系统历史为 `wan`（蓝色 WAN 口） |
| F50 USB 物理设备 | 历史 `eth1` 或 `usb0`，当前待读取 |
| 校园网逻辑 WAN / WAN6 接口 | 待确认；可以在 LuCI 中自行选择已有接口 |
| F50 逻辑 WAN / WAN6 接口 | 待确认；可以在 LuCI 中自行选择已有接口 |
| 校园 DHCP 地址、网关、DNS | 待连接校园网后读取，不能根据认证地址推算 |
| 校园/F50 IPv6 前缀、PD、默认路由 | 都待确认；是否支持 IPv6 分流需根据真实地址及路由验证 |

保留 R3G 原有 LAN 地址、DHCP、Wi-Fi、局域网设备互访和 VLAN 设置。若当前 R3G 配置与历史不同，以实际系统读取为准。若两条上联网段或上联与 LAN 重叠，先纠正冲突再启用双 WAN。

## 4. 校园网认证

- 学校：合工大宣城校区。用户确认门户为 `http://172.18.3.3/`（[学校说明](https://xc.hfut.edu.cn/2026/list.htm)）。
- 用户的真实体验：短时间断开后重新连接，认证状态通常仍有效；间隔较长会失效，需要重新认证。具体时长、当前表单版本及是否有额外登录参数尚无实测，不写死有效期。
- 插件先判断校园网实际外网可达性，仅在识别到认证门户后使用本机保存的账号、密码。2026-12-28 在 R3G 上通过 WAN 验证了入口页、桌面登录表单、认证和登录后的 HTTPS 探测。未等待会话自然过期。
- 帐号密码由用户在 LuCI 本地配置；不得写入 GitHub、测试日志、截图或设备文档。校园门户原生 HTTP 登录在校园网络上明文传输，使用时需注意。

## 5. 用户要求与验收标准

1. 同一 Wi-Fi 的客户端可手动选择只走校园网或只走 F50；固定模式断网不偷偷使用另一个出口。
2. 校园网优先或 F50 优先，实际外网断开时自动走备用路线，恢复后新连接切回首选路线。
3. 按权重分配多个新连接；不将其描述为单个下载连接带宽叠加。
4. IPv4、IPv6 分开选择出口，包括 IPv4 走 F50、IPv6 走校园网以及反向组合。IPv6 单线路需要可用的本地委派公网前缀或已有 NAT66，双线路主备/均衡需用户事先正确配置 NAT66 与独立默认路由。不自动修改 RA、PD 或 NAT66。
5. 认证状态、所选线路及实际可用出口可在 LuCI 中查看；用户名、密码、本机接口与认证地址可配置。
6. 仅在明确启用时接管 LAN 发往两条上联的流量。默认禁用，不更改原 LAN/Wi-Fi、F50 代理、现有 DNS 服务或自定义 mwan3 规则；检测路由/防火墙冲突，应用失败应恢复原配置。
7. 首次部署通过 R3G 本地 LAN/Wi-Fi 操作；手动固定、主备、均衡、双栈、拔插、重启恢复、禁用还原和门户过期登录均需实际验收。已有连接可能因公网 IP 改变而重连。页面应显示四个线路族的延迟诊断，并按路由器本地自然日记录两条上联的 MiB 流量额度。

2026-12-28 实机为 ImmortalWrt 24.10.6。校园网为 `wan`（物理 WAN，metric 20），F50 为 `usbwan` 和 `wan6`（USB eth1）。F50 的固定源地址转换须限定到 eth1，否则校园网也会使用 F50 的源地址。已验证两条线路各自的 HTTPS 访问。家庭 LAN 当前使用 ULA + NAT66 访问 IPv6 外网，Wi-Fi 终端没有直接获得校园公网 GUA。服务重启后已验证插件、校园认证、IPv4 和 IPv6 恢复，真实物理断电仍需现场验证。隔离测试见 [TESTING.md](TESTING.md) 和 [VM-TESTS.md](VM-TESTS.md)。

## 6. 下次从 R3G 读取的实际信息（只读）

连接本地网络，SSH 到 R3G，执行：

```sh
cat /etc/openwrt_release
ubus call system board
command -v apk || command -v opkg
ip -br link
ip -4 route show default
ip -6 route show default
ip -4 rule show
ip -6 rule show
uci -q show network | grep -E '\.(proto|device|metric|ip6assign|ip4table|ip6table)='
uci -q show firewall | grep -E '\.(name|network|masq|masq6|flow_offloading|flow_offloading_hw|src|dest|enabled)='
```

两条上联都接好后，确认 WAN 与 USB 对应的实际逻辑接口、不同 metric、WAN 区域 NAT 与 LAN 转发。需要检查 IPv6 时，分别对相应逻辑接口运行 `ubus call network.interface.<接口名> status`，核对地址、委派前缀、LAN 分配和默认路由。

这些命令不修改系统；结果分享前删去真实账号、密码、Token、订阅链接或不需要公开的公网 IPv6 前缀、MAC 等信息。以后设备版本、接线、网段或出口行为变化时，仅更新本文件实际确认的字段和日期，不覆盖历史事实或把推测改写为已验证。
