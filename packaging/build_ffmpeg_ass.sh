#!/usr/bin/env bash
set -euo pipefail

# 在含有 archives/ 的全新构建目录中，通过 UCRT64 Bash 运行。
if [[ $# != 2 ]]; then
    echo 'Usage: bash build_ffmpeg_ass.sh <cmake.exe> <ninja.exe>' >&2
    exit 1
fi
cmake=$(cygpath -a "$1")
ninja=$(cygpath -am "$2")
if [[ $(gcc -dumpmachine) != x86_64-w64-mingw32 || $(gcc -dumpfullversion) != 16.1.0 ]]; then
    echo 'Use MSYS2 UCRT64 GCC 16.1.0.' >&2
    exit 1
fi
if [[ $(pkg-config --modversion zlib) != 1.3.2 ]]; then
    echo 'Use MSYS2 UCRT64 zlib 1.3.2-2.' >&2
    exit 1
fi
nasm -v

(
    cd archives
    sha256sum -c <<'CHECKSUMS'
1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433  ffmpeg-9.1.tar.xz
93cd47eb719c325107f2d3cf087d06299e944c3b48a40b55537302304dea1dd5  freetype-2.15.0.tar.xz
e2ec49090744383cdbe7df808c1cedaafba06a97be8dc4211fe546ba585f12cb  harfbuzz-15.2.0.tar.xz
1de5e8073d035388b71d0b2d452b1da1f8caeea8a7702997b401fe1b6250727f  fribidi-1.0.18.tar.xz
2dca25c0e0c837ddf00b52011b3f82cac1e4ddd3ad018227806b0c2288864acc  libass-0.17.5.tar.xz
CHECKSUMS
)

mkdir src
for archive in ffmpeg-9.1 freetype-2.15.0 harfbuzz-15.2.0 fribidi-1.0.18 libass-0.17.5; do
    # Windows 无需为构建创建 HarfBuzz 的文档符号链接。
    tar -xf "archives/$archive.tar.xz" -C src --exclude=harfbuzz-15.2.0/CLAUDE.md
done
prefix=$(cygpath -am "$PWD/prefix")
toolchain=$(cygpath -am /ucrt64)
jobs=$(nproc)
cmake_options=(
    -G Ninja "-DCMAKE_MAKE_PROGRAM=$ninja"
    "-DCMAKE_C_COMPILER=$toolchain/bin/gcc.exe" "-DCMAKE_CXX_COMPILER=$toolchain/bin/g++.exe"
    "-DCMAKE_INSTALL_PREFIX=$prefix" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF
)

"$cmake" -S src/freetype-2.15.0 -B freetype "${cmake_options[@]}" \
    -DFT_DISABLE_HARFBUZZ=ON -DFT_DISABLE_BZIP2=ON -DFT_DISABLE_PNG=ON \
    -DFT_DISABLE_BROTLI=ON -DFT_DISABLE_HVF=ON -DFT_REQUIRE_ZLIB=ON \
    -DZLIB_USE_STATIC_LIBS=ON "-DZLIB_ROOT=$toolchain"
"$cmake" --build freetype --parallel "$jobs"
"$cmake" --install freetype

"$cmake" -S src/harfbuzz-15.2.0 -B harfbuzz "${cmake_options[@]}" \
    "-DCMAKE_PREFIX_PATH=$prefix" -DHB_HAVE_FREETYPE=ON -DHB_BUILD_SUBSET=OFF \
    -DHB_BUILD_RASTER=OFF -DHB_BUILD_VECTOR=OFF -DHB_BUILD_GPU=OFF -DHB_BUILD_UTILS=OFF
"$cmake" --build harfbuzz --parallel "$jobs"
"$cmake" --install harfbuzz

mkdir fribidi libass ffmpeg
(
    cd fribidi
    ../src/fribidi-1.0.18/configure --prefix="$prefix" --host=x86_64-w64-mingw32 \
        --enable-shared --disable-static
    # 只编译和安装 DLL、头文件、导入库和 pkg-config 描述。
    make -j"$jobs" -C lib
    make -C lib install
    make install-pkgconfigDATA
)
# 其余库静态链接，FriBidi 明确选用 DLL 导入库。
sed -i 's/ -lfribidi$/ -l:libfribidi.dll.a/' "$prefix/lib/pkgconfig/fribidi.pc"

export PKG_CONFIG_PATH="$prefix/lib/pkgconfig"
export PKG_CONFIG_LIBDIR="$toolchain/lib/pkgconfig"
(
    cd libass
    ac_cv_header_iconv_h=no ../src/libass-0.17.5/configure --prefix="$prefix" --host=x86_64-w64-mingw32 \
        --enable-static --disable-shared --enable-directwrite --disable-coretext \
        --disable-fontconfig --disable-libunibreak
    make -j"$jobs"
    make install
)

(
    cd ffmpeg
    bash ../src/ffmpeg-9.1/configure \
        --arch=x86_64 --disable-autodetect --enable-static --disable-shared \
        --disable-ffplay --disable-doc --disable-debug --enable-zlib --enable-libass \
        --pkg-config-flags=--static --extra-ldflags=-static --extra-libs=-lstdc++
    make -j"$jobs" SRC_PATH=../src/ffmpeg-9.1 SRC_LINK=../src/ffmpeg-9.1 ffmpeg.exe ffprobe.exe
)
