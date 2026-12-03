#!/bin/bash
# Builds the two ARM64 files the plugin downloads for MAKO frame generation on Armada:
#   libmako-render.so      MAKO Renderer 4.6.0's Vulkan layer (GPL-3.0-or-later), unmodified source
#   libvkd3d-shader.so.1   vkd3d-shader 1.19 (LGPL-2.1-or-later), unmodified source; MAKO uses it to read the
#                          frame generation shaders of the default Lossless Scaling branch (DirectX bytecode)
# Runs on an x86_64 Linux host with Docker or Podman: cross-compiles in ubuntu:22.04, as MAKO's own releases do.
# Usage: tools/mako-arm64/build.sh [output dir]   (default: tools/mako-arm64/out)
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
out="$(mkdir -p "${1:-$here/out}" && cd "${1:-$here/out}" && pwd)"
sources="$out/sources"
mkdir -p "$sources"

MAKO_URL="https://github.com/eugeniosegala/MAKO/archive/refs/tags/render-v4.6.0.tar.gz"
MAKO_ARCHIVE="MAKO-render-v4.6.0.tar.gz"
MAKO_SHA256="0ac531516f52c22694b7ded5486864fcacbc030653d55f0b9fefa8a286dad09e"
VKD3D_URL="https://dl.winehq.org/vkd3d/source/vkd3d-1.19.tar.xz"
VKD3D_ARCHIVE="vkd3d-1.19.tar.xz"
VKD3D_SHA256="034613605baab8ba84674f8d272cf22b5e86bc6bc03fc5728ef9bce07308baa6"

fetch() {
    local url="$1" name="$2" sha="$3"
    if [[ ! -f "$sources/$name" ]] || ! echo "$sha  $sources/$name" | sha256sum -c --quiet - 2>/dev/null; then
        curl -fsSL --retry 3 -o "$sources/$name.part" "$url"
        mv "$sources/$name.part" "$sources/$name"
    fi
    echo "$sha  $sources/$name" | sha256sum -c --quiet -
}
fetch "$MAKO_URL" "$MAKO_ARCHIVE" "$MAKO_SHA256"
fetch "$VKD3D_URL" "$VKD3D_ARCHIVE" "$VKD3D_SHA256"

runtime="$(command -v docker || command -v podman || true)"
if [[ -z "$runtime" ]]; then
    echo "Docker or Podman is needed." >&2
    exit 1
fi
"$runtime" run --rm --platform linux/amd64 \
    -e MAKO_ARCHIVE="$MAKO_ARCHIVE" -e VKD3D_ARCHIVE="$VKD3D_ARCHIVE" \
    -v "$sources:/sources:ro" -v "$here/container-build.sh:/container-build.sh:ro" -v "$out:/out" \
    ubuntu:22.04 bash /container-build.sh

cd "$out"
sha256sum libmako-render.so libvkd3d-shader.so.1 | tee SHA256SUMS
