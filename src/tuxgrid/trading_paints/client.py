"""Clean-room async Trading Paints HTTP/XML client."""
from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import ssl
import urllib.error
import urllib.parse
import urllib.request
import weakref
import xml.etree.ElementTree as ET

from ..http_tls import create_ssl_context
from .watcher import DriverEntry, SessionSnapshot

DEFAULT_BASE_URL = "https://fetch.tradingpaints.gg"
USER_AGENT = "tuxgrid"
DEFAULT_TIMEOUT = 15.0
DEFAULT_MAX_CONCURRENCY = 4
MAX_XML_BYTES = 8 * 1024 * 1024
MAX_PAINT_BYTES = 64 * 1024 * 1024
VALID_PAINT_TYPES = frozenset(
    {"car", "car_decal", "car_spec", "car_num", "helmet", "suit"}
)


class TradingPaintsError(RuntimeError):
    """Base error for Trading Paints client failures."""


class TradingPaintsNetworkError(TradingPaintsError):
    """HTTP, DNS, timeout, or TLS error while contacting Trading Paints."""


class TradingPaintsProtocolError(TradingPaintsError):
    """Malformed XML, invalid URL, or unexpected Trading Paints payload."""


@dataclass(frozen=True)
class PaintAsset:
    """One custom paint asset returned by Trading Paints XML."""

    file_url: str
    directory: str
    paint_type: str
    user_id: int
    team_id: int = 0


@dataclass(frozen=True)
class FetchResult:
    """Aggregated assets and non-fatal per-driver errors for a sync batch."""

    assets: tuple[PaintAsset, ...]
    errors: tuple[str, ...]


def _parse_int(value: str | None, default: int = 0) -> int:
    if value is None:
        return default
    stripped = value.strip()
    if not stripped:
        return default
    try:
        return int(stripped)
    except ValueError:
        return default


def parse_paint_xml(xml_bytes: bytes, *, default_user_id: int = 0) -> list[PaintAsset]:
    """Parse a Trading Paints XML response into ``PaintAsset`` entries."""
    if not xml_bytes or not xml_bytes.strip():
        return []
    try:
        text = xml_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        text = xml_bytes.decode("cp1252", errors="replace")

    stripped = text.strip()
    if not stripped:
        return []

    try:
        root = ET.fromstring(stripped)
    except ET.ParseError as exc:
        raise TradingPaintsProtocolError(f"invalid Trading Paints XML: {exc}") from exc

    assets: list[PaintAsset] = []
    for element in root.iter():
        tag_name = element.tag.rsplit("}", 1)[-1].lower()
        if tag_name != "car":
            continue
        fields: dict[str, str] = {}
        for child in element:
            child_tag = child.tag.rsplit("}", 1)[-1].lower()
            fields[child_tag] = (child.text or "").strip()

        paint_type = fields.get("type", "").lower()
        file_url = fields.get("file", "")
        directory = fields.get("directory", "")
        if paint_type not in VALID_PAINT_TYPES or not file_url:
            continue
        user_id = _parse_int(fields.get("userid"), default=default_user_id)
        team_id = max(0, _parse_int(fields.get("teamid"), default=0))
        assets.append(
            PaintAsset(
                file_url=file_url,
                directory=directory,
                paint_type=paint_type,
                user_id=max(0, user_id),
                team_id=team_id,
            )
        )
    return assets


def filter_individual_assets(
    assets: Iterable[PaintAsset], car_path: str
) -> list[PaintAsset]:
    """Filter individual ``fetch_user.php`` assets to driver's current car."""
    target_car = car_path.strip().lower()
    filtered: list[PaintAsset] = []
    for asset in assets:
        if asset.paint_type in ("helmet", "suit"):
            filtered.append(asset)
        elif target_car and asset.directory.strip().lower() == target_car:
            filtered.append(asset)
    return filtered


class _SchemeValidatingRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_schemes: frozenset[str]) -> None:
        super().__init__()
        self._allowed_schemes = allowed_schemes

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if parsed.scheme.lower() not in self._allowed_schemes or not parsed.netloc:
            raise TradingPaintsProtocolError(
                f"Trading Paints redirected to an unsupported URL scheme: {parsed.scheme!r}"
            )
        if parsed.username is not None or parsed.password is not None:
            raise TradingPaintsProtocolError(
                "Trading Paints redirected to a URL containing embedded credentials"
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class TradingPaintsClient:
    """Bounded-concurrency async HTTP/XML client for Trading Paints."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        max_xml_bytes: int = MAX_XML_BYTES,
        max_paint_bytes: int = MAX_PAINT_BYTES,
        user_agent: str = USER_AGENT,
        ssl_context: ssl.SSLContext | None = None,
        allow_http: bool = False,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if max_concurrency <= 0:
            raise ValueError("max_concurrency must be positive")
        if max_xml_bytes <= 0 or max_paint_bytes <= 0:
            raise ValueError("response size limits must be positive")

        self._base_url = base_url.rstrip("/")
        self._timeout = float(timeout)
        self._max_concurrency = int(max_concurrency)
        self._max_xml_bytes = int(max_xml_bytes)
        self._max_paint_bytes = int(max_paint_bytes)
        self._user_agent = user_agent or USER_AGENT
        self._ssl_context = ssl_context
        self._allow_http = bool(allow_http)
        self._allowed_schemes = (
            frozenset({"https", "http"}) if self._allow_http else frozenset({"https"})
        )
        self._validate_url(self._base_url, "base URL")
        self._semaphores: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Semaphore
        ] = weakref.WeakKeyDictionary()

    def _get_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        semaphore = self._semaphores.get(loop)
        if semaphore is None:
            semaphore = asyncio.Semaphore(self._max_concurrency)
            self._semaphores[loop] = semaphore
        return semaphore

    def _get_ssl_context(self) -> ssl.SSLContext:
        if self._ssl_context is None:
            self._ssl_context = create_ssl_context()
        return self._ssl_context

    def _validate_url(self, url: str, label: str = "URL") -> urllib.parse.SplitResult:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme.lower() not in self._allowed_schemes or not parsed.netloc:
            raise TradingPaintsProtocolError(
                f"invalid Trading Paints {label} scheme or host: {url!r}"
            )
        if parsed.username is not None or parsed.password is not None:
            raise TradingPaintsProtocolError(
                f"Trading Paints {label} must not contain embedded credentials"
            )
        return parsed

    def _request_sync(
        self,
        url: str,
        *,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        max_bytes: int,
        action: str,
    ) -> bytes:
        self._validate_url(url)
        req_headers = {"User-Agent": self._user_agent}
        if headers:
            req_headers.update(headers)
        request = urllib.request.Request(url, data=data, headers=req_headers)
        opener = urllib.request.build_opener(
            _SchemeValidatingRedirectHandler(self._allowed_schemes),
            urllib.request.HTTPSHandler(context=self._get_ssl_context()),
        )
        try:
            with opener.open(request, timeout=self._timeout) as response:
                chunks: list[bytes] = []
                total = 0
                while True:
                    block = response.read(64 * 1024)
                    if not block:
                        break
                    total += len(block)
                    if total > max_bytes:
                        raise TradingPaintsProtocolError(
                            f"{action} exceeded response size limit ({max_bytes} bytes)"
                        )
                    chunks.append(block)
                return b"".join(chunks)
        except TradingPaintsError:
            raise
        except urllib.error.HTTPError as exc:
            raise TradingPaintsNetworkError(
                f"{action} failed with HTTP {exc.code}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            if isinstance(reason, ssl.SSLCertVerificationError):
                raise TradingPaintsNetworkError(
                    f"{action} failed: could not verify Trading Paints TLS certificate. "
                    "Check the system CA certificates or SSL_CERT_FILE."
                ) from exc
            if isinstance(reason, ssl.SSLError):
                raise TradingPaintsNetworkError(
                    f"{action} failed: TLS error {reason.reason or reason}"
                ) from exc
            raise TradingPaintsNetworkError(f"{action} failed: {exc}") from exc

    async def _request(
        self,
        url: str,
        *,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        max_bytes: int,
        action: str,
    ) -> bytes:
        semaphore = self._get_semaphore()
        async with semaphore:
            return await asyncio.to_thread(
                self._request_sync,
                url,
                data=data,
                headers=headers,
                max_bytes=max_bytes,
                action=action,
            )

    async def fetch_user_assets(self, user_id: int) -> list[PaintAsset]:
        """Fetch custom paints for a single driver via ``fetch_user.php``."""
        if user_id <= 0:
            return []
        url = f"{self._base_url}/fetch_user.php?user={int(user_id)}"
        payload = await self._request(
            url,
            max_bytes=self._max_xml_bytes,
            action=f"fetch user {user_id} paints",
        )
        return parse_paint_xml(payload, default_user_id=user_id)

    async def fetch_team_assets(
        self,
        drivers: Sequence[DriverEntry],
        *,
        series_id: int,
        league_id: int,
        driver_user_id: int,
    ) -> list[PaintAsset]:
        """Fetch custom paints for a team session via ``fetch.php``."""
        entries = [
            f"{d.user_id}={d.car_path}={d.team_id}={d.car_number}"
            for d in drivers
            if d.user_id > 0 and d.car_path
        ]
        if not entries:
            return []
        body = urllib.parse.urlencode(
            {
                "list": ",".join(entries),
                "series": str(series_id),
                "league": str(league_id),
                "team": "1",
                "user": str(driver_user_id),
            }
        ).encode("utf-8")
        url = f"{self._base_url}/fetch.php"
        payload = await self._request(
            url,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            max_bytes=self._max_xml_bytes,
            action="fetch team paints",
        )
        return parse_paint_xml(payload, default_user_id=0)

    async def fetch_session_assets(
        self,
        snapshot: SessionSnapshot,
        drivers: Sequence[DriverEntry] | None = None,
    ) -> FetchResult:
        """Fetch and deduplicate paints for the given session snapshot and drivers."""
        target_drivers = tuple(snapshot.drivers) if drivers is None else tuple(drivers)
        if not target_drivers:
            return FetchResult((), ())

        errors: list[str] = []
        raw_assets: list[PaintAsset] = []

        if snapshot.team_racing:
            try:
                raw_assets.extend(
                    await self.fetch_team_assets(
                        target_drivers,
                        series_id=snapshot.series_id,
                        league_id=snapshot.league_id,
                        driver_user_id=snapshot.driver_user_id,
                    )
                )
            except TradingPaintsError as exc:
                errors.append(str(exc))
        else:
            car_paths_by_user: dict[int, list[str]] = {}
            for driver in target_drivers:
                if driver.user_id <= 0 or not driver.car_path:
                    continue
                paths = car_paths_by_user.setdefault(driver.user_id, [])
                if driver.car_path not in paths:
                    paths.append(driver.car_path)

            user_ids = list(car_paths_by_user)
            responses = await asyncio.gather(
                *(self.fetch_user_assets(uid) for uid in user_ids),
                return_exceptions=True,
            )
            for uid, result in zip(user_ids, responses):
                if isinstance(result, BaseException):
                    if isinstance(result, asyncio.CancelledError):
                        raise result
                    errors.append(f"user {uid}: {result}")
                    continue
                for car_path in car_paths_by_user[uid]:
                    raw_assets.extend(filter_individual_assets(result, car_path))

        deduped: list[PaintAsset] = []
        seen: set[tuple[str, str, int, int, str]] = set()
        for asset in raw_assets:
            key = (
                asset.paint_type,
                asset.directory.strip().lower(),
                asset.user_id,
                asset.team_id,
                asset.file_url,
            )
            if key not in seen:
                seen.add(key)
                deduped.append(asset)
        return FetchResult(tuple(deduped), tuple(errors))

    async def download_paint(self, url: str) -> bytes:
        """Download a single paint payload (raw or .bz2) within size limits."""
        return await self._request(
            url,
            max_bytes=self._max_paint_bytes,
            action="download paint",
        )
