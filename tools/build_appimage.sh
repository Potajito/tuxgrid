#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
python=${PYTHON:-python3}
work="$root/build/appimage"
venv="$root/build/appimage-venv"
version=1.9.1
checksum=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0

[[ $(uname -m) == x86_64 ]] || { echo 'Only x86_64 builds are supported.' >&2; exit 1; }
"$python" -c 'import sys; assert sys.version_info[:2] == (3, 13), "Python 3.13 is required"'
build_version=${TUXGRID_BUILD_VERSION:-}
if [[ -z $build_version ]]; then
    command -v git >/dev/null || { echo 'Git is required to determine the release version; alternatively set TUXGRID_BUILD_VERSION.' >&2; exit 1; }
    build_version=$(git -C "$root" describe --tags --match 'v[0-9]*' --abbrev=0 2>/dev/null || true)
    build_version=${build_version#v}
fi
if [[ -z $build_version ]]; then
    echo 'No release tag found; fetch tags or set TUXGRID_BUILD_VERSION.' >&2
    exit 1
fi
[[ $build_version =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || { echo "Invalid build version: $build_version" >&2; exit 1; }
mkdir -p "$root/build" "$root/dist"
if [[ ! -x "$venv/bin/python" ]]; then
    "$python" -m venv "$venv"
fi
"$venv/bin/python" -c 'import sys; assert sys.version_info[:2] == (3, 13), "Build venv must use Python 3.13"'
"$venv/bin/python" -m pip install 'PySide6==6.9.3' 'pyinstaller==6.16.0' "$root"

# Keep downloaded tools and build products under the ignored build directory.
appimagetool=${APPIMAGETOOL:-"$root/build/appimagetool-$version-x86_64.AppImage"}
if [[ -z ${APPIMAGETOOL:-} ]]; then
    if [[ ! -f "$appimagetool" ]]; then
        curl -fL --retry 3 -o "$appimagetool.tmp" "https://github.com/AppImage/appimagetool/releases/download/$version/appimagetool-x86_64.AppImage"
        mv "$appimagetool.tmp" "$appimagetool"
    fi
    echo "$checksum  $appimagetool" | sha256sum -c -
    chmod +x "$appimagetool"
fi
[[ -x "$appimagetool" ]] || { echo "appimagetool is not executable: $appimagetool" >&2; exit 1; }

mkdir -p "$work"
reload_exe="$work/tuxgrid-irsdk-reload.exe"
if command -v "${MINGW_CC:-x86_64-w64-mingw32-gcc}" >/dev/null; then
    "$root/tools/build_irsdk_reload.sh" "$reload_exe"
elif [[ -f "$root/src/tuxgrid/trading_paints/bin/tuxgrid-irsdk-reload.exe" ]]; then
    cp "$root/src/tuxgrid/trading_paints/bin/tuxgrid-irsdk-reload.exe" "$reload_exe"
else
    echo "Neither ${MINGW_CC:-x86_64-w64-mingw32-gcc} nor prebuilt tuxgrid-irsdk-reload.exe was found." >&2
    exit 1
fi
output="$root/dist/TuxGrid-${build_version}-x86_64.AppImage"
printf '%s\n' "$build_version" > "$work/_build_version.txt"
"$venv/bin/python" -m PyInstaller --noconfirm --clean --onedir --name tuxgrid \
    --distpath "$work/pyinstaller-dist" --workpath "$work/pyinstaller-work" --specpath "$work" \
    --paths "$root/src" --add-data "$root/src/tuxgrid/qml:tuxgrid/qml" \
    --add-data "$reload_exe:tuxgrid/trading_paints/bin" \
    --add-data "$work/_build_version.txt:tuxgrid" \
    --runtime-hook "$root/packaging/appimage/restore_library_path.py" \
    "$root/packaging/appimage/launcher.py"

# Ship a standalone host bridge beside the launcher. The UI copies this binary
# into the user's private data directory when they choose Install Bridge.
"$venv/bin/python" -m PyInstaller --noconfirm --clean --onefile --name tuxgrid-bridge \
    --distpath "$work/bridge-dist" --workpath "$work/bridge-work" --specpath "$work/bridge-spec" \
    --add-data "$reload_exe:tuxgrid/trading_paints/bin" \
    --paths "$root/src" "$root/packaging/appimage/bridge_launcher.py"

appdir="$work/TuxGrid.AppDir"
rm -rf -- "$appdir"
mkdir -p "$appdir/usr/bin"
cp -a "$work/pyinstaller-dist/tuxgrid/." "$appdir/usr/bin/"
install -m 0755 "$work/bridge-dist/tuxgrid-bridge" "$appdir/usr/bin/tuxgrid-bridge"
cp "$root/packaging/appimage/tuxgrid.desktop" "$root/packaging/appimage/tuxgrid.svg" "$appdir/"

# Gear Lever shows X-AppImage-Version as the installed version. Both keys must
# stay in the leading [Desktop Entry] group.
desktop="$appdir/tuxgrid.desktop"
[[ $(head -n 1 "$desktop") == '[Desktop Entry]' ]] || { echo 'The desktop entry must start with [Desktop Entry].' >&2; exit 1; }
if grep -q -E '^X-App(Image-Version|Update-Info)=' "$desktop"; then
    echo 'The desktop entry must leave X-AppImage-Version and X-AppUpdate-Info to the build.' >&2
    exit 1
fi
update_information=$("$python" "$root/tools/appimage_release.py" update-info "$build_version")
if [[ -z $update_information ]]; then
    echo 'No GitHub repository found for this checkout; building without update information. Set TUXGRID_RELEASE_REPOSITORY=owner/repository to embed it.' >&2
fi
{
    echo '[Desktop Entry]'
    echo "X-AppImage-Version=$build_version"
    [[ -z $update_information ]] || echo "X-AppUpdate-Info=$update_information"
    tail -n +2 "$desktop"
} > "$desktop.new"
mv "$desktop.new" "$desktop"
cat > "$appdir/AppRun" <<'APPRUN'
#!/usr/bin/env bash
set -e
here=$(cd -- "$(dirname -- "$0")" && pwd)
exec "$here/usr/bin/tuxgrid" "$@"
APPRUN
chmod +x "$appdir/AppRun"
rm -f "$output" "$output.zsync"
appimagetool_arguments=()
[[ -z $update_information ]] || appimagetool_arguments+=(-u "$update_information")
# appimagetool 1.9.1 answers -u by running zsyncmake, and leaves the control file
# in the home directory of the current user. Its binary is therefore run directly
# with every program it may need on PATH except zsyncmake; the release file is
# written beside the AppImage below.
if [[ $(head -c 11 "$appimagetool" | tail -c 3) == $'AI\x02' ]]; then
    tool="$work/appimagetool"
    rm -rf -- "$tool"
    mkdir -p "$tool/bin"
    if ! (cd "$tool" && ARCH=x86_64 "$appimagetool" --appimage-extract >/dev/null); then
        echo "Could not extract $appimagetool" >&2
        exit 1
    fi
    bundled="$tool/squashfs-root/usr/bin"
    IFS=: read -r -a path_dirs <<< "$PATH"
    for directory in "$bundled" "${path_dirs[@]}"; do
        [[ -d $directory ]] || continue
        for program in "$directory"/*; do
            name=${program##*/}
            if [[ -f $program && -x $program && $name != zsyncmake && ! -e $tool/bin/$name ]]; then
                ln -s "$program" "$tool/bin/$name"
            fi
        done
    done
    appimagetool_command=(env PATH="$tool/bin" ARCH=x86_64 "$bundled/appimagetool")
else
    appimagetool_command=(env ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$appimagetool")
fi
if ! "${appimagetool_command[@]}" "${appimagetool_arguments[@]}" "$appdir" "$output"; then
    rm -f -- "$output"
    echo 'appimagetool failed; the AppImage was not kept.' >&2
    exit 1
fi

if [[ -n $update_information ]]; then
    if zsyncmake=$(command -v zsyncmake); then
        # Update managers compare this file's SHA-1 with the installed AppImage.
        "$zsyncmake" "$output" -o "$output.zsync" -u "$(basename "$output")"
    else
        echo 'zsyncmake was not found, so no .zsync control file was written. Install the zsync package to write it.' >&2
    fi
fi
chmod +x "$output"
printf '\nAppImage: %s\n' "$output"
[[ ! -f $output.zsync ]] || printf 'Zsync: %s\n' "$output.zsync"
