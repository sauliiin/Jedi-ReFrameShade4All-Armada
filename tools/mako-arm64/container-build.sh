#!/bin/bash
# Runs inside ubuntu:22.04 (see build.sh): cross-compiles for aarch64 with clang and the aarch64 GNU toolchain.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
VULKAN_HEADERS_TAG=v1.4.365            # MAKO 4.6.0's engine/vulkan-headers-revision.txt
SPIRV_HEADERS_TAG=vulkan-sdk-1.4.363.0

apt-get update -qq
apt-get install -y -qq --no-install-recommends ca-certificates git clang lld cmake ninja-build python3 make \
    pkg-config bison flex perl libjson-perl xz-utils file \
    g++-aarch64-linux-gnu binutils-aarch64-linux-gnu libc6-dev-arm64-cross \
    libx11-dev libxcb1-dev >/dev/null
git clone -q --depth=1 -b "$VULKAN_HEADERS_TAG" https://github.com/KhronosGroup/Vulkan-Headers /tmp/vkh
git clone -q --depth=1 -b "$SPIRV_HEADERS_TAG" https://github.com/KhronosGroup/SPIRV-Headers /tmp/spvh

# ----- MAKO Renderer: the Vulkan layer only (no UI, no tests) -----
mkdir -p /tmp/mako && tar -xzf "/sources/$MAKO_ARCHIVE" -C /tmp/mako --strip-components=1
# The layer only includes X11/xcb headers; it opens libX11/libxcb at run time, so the host's headers do.
mkdir -p /tmp/xinc && cp -a /usr/include/X11 /usr/include/xcb /tmp/xinc/
cat > /tmp/aarch64.cmake <<'EOF'
set(CMAKE_SYSTEM_NAME Linux)
set(CMAKE_SYSTEM_PROCESSOR aarch64)
set(CMAKE_C_COMPILER clang)
set(CMAKE_CXX_COMPILER clang++)
set(CMAKE_C_COMPILER_TARGET aarch64-linux-gnu)
set(CMAKE_CXX_COMPILER_TARGET aarch64-linux-gnu)
set(CMAKE_EXE_LINKER_FLAGS_INIT "-fuse-ld=lld")
set(CMAKE_SHARED_LINKER_FLAGS_INIT "-fuse-ld=lld")
set(CMAKE_STRIP aarch64-linux-gnu-strip)
set(CMAKE_FIND_ROOT_PATH /usr/aarch64-linux-gnu)
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
EOF
cmake -S /tmp/mako/engine -B /tmp/mako-build -G Ninja -Wno-dev \
    -DCMAKE_TOOLCHAIN_FILE=/tmp/aarch64.cmake -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_CXX_FLAGS="-isystem /tmp/xinc" -DBUILD_TESTING=OFF \
    -DMAKO_BUILD_VK_LAYER=ON -DMAKO_BUILD_UI=OFF -DMAKO_BUILD_CLI=OFF \
    -DMAKO_VULKAN_HEADERS_INCLUDE_DIR=/tmp/vkh/include >/dev/null
cmake --build /tmp/mako-build --target mako-render
aarch64-linux-gnu-strip --strip-unneeded -o /out/libmako-render.so /tmp/mako-build/mako-render/libmako-render.so

# ----- vkd3d-shader only (configure wants libvulkan for libvkd3d, which isn't built: a stub satisfies it) -----
mkdir -p /tmp/stub && echo 'void vkGetInstanceProcAddr(void){}' > /tmp/stub/v.c
aarch64-linux-gnu-gcc -shared -fPIC -o /tmp/stub/libvulkan.so /tmp/stub/v.c
mkdir -p /tmp/vkd3d && tar -xJf "/sources/$VKD3D_ARCHIVE" -C /tmp/vkd3d --strip-components=1
cd /tmp/vkd3d
./configure -q --host=aarch64-linux-gnu --disable-tests --disable-demos --disable-static \
    --without-spirv-tools --without-ncurses --without-xcb --without-opengl \
    CPPFLAGS="-I/tmp/spvh/include -I/tmp/vkh/include" CFLAGS="-O2" LDFLAGS="-L/tmp/stub"
make -s include/private/vkd3d_version.h
make -s -j"$(nproc)" libvkd3d-shader.la
aarch64-linux-gnu-strip --strip-unneeded -o /out/libvkd3d-shader.so.1 "$(readlink -f .libs/libvkd3d-shader.so.1)"

for lib in /out/libmako-render.so /out/libvkd3d-shader.so.1; do
    file "$lib"
    if aarch64-linux-gnu-readelf -d "$lib" | grep -q 'NEEDED.*libvulkan'; then
        echo "$lib links libvulkan" >&2
        exit 1
    fi
done
chown "$(stat -c %u:%g /out)" /out/libmako-render.so /out/libvkd3d-shader.so.1
