# SPDX-License-Identifier: GPL-2.0-only
include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-campus-dualwan
PKG_VERSION:=0.1.0
PKG_RELEASE:=3
PKG_LICENSE:=GPL-2.0-only

include $(INCLUDE_DIR)/package.mk

define Package/luci-app-campus-dualwan
  SECTION:=luci
  CATEGORY:=LuCI
  SUBMENU:=3. Applications
  TITLE:=Campus Ethernet and F50 USB uplink policies
  DEPENDS:=+luci-base +rpcd +uci +ubus +ucode +ucode-mod-fs +ucode-mod-uci +jshn +jsonfilter +flock +coreutils-stat +curl +ca-bundle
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
# Stop and restore before package files are removed.  Keep this in prerm rather
# than postrm: opkg runs prerm before deletion and APK maps it to pre-deinstall.
# A failed restore aborts both remove and upgrade, preserving the backup/config.
define Package/luci-app-campus-dualwan/prerm
#!/bin/sh
[ -n "$${IPKG_INSTROOT}" ] && exit 0
case "$${1:-remove}" in
	remove|upgrade|deinstall|'') ;;
	*) exit 0 ;;
esac
if [ ! -x /etc/init.d/campus-dualwan ]; then
	[ ! -e /etc/campus-dualwan-state ] && [ ! -L /etc/campus-dualwan-state ] || {
		echo "campus-dualwan: init script missing; refusing to remove managed state" >&2
		exit 1
	}
	exit 0
fi
/etc/init.d/campus-dualwan stop || {
	echo "campus-dualwan: unable to restore mwan3; package operation aborted" >&2
	exit 1
}
if [ -e /etc/campus-dualwan-state ] || [ -L /etc/campus-dualwan-state ]; then
	echo "campus-dualwan: restore left managed state; package operation aborted" >&2
	exit 1
fi
exit 0
endef

$(eval $(call BuildPackage,luci-app-campus-dualwan))
