# 操作记录

## 2026-12-31 16:28 (UTC+8) | 完成校园网双 WAN 改造
- **执行者**：Codex
- **提出方与背景**：用户要求完善 `luci-usbwan` 的合工大宣城校园网与中兴 F50 双 WAN 切换，并补齐自动化测试。
- **做了什么**：更新线路切换、conntrack 选择性清理、校园网探活防抖与冷启动门控、Fake-IP fallback/DNS 容灾、RX 默认的日/月限额与延迟落盘、USB 网卡改名自愈和 F50 单侧隔离。同步更新 UCI 配置、LuCI/RPC、README、构建脚本及测试。
- **怎么实现**：保留原有合计月度限额口径并补充两条线路的本月累计展示，运行态限额写入 tmpfs，落盘沿用原子写入和周期/阈值触发。隔离规则只阻断异常 F50 出口，conntrack 按出口 mark 分族清理，Fake-IP 策略以 F50 为首选并带校园网 fallback。
- **验证结果**：PASS：`sh -n root/usr/libexec/campus-dualwan`；`PYTHONPATH=tests python3 -m unittest -v tests.test_new_features`（68 项）；`PYTHONPATH=tests python3 -m unittest discover -s tests -q`（704 项通过，40 项跳过，1 项既有 expected failure）。未在 R3G 实机部署验证。
