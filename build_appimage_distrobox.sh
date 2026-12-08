#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

if [[ -f "$script_dir/tools/build_appimage.sh" ]]; then
    root="$script_dir"
elif [[ -f "$script_dir/build_appimage.sh" ]]; then
    root=$(cd -- "$script_dir/.." && pwd)
elif [[ -f "$script_dir/../tools/build_appimage.sh" ]]; then
    root=$(cd -- "$script_dir/.." && pwd)
else
    echo "Error: Could not locate build_appimage.sh relative to $script_dir" >&2
    exit 1
fi

target_script="$root/tools/build_appimage.sh"
container="${DISTROBOX_NAME:-lapr-debian13}"

# If already inside the target container, execute the build script directly.
if [[ "${CONTAINER_ID:-}" == "$container" ]]; then
    exec "$target_script" "$@"
fi

# The container may not have Git even when the host checkout does. Resolve the
# same reachable release tag and origin remote on the host, while preserving an
# explicit override.
build_version=${TUXGRID_BUILD_VERSION:-}
origin_url=''
if command -v git >/dev/null 2>&1; then
    if [[ -z $build_version ]]; then
        build_version=$(git -C "$root" describe --tags --match 'v[0-9]*' --abbrev=0 2>/dev/null || true)
        build_version=${build_version#v}
    fi
    # The build derives the AppImage's update information from the origin remote.
    origin_url=$(git -C "$root" remote get-url origin 2>/dev/null || true)
fi
container_env=()
if [[ -n $build_version ]]; then
    container_env+=("TUXGRID_BUILD_VERSION=$build_version")
fi
if [[ -n ${TUXGRID_RELEASE_REPOSITORY:-} ]]; then
    container_env+=("TUXGRID_RELEASE_REPOSITORY=$TUXGRID_RELEASE_REPOSITORY")
elif [[ -n $origin_url ]]; then
    container_env+=("TUXGRID_ORIGIN_URL=$origin_url")
fi

if command -v distrobox >/dev/null 2>&1; then
    exec distrobox enter "$container" -- env "${container_env[@]}" "$target_script" "$@"
fi

if command -v podman >/dev/null 2>&1; then
    podman_env=()
    for assignment in "${container_env[@]}"; do
        podman_env+=(--env "$assignment")
    done
    exec podman exec --user 1000:1000 --workdir "/run/host$root" "${podman_env[@]}" "$container" "$target_script" "$@"
fi

echo "Error: Neither distrobox nor podman could execute build script inside $container." >&2
exit 1
