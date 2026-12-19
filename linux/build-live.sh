#!/bin/bash
# Debian 13 amd64. Use a disposable, privileged Debian build VM.
set -euo pipefail
src=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$src/build"
work=$(mktemp -d "$src/build/live.XXXXXXXX")
cd "$work"
lb config --distribution trixie --architectures amd64 --binary-images iso-hybrid \
  --debian-installer none --apt-recommends false --memtest none \
  --archive-areas "main non-free-firmware" --firmware-chroot true \
  --mirror-bootstrap http://deb.debian.org/debian/ --iso-volume ORYON
cp "$src/linux/packages" config/package-lists/oryon.list.chroot
cat >>config/package-lists/oryon.list.chroot <<'EOF'
live-boot
live-config
live-config-systemd
user-setup
systemd-sysv
sudo
network-manager
wpasupplicant
firmware-iwlwifi
firmware-realtek
labwc
foot
libgl1-mesa-dri
libegl-mesa0
libglx-mesa0
dbus-x11
xkb-data
libinput10
libseat1
libqt6svg6
qt6-qpa-plugins
EOF
mkdir -p config/includes.chroot/opt/oryon-src config/hooks/live
cp -r "$src"/{oryon,linux,LICENSE,NOTICE} config/includes.chroot/opt/oryon-src/
cat >config/hooks/live/0100-oryon.hook.chroot <<'EOF'
#!/bin/sh
set -eu
sh /opt/oryon-src/linux/install.sh --image
mkdir -p /etc/skel/.config/labwc
echo '/usr/local/bin/oryon gui &' > /etc/skel/.config/labwc/autostart
cat >> /etc/skel/.profile <<'LOGIN'
if [ "$(tty)" = /dev/tty1 ]; then
    export WLR_RENDERER=pixman QT_QPA_PLATFORM=wayland
    export XDG_SESSION_TYPE=wayland
    labwc 2>"$HOME/oryon-session.log"
fi
LOGIN
EOF
chmod +x config/hooks/live/0100-oryon.hook.chroot
lb build
grep -q '^user-setup[[:space:]]' binary/live/filesystem.packages
sha256sum *.iso > SHA256SUMS

