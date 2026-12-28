#!/bin/bash
# Builds the small FFmpeg the player uses, from an unpacked FFmpeg source folder: build-ffmpeg.sh <source folder> <where to put it>
# Then: FFMPEG_DIR=<where> cargo build --release
set -e; cd "$1"; ./configure --prefix="$2" --disable-everything --disable-programs --disable-doc --disable-avdevice --disable-avfilter --disable-postproc --disable-autodetect \
  --enable-pic --enable-static --disable-shared --disable-debug --enable-decoder=h264,hevc,vp9,vp8,aac,mp3,opus,flac,pcm_s16le,pcm_s24le,mjpeg \
  --enable-parser=h264,hevc,vp9,aac,opus,mpegaudio --enable-demuxer=mov,matroska,wav,mp3 --enable-protocol=file,http,tcp --enable-bsf=h264_mp4toannexb,hevc_mp4toannexb,vp9_superframe_split
make -j"$(nproc)" install
