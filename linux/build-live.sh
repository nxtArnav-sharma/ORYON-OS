#!/bin/bash
# Debian 13 amd64. Use a disposable, privileged Debian build VM.
set -euo pipefail
src=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$src/build"
work=$(mktemp -d "$src/build/live.XXXXXXXX")
cd "$work"
lb config --distribution trixie --architectures amd64 --binary-images iso-hybrid \
  --debian-installer live --debian-installer-gui true --apt-recommends false --memtest none \
  --bootappend-live "boot=live components quiet splash" \
  --archive-areas "main non-free-firmware" --firmware-chroot true \
  --mirror-bootstrap http://deb.debian.org/debian/ --iso-volume ORYON
cp "$src/linux/packages" config/package-lists/oryon.list.chroot
cat >>config/package-lists/oryon.list.chroot <<'EOF'
live-boot
live-config
live-config-systemd
user-setup
systemd-sysv
wpasupplicant
firmware-iwlwifi
firmware-realtek
labwc
brightnessctl
wdisplays
wlr-randr
swaylock
grim
mako-notifier
smartmontools
rfkill
unzip
7zip
ethtool
libpam-gnome-keyring
python3-venv
libqt6waylandclient6
qt6-wayland
libgl1
fonts-noto-core
sound-theme-freedesktop
xdg-user-dirs
libnotify-bin
libgl1-mesa-dri
libegl-mesa0
libglx-mesa0
dbus-x11
xkb-data
libinput10
libseat1
qt6-qpa-plugins
EOF
mkdir -p config/includes.chroot/opt/oryon-src config/hooks/live
mkdir -p config/includes.binary
python3 "$src/tools/bundle.py" live config/includes.binary/oryon.pyz
cp -r "$src"/{oryon,linux,LICENSE,NOTICE} config/includes.chroot/opt/oryon-src/
cat >config/hooks/live/0100-oryon.hook.chroot <<'EOF'
#!/bin/sh
set -eu
sh /opt/oryon-src/linux/install.sh --image
mkdir -p /etc/skel/.config/labwc
echo '/opt/oryon/session &' > /etc/skel/.config/labwc/autostart
cat >> /etc/skel/.profile <<'LOGIN'
if [ "$(tty)" = /dev/tty1 ]; then
    export WLR_RENDERER=pixman QT_QPA_PLATFORM=wayland QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu
    export XDG_SESSION_TYPE=wayland
    exec labwc 2>"$HOME/oryon-session.log"
fi
LOGIN
EOF
chmod +x config/hooks/live/0100-oryon.hook.chroot
lb build
python3 "$src/tools/bundle.py" autoboot *.iso
grep -q '^user-setup[[:space:]]' binary/live/filesystem.packages
sha256sum *.iso > SHA256SUMS


