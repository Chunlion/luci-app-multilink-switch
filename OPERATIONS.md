# 操作记录

## 2026-12-31 16:28 (UTC+8) | 完成校园网双 WAN 改造
- **执行者**：Codex
- **提出方与背景**：用户要求完善 `luci-usbwan` 的合工大宣城校园网与中兴 F50 双 WAN 切换，并补齐自动化测试。
- **做了什么**：更新线路切换、conntrack 选择性清理、校园网探活防抖与冷启动门控、Fake-IP fallback/DNS 容灾、RX 默认的日/月限额与延迟落盘、USB 网卡改名自愈和 F50 单侧隔离。同步更新 UCI 配置、LuCI/RPC、README、构建脚本及测试。
- **怎么实现**：保留原有合计月度限额口径并补充两条线路的本月累计展示，运行态限额写入 tmpfs，落盘沿用原子写入和周期/阈值触发。隔离规则只阻断异常 F50 出口，conntrack 按出口 mark 分族清理，Fake-IP 策略以 F50 为首选并带校园网 fallback。
- **验证结果**：PASS：`sh -n root/usr/libexec/campus-dualwan`；`PYTHONPATH=tests python3 -m unittest -v tests.test_new_features`（68 项）；`PYTHONPATH=tests python3 -m unittest discover -s tests -q`（704 项通过，40 项跳过，1 项既有 expected failure）。未在 R3G 实机部署验证。

## 2026-12-31 17:27 (UTC+8) | 拆分 campus-dualwan 控制器
- **执行者**：Codex
- **提出方与背景**：用户要求在 `1469ca2` 基础上进行纯结构重构，降低单文件入口复杂度并按模块整理测试，不改变 CLI、RPCD、init.d 或业务行为。
- **做了什么**：将 `root/usr/libexec/campus-dualwan` 收敛为环境初始化、库加载、事务入口和子命令分发，新增 `root/usr/lib/campus-dualwan/common.sh`、`quota.sh`、`mwan3.sh`、`guard.sh`、`network.sh`、`probe.sh`。新增并整理 `test_quota.py`、`test_dns_conntrack.py`、`test_guard_rebind.py`，同步让静态契约测试读取入口和模块合并源码，并更新打包检查。
- **怎么实现**：入口按 `common → quota → mwan3 → guard → network → probe` 顺序加载库文件，宿主单测通过 `CAMPUS_DUALWAN_LIBDIR` 使用工作区库副本，原有路径替换和安全夹具保持有效。六个库文件保持 POSIX `sh` 语法和 0644 打包权限，未新增依赖。
- **验证结果**：PASS：入口与六个库 `sh -n`；模块定向测试 19 项；静态契约测试 21 项；全量 `PYTHONPATH=tests python3 -m unittest discover -s tests -q`（655 项通过，40 项跳过，1 项既有 expected failure）。未在 R3G 实机部署验证。

## 2026-12-31 17:55 (UTC+8) | 修复宿舍作息与双 WAN 边界问题
- **执行者**：Codex 与并行子 Agent
- **提出方与背景**：用户要求修复 CI `.pyc` 扫描、RPC ucode 设备解析、nft guard、月度限额、冷启动与 F50 自愈，并加入宵禁时段和双栈联动，不部署 R3G。
- **做了什么**：更新 RPC/LuCI 字段与折叠面板，修复 guard 的同级 chain、空出口和同名 USB 回归，调整校园网独立月限与默认不限额，移除 Fake-IP 校园回退，增加网关探测/USB re-authorize、F50 DNS 容灾、rc14 退避、冷启动退避、宵禁和 IPv4/IPv6 联动。修复 `lease_ipv4_for_mac()` 的 awk 转义和字段顺序依赖，新增静态租约顺序回归测试。
- **怎么实现**：宵禁仅在可信系统时间生效，进入时段清理校园网 conntrack 并切换出口，离开时清退避并触发认证。包检查跳过 `__pycache__`、`.pyc` 和 `.pyo`，模块与配置保持原有打包路径和权限。
- **验证结果**：PASS：入口、六个库和认证脚本 `sh -n`；JS `node --check`；定向测试 53 项通过、15 项跳过；全量 `PYTHONPATH=tests python3 -m unittest discover -s tests -q`（665 项通过，40 项跳过，1 项既有 expected failure）。未在 R3G 实机部署验证。
## 2026-12-31 18:30 (UTC+8) | 收尾修复宵禁探测与旧配置回退
- **执行者**：Codex 与并行子 Agent
- **提出方与背景**：用户要求在 `49245dc` 基础上完成发版前最后收尾，不部署 R3G。
- **做了什么**：修复 `quiet_hours_active()` 的 POSIX 分钟比较和跨午夜星期归属，宵禁期间先刷新 F50 DNS 状态，补全运行态探测临时文件白名单。`probe_worker()` 改用独立 `.curl`、`.tmp` 文件并原子发布结果。统一 common/rpcd/LuCI 对月限额和 DNS 容灾的缺省回退为 `0`/`false`，补齐运行与静态回归测试。
- **怎么实现**：沿用现有模块和安全写入函数，仅调整状态判断顺序、临时文件命名及缺省值。测试新增周五凌晨、周日凌晨和周日夜间的跨午夜运行样例，并覆盖白名单、探测并发和旧配置字段缺失场景。
- **验证结果**：PASS：`sh -n root/usr/libexec/campus-dualwan root/usr/lib/campus-dualwan/*.sh root/usr/libexec/campus-dualwan-auth`；`node --check root/www/luci-static/resources/view/campus-dualwan.js`；定向 46 项通过、15 项跳过；全量 `PYTHONPATH=tests python3 -m unittest discover -s tests -q`（670 项通过，40 项跳过，1 项既有 expected failure）。未在 R3G 实机部署验证。`dist/.24.10.7.backup.GdritFIj` 与 `dist/.24.10.7.publish.S0YmCVpX` 为旧残留目录，未纳入提交。
