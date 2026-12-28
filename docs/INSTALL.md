# 安装与恢复

首次安装前确认当前固件：

```sh
cat /etc/openwrt_release
command -v apk || command -v opkg
```

在 LuCI「系统 → 软件包」检查是否已安装与固件匹配的 `mwan3`、`ip-full`、`iptables-nft`、`ip6tables-nft`。若未安装，先在本地 LAN 管理时通过固件自带软件源安装，避免混用其他版本源。安装 mwan3 可能启动系统默认策略；不要覆盖已有自定义配置。

将对应版本的安装包目录（含 SHA256SUMS；APK 还包含 keys/ 公钥）解压上传到路由器 `/tmp`，进入该目录。

**24.10 / IPK**

```sh
sha256sum -c SHA256SUMS && opkg install ./luci-app-campus-dualwan_0.1.0-r3_all.ipk
```

**25.12 / APK**

```sh
(
  set -e
  sha256sum -c SHA256SUMS
  k=$(mktemp -d)
  trap 'rm -rf "$k"' EXIT
  cp /etc/apk/keys/* "$k/"
  cp keys/campus-dualwan-build.pem "$k/"
  apk --keys-dir "$k" verify ./luci-app-campus-dualwan-0.1.0-r3.apk
  apk --keys-dir "$k" add ./luci-app-campus-dualwan-0.1.0-r3.apk
)
```

APK 用此次构建的公钥验签，临时公钥目录保留原系统公钥。不全局关闭签名检查。不要使用强制安装或不匹配的内核模块。

安装后刷新 LuCI 菜单，进入「网络 → 多设备自由切换」。默认禁用；先分别选择两个真实的 IPv4 逻辑上联接口，分别对应线路 A 和线路 B，再应用策略。固定模式仍要求两条接口都可识别，不能只填写当前要出网的那条。线路 B 若从 eth1 重新枚举为 usb0，先核对 netifd 逻辑接口、地址和默认路由，再重新应用；当前 watchdog 不会自动迁移设备身份。若已拥有的保护表检测到身份漂移，会将整个 IP `forward` hook 设为 `policy drop` 隔离并阻止线路 A 认证，但路由器 `INPUT`/`OUTPUT` 管理面仍可用。确认新设备身份后，必须显式「重新应用」才能清除隔离。

如无法通过外网访问路由器，连接同一个 LAN/Wi-Fi 后进入本地管理地址；停止使用插件的首选方式是在 LuCI 关闭「启用双线路管理」并保存。确认 `/etc/campus-dualwan-state` 中没有活动备份后再卸载或升级。不要同时直接修改插件正在管理的 mwan3 配置。若还原失败，保留错误提示和备份，不直接清空路由表或防火墙。

## 卸载与升级的安全边界

IPK 的 `prerm` 和 APK 的 `pre-deinstall` 都会在删除旧文件前调用 `/etc/init.d/campus-dualwan stop`。插件先核对自己保存的托管状态，再停止检测服务、还原接管前的 mwan3 配置和转发保护；这个钩子不是 `postrm`，因此 APK 不依赖删除后的脚本。升级也走同一条还原路径，避免旧进程继续使用已删除的脚本。

还原或状态校验失败时，钩子返回非零并中止卸载/升级，保留 `/etc/campus-dualwan-state`、插件配置和现有 mwan3 文件，便于从 LAN 管理页面排查。插件不会删除外部 mwan3 配置，也不要用强制卸载绕过这个保护。修复冲突后重试；升级成功后默认不会自动重新接管线路，请在 LuCI 确认配置和网络状态，再重新启用。生命周期测试只验证脚本契约和模拟文件，实际升级/卸载前仍需在 LAN 管理页面确认禁用和恢复状态。
