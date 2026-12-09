#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
src="$root/src/tuxgrid/trading_paints/native/tuxgrid_irsdk_reload.c"
out=${1:-"$root/src/tuxgrid/trading_paints/bin/tuxgrid-irsdk-reload.exe"}
cc=${MINGW_CC:-x86_64-w64-mingw32-gcc}

command -v "$cc" >/dev/null || {
    echo "Cross-compiler not found: $cc" >&2
    exit 1
}

mkdir -p "$(dirname -- "$out")"
"$cc" -Os -s -Wall -Wextra -Werror -nostdlib -fno-builtin \
    -Wl,--subsystem,windows -e tuxgrid_reload_entry \
    "$src" -o "$out" -lkernel32 -luser32
