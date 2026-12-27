# 修改说明

- `root/usr/libexec/campus-dualwan`：mwan3 策略生成、应用、回滚、校园网状态协作。
- `root/usr/libexec/campus-dualwan-auth`：校园网门户检测和受限认证。
- `root/usr/libexec/rpcd/campus-dualwan`：LuCI RPC、配置校验及写入事务。
- `root/www/luci-static/resources/view/campus-dualwan.*`：LuCI 页面。
- `tests/`：自动测试与独立恢复验证；`scripts/build-package.sh`：固定 SDK 构建。
- `docs/DEVICE_CONTEXT.md`：用户的 R3G/F50 实际部署环境与待确认信息；修改网络逻辑前先读取，确认历史配置与实时配置的区别。

不在代码、测试和日志中保存真实账号、密码、Token 或路由器备份。不得覆盖用户已有的 LAN/Wi-Fi、防火墙、路由策略或 DNS；启用前检查冲突，失败应保留原配置。新增功能须验证禁用、应用、失败回滚及重复应用，不将模拟通过写成实机通过。
