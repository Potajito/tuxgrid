import json
import os
from pathlib import Path
import urllib.error
import urllib.request

import pytest

from appimage_fixture import make_appimage
from tuxgrid import appimage_manager as manager

def github_release(*, name="irFFB-0.2-x86_64.AppImage", asset_id=22, tag="v0.2", digest=None):
    asset = {
        "id": asset_id,
        "name": name,
        "browser_download_url": f"https://github.com/owner/repo/releases/download/{tag}/{name}",
        "size": 123,
    }
    if digest:
        asset["digest"] = digest
    return {"tag_name": tag, "published_at": "2026-11-26T00:00:00Z", "assets": [asset]}


def test_inspect_embedded_github_update_and_architecture(tmp_path):
    path = make_appimage(
        tmp_path / "irFFB-0.1-x86_64.AppImage",
        "gh-releases-zsync|owner|repo|latest|irFFB-*-x86_64.AppImage.zsync",
    )

    result = manager.inspect_appimage(path)

    assert result.architecture == "x86_64"
    assert result.embedded_github == manager.GithubUpdateConfig(
        "owner/repo", "irFFB-*-x86_64.AppImage", False, "latest"
    )


def test_rejects_plain_elf_without_appimage_marker(tmp_path):
    path = make_appimage(tmp_path / "plain.AppImage")
    contents = bytearray(path.read_bytes())
    contents[8:11] = b"\0\0\0"
    path.write_bytes(contents)

    with pytest.raises(manager.AppImageError, match="AppImage format marker"):
        manager.inspect_appimage(path)


def test_import_uses_stable_name_and_creates_empty_source_marker(tmp_path):
    source = make_appimage(tmp_path / "irFFB-0.1-x86_64.AppImage")
    managed_dir = tmp_path / "managed"

    target = manager.install_managed_appimage(source, "irFFB", managed_dir)

    assert target == managed_dir / "irFFB.AppImage"
    assert target.read_bytes() == source.read_bytes()
    assert os.access(target, os.X_OK)
    assert manager.is_managed_appimage(target)
    assert manager.load_github_config(target) is None
    assert manager._marker_path(target).exists()
    # The same file selected again resolves to the existing managed copy.
    assert manager.install_managed_appimage(source, "irFFB", managed_dir) == target
    with pytest.raises(FileExistsError):
        manager.install_managed_appimage(
            make_appimage(tmp_path / "newer.AppImage", "gh-releases-zsync|owner|repo|latest|*.AppImage"),
            "irFFB", managed_dir
        )


def test_import_does_not_replace_target_created_after_precheck(tmp_path, monkeypatch):
    source = make_appimage(tmp_path / "irFFB-0.1-x86_64.AppImage")
    managed_dir = tmp_path / "managed"
    real_link = os.link

    def race_create(source_path, target_path):
        Path(target_path).write_text("racing file")
        return real_link(source_path, target_path)

    monkeypatch.setattr(manager.os, "link", race_create)

    with pytest.raises(FileExistsError):
        manager.install_managed_appimage(source, "irFFB", managed_dir)
    assert (managed_dir / "irFFB.AppImage").read_text() == "racing file"


def test_save_and_load_manual_github_config(tmp_path):
    source = make_appimage(tmp_path / "irFFB-0.1-x86_64.AppImage")
    target = manager.install_managed_appimage(source, "irFFB", tmp_path / "managed")
    config = manager.GithubUpdateConfig("owner/repo", "irFFB-*-x86_64.AppImage")

    manager.save_github_config(target, config)

    assert manager.load_github_config(target) == config


def test_asset_architecture_is_normalized_and_mismatch_rejected(monkeypatch):
    assert manager._asset_arch("irFFB-0.2-x86_64.AppImage") == "x86_64"
    assert manager._asset_arch("irFFB-0.2-aarch64.AppImage") == "aarch64"
    config = manager.GithubUpdateConfig("owner/repo", "irFFB-*.AppImage")
    monkeypatch.setattr(manager, "_release_data", lambda _config: [github_release(name="irFFB-0.2-aarch64.AppImage")])

    with pytest.raises(manager.AppImageError, match="no GitHub release asset"):
        manager._select_release_and_asset(config, "x86_64")


def test_architecture_glob_rejects_ambiguous_matches(monkeypatch):
    config = manager.GithubUpdateConfig("owner/repo", "irFFB-*.AppImage")
    release = github_release()
    release["assets"].append({
        "id": 23,
        "name": "irFFB-0.2-x86_64.AppImage",
        "browser_download_url": "https://github.com/owner/repo/releases/download/v0.2/other.AppImage",
        "size": 123,
    })
    monkeypatch.setattr(manager, "_release_data", lambda _config: [release])

    with pytest.raises(manager.AppImageError, match="multiple assets"):
        manager._select_release_and_asset(config, "x86_64")


def test_check_reports_unknown_initial_version_then_recognizes_digest(tmp_path, monkeypatch):
    source = make_appimage(tmp_path / "irFFB-0.1-x86_64.AppImage")
    target = manager.install_managed_appimage(source, "irFFB", tmp_path / "managed")
    config = manager.GithubUpdateConfig("owner/repo", "irFFB-*-x86_64.AppImage")
    monkeypatch.setattr(manager, "_release_data", lambda _config: [github_release()])

    first = manager.check_github_update(target, config)
    assert first.installed_match is None

    digest = manager._sha256(target)
    monkeypatch.setattr(manager, "_release_data", lambda _config: [github_release(digest=f"sha256:{digest}")])
    same = manager.check_github_update(target, config)
    assert same.installed_match is True


def test_update_is_atomic_retains_previous_and_can_roll_back(tmp_path, monkeypatch):
    source = make_appimage(tmp_path / "irFFB-0.1-x86_64.AppImage")
    target = manager.install_managed_appimage(source, "irFFB", tmp_path / "managed")
    old_bytes = target.read_bytes()
    new_image = make_appimage(tmp_path / "new.AppImage")
    new_bytes = new_image.read_bytes()
    config = manager.GithubUpdateConfig("owner/repo", "irFFB-*-x86_64.AppImage")
    release = github_release()
    candidate = manager.GithubUpdate(
        asset_id=22,
        asset_name=release["assets"][0]["name"],
        tag_name="v0.2",
        published_at=None,
        download_url=release["assets"][0]["browser_download_url"],
        size=len(new_bytes),
        digest=None,
        installed_match=None,
    )
    monkeypatch.setattr(manager, "check_github_update", lambda *_args: candidate)
    monkeypatch.setattr(manager, "is_appimage_running", lambda _path: False)

    def write_image(_url, stream, expected_size, _digest, progress=None):
        stream.write(new_bytes)
        stream.flush()
        if progress:
            progress(len(new_bytes), expected_size)

    monkeypatch.setattr(manager, "_download_asset", write_image)
    progress = []
    manager.update_managed_appimage(target, candidate, config, progress=lambda done, total: progress.append((done, total)))

    assert target.read_bytes() == new_bytes
    assert target.with_name(target.name + ".previous").read_bytes() == old_bytes
    assert progress == [(len(new_bytes), len(new_bytes))]
    assert manager._read_marker(target)["installed_asset_id"] == candidate.asset_id
    manager.rollback_managed_appimage(target)
    assert target.read_bytes() == old_bytes


def test_changed_managed_bytes_clear_old_asset_identity(tmp_path, monkeypatch):
    source = make_appimage(tmp_path / "irFFB-0.1-x86_64.AppImage")
    target = manager.install_managed_appimage(source, "irFFB", tmp_path / "managed")
    config = manager.GithubUpdateConfig("owner/repo", "irFFB-*-x86_64.AppImage")
    manager.save_github_config(target, config)
    marker = manager._read_marker(target)
    marker["installed_asset_id"] = 99
    marker["installed_tag"] = "old"
    marker["installed_sha256"] = "stale"
    manager._atomic_json(manager._marker_path(target), marker)
    monkeypatch.setattr(manager, "_release_data", lambda _config: [github_release()])

    update = manager.check_github_update(target)

    assert update.installed_match is None
    refreshed = manager._read_marker(target)
    assert refreshed["installed_asset_id"] is None
    assert refreshed["installed_tag"] is None
    assert refreshed["installed_sha256"] == manager._sha256(target)


def test_changing_github_source_clears_old_asset_identity(tmp_path):
    source = make_appimage(tmp_path / "irFFB-0.1-x86_64.AppImage")
    target = manager.install_managed_appimage(source, "irFFB", tmp_path / "managed")
    first = manager.GithubUpdateConfig("owner/repo", "irFFB-*-x86_64.AppImage")
    second = manager.GithubUpdateConfig("other/repo", "irFFB-*-x86_64.AppImage")
    manager.save_github_config(target, first)
    marker = manager._read_marker(target)
    marker["installed_asset_id"] = 77
    marker["installed_tag"] = "v-old"
    manager._atomic_json(manager._marker_path(target), marker)

    manager.save_github_config(target, second)

    refreshed = manager._read_marker(target)
    assert refreshed["installed_asset_id"] is None
    assert refreshed["installed_tag"] is None


def test_suggested_name_drops_version_architecture_and_download_copy_suffix():
    cases = {
        "irFFB-0.3-x86_64(2).AppImage": "irFFB",
        "SimHub (1).AppImage": "SimHub",
        "SimHub-2.0.11-linux-x86_64.AppImage": "SimHub",
        "TradeSim-1.2.3-beta-linux.AppImage": "TradeSim",
        "TuxGrid-0.9-x86_64.AppImage": "TuxGrid",
        "Race_Tools-0.7-x86_64.AppImage": "Race_Tools",
        "JoyToKey.AppImage": "JoyToKey",
        "CrewChiefV4.AppImage": "CrewChiefV4",
        "x86_64.AppImage": "AppImage",
    }
    for filename, expected in cases.items():
        assert manager.suggest_appimage_name(filename) == expected


def test_import_of_non_executable_source_is_executable_and_lets_same_file_be_adopted_again(tmp_path):
    source = make_appimage(tmp_path / "irFFB-0.3-x86_64(2).AppImage")
    source.chmod(0o644)
    managed_dir = tmp_path / "managed"

    target = manager.install_managed_appimage(source, manager.suggest_appimage_name(source.name), managed_dir)
    again = manager.install_managed_appimage(source, "irFFB", managed_dir)

    assert target == managed_dir / "irFFB.AppImage"
    assert again == target
    assert os.access(target, os.X_OK)
    assert not os.access(source, os.X_OK)
    assert target.stat().st_mode & 0o022 == 0

    other = make_appimage(tmp_path / "other.AppImage", "gh-releases-zsync|owner|repo|latest|*.AppImage")
    with pytest.raises(FileExistsError):
        manager.install_managed_appimage(other, "irFFB", managed_dir)
    assert target.read_bytes() == source.read_bytes()


@pytest.mark.parametrize("embedded", [True, False])
def test_requests_trust_system_ca_bundle_when_openssl_default_paths_are_missing(tmp_path, monkeypatch, embedded):
    import http.server
    import shutil
    import ssl
    import subprocess
    import threading

    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("openssl is required for the local TLS server")
    certificate, key = tmp_path / "ca.pem", tmp_path / "ca.key"
    subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
         "-out", str(certificate), "-days", "2", "-subj", "/CN=127.0.0.1",
         "-addext", "subjectAltName=IP:127.0.0.1"],
        check=True, capture_output=True, timeout=60,
    )

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(certificate, key)
    server.socket = server_context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def context_without_trusted_certificates():
        # What create_default_context yields when OpenSSL's default trust
        # directory does not exist on the host.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        assert context.get_ca_certs() == []
        return context

    monkeypatch.setattr(manager, "_CA_LOCATIONS", (str(certificate),) if embedded else ())
    monkeypatch.setattr(ssl, "create_default_context", context_without_trusted_certificates)
    try:
        if embedded:
            with manager._open(urllib.request.Request(f"https://127.0.0.1:{server.server_port}/"),
                               manager._SafeRedirectHandler) as response:
                assert json.loads(response.read()) == {"ok": True}
        else:
            with pytest.raises(urllib.error.URLError) as excinfo:
                manager._open(urllib.request.Request(f"https://127.0.0.1:{server.server_port}/"),
                              manager._SafeRedirectHandler)
            message = str(manager._request_error("GitHub request", excinfo.value))
            assert "could not verify GitHub's TLS certificate" in message
            assert "CERTIFICATE_VERIFY_FAILED" not in message
    finally:
        server.shutdown()
        server.server_close()


def test_request_json_reports_certificate_failures_with_guidance(monkeypatch):
    import ssl
    import urllib.error
    import urllib.request

    def refuse(_request, timeout):
        raise urllib.error.URLError(ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED]"))

    monkeypatch.setattr(manager, "_open", refuse)
    with pytest.raises(manager.AppImageError, match="could not verify GitHub's TLS certificate"):
        manager._request_json(f"{manager.GITHUB_API}/repos/owner/repo/releases/latest")
