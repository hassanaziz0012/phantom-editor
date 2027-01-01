#!/usr/bin/env bash
# Run one CPU-heavy B-roll command (setup, layout, snap, render, ffmpeg, Chrome shots) without starving the
# desktop. Usage: bash heavy.sh <command> [args...]
#
# - One heavy job at a time across every session/project: a shared flock (~/.cache/phantom/broll-cpu.lock).
# - Core 0 is left to the desktop (taskset), the job runs at nice 19 / idle IO, and under a systemd scope
#   capped at HEAVY_CPU (default 250%) and HEAVY_MEM (default 6G). The job gets no session bus: with one, Chrome
#   asks systemd for a scope of its own and leaves the caps behind.
# - RENDER_WORKERS / FFMPEG_THREADS default to 2 / 3 so Chrome and ffmpeg don't oversubscribe the 3 cores.
# - HEAVY_NOLOCK=1 keeps the limits but skips the lock: for short foreground steps (a Short's layout/snap/
#   compose) that must not wait half an hour behind a long-form render. Core 0 stays free either way.
# - The command gets HEAVY_ACTIVE: the kit's scripts start themselves under heavy.sh when it is unset, and a
#   heavy.sh inside a job that holds the lock doesn't wait for it again.
#
# Why: a full-tilt render pinned all 4 cores; GNOME Shell's real-time KMS thread then overran its
# RLIMIT_RTTIME and the kernel SIGKILLed the shell, dropping the user to the login screen (2026-12-09).
set -euo pipefail
[ $# -gt 0 ] || { echo "usage: heavy.sh <command> [args...]" >&2; exit 2; }
LOCK="${HEAVY_LOCK:-$HOME/.cache/phantom/broll-cpu.lock}"
mkdir -p "$(dirname "$LOCK")"
NCPU=$(nproc)
CPUS="${HEAVY_CPUS:-1-$((NCPU - 1))}"; [ "$NCPU" -gt 1 ] || CPUS=0
export RENDER_WORKERS="${RENDER_WORKERS:-2}" FFMPEG_THREADS="${FFMPEG_THREADS:-3}"
[ "${HEAVY_ACTIVE:-}" != locked ] || HEAVY_NOLOCK=1   # the job around this one holds the lock: waiting would deadlock
ACTIVE=locked; [ "${HEAVY_NOLOCK:-0}" != 1 ] || ACTIVE="${HEAVY_ACTIVE:-nolock}"
RUN=(taskset -c "$CPUS" nice -n 19 ionice -c 3 env DBUS_SESSION_BUS_ADDRESS=unix:path=/nonexistent HEAVY_ACTIVE="$ACTIVE" "$@")
if command -v systemd-run >/dev/null && systemctl --user show-environment >/dev/null 2>&1; then
  RUN=(systemd-run --user --scope --quiet --collect -p "CPUQuota=${HEAVY_CPU:-250%}" \
       -p "MemoryMax=${HEAVY_MEM:-6G}" -p MemorySwapMax=1G "${RUN[@]}")
fi
[ "${HEAVY_NOLOCK:-0}" = 1 ] && exec "${RUN[@]}"
exec flock "$LOCK" "${RUN[@]}"
