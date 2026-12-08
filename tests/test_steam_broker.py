import socket
import threading

import pytest

from tuxgrid.steam_broker import SteamBroker, encode_message, read_message
from tuxgrid.steam_request import SteamRequest


def connect(path):
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(2)
    client.connect(str(path))
    return client


def test_broker_claim_acknowledge_and_duplicate(tmp_path):
    request = SteamRequest("266410", {"environment": {"LD_PRELOAD": ""}, "wrappers": []}, 10)
    path = tmp_path / "broker.sock"
    with SteamBroker(path, request):
        with connect(path) as client:
            client.sendall(encode_message({"version": 1, "app_id": "wrong"}))
            assert read_message(client) == {"version": 1, "status": "pass"}
        with connect(path) as client:
            client.sendall(encode_message({"version": 1, "app_id": "266410"}))
            reply = read_message(client)
            assert reply["configuration"]["environment"]["LD_PRELOAD"] == ""
            assert reply["status"] == "committed"
            client.sendall(encode_message({"version": 1, "ack": reply["request_id"]}))
            assert read_message(client) == {"version": 1, "status": "acknowledged", "request_id": request.request_id}
        with connect(path) as client:
            client.sendall(encode_message({"version": 1, "app_id": "266410"}))
            assert read_message(client)["status"] == "pass"
        assert request.state == "acknowledged"
    assert not path.exists()


def test_disconnect_after_commit_is_uncertain(tmp_path):
    request = SteamRequest("1", {"environment": {}, "wrappers": []}, 10)
    with SteamBroker(tmp_path / "s", request, timeout=0.1) as broker:
        with connect(broker.path) as client:
            client.sendall(encode_message({"version": 1, "app_id": "1"}))
            assert read_message(client)["status"] == "committed"
        # close waits for all handlers to settle
    assert request.state == "uncertain"
    assert not request.cancel()


def test_cancel_expire_and_malformed_claims_do_not_consume(tmp_path):
    now = [0.0]
    request = SteamRequest("1", {"environment": {}, "wrappers": []}, 1, clock=lambda: now[0])
    with SteamBroker(tmp_path / "s", request) as broker:
        with connect(broker.path) as client:
            client.sendall(encode_message({"version": True, "app_id": "1"}))
            assert client.recv(1) == b""
        assert request.state == "pending"
        now[0] = 1.0
        with connect(broker.path) as client:
            client.sendall(encode_message({"version": 1, "app_id": "1"}))
            assert read_message(client)["status"] == "pass"
    assert request.state == "expired"
    request = SteamRequest("1", {"environment": {}, "wrappers": []}, 1)
    assert request.cancel()
    with SteamBroker(tmp_path / "s", request):
        with connect(tmp_path / "s") as client:
            client.sendall(encode_message({"version": 1, "app_id": "1"}))
            assert read_message(client)["status"] == "pass"


def test_existing_path_and_nonprivate_directory_refused(tmp_path):
    path = tmp_path / "s"
    path.write_text("keep")
    with pytest.raises(OSError):
        SteamBroker(path, SteamRequest("1", {"environment": {}, "wrappers": []}, 1))
    assert path.read_text() == "keep"
    path.unlink()
    tmp_path.chmod(0o755)
    with pytest.raises(ValueError):
        SteamBroker(path, SteamRequest("1", {"environment": {}, "wrappers": []}, 1))


def test_simultaneous_claims_have_one_winner(tmp_path):
    request = SteamRequest("1", {"environment": {}, "wrappers": []}, 5)
    with SteamBroker(tmp_path / "s", request) as broker:
        barrier = threading.Barrier(8)
        replies = []
        def claim():
            with connect(broker.path) as client:
                barrier.wait()
                client.sendall(encode_message({"version": 1, "app_id": "1"}))
                reply = read_message(client)
                replies.append(reply["status"])
                if reply["status"] == "committed":
                    client.sendall(encode_message({"version": 1, "ack": reply["request_id"]}))
                    read_message(client)
        threads = [threading.Thread(target=claim) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert replies.count("committed") == 1
    assert replies.count("pass") == 7
    assert request.state == "acknowledged"
