"""Import AppImages to stable paths and manage GitHub release updates.

The module is deliberately independent of Qt. Update metadata is stored beside
the managed image so the companion profile only needs its stable executable
path.
"""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import stat
import struct
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import fcntl
from typing import Any, Callable


GITHUB_API = "https://api.github.com"
USER_AGENT = "tuxgrid"
REQUEST_TIMEOUT = 20
MAX_API_BYTES = 8 * 1024 * 1024
_MARKER_SUFFIX = ".tuxgrid.json"
_ALLOWED_ASSET_HOSTS = {
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
_REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
# The AppImage bundles its own OpenSSL, whose compiled-in trust directory may
# not exist on the host. Load the usual system trust locations explicitly.
_CA_LOCATIONS = (
    "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu
    "/etc/pki/tls/certs/ca-bundle.crt",  # Fedora, RHEL, Arch
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # Fedora, RHEL
    "/etc/ssl/cert.pem",  # Fedora, openSUSE
    "/etc/ssl/certs",
    "/etc/pki/tls/certs",
)
_ARCH_ALIASES = {
    "x86_64": {"x86_64", "amd64"},
    "aarch64": {"aarch64", "arm64"},
    "i386": {"i386", "i686", "x86"},
    "arm": {"arm", "armv7", "armhf"},
    "riscv64": {"riscv64"},
}


class AppImageError(RuntimeError):
    """An AppImage could not be inspected, managed, or updated safely."""


@dataclass(frozen=True)
class GithubUpdateConfig:
    """GitHub release selection for one managed AppImage.

    ``asset_pattern`` uses shell-style glob syntax (``*`` and ``?``), as in
    Gear Lever. ``release`` can be ``latest``, ``latest-pre``, ``latest-all``
    or an exact GitHub tag name.
    """

    repository: str
    asset_pattern: str
    allow_prereleases: bool = False
    release: str = "latest"

    def __post_init__(self) -> None:
        if not isinstance(self.repository, str) or not _REPOSITORY_RE.fullmatch(self.repository):
            raise ValueError("GitHub repository must be owner/repository")
        if (not isinstance(self.asset_pattern, str) or not self.asset_pattern
                or "\0" in self.asset_pattern or "/" in self.asset_pattern):
            raise ValueError("asset pattern must be a filename glob")
        if not self.asset_pattern.lower().endswith(".appimage"):
            raise ValueError("asset pattern must select an .AppImage file")
        if not isinstance(self.allow_prereleases, bool):
            raise ValueError("allow_prereleases must be a boolean")
        if (not isinstance(self.release, str) or not self.release
                or "\0" in self.release or "/" in self.release):
            raise ValueError("release must be a selector or tag name")


@dataclass(frozen=True)
class AppImageInspection:
    path: Path
    architecture: str | None
    embedded_github: GithubUpdateConfig | None


@dataclass(frozen=True)
class GithubUpdate:
    asset_id: int
    asset_name: str
    tag_name: str
    published_at: str | None
    download_url: str
    size: int
    digest: str | None
    installed_match: bool | None


def _default_managed_dir() -> Path:
    data_home = os.environ.get("XDG_DATA_HOME")
    if data_home and Path(data_home).is_absolute():
        base = Path(data_home)
    else:
        base = Path.home() / ".local" / "share"
    return base / "tuxgrid" / "companions"


def _ssl_context() -> ssl.SSLContext:
    """A client TLS context that also trusts the system CA bundle explicitly.

    ``create_default_context`` alone relies on the OpenSSL default paths, which
    inside the AppImage point at a directory that does not exist on most
    distributions. ``SSL_CERT_FILE`` and ``SSL_CERT_DIR`` keep precedence.
    """
    context = ssl.create_default_context()
    for location in _CA_LOCATIONS:
        try:
            if os.path.isdir(location):
                context.load_verify_locations(capath=location)
            elif os.path.isfile(location):
                context.load_verify_locations(cafile=location)
        except (OSError, ssl.SSLError):
            continue
    return context


def _open(request: urllib.request.Request, handler: type[urllib.request.HTTPRedirectHandler]):
    opener = urllib.request.build_opener(
        handler(), urllib.request.HTTPSHandler(context=_ssl_context())
    )
    return opener.open(request, timeout=REQUEST_TIMEOUT)


def _request_error(action: str, exc: Exception) -> AppImageError:
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, ssl.SSLCertVerificationError):
        return AppImageError(
            f"{action} failed: the system could not verify GitHub's TLS certificate. "
            "Check the system CA certificates or SSL_CERT_FILE."
        )
    if isinstance(reason, ssl.SSLError):
        return AppImageError(f"{action} failed: TLS error {reason.reason or reason}")
    return AppImageError(f"{action} failed: {exc}")


def _marker_path(path: Path) -> Path:
    return path.with_name(path.name + _MARKER_SUFFIX)


def _read_elf(path: Path) -> tuple[str | None, bytes | None]:
    """Read ELF machine and optional .upd_info section without external tools."""
    try:
        with path.open("rb") as stream:
            ident = stream.read(64)
            if len(ident) < 16 or ident[:4] != b"\x7fELF":
                raise AppImageError("file is not an ELF AppImage")
            elf_class = ident[4]
            encoding = ident[5]
            if elf_class not in (1, 2) or encoding not in (1, 2):
                raise AppImageError("AppImage has an unsupported ELF format")
            endian = "<" if encoding == 1 else ">"
            if elf_class == 2:
                stream.seek(16)
                header = stream.read(48)
                if len(header) != 48:
                    raise AppImageError("truncated ELF header")
                values = struct.unpack(endian + "HHIQQQIHHHHHH", header)
                machine, section_offset = values[1], values[5]
                section_entry_size, section_count, names_index = values[10:13]
                section_format = endian + "IIQQQQIIQQ"
            else:
                stream.seek(16)
                header = stream.read(36)
                if len(header) != 36:
                    raise AppImageError("truncated ELF header")
                values = struct.unpack(endian + "HHIIIIIHHHHHH", header)
                machine, section_offset = values[1], values[5]
                section_entry_size, section_count, names_index = values[10:13]
                section_format = endian + "IIIIIIIIII"
            architecture = {
                3: "i386",
                40: "arm",
                62: "x86_64",
                183: "aarch64",
                243: "riscv64",
            }.get(machine)
            expected_section_size = struct.calcsize(section_format)
            if not section_count or section_count > 65535 or section_entry_size < expected_section_size:
                return architecture, None
            file_size = path.stat().st_size
            if section_offset + section_entry_size * section_count > file_size:
                return architecture, None

            sections: list[tuple[int, int, int]] = []
            for index in range(section_count):
                stream.seek(section_offset + section_entry_size * index)
                raw = stream.read(expected_section_size)
                if len(raw) != expected_section_size:
                    return architecture, None
                values = struct.unpack(section_format, raw)
                if elf_class == 2:
                    name_index, offset, size = values[0], values[4], values[5]
                else:
                    name_index, offset, size = values[0], values[4], values[5]
                if offset + size > file_size:
                    return architecture, None
                sections.append((name_index, offset, size))
            if names_index >= len(sections):
                return architecture, None
            _, names_offset, names_size = sections[names_index]
            stream.seek(names_offset)
            section_names = stream.read(names_size)
            for name_index, offset, size in sections:
                end = section_names.find(b"\0", name_index)
                if name_index >= len(section_names) or end < 0:
                    continue
                if section_names[name_index:end] == b".upd_info":
                    stream.seek(offset)
                    return architecture, stream.read(size)
            return architecture, None
    except OSError as exc:
        raise AppImageError(f"cannot read AppImage: {exc}") from exc
    except struct.error as exc:
        raise AppImageError("AppImage has a malformed ELF header") from exc


def _update_string(section: bytes | None) -> str | None:
    # AppImage's .upd_info currently uses a NUL-terminated ASCII string.
    if not section:
        return None
    return section.split(b"\0", 1)[0].decode("ascii", errors="ignore").strip() or None


def _parse_embedded_update(section: bytes | None) -> GithubUpdateConfig | None:
    raw = _update_string(section)
    if not raw or not raw.startswith("gh-releases-zsync|"):
        return None
    fields = raw.split("|")
    if len(fields) != 5:
        return None
    _, owner, repository, release, asset_pattern = fields
    if asset_pattern.lower().endswith(".zsync"):
        asset_pattern = asset_pattern[:-len(".zsync")]
    if not asset_pattern.lower().endswith(".appimage"):
        return None
    try:
        return GithubUpdateConfig(
            repository=f"{owner}/{repository}",
            asset_pattern=asset_pattern,
            allow_prereleases=release in {"latest-pre", "latest-all"},
            release=release,
        )
    except ValueError:
        return None


def inspect_appimage(path: str | os.PathLike[str]) -> AppImageInspection:
    image = Path(path).expanduser().resolve(strict=True)
    if not image.is_file():
        raise AppImageError("AppImage path is not a regular file")
    _validate_appimage_format(image)
    architecture, update_section = _read_elf(image)
    return AppImageInspection(image, architecture, _parse_embedded_update(update_section))


def embedded_update_information(path: str | os.PathLike[str]) -> str | None:
    """The raw update information string in an AppImage's ``.upd_info`` section."""
    image = Path(path).expanduser().resolve(strict=True)
    if not image.is_file():
        raise AppImageError("AppImage path is not a regular file")
    _validate_appimage_format(image)
    return _update_string(_read_elf(image)[1])


def _validate_appimage_format(path: Path) -> None:
    """Require an ELF AppImage marker and its format-specific signature."""
    _read_elf(path)
    try:
        with path.open("rb") as stream:
            stream.seek(8)
            magic = stream.read(3)
            if magic == b"AI\x02":
                return
            if magic == b"AI\x01":
                stream.seek(32769)
                if stream.read(5) == b"CD001":
                    return
    except OSError as exc:
        raise AppImageError(f"cannot inspect AppImage format: {exc}") from exc
    raise AppImageError("file does not have a recognized AppImage format marker")


def _safe_name(name: str) -> str:
    name = Path(name).name.strip()
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip(".-_")
    if name.lower().endswith(".appimage"):
        name = name[:-len(".appimage")]
    if not name:
        raise ValueError("AppImage name must contain letters or numbers")
    return f"{name}.AppImage"


_ARCH_TOKENS = {"x86_64", "x86", "amd64", "aarch64", "arm64", "armhf", "armv7", "i386", "i686", "riscv64",
                "linux", "gnu"}


def suggest_appimage_name(filename: str) -> str:
    """A short companion name for an AppImage filename.

    ``irFFB-0.3-x86_64(2).AppImage`` becomes ``irFFB``. Download copies,
    architecture, platform and trailing version tokens are removed; the result
    keeps the characters the managed filename allows.
    """
    stem = Path(filename).name
    if stem.lower().endswith(".appimage"):
        stem = stem[: -len(".appimage")]
    # Browser download copies: "name(2).AppImage", "name (1).AppImage".
    stem = re.sub(r"(?i)(\s*\(\d+\))+$", "", stem)
    suffixes = (
        rf"(?:{('|'.join(sorted(_ARCH_TOKENS)))}|copy)",  # x86_64, linux, "copy"
        r"\d+(?:\.\d+)*[-_.]?(?:alpha|beta|rc|pre|dev|nightly)\d*",  # 1.2.3-beta
        r"v?\d[\w.]*",  # 0.3, v2, 2026-12-05 (one token at a time)
    )
    while True:
        trimmed = stem
        for suffix in suffixes:
            trimmed = re.sub(rf"(?i)(?:^|[-_. ]){suffix}$", "", trimmed)
        if trimmed == stem:
            break
        stem = trimmed
    return re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip(".-_") or "AppImage"


def _atomic_json(path: Path, data: dict[str, Any], *, exclusive: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, 0o600)
        if exclusive:
            os.link(temp, path)
        else:
            os.replace(temp, path)
        _fsync_dir(path.parent)
    finally:
        temp.unlink(missing_ok=True)


def _fsync_dir(path: Path) -> None:
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        os.fsync(fd)
    except OSError:
        return
    finally:
        if fd is not None:
            os.close(fd)


def _copy_to_temp(source: Path, target_dir: Path, *, mode: int | None = None) -> Path:
    fd, temp_name = tempfile.mkstemp(prefix=".tuxgrid-appimage-", suffix=".tmp", dir=target_dir)
    temp = Path(temp_name)
    try:
        with source.open("rb") as src, os.fdopen(fd, "wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
            dst.flush()
            os.fsync(dst.fileno())
        os.chmod(temp, mode if mode is not None else 0o700)
        return temp
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def install_managed_appimage(
    source: str | os.PathLike[str],
    name: str,
    managed_dir: str | os.PathLike[str] | None = None,
) -> Path:
    """Copy an AppImage to a stable managed filename without replacing files."""
    source_path = Path(source).expanduser().resolve(strict=True)
    source_stat = source_path.stat()
    if not stat.S_ISREG(source_stat.st_mode):
        raise AppImageError("source AppImage must be a regular file")
    inspection = inspect_appimage(source_path)
    target_dir = Path(managed_dir).expanduser() if managed_dir is not None else _default_managed_dir()
    target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = target_dir / _safe_name(name)
    marker = _marker_path(target)
    if target.exists() or target.is_symlink() or marker.exists() or marker.is_symlink():
        if _same_image(source_path, source_stat, target):
            return target
        raise FileExistsError(f"managed AppImage already exists: {target}")
    temp = _copy_to_temp(source_path, target_dir)
    marker_created = False
    try:
        arch, _ = _read_elf(temp)
        if arch != inspection.architecture:
            raise AppImageError("source AppImage changed while it was being imported")
        # Hard-link creation is an atomic no-replace operation on the same
        # filesystem, unlike os.replace which could clobber a racing file.
        os.link(temp, target)
        _atomic_json(marker, {
            "schema_version": 1,
            "managed_by": "tuxgrid",
            "filename": target.name,
            "github": None,
            "installed_asset_id": None,
            "installed_tag": None,
        }, exclusive=True)
        marker_created = True
        temp.unlink()
        _fsync_dir(target_dir)
        return target
    except BaseException:
        if marker_created:
            marker.unlink(missing_ok=True)
        if target.exists() and temp.exists():
            try:
                target_stat, temp_stat = target.stat(), temp.stat()
                if (target_stat.st_dev, target_stat.st_ino) == (temp_stat.st_dev, temp_stat.st_ino):
                    target.unlink()
            except OSError:
                pass
        temp.unlink(missing_ok=True)
        raise


def _same_image(source: Path, source_stat: os.stat_result, target: Path) -> bool:
    """Whether ``target`` is an intact managed copy of the same bytes as ``source``."""
    try:
        if not target.is_file() or target.is_symlink() or _read_marker(target) is None:
            return False
        target_stat = target.stat()
        if (target_stat.st_dev, target_stat.st_ino) == (source_stat.st_dev, source_stat.st_ino):
            return True
        return target_stat.st_size == source_stat.st_size and _sha256(source) == _sha256(target)
    except (OSError, AppImageError):
        return False


def _read_marker(path: Path) -> dict[str, Any] | None:
    marker = _marker_path(path)
    if marker.is_symlink():
        raise AppImageError("managed AppImage metadata must not be a symbolic link")
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError) as exc:
        raise AppImageError(f"managed AppImage metadata is unreadable: {exc}") from exc
    if (
        not isinstance(data, dict)
        or data.get("schema_version") != 1
        or data.get("managed_by") != "tuxgrid"
        or data.get("filename") != path.name
    ):
        raise AppImageError("managed AppImage metadata is invalid")
    return data


def is_managed_appimage(path: str | os.PathLike[str]) -> bool:
    image = Path(path).expanduser().resolve()
    return _read_marker(image) is not None


def _config_from_dict(data: Any) -> GithubUpdateConfig | None:
    if data is None:
        return None
    if not isinstance(data, dict):
        raise AppImageError("GitHub update configuration is invalid")
    try:
        return GithubUpdateConfig(
            repository=data["repository"],
            asset_pattern=data["asset_pattern"],
            allow_prereleases=data.get("allow_prereleases", False),
            release=data.get("release", "latest"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise AppImageError(f"GitHub update configuration is invalid: {exc}") from exc


def _config_to_dict(config: GithubUpdateConfig | None) -> dict[str, Any] | None:
    if config is None:
        return None
    return {
        "repository": config.repository,
        "asset_pattern": config.asset_pattern,
        "allow_prereleases": config.allow_prereleases,
        "release": config.release,
    }


def save_github_config(
    managed_path: str | os.PathLike[str], config: GithubUpdateConfig | None
) -> None:
    image = Path(managed_path).expanduser().resolve(strict=True)
    marker = _read_marker(image)
    if marker is None:
        raise AppImageError("AppImage must be imported before configuring updates")
    if config is not None and not isinstance(config, GithubUpdateConfig):
        raise TypeError("config must be GithubUpdateConfig or None")
    current_sha = _sha256(image)
    stored_config = _config_from_dict(marker.get("github"))
    if marker.get("installed_sha256") != current_sha or stored_config != config:
        marker["installed_asset_id"] = None
        marker["installed_tag"] = None
    marker["github"] = None if config is None else {
        "repository": config.repository,
        "asset_pattern": config.asset_pattern,
        "allow_prereleases": config.allow_prereleases,
        "release": config.release,
    }
    marker["installed_sha256"] = current_sha
    _atomic_json(_marker_path(image), marker)


def load_github_config(managed_path: str | os.PathLike[str]) -> GithubUpdateConfig | None:
    image = Path(managed_path).expanduser().resolve()
    marker = _read_marker(image)
    if marker is None:
        return None
    return _config_from_dict(marker.get("github"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _validate_api_url(url: str) -> None:
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname != "api.github.com"
            or parsed.username is not None or parsed.password is not None
            or parsed.port not in (None, 443)):
        raise AppImageError("GitHub API returned an unexpected URL")


def _request_json(url: str) -> Any:
    _validate_api_url(url)
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    })
    try:
        with _open(request, _ApiRedirectHandler) as response:
            payload = response.read(MAX_API_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise AppImageError("GitHub repository or release was not found") from exc
        if exc.code == 403 and exc.headers.get("X-RateLimit-Remaining") == "0":
            raise AppImageError("GitHub API rate limit reached; try again later") from exc
        raise AppImageError(f"GitHub request failed with HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise _request_error("GitHub request", exc) from exc
    if len(payload) > MAX_API_BYTES:
        raise AppImageError("GitHub API response exceeded the size limit")
    try:
        return json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AppImageError("GitHub returned invalid JSON") from exc


def _release_data(config: GithubUpdateConfig) -> list[dict[str, Any]]:
    owner, repository = config.repository.split("/", 1)
    encoded_owner = urllib.parse.quote(owner, safe="")
    encoded_repo = urllib.parse.quote(repository, safe="")
    if config.release not in {"latest", "latest-pre", "latest-all"}:
        tag = urllib.parse.quote(config.release, safe="")
        data = _request_json(f"{GITHUB_API}/repos/{encoded_owner}/{encoded_repo}/releases/tags/{tag}")
        return [data] if isinstance(data, dict) else []
    if config.release == "latest" and not config.allow_prereleases:
        data = _request_json(f"{GITHUB_API}/repos/{encoded_owner}/{encoded_repo}/releases/latest")
        return [data] if isinstance(data, dict) else []
    url = f"{GITHUB_API}/repos/{encoded_owner}/{encoded_repo}/releases?per_page=100"
    data = _request_json(url)
    if not isinstance(data, list):
        raise AppImageError("GitHub release response has an unexpected format")
    releases = [r for r in data if isinstance(r, dict) and not r.get("draft")]
    if config.release == "latest-pre":
        return [r for r in releases if r.get("prerelease")]
    if config.release == "latest-all" or config.allow_prereleases:
        return releases
    return [r for r in releases if not r.get("prerelease")]


def _asset_arch(name: str) -> str | None:
    # Treat underscore and hyphen as equivalent separators while retaining
    # architecture spellings such as x86_64 as one token.
    normalized = name.lower().replace("_", "-")
    for architecture, aliases in _ARCH_ALIASES.items():
        normalized_aliases = {alias.replace("_", "-") for alias in aliases}
        if any(
            re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", normalized)
            for alias in normalized_aliases
        ):
            return architecture
    return None


def _select_release_and_asset(
    config: GithubUpdateConfig, local_architecture: str | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    for release in _release_data(config):
        if release.get("draft") or (release.get("prerelease") and not config.allow_prereleases
                                     and config.release not in {"latest-pre", "latest-all"}):
            continue
        assets = release.get("assets")
        if not isinstance(assets, list):
            continue
        matches = [a for a in assets if isinstance(a, dict) and isinstance(a.get("name"), str)
                   and fnmatch.fnmatchcase(a["name"], config.asset_pattern)]
        if local_architecture:
            expected = _ARCH_ALIASES.get(local_architecture, {local_architecture})
            arch_matches = [a for a in matches if _asset_arch(a["name"]) in expected]
            labelled = [a for a in matches if _asset_arch(a["name"]) is not None]
            # An explicitly architecture-labelled mismatch is never accepted,
            # even when it is the only result. If none are labelled, a
            # singleton can be a deliberately architecture-neutral asset.
            matches = arch_matches if labelled else matches
        if len(matches) > 1:
            raise AppImageError(
                f"GitHub release {release.get('tag_name', '')!r} has multiple assets matching "
                f"{config.asset_pattern!r}; make the pattern more specific"
            )
        if len(matches) == 1:
            return release, matches[0]
    raise AppImageError(f"no GitHub release asset matches {config.asset_pattern!r}")


def check_github_update(
    managed_path: str | os.PathLike[str],
    config: GithubUpdateConfig | None = None,
) -> GithubUpdate:
    image = Path(managed_path).expanduser().resolve(strict=True)
    marker = _read_marker(image)
    if marker is None:
        raise AppImageError("AppImage must be imported before checking updates")
    chosen = config or _config_from_dict(marker.get("github"))
    if chosen is None:
        raise AppImageError("no GitHub update source is configured")
    inspection = inspect_appimage(image)
    release, asset = _select_release_and_asset(chosen, inspection.architecture)
    asset_id = asset.get("id")
    asset_name = asset.get("name")
    url = asset.get("browser_download_url")
    size = asset.get("size")
    if not isinstance(asset_id, int) or not isinstance(asset_name, str) or not isinstance(url, str):
        raise AppImageError("GitHub release asset metadata is incomplete")
    parsed_url = urllib.parse.urlsplit(url)
    if parsed_url.scheme != "https" or parsed_url.hostname != "github.com":
        raise AppImageError("GitHub release asset has an unexpected download URL")
    if not isinstance(size, int) or size <= 0:
        raise AppImageError("GitHub release asset has an invalid size")
    digest = asset.get("digest")
    if not isinstance(digest, str) or not digest.startswith("sha256:"):
        digest = None
    local_sha = _sha256(image)
    installed_sha = marker.get("installed_sha256")
    installed_id = marker.get("installed_asset_id")
    source_matches = _config_from_dict(marker.get("github")) == chosen
    if installed_sha != local_sha or not source_matches:
        # The managed file or selected source changed. The old release identity
        # no longer describes the bytes/source at the stable path.
        marker["installed_asset_id"] = None
        marker["installed_tag"] = None
        marker["installed_sha256"] = local_sha
        _atomic_json(_marker_path(image), marker)
        installed_id = None
        installed_sha = local_sha
    if installed_id == asset_id and installed_sha == local_sha:
        installed_match: bool | None = True
    elif digest:
        installed_match = digest.removeprefix("sha256:").lower() == local_sha
    elif installed_sha == local_sha and installed_id is not None:
        installed_match = False
    else:
        installed_match = None
    return GithubUpdate(
        asset_id=asset_id,
        asset_name=asset_name,
        tag_name=str(release.get("tag_name", "")),
        published_at=release.get("published_at") if isinstance(release.get("published_at"), str) else None,
        download_url=url,
        size=size,
        digest=digest,
        installed_match=installed_match,
    )


def _same_candidate(current: GithubUpdate, candidate: GithubUpdate) -> bool:
    return (
        current.asset_id == candidate.asset_id
        and current.asset_name == candidate.asset_name
        and current.tag_name == candidate.tag_name
        and current.download_url == candidate.download_url
        and current.size == candidate.size
    )


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if (parsed.scheme != "https" or parsed.hostname not in _ALLOWED_ASSET_HOSTS
                or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443)):
            raise AppImageError("GitHub download redirected to an unexpected host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _ApiRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if (parsed.scheme != "https" or parsed.hostname != "api.github.com"
                or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443)):
            raise AppImageError("GitHub API redirected to an unexpected host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download_asset(
    url: str,
    stream,
    expected_size: int,
    expected_digest: str | None,
    progress: Callable[[int, int], None] | None = None,
) -> None:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        raise AppImageError("refusing an untrusted AppImage download URL")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    digest = hashlib.sha256()
    written = 0
    try:
        with _open(request, _SafeRedirectHandler) as response:
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                written += len(block)
                if expected_size and written > expected_size:
                    raise AppImageError("download exceeded GitHub's advertised asset size")
                digest.update(block)
                stream.write(block)
                if progress is not None:
                    progress(written, expected_size)
        stream.flush()
        os.fsync(stream.fileno())
    except AppImageError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise _request_error("AppImage download", exc) from exc
    if expected_size and written != expected_size:
        raise AppImageError("download size did not match GitHub's advertised asset size")
    if expected_digest and digest.hexdigest() != expected_digest.removeprefix("sha256:").lower():
        raise AppImageError("download SHA-256 did not match GitHub's digest")


def is_appimage_running(path: str | os.PathLike[str]) -> bool:
    """Best-effort check for a running process launched from this exact image."""
    image = Path(path).expanduser().resolve()
    expected = os.fsencode(str(image))
    proc = Path("/proc")
    try:
        entries = list(proc.iterdir())
    except OSError:
        return False
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            environ = (entry / "environ").read_bytes()
            cmdline = (entry / "cmdline").read_bytes()
        except (OSError, PermissionError, ProcessLookupError):
            continue
        env_match = any(
            value.startswith(b"APPIMAGE=") and value[len(b"APPIMAGE="):].rstrip(b"\0") == expected
            for value in environ.split(b"\0")
        )
        command_match = any(argument.rstrip(b"\0") == expected for argument in cmdline.split(b"\0"))
        if env_match or command_match:
            return True
    return False


def _take_update_lock(path: Path):
    lock_path = path.with_name(path.name + ".update.lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        os.close(fd)
        raise AppImageError("another update is already running for this AppImage") from exc
    return fd


def update_managed_appimage(
    managed_path: str | os.PathLike[str],
    candidate: GithubUpdate,
    config: GithubUpdateConfig | None = None,
    *,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Download a checked release asset and atomically install it.

    The candidate is revalidated against GitHub immediately before download.
    The previous image is kept at ``<filename>.previous`` for rollback.
    """
    image = Path(managed_path).expanduser().resolve(strict=True)
    marker = _read_marker(image)
    if marker is None:
        raise AppImageError("AppImage must be imported before updating")
    chosen = config or _config_from_dict(marker.get("github"))
    if chosen is None:
        raise AppImageError("no GitHub update source is configured")
    if is_appimage_running(image):
        raise AppImageError("close this companion before updating its AppImage")
    lock_fd = _take_update_lock(image)
    temp: Path | None = None
    backup_temp: Path | None = None
    try:
        # Check again after taking the lock to avoid racing another launcher action.
        if is_appimage_running(image):
            raise AppImageError("close this companion before updating its AppImage")
        current = check_github_update(image, chosen)
        if not _same_candidate(current, candidate):
            raise AppImageError("the selected release asset changed; check for updates again")
        fd, temp_name = tempfile.mkstemp(prefix=f".{image.name}.", suffix=".download", dir=image.parent)
        temp = Path(temp_name)
        expected_digest = candidate.digest or current.digest
        with os.fdopen(fd, "wb") as download_stream:
            _download_asset(candidate.download_url, download_stream, candidate.size, expected_digest, progress)
        os.chmod(temp, 0o700)
        _validate_appimage_format(temp)
        new_arch, _ = _read_elf(temp)
        old_arch = inspect_appimage(image).architecture
        if old_arch and new_arch != old_arch:
            raise AppImageError("downloaded AppImage has a different architecture")
        if not candidate.asset_name.lower().endswith(".appimage"):
            raise AppImageError("selected GitHub asset is not an AppImage")
        if is_appimage_running(image):
            raise AppImageError("close this companion before updating its AppImage")
        # Save a complete copy before replacing the active image. The old active
        # pathname remains valid until the final atomic replace.
        backup_path = image.with_name(image.name + ".previous")
        backup_temp = _copy_to_temp(image, image.parent, mode=stat.S_IMODE(image.stat().st_mode))
        if is_appimage_running(image):
            raise AppImageError("close this companion before updating its AppImage")
        os.replace(backup_temp, backup_path)
        backup_temp = None
        os.replace(temp, image)
        temp = None
        _fsync_dir(image.parent)
        marker["github"] = _config_to_dict(chosen)
        marker["installed_asset_id"] = candidate.asset_id
        marker["installed_tag"] = candidate.tag_name
        marker["installed_sha256"] = _sha256(image)
        _atomic_json(_marker_path(image), marker)
        return image
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
        if backup_temp is not None:
            backup_temp.unlink(missing_ok=True)
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)

def rollback_managed_appimage(managed_path: str | os.PathLike[str]) -> Path:
    """Restore the last image kept by :func:`update_managed_appimage`."""
    image = Path(managed_path).expanduser().resolve(strict=True)
    marker = _read_marker(image)
    if marker is None:
        raise AppImageError("AppImage must be imported before rollback")
    if is_appimage_running(image):
        raise AppImageError("close this companion before rolling back its AppImage")
    backup = image.with_name(image.name + ".previous")
    if not backup.is_file():
        raise AppImageError("no previous AppImage is available for rollback")
    lock_fd = _take_update_lock(image)
    try:
        if is_appimage_running(image):
            raise AppImageError("close this companion before rolling back its AppImage")
        old_arch = inspect_appimage(image).architecture
        backup_arch = inspect_appimage(backup).architecture
        if old_arch and backup_arch != old_arch:
            raise AppImageError("previous AppImage has a different architecture")
        temp = _copy_to_temp(backup, image.parent, mode=stat.S_IMODE(image.stat().st_mode))
        try:
            os.replace(temp, image)
            _fsync_dir(image.parent)
        finally:
            temp.unlink(missing_ok=True)
        marker["installed_asset_id"] = None
        marker["installed_tag"] = None
        marker["installed_sha256"] = _sha256(image)
        _atomic_json(_marker_path(image), marker)
        return image
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)
