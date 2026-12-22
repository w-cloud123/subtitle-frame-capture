#!/usr/bin/env bash
set -euo pipefail

# 在包含 ffmpeg-9.1 源码目录的目录中运行。
if [[ ! -f ffmpeg-9.1/configure ]]; then
    echo 'Extract ffmpeg-9.1.tar.xz beside this script and run it from that directory.' >&2
    exit 1
fi
if [[ $(gcc -dumpmachine) != x86_64-w64-mingw32 || $(gcc -dumpfullversion) != 16.1.0 ]]; then
    echo 'Use the documented MSYS2 UCRT64 GCC 16.1.0 toolchain.' >&2
    exit 1
fi
if [[ $(pkg-config --modversion zlib) != 1.3.2 ]]; then
    echo 'Use MSYS2 UCRT64 zlib 1.3.2-2.' >&2
    exit 1
fi
nasm -v
mkdir build
cd build
bash ../ffmpeg-9.1/configure \
    --arch=x86_64 --disable-autodetect --enable-static --disable-shared \
    --disable-ffplay --disable-doc --disable-debug --enable-zlib --extra-ldflags=-static
make -j"$(nproc)" SRC_PATH=../ffmpeg-9.1 SRC_LINK=../ffmpeg-9.1 ffmpeg.exe ffprobe.exe