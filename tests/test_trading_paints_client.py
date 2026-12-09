from __future__ import annotations

import asyncio
import http.server
import ssl
import threading
import time
import urllib.error
import urllib.parse

import pytest

from tuxgrid.trading_paints.client import (
    PaintAsset,
    TradingPaintsClient,
    TradingPaintsNetworkError,
    TradingPaintsProtocolError,
    filter_individual_assets,
    parse_paint_xml,
)
from tuxgrid.trading_paints.watcher import DriverEntry, SessionSnapshot


def test_parse_paint_xml_and_filter_individual_assets():
    xml_data = b"""<?xml version="1.0" encoding="utf-8"?>
    <TradingPaints>
      <Car>
        <file>https://cdn.example/mx5.tga.bz2</file>
        <directory>mx5 mx52016</directory>
        <type>car</type>
      </Car>
      <Car>
        <file>https://cdn.example/gt3.tga.bz2</file>
        <directory>porsche992gt3r</directory>
        <type>car</type>
      </Car>
      <Car>
        <file>https://cdn.example/helmet.tga.bz2</file>
        <directory></directory>
        <type>helmet</type>
      </Car>
      <Car>
        <file>https://cdn.example/suit.tga.bz2</file>
        <directory></directory>
        <type>suit</type>
      </Car>
      <Car>
        <file>https://cdn.example/ignored.tga</file>
        <directory>mx5 mx52016</directory>
        <type>unknown_type</type>
      </Car>
    </TradingPaints>
    """
    assets = parse_paint_xml(xml_data, default_user_id=540207)
    assert len(assets) == 4
    assert all(a.user_id == 540207 for a in assets)

    filtered = filter_individual_assets(assets, "MX5 MX52016")
    assert [(a.paint_type, a.directory) for a in filtered] == [
        ("car", "mx5 mx52016"),
        ("helmet", ""),
        ("suit", ""),
    ]

    assert parse_paint_xml(b"   \n") == []
    with pytest.raises(TradingPaintsProtocolError):
        parse_paint_xml(b"<Car><unclosed>")


def test_client_individual_team_concurrency_and_limits():
    requests_seen: list[tuple[str, str, str, bytes]] = []
    lock = threading.Lock()
    active = 0
    max_active = 0

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
                requests_seen.append(
                    ("GET", self.path, self.headers.get("User-Agent", ""), b"")
                )
            try:
                time.sleep(0.03)
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path == "/fetch_user.php":
                    uid = urllib.parse.parse_qs(parsed.query).get("user", ["0"])[0]
                    if uid == "999":
                        self.send_response(500)
                        self.end_headers()
                        return
                    body = (
                        f"<TP><Car><file>http://127.0.0.1:{server.server_port}/p/{uid}.tga</file>"
                        f"<directory>mx5 mx52016</directory><type>car</type></Car>"
                        f"<Car><file>http://127.0.0.1:{server.server_port}/p/other_{uid}.tga</file>"
                        f"<directory>othercar</directory><type>car</type></Car>"
                        f"<Car><file>http://127.0.0.1:{server.server_port}/p/h_{uid}.tga</file>"
                        f"<directory></directory><type>helmet</type></Car></TP>"
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parsed.path == "/oversized.tga":
                    body = b"X" * 2048
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = b"TGA-DATA"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            finally:
                with lock:
                    active -= 1

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length)
            with lock:
                requests_seen.append(
                    ("POST", self.path, self.headers.get("User-Agent", ""), raw_body)
                )
            body = (
                f"<TP><Car><file>http://127.0.0.1:{server.server_port}/p/team.tga</file>"
                f"<directory>porsche9922cup</directory><type>car</type>"
                f"<userid>540207</userid><teamid>77</teamid></Car></TP>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}"
        client = TradingPaintsClient(
            base_url=base_url,
            max_concurrency=2,
            max_paint_bytes=512,
            allow_http=True,
        )

        async def run_checks():
            drivers = tuple(
                DriverEntry(i, uid, 0, "003", "mx5 mx52016")
                for i, uid in enumerate((101, 102, 103, 104, 999))
            )
            snapshot = SessionSnapshot(
                session_id=10,
                sub_session_id=20,
                track_name="tsukuba 2kfull",
                series_id=139,
                league_id=0,
                team_racing=False,
                driver_user_id=101,
                session_info_update=1,
                drivers=drivers,
            )
            res = await client.fetch_session_assets(snapshot)
            assert len(res.errors) == 1
            assert "999" in res.errors[0]
            assert len(res.assets) == 8
            assert max_active <= 2

            team_snapshot = SessionSnapshot(
                session_id=11,
                sub_session_id=22,
                track_name="spa",
                series_id=55,
                league_id=9,
                team_racing=True,
                driver_user_id=540207,
                session_info_update=1,
                drivers=(DriverEntry(0, 540207, 77, "003", "porsche9922cup"),),
            )
            team_res = await client.fetch_session_assets(team_snapshot)
            assert team_res.errors == ()
            assert team_res.assets == (
                PaintAsset(
                    file_url=f"{base_url}/p/team.tga",
                    directory="porsche9922cup",
                    paint_type="car",
                    user_id=540207,
                    team_id=77,
                ),
            )

            assert await client.download_paint(f"{base_url}/p/101.tga") == b"TGA-DATA"
            with pytest.raises(TradingPaintsProtocolError, match="size limit"):
                await client.download_paint(f"{base_url}/oversized.tga")

        asyncio.run(run_checks())

        assert all(ua == "tuxgrid" for _, _, ua, _ in requests_seen)
        post_entries = [item for item in requests_seen if item[0] == "POST"]
        assert len(post_entries) == 1
        form = urllib.parse.parse_qs(post_entries[0][3].decode("utf-8"))
        assert form == {
            "list": ["540207=porsche9922cup=77=003"],
            "series": ["55"],
            "league": ["9"],
            "team": ["1"],
            "user": ["540207"],
        }
    finally:
        server.shutdown()
        server.server_close()


def test_client_rejects_http_by_default_and_formats_tls_errors(monkeypatch):
    with pytest.raises(TradingPaintsProtocolError, match="scheme"):
        TradingPaintsClient(base_url="http://fetch.tradingpaints.gg", allow_http=False)

    client = TradingPaintsClient()

    class FailingOpener:
        def open(self, *_args, **_kwargs):
            raise urllib.error.URLError(
                ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED]")
            )

    monkeypatch.setattr("urllib.request.build_opener", lambda *_args: FailingOpener())
    with pytest.raises(
        TradingPaintsNetworkError, match="could not verify Trading Paints TLS certificate"
    ):
        asyncio.run(client.fetch_user_assets(540207))
