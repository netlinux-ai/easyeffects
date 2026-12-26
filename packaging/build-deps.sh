#!/usr/bin/env bash
# Build the libraries that Ubuntu does not package, into .dev/deps.
# WebRTC audio processing 2.1 is patched because recent Abseil versions
# removed the absl::Nullable and absl::Nonnull aliases.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."

PREFIX="$PWD/.dev/deps"
WORK="$PWD/.dev/deps-build"
PATCH="$PWD/packaging/webrtc-abseil.patch"
JOBS="${JOBS:-$(nproc)}"

RNNOISE=2e3c812c62c32b3ac486c3cd4f4894e6f57d45fd
RNNOISE_SHA=5bb718f676214097c5cd0b8defbed1cef50f26c4cea981df5bc7a3abd4b4ea15
MODEL=4ac81c5c0884ec4bd5907026aaae16209b7b76cd9d7f71af582094a2f98f4b43
WEBRTC=webrtc-audio-processing-2.1
WEBRTC_SHA=35e86b986d02ea15f3d04741a1a5a735ba399bc0fac0ee089c39480e35fc3253

rm -rf "$WORK"
mkdir -p "$WORK" "$PREFIX/licenses"
cd "$WORK"

curl -fsSL -o rnnoise.zip "https://github.com/xiph/rnnoise/archive/$RNNOISE.zip" & a=$!
curl -fsSL -o model.tar.gz "https://media.xiph.org/rnnoise/models/rnnoise_data-$MODEL.tar.gz" & b=$!
curl -fsSL -o webrtc.tar.gz "https://freedesktop.org/software/pulseaudio/webrtc-audio-processing/$WEBRTC.tar.gz" & c=$!
wait $a; wait $b; wait $c

sha256sum -c <<SUMS
$RNNOISE_SHA  rnnoise.zip
$MODEL  model.tar.gz
$WEBRTC_SHA  webrtc.tar.gz
SUMS

unzip -q rnnoise.zip
tar xzf model.tar.gz -C "rnnoise-$RNNOISE"
tar xzf webrtc.tar.gz

(
  cd "rnnoise-$RNNOISE"
  autoreconf -isf
  ./configure --prefix="$PREFIX" --disable-static --disable-examples --disable-doc CFLAGS="-O2 -g"
  make -j"$JOBS"
  make install
  cp COPYING "$PREFIX/licenses/rnnoise"
) > rnnoise.log 2>&1 || { tail -30 rnnoise.log; exit 1; }

(
  cd "$WEBRTC"
  patch -p1 < "$PATCH"
  meson setup build --prefix="$PREFIX" --libdir=lib --buildtype=release --wrap-mode=nodownload
  ninja -C build -j"$JOBS"
  meson install -C build
  cp COPYING "$PREFIX/licenses/webrtc-audio-processing"
) > webrtc.log 2>&1 || { grep -m10 "error" webrtc.log; tail -10 webrtc.log; exit 1; }

echo "Libraries are ready in $PREFIX"
