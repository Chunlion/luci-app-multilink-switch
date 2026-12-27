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
sha256sum -c SHA256SUMS && opkg install ./luci-app-campus-dualwan_0.1.0-r1_all.ipk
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
  apk --keys-dir "$k" verify ./luci-app-campus-dualwan-0.1.0-r1.apk
  apk --keys-dir "$k" add ./luci-app-campus-dualwan-0.1.0-r1.apk
)
```

APK 用此次构建的公钥验签，临时公钥目录保留原系统公钥。不全局关闭签名检查。不要使用强制安装或不匹配的内核模块。

安装后刷新 LuCI 菜单，进入「网络 → 校园网与 F50」。默认禁用；先选择两个真实逻辑接口，再应用策略。

如无法通过外网访问路由器，连接同一个 LAN/Wi-Fi 后进入本地管理地址；停止使用插件的首选方式是在 LuCI 关闭「启用双线路管理」并保存。确认 `/etc/campus-dualwan-state` 中没有活动备份后再卸载或升级。不要同时直接修改插件正在管理的 mwan3 配置。若还原失败，保留错误提示和备份，不直接清空路由表或防火墙。
