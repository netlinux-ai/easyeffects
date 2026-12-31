#!/usr/bin/env bash
# Install what is needed from Ubuntu 26.04 to build, run and test this project. See BUILDING.md.
#
#   packaging/install-deps.sh            everything
#   packaging/install-deps.sh build      only what the build needs
#   packaging/install-deps.sh run        only what the built application needs to run
#   packaging/install-deps.sh tests      only what the tests need on top of the two above
#
# Two libraries are not in Ubuntu. Build them afterwards with packaging/build-deps.sh.
set -euo pipefail
root=$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)

build=(build-essential cmake ninja-build pkgconf git ccache gettext appstream extra-cmake-modules ladspa-sdk
  qt6-base-dev qt6-declarative-dev qt6-graphs-dev qt6-quick3d-dev
  libkirigami-dev kirigami-addons-dev libkf6colorscheme-dev libkf6config-dev libkf6configwidgets-dev
  libkf6coreaddons-dev libkf6i18n-dev libkf6iconthemes-dev libkf6qqc2desktopstyle-dev
  libpipewire-0.3-dev liblilv-dev lv2-dev libebur128-dev libfftw3-dev libtbb-dev libgsl-dev libspeexdsp-dev
  nlohmann-json3-dev libmysofa-dev libbs2b-dev libsndfile1-dev libsoundtouch-dev libzita-convolver-dev
  libsamplerate0-dev
  # for packaging/build-deps.sh
  curl ca-certificates unzip patch autoconf automake libtool make meson libabsl-dev)

# The parts of the interface that are loaded while running are the ones that the package depends on
mapfile -t qml < <(grep -oE "^ (qml6-module-[a-z0-9-]+|qt6-svg-plugins)" "$root/debian/control" | tr -d " ")
run=("${qml[@]}" pipewire pipewire-bin wireplumber breeze-icon-theme
  # the plugins that provide many of the effects
  lsp-plugins-lv2 calf-plugins mda-lv2 zam-plugins x42-plugins)

tests=(python3-numpy python3-gi python3-dbus gir1.2-atspi-2.0 at-spi2-core dbus-daemon pipewire-pulse
  xvfb xdotool imagemagick openbox bubblewrap desktop-file-utils rsync gcovr gdb)

case "${1:-all}" in
  build) packages=("${build[@]}") ;;
  run) packages=("${run[@]}") ;;
  tests) packages=("${tests[@]}") ;;
  all) packages=("${build[@]}" "${run[@]}" "${tests[@]}") ;;
  *) sed -n '2,9p' "$0"; exit 1 ;;
esac
[ "$(id -u)" = 0 ] && sudo=() || sudo=(sudo)
"${sudo[@]}" apt-get update
"${sudo[@]}" apt-get install -y "${packages[@]}"
