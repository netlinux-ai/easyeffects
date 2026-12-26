#!/bin/sh
# Build the .deb from the committed tree, entirely inside .dev/release.
# dpkg-buildpackage writes its output next to the source directory, so the
# source is exported into .dev/release/src and the .deb lands in .dev/release/.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
out="$root/.dev/release"
export EE_DEPS="$root/.dev/deps" CCACHE_DIR="$root/.dev/ccache"
[ -e "$EE_DEPS/lib/librnnoise.so" ] || "$root/packaging/build-deps.sh"
mkdir -p "$out"
rm -rf "$out/src"
mkdir -p "$out/src"
git -C "$root" archive HEAD | tar -x -C "$out/src"
cd "$out/src"
dpkg-buildpackage -b -us -uc
ls -l "$out"/*.deb
