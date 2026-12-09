"""Safe paint extraction, path-traversal protection, and ownership-tracked cleanup."""
from __future__ import annotations

import bz2
from dataclasses import dataclass
import errno
import os
from pathlib import Path
import tempfile
from typing import Literal
import urllib.parse

from .client import PaintAsset, VALID_PAINT_TYPES

DEFAULT_MAX_DECOMPRESSED_BYTES = 128 * 1024 * 1024
_CAR_SCOPED_TYPES = frozenset({"car", "car_decal", "car_num", "car_spec"})
_HARDLINK_UNSUPPORTED_ERRNOS = frozenset(
    err
    for err in (
        getattr(errno, "EPERM", None),
        getattr(errno, "EXDEV", None),
        getattr(errno, "ENOTSUP", None),
        getattr(errno, "EOPNOTSUPP", None),
    )
    if err is not None
)


class PaintManagerError(RuntimeError):
    """Base error for paint installation and cleanup."""


class PaintPathError(PaintManagerError, ValueError):
    """Unsafe or invalid target paint directory or filename."""


class PaintExtractionError(PaintManagerError):
    """Invalid, truncated, oversized, or corrupt paint payload."""


@dataclass(frozen=True)
class InstallResult:
    """Outcome of installing one paint asset."""

    path: Path
    status: Literal["written", "skipped_existing"]


def _validate_directory_component(directory: str) -> str:
    if not isinstance(directory, str) or not directory:
        raise PaintPathError("paint directory name must be non-empty")
    if "\0" in directory or any(ord(ch) < 32 for ch in directory):
        raise PaintPathError("paint directory name contains control or NUL characters")
    if "/" in directory or "\\" in directory or ".." in directory:
        raise PaintPathError(f"unsafe paint directory path: {directory!r}")
    if directory != directory.strip():
        raise PaintPathError(f"unsafe leading or trailing whitespace in directory: {directory!r}")
    if directory.startswith("."):
        raise PaintPathError(f"paint directory must not start with '.': {directory!r}")
    return directory


def _asset_filename(asset: PaintAsset) -> str:
    paint_type = asset.paint_type
    if paint_type not in VALID_PAINT_TYPES:
        raise PaintPathError(f"unsupported paint type: {paint_type!r}")

    if paint_type == "helmet":
        if asset.user_id <= 0:
            raise PaintPathError("helmet paint requires a positive user_id")
        return f"helmet_{asset.user_id}.tga"

    if asset.team_id <= 0 and asset.user_id <= 0:
        raise PaintPathError(f"{paint_type} paint requires a positive user_id or team_id")

    id_part = f"team_{asset.team_id}" if asset.team_id > 0 else f"{asset.user_id}"
    if paint_type == "suit":
        return f"suit_{id_part}.tga"
    if paint_type == "car":
        return f"car_{id_part}.tga"
    if paint_type == "car_decal":
        return f"decal_{id_part}.tga"
    if paint_type == "car_num":
        return f"car_num_{id_part}.tga"
    if paint_type == "car_spec":
        return f"car_spec_{id_part}.mip"
    raise PaintPathError(f"unsupported paint type: {paint_type!r}")


def resolve_target_path(
    paint_dir: str | os.PathLike[str],
    asset: PaintAsset,
    *,
    allow_existing_symlink: bool = False,
) -> Path:
    """Resolve and validate the safe destination path under ``paint_dir``."""
    base_dir = Path(paint_dir)
    base_resolved = base_dir.resolve()
    filename = _asset_filename(asset)

    if asset.paint_type in _CAR_SCOPED_TYPES:
        car_dir_name = _validate_directory_component(asset.directory)
        parent_dir = base_dir / car_dir_name
        if parent_dir.is_symlink():
            raise PaintPathError(f"refusing symlinked car paint directory: {parent_dir}")
        parent_resolved = parent_dir.resolve()
        if not parent_resolved.is_relative_to(base_resolved) or parent_resolved == base_resolved:
            raise PaintPathError(f"paint directory escapes paint root: {parent_dir}")
        target = parent_dir / filename
    else:
        target = base_dir / filename

    if not allow_existing_symlink and target.is_symlink():
        raise PaintPathError(f"refusing symlinked paint file: {target}")

    target_resolved = target.resolve()
    if not target_resolved.is_relative_to(base_resolved) or target_resolved == base_resolved:
        raise PaintPathError(f"paint file escapes paint root: {target}")
    return target


def extract_paint_payload(
    payload: bytes,
    *,
    source_url: str = "",
    max_decompressed_bytes: int = DEFAULT_MAX_DECOMPRESSED_BYTES,
) -> bytes:
    """Extract a ``.bz2`` paint payload or pass through raw paint bytes."""
    if not payload:
        raise PaintExtractionError("paint payload is empty")
    if max_decompressed_bytes <= 0:
        raise ValueError("max_decompressed_bytes must be positive")

    url_path = urllib.parse.urlsplit(source_url).path.lower() if source_url else ""
    is_bz2 = payload.startswith(b"BZh") or url_path.endswith(".bz2")
    if not is_bz2:
        return payload

    decompressor = bz2.BZ2Decompressor()
    chunks: list[bytes] = []
    total = 0
    chunk_size = 64 * 1024
    try:
        for offset in range(0, len(payload), chunk_size):
            remaining = max_decompressed_bytes - total
            piece = decompressor.decompress(
                payload[offset : offset + chunk_size],
                max_length=remaining + 1,
            )
            total += len(piece)
            if total > max_decompressed_bytes:
                raise PaintExtractionError(
                    f"decompressed paint exceeded size limit ({max_decompressed_bytes} bytes)"
                )
            if piece:
                chunks.append(piece)
            while not decompressor.needs_input and not decompressor.eof:
                remaining = max_decompressed_bytes - total
                piece = decompressor.decompress(b"", max_length=remaining + 1)
                total += len(piece)
                if total > max_decompressed_bytes:
                    raise PaintExtractionError(
                        f"decompressed paint exceeded size limit ({max_decompressed_bytes} bytes)"
                    )
                if piece:
                    chunks.append(piece)
    except OSError as exc:
        raise PaintExtractionError(f"corrupt bz2 paint payload: {exc}") from exc

    if not decompressor.eof:
        raise PaintExtractionError("truncated bz2 paint payload")
    result = b"".join(chunks)
    if not result:
        raise PaintExtractionError("decompressed bz2 paint payload is empty")
    return result


class PaintManager:
    """Writes extracted paints atomically and cleans up only TuxGrid-owned files."""

    def __init__(
        self,
        paint_dir: str | os.PathLike[str],
        *,
        preserve_existing_paints: bool = True,
        max_decompressed_bytes: int = DEFAULT_MAX_DECOMPRESSED_BYTES,
    ) -> None:
        if max_decompressed_bytes <= 0:
            raise ValueError("max_decompressed_bytes must be positive")
        self._paint_dir = Path(paint_dir)
        self._preserve_existing_paints = bool(preserve_existing_paints)
        self._max_decompressed_bytes = int(max_decompressed_bytes)
        self._owned_files: set[Path] = set()

    @property
    def paint_dir(self) -> Path:
        return self._paint_dir

    @property
    def owned_files(self) -> frozenset[Path]:
        return frozenset(self._owned_files)

    def should_skip(self, asset: PaintAsset) -> bool:
        """Return True if a pre-existing local paint must be preserved."""
        if not self._preserve_existing_paints:
            return False
        target = resolve_target_path(
            self._paint_dir, asset, allow_existing_symlink=True
        )
        if target in self._owned_files:
            return False
        return target.exists() or target.is_symlink()

    def install_paint(self, asset: PaintAsset, payload: bytes) -> InstallResult:
        """Validate, decompress, and atomically write one paint asset."""
        if self.should_skip(asset):
            target = resolve_target_path(
                self._paint_dir, asset, allow_existing_symlink=True
            )
            return InstallResult(path=target, status="skipped_existing")

        target = resolve_target_path(self._paint_dir, asset)
        data = extract_paint_payload(
            payload,
            source_url=asset.file_url,
            max_decompressed_bytes=self._max_decompressed_bytes,
        )

        target.parent.mkdir(parents=True, exist_ok=True)
        base_resolved = self._paint_dir.resolve()
        parent_resolved = target.parent.resolve()
        if not parent_resolved.is_relative_to(base_resolved):
            raise PaintPathError(f"paint parent escapes paint root: {target.parent}")
        if target.is_symlink():
            raise PaintPathError(f"refusing symlinked paint file: {target}")

        fd, temp_name = tempfile.mkstemp(
            prefix=".tuxgrid-paint-", suffix=".tmp", dir=target.parent
        )
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()

            if self._preserve_existing_paints and target not in self._owned_files:
                try:
                    os.link(temp_path, target)
                except FileExistsError:
                    return InstallResult(path=target, status="skipped_existing")
                except OSError as exc:
                    if exc.errno not in _HARDLINK_UNSUPPORTED_ERRNOS:
                        raise
                    if target.exists() or target.is_symlink():
                        return InstallResult(path=target, status="skipped_existing")
                    os.replace(temp_path, target)
            else:
                os.replace(temp_path, target)

            self._owned_files.add(target)
            return InstallResult(path=target, status="written")
        finally:
            temp_path.unlink(missing_ok=True)

    def cleanup(self) -> int:
        """Remove only files created by this PaintManager instance."""
        removed = 0
        base_resolved = self._paint_dir.resolve()
        for path in list(self._owned_files):
            try:
                if path.is_symlink():
                    continue
                if not path.resolve().is_relative_to(base_resolved):
                    continue
                if path.exists():
                    path.unlink()
                    removed += 1
            except OSError:
                continue
            finally:
                self._owned_files.discard(path)
        return removed
