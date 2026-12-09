"""
iRacing Memory Map Control for accessing irsdk shared memory telemetry

Reads a Linux '/dev/shm' mirror file of the Wine named section
('Local\\IRSDKMemMapFileName') written by an external bridge (e.g. wine2linux),
instead of opening the named section directly (impossible outside the prefix).

Binary layout reference: kutu/pyirsdk 1.3.7 (MIT), irsdk_defines.h.

The client never blocks, never creates or modifies the mirror file, and idles
quietly while the file is absent. The header is re-read on every update, so
tick counts and schema changes (variable table / session info update) are
picked up live; the variable table and cached session info are rebuilt whenever
the schema fingerprint changes.
"""

from __future__ import annotations

import logging
import mmap
import os
import struct

from .irsdk_data import DEFAULT_MIRROR_NAME, STATUS_CONNECTED, VAR_TYPE_MAP, VAR_TYPE_NAMES
from .irsdk_yaml import parse_session_info

logger = logging.getLogger(__name__)

# Header: 11 ints + cur_buf byte + 3 pad; var_buf entries follow at offset 48
HEADER_FMT = "<11iB3x"
HEADER_SIZE = 48
VAR_BUFFER_FMT = "<iii"  # tick_count, buf_offset, tick_count_begin
VAR_BUFFER_SIZE = 16

VARHEADER_FMT = "<iiib3x32s64s32s"  # type, offset, count, countAsTime, pad, name, desc, unit
VARHEADER_SIZE = 144

DISK_SUBHEADER_OFFSET = 112
DISK_SUBHEADER_FMT = "<Qddii"  # startDate, startTime, endTime, lapCount, recordCount
DISK_SUBHEADER_SIZE = 32


def read_cstr(raw: bytes) -> str:
    """Decode a null-terminated fixed-width string (latin-1 safe)"""
    return raw.split(b"\x00", 1)[0].decode("latin-1", errors="replace")


def set_mmap_path(mmap_name: str, mmap_prefix: str = "") -> str:
    """Set '/dev/shm' mirror file path from base name & prefix"""
    return f"/dev/shm/{mmap_prefix}{mmap_name}"


class VarBuffer:
    """One of header.num_buf ring-buffer slots (16 bytes each at header offset 48)"""

    __slots__ = (
        "tick_count",
        "buf_offset",
        "tick_count_begin",
    )

    def __init__(self, mm: mmap.mmap, base: int):
        self.tick_count, self.buf_offset, self.tick_count_begin = struct.unpack_from(
            VAR_BUFFER_FMT, mm, base
        )

    def __repr__(self):
        return (
            f"VarBuffer(tick_count={self.tick_count}, buf_offset={self.buf_offset},"
            f" tick_count_begin={self.tick_count_begin})"
        )


class Header:
    """Shared memory header (48 fixed bytes + num_buf * 16)"""

    __slots__ = (
        "version",
        "status",
        "tick_rate",
        "session_info_update",
        "session_info_len",
        "session_info_offset",
        "num_vars",
        "var_header_offset",
        "num_buf",
        "buf_len",
        "cur_buf_tick_count",
        "cur_buf",
        "var_buf",
    )

    def __init__(self, mm: mmap.mmap):
        (
            self.version,
            self.status,
            self.tick_rate,
            self.session_info_update,
            self.session_info_len,
            self.session_info_offset,
            self.num_vars,
            self.var_header_offset,
            self.num_buf,
            self.buf_len,
            self.cur_buf_tick_count,
            self.cur_buf,
        ) = struct.unpack_from(HEADER_FMT, mm, 0)
        self.var_buf = [VarBuffer(mm, HEADER_SIZE + i * VAR_BUFFER_SIZE) for i in range(self.num_buf)]

    @property
    def connected(self) -> bool:
        """Whether game reports connection via status bitfield"""
        return bool(self.status & STATUS_CONNECTED)

    def schema_fingerprint(self) -> tuple:
        """Value changes whenever the variable table must be re-scanned"""
        return (
            self.version,
            self.num_vars,
            self.var_header_offset,
            self.num_buf,
            self.buf_len,
            self.session_info_update,
        )

    def __repr__(self):
        return (
            f"Header(version={self.version}, status={self.status}"
            f" ({'connected' if self.connected else 'disconnected'}),"
            f" tick_rate={self.tick_rate}, session_info_update={self.session_info_update},"
            f" session_info_len={self.session_info_len},"
            f" session_info_offset={self.session_info_offset}, num_vars={self.num_vars},"
            f" var_header_offset={self.var_header_offset}, num_buf={self.num_buf},"
            f" buf_len={self.buf_len}, cur_buf_tick_count={self.cur_buf_tick_count},"
            f" cur_buf={self.cur_buf}, var_buf={self.var_buf})"
        )


class VarHeader:
    """Variable header; describes one variable received in VarBuffer"""

    __slots__ = (
        "type",
        "offset",
        "count",
        "count_as_time",
        "name",
        "desc",
        "unit",
    )

    def __init__(self, mm: mmap.mmap, base: int):
        (
            self.type,
            self.offset,
            self.count,
            self.count_as_time,
            name,
            desc,
            unit,
        ) = struct.unpack_from(VARHEADER_FMT, mm, base)
        self.name = read_cstr(name)
        self.desc = read_cstr(desc)
        self.unit = read_cstr(unit)

    @property
    def type_name(self) -> str:
        return VAR_TYPE_NAMES[self.type] if 0 <= self.type < len(VAR_TYPE_NAMES) else f"?{self.type}"

    @property
    def struct_fmt(self) -> str:
        return VAR_TYPE_MAP[self.type] * self.count

    def read(self, buf, buf_offset: int = 0):
        """Decode this variable's value(s) from a buffer"""
        values = struct.unpack_from(self.struct_fmt, buf, buf_offset + self.offset)
        return values[0] if self.count == 1 else list(values)

    def __repr__(self):
        return (
            f"VarHeader({self.name!r}, type={self.type_name}, offset={self.offset},"
            f" count={self.count}, unit={self.unit!r})"
        )


class DiskSubHeader:
    """Disk sub-header (only present in '.ibt' telemetry files)"""

    __slots__ = (
        "session_start_date",
        "session_start_time",
        "session_end_time",
        "session_lap_count",
        "session_record_count",
    )

    def __init__(self, mm: mmap.mmap):
        (
            self.session_start_date,
            self.session_start_time,
            self.session_end_time,
            self.session_lap_count,
            self.session_record_count,
        ) = struct.unpack_from(DISK_SUBHEADER_FMT, mm, DISK_SUBHEADER_OFFSET)


def parse_header(mm: mmap.mmap) -> Header:
    return Header(mm)


def parse_var_headers(mm: mmap.mmap, header: Header) -> list[VarHeader]:
    return [
        VarHeader(mm, header.var_header_offset + i * VARHEADER_SIZE)
        for i in range(header.num_vars)
    ]


class VarBufferView:
    """Frozen copy of one complete telemetry buffer plus named variable access"""

    __slots__ = (
        "tick_count",
        "data",
        "_var_header_by_name",
    )

    def __init__(self, tick_count: int, data: bytes, var_header_by_name: dict):
        self.tick_count = tick_count
        self.data = data
        self._var_header_by_name = var_header_by_name

    def get(self, name: str):
        """Get variable value by name; None when the variable is not exposed this session"""
        var_header = self._var_header_by_name.get(name)
        if var_header is None:
            return None
        return var_header.read(self.data)

    def __contains__(self, name: str) -> bool:
        return name in self._var_header_by_name

    def __repr__(self):
        return f"VarBufferView(tick_count={self.tick_count}, size={len(self.data)})"


class MMapControl:
    """Memory map control

    Non-blocking client for the mirrored irsdk shared memory image
    ('/dev/shm/<prefix><name>', default '<prefix>irsdk_mirror').

    Attributes:
        data: VarBufferView of the most recent complete buffer, or None while
            unavailable.
    """

    __slots__ = (
        "_mmap_name",
        "_mmap_prefix",
        "_mmap_path",
        "_file",
        "_mmap_buffer",
        "_header",
        "_var_headers",
        "_var_header_by_name",
        "_schema",
        "_last_tick",
        "_session_info_update",
        "_session_info_cache",
        "_is_active_logged",
        "data",
    )

    def __init__(self, mmap_name: str = DEFAULT_MIRROR_NAME, mmap_prefix: str = "") -> None:
        """Initialize memory map setting

        Args:
            mmap_name: mirror file base name, e.g. 'irsdk_mirror' (dest name of
                the bridge, as with wine2linux --from-wine '...|<name>').
            mmap_prefix: mirror file name prefix, appended to base name.
        """
        self._mmap_name = mmap_name
        self._mmap_prefix = mmap_prefix
        self._mmap_path = set_mmap_path(mmap_name, mmap_prefix)
        self._file = None
        self._mmap_buffer = None
        self._header = None
        self._var_headers = []
        self._var_header_by_name = {}
        self._schema = None
        self._last_tick = -1
        self._session_info_update = -1
        self._session_info_cache = None
        self._is_active_logged = False
        self.data = None

    def __del__(self):
        logger.debug("sharedmemory: GC: MMap %s", self._mmap_path)

    @property
    def mmap_path(self) -> str:
        """Full path of the '/dev/shm' mirror file"""
        return self._mmap_path

    @property
    def connected(self) -> bool:
        """Whether the header reports a connected session"""
        return self._header is not None and self._header.connected

    @property
    def header(self) -> Header | None:
        """Most recently read header"""
        return self._header

    @property
    def version(self) -> int:
        return self._header.version if self._header else 0

    @property
    def tick_rate(self) -> int:
        return self._header.tick_rate if self._header else 0

    @property
    def session_info_update(self) -> int:
        return self._header.session_info_update if self._header else -1

    @property
    def var_headers(self) -> list[VarHeader]:
        return self._var_headers

    @property
    def var_headers_names(self) -> tuple:
        return tuple(var_header.name for var_header in self._var_headers)

    @property
    def last_tick(self) -> int:
        return self._last_tick

    def create(self) -> bool:
        """Open mirror file & initial scan; keep retrying via update() while absent

        Returns False when the mirror file is missing or unusable (idle quietly);
        never creates or modifies the mirror file.
        """
        if self._mmap_buffer is not None:
            return True
        try:
            self._file = open(self._mmap_path, "rb")
            self._mmap_buffer = mmap.mmap(self._file.fileno(), 0, access=mmap.ACCESS_READ)
            self._rescan()
        except (OSError, ValueError, struct.error) as e:
            logger.debug("sharedmemory: %s unavailable: %s", self._mmap_path, e)
            self._close_handles()
            return False
        if not self._is_active_logged:
            logger.info("sharedmemory: ACTIVE: %s", self._mmap_path)
            self._is_active_logged = True
        return True

    def close(self) -> None:
        """Close memory mapping"""
        self._close_handles()
        self._header = None
        self._var_headers = []
        self._var_header_by_name = {}
        self._schema = None
        self._last_tick = -1
        self._session_info_update = -1
        self._session_info_cache = None
        self.data = None

    def _close_handles(self) -> None:
        if self._is_active_logged:
            logger.info("sharedmemory: CLOSED: %s", self._mmap_path)
            self._is_active_logged = False
        self._mmap_buffer = None
        if self._file is not None:
            self._file.close()
            self._file = None

    def _rescan(self) -> None:
        """Rebuild header & variable table from current mmap state"""
        header = parse_header(self._mmap_buffer)
        self._header = header
        self._var_headers = parse_var_headers(self._mmap_buffer, header)
        self._var_header_by_name = {vh.name: vh for vh in self._var_headers}
        self._schema = header.schema_fingerprint()
        # Session info layout may have changed; force re-parse on next access
        self._session_info_cache = None

    def _is_usable_slot(self, var_buf: VarBuffer, buf_len: int) -> bool:
        """Whether slot tick is positive & buffer range lies within the image"""
        end = var_buf.buf_offset + buf_len
        return var_buf.tick_count > 0 and 0 <= var_buf.buf_offset < end <= len(self._mmap_buffer)

    def update(self) -> bool:
        """Poll latest complete buffer into self.data

        Returns True when new data was copied. Never blocks; re-reads the
        header every call (tick counts & schema changes are live), uses the
        2nd-most-recent buffer slot while live to avoid torn reads. The first
        buffer observed after connect is held back until the tick count
        advances, so a mirror file left over from an earlier session (the
        file outlives the game) is never published as live data.
        """
        if self._mmap_buffer is None and not self.create():
            return False
        try:
            header = parse_header(self._mmap_buffer)
        except (ValueError, struct.error):
            return False
        if header.schema_fingerprint() != self._schema:
            self._rescan()
            header = self._header
        self._header = header
        if not header.connected or not header.num_buf:
            return False
        # Pick most recent complete buffer; while the game is running the
        # newest slot may be mid-write, so prefer the 2nd-most-recent one.
        # Slots never written (tick <= 0) or with ranges outside the image
        # (torn header read) are ignored.
        usable_slots = sorted(
            (vb for vb in header.var_buf if self._is_usable_slot(vb, header.buf_len)),
            key=lambda v: v.tick_count,
            reverse=True,
        )
        if not usable_slots:
            return False
        var_buf = usable_slots[min(1, len(usable_slots) - 1)]
        if var_buf.tick_count == self._last_tick:
            return False
        if self._last_tick < 0:
            # Arm on the first tick seen; only an advance proves the game is
            # actively writing now
            self._last_tick = var_buf.tick_count
            return False
        self._last_tick = var_buf.tick_count
        buf_start = var_buf.buf_offset
        self.data = VarBufferView(
            var_buf.tick_count,
            self._mmap_buffer[buf_start : buf_start + header.buf_len],
            self._var_header_by_name,
        )
        return True

    def get_var(self, name: str):
        """Get variable value from latest data; None when unavailable"""
        if self.data is None:
            return None
        return self.data.get(name)

    def session_info_raw(self) -> bytes:
        """Raw session info bytes from most recently read header"""
        header = self._header
        if self._mmap_buffer is None or header is None:
            return b""
        start = header.session_info_offset
        return self._mmap_buffer[start : start + header.session_info_len]

    def session_info(self) -> dict | None:
        """Parsed session info dict, cached per session info update counter"""
        header = self._header
        if header is None or header.session_info_len == 0:
            return None
        if self._session_info_cache is None or header.session_info_update != self._session_info_update:
            self._session_info_cache = parse_session_info(self.session_info_raw())
            self._session_info_update = header.session_info_update
        return self._session_info_cache


class IBTReader:
    """Minimal '.ibt' telemetry file reader (offline fixtures & analysis)

    Same binary format as the shared memory image, prefixed with a disk
    sub-header; one continuous record stream instead of ring buffers.
    """

    __slots__ = (
        "_file",
        "_mmap_buffer",
        "header",
        "disk_sub_header",
        "var_headers",
        "var_header_by_name",
    )

    def __init__(self, path: str | os.PathLike):
        self._file = open(path, "rb")
        self._mmap_buffer = mmap.mmap(self._file.fileno(), 0, access=mmap.ACCESS_READ)
        self.header = parse_header(self._mmap_buffer)
        self.disk_sub_header = DiskSubHeader(self._mmap_buffer)
        self.var_headers = parse_var_headers(self._mmap_buffer, self.header)
        self.var_header_by_name = {vh.name: vh for vh in self.var_headers}

    def close(self) -> None:
        self._mmap_buffer.close()
        self._file.close()

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        self.close()

    @property
    def record_count(self) -> int:
        return self.disk_sub_header.session_record_count

    def session_info_raw(self) -> bytes:
        header = self.header
        start = header.session_info_offset
        return self._mmap_buffer[start : start + header.session_info_len]

    def get(self, index: int, name: str):
        """Get variable value from one record by variable name"""
        var_header = self.var_header_by_name[name]
        buf_offset = self.header.var_buf[0].buf_offset + index * self.header.buf_len
        return var_header.read(self._mmap_buffer, buf_offset)
