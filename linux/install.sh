#!/bin/sh
# Install into an existing Debian system, or the root of the live image.
set -eu
cd "$(dirname "$0")/.."
if [ "$(id -u)" != 0 ]; then echo 'Run as root on Debian 13.'; exit 1; fi
if [ "$1" = "--packages" ]; then
  apt-get update
  xargs apt-get -y install --no-install-recommends < linux/packages
elif [ "$1" != "--image" ]; then exit 2; fi
install -d /opt/oryon/oryon /etc/xdg/autostart /usr/share/applications
install -m644 oryon/*.py /opt/oryon/oryon/
cp -R oryon/assets /opt/oryon/oryon/
install -m644 linux/release.pub linux/launch.py linux/startup.mp4 /opt/oryon/
install -m755 linux/session /opt/oryon/session
install -m755 linux/console-session /opt/oryon/console-session
install -m644 LICENSE NOTICE /opt/oryon/
install -m755 linux/oryon /usr/local/bin/oryon
install -m644 linux/oryon.desktop /usr/share/applications/
install -m644 linux/oryon.desktop /etc/xdg/autostart/
echo 'Installed. Launch oryon as a non-root desktop user.'
