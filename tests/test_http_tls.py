from __future__ import annotations

import shutil
import ssl
import subprocess

import pytest

from tuxgrid import http_tls


def test_create_ssl_context_loads_explicit_ca_and_skips_missing(tmp_path, monkeypatch):
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("openssl is required to generate a test CA certificate")

    cert = tmp_path / "ca.pem"
    key = tmp_path / "ca.key"
    subprocess.run(
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-days",
            "2",
            "-subj",
            "/CN=127.0.0.1",
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    bad_file = tmp_path / "corrupt.pem"
    bad_file.write_text("not a valid certificate", encoding="utf-8")

    def empty_default_context():
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
        assert ctx.get_ca_certs() == []
        return ctx

    monkeypatch.setattr(ssl, "create_default_context", empty_default_context)

    ctx = http_tls.create_ssl_context(
        [str(tmp_path / "missing.pem"), str(bad_file), str(cert)]
    )
    assert len(ctx.get_ca_certs()) == 1


def test_find_system_ca_locations_and_has_bundle(tmp_path, monkeypatch):
    ca_file = tmp_path / "bundle.crt"
    ca_file.write_text("placeholder", encoding="utf-8")
    ca_dir = tmp_path / "certs"
    ca_dir.mkdir()
    monkeypatch.setenv("SSL_CERT_FILE", str(ca_file))
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)

    found = http_tls.find_system_ca_locations(
        [str(tmp_path / "missing.crt"), str(ca_dir), str(ca_file)]
    )
    assert found == [str(ca_file), str(ca_dir)]
    assert http_tls.has_system_ca_bundle([str(ca_dir)]) is True

    monkeypatch.delenv("SSL_CERT_FILE", raising=False)

    def empty_default_context():
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        return ctx

    monkeypatch.setattr(ssl, "create_default_context", empty_default_context)
    assert http_tls.find_system_ca_locations([str(tmp_path / "absent.crt")]) == []
    assert http_tls.has_system_ca_bundle([str(tmp_path / "absent.crt")]) is False
