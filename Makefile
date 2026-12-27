# SPDX-License-Identifier: GPL-2.0-only
include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-campus-dualwan
PKG_VERSION:=0.1.0
PKG_RELEASE:=1
PKG_LICENSE:=GPL-2.0-only

include $(INCLUDE_DIR)/package.mk

define Package/luci-app-campus-dualwan
  SECTION:=luci
  CATEGORY:=LuCI
  SUBMENU:=3. Applications
  TITLE:=Campus Ethernet and F50 USB uplink policies
  DEPENDS:=+luci-base +rpcd +uci +ubus +ucode +ucode-mod-fs +ucode-mod-uci +jshn +jsonfilter +flock +curl +ca-bundle
  PKGARCH:=all
endef

define Package/luci-app-campus-dualwan/description
 Select independent IPv4 and IPv6 uplink policies and authenticate an HFUT
 Xuancheng campus Ethernet connection on an OpenWrt router.
endef

define Package/luci-app-campus-dualwan/conffiles
/etc/config/campus_dualwan
endef

define Build/Prepare
	mkdir -p $(PKG_BUILD_DIR)
endef

define Build/Compile
endef

define Package/luci-app-campus-dualwan/install
	$(INSTALL_DIR) $(1)
	$(CP) ./root/. $(1)/
	chmod 0600 $(1)/etc/config/campus_dualwan
endef

# Refresh only the LuCI menu and rpcd plugin registry on a live installation.
define Package/luci-app-campus-dualwan/postinst
#!/bin/sh
[ -n "$${IPKG_INSTROOT}" ] || {
	rm -f /tmp/luci-indexcache.*
	/etc/init.d/rpcd reload 2>/dev/null || true
}
exit 0
endef

$(eval $(call BuildPackage,luci-app-campus-dualwan))
