import json

import pytest

from tuxgrid import steam_bridge


class FakeSocket:
    def __init__(self, responses=(), *, connect_error=None):
        self.responses = list(responses)
        self.connect_error = connect_error
        self.sent = []
        self.timeout = None
        self.closed = False

    def settimeout(self, value):
        self.timeout = value

    def connect(self, path):
        self.path = path
        if self.connect_error:
            raise self.connect_error

    def sendall(self, payload):
        self.sent.append(payload)

    def recv(self, _size):
        if not self.responses:
            return b""
        return self.responses.pop(0)

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


def frame(message):
    return json.dumps(message, separators=(",", ":")).encode() + b"\n"


def install_socket(monkeypatch, fake):
    monkeypatch.setattr(steam_bridge.socket, "socket", lambda *_args: fake)


def test_committed_request_preserves_wrapper_order_arguments_and_empty_environment(monkeypatch):
    config = {
        "environment": {"LD_PRELOAD": "", "REMOVE_ME": None},
        "wrappers": [["outer", "path with spaces"], ["inner", "--flag"]],
    }
    request_id = "request-123"
    fake = FakeSocket([
        frame({"version": 1, "status": "committed", "request_id": request_id,
               "configuration": config}),
        frame({"version": 1, "status": "acknowledged", "request_id": request_id}),
    ])
    install_socket(monkeypatch, fake)
    original_env = {"SteamAppId": "266410", "LD_PRELOAD": "inherited", "REMOVE_ME": "yes"}
    executed = []

    result = steam_bridge.launch(["/game path/sim", "arg with spaces"], "/run/user/1000/broker.sock",
                                 environment=original_env,
                                 exec_fn=lambda path, args, env: executed.append((path, args, env)))

    assert result is None
    path, args, env = executed[0]
    assert path == "outer"
    assert args == ["outer", "path with spaces", "inner", "--flag", "/game path/sim", "arg with spaces"]
    assert env["LD_PRELOAD"] == ""
    assert "REMOVE_ME" not in env
    assert original_env["LD_PRELOAD"] == "inherited"
    assert json.loads(fake.sent[0]) == {"version": 1, "app_id": "266410"}
    assert json.loads(fake.sent[1]) == {"version": 1, "ack": request_id}
    assert fake.closed


def test_explicit_pass_uses_fallback_configuration(monkeypatch):
    fake = FakeSocket([frame({"version": 1, "status": "pass"})])
    install_socket(monkeypatch, fake)
    selected = []
    fallback = {"environment": {"EMPTY_VALUE": ""}, "wrappers": [["fallback-wrapper"]]}

    steam_bridge.launch(["game", "x y"], "/broker", fallback,
                        environment={"SteamAppId": "123"},
                        exec_fn=lambda path, args, env: selected.append((path, args, env)))

    assert selected[0][0] == "fallback-wrapper"
    assert selected[0][1] == ["fallback-wrapper", "game", "x y"]
    assert selected[0][2]["EMPTY_VALUE"] == ""
    assert len(fake.sent) == 1


def test_unavailable_broker_uses_fallback(monkeypatch):
    fake = FakeSocket(connect_error=FileNotFoundError("missing"))
    install_socket(monkeypatch, fake)
    selected = []

    steam_bridge.launch(["game"], "/missing", {"environment": {}, "wrappers": [["baseline"]]},
                        environment={}, exec_fn=lambda *args: selected.append(args))

    assert selected[0][0:2] == ("baseline", ["baseline", "game"])
    assert fake.sent == []


def test_no_broker_or_fallback_executes_original_command_and_environment(monkeypatch):
    fake = FakeSocket(connect_error=ConnectionRefusedError("no broker"))
    install_socket(monkeypatch, fake)
    selected = []
    env = {"A": "", "SteamAppId": ""}

    steam_bridge.launch(["/game", "space value", "--x"], "/missing",
                        environment=env, exec_fn=lambda *args: selected.append(args))

    assert selected == [("/game", ["/game", "space value", "--x"], env)]
    assert fake.sent == []


def test_malformed_reply_after_claim_aborts_instead_of_falling_back(monkeypatch):
    fake = FakeSocket([b"{\"version\":1,\"status\":\"committed\"}\n"])
    install_socket(monkeypatch, fake)
    selected = []

    with pytest.raises(steam_bridge.BridgeError, match="outcome is uncertain"):
        steam_bridge.launch(["game"], "/broker", {"environment": {}, "wrappers": [["fallback"]]},
                            environment={"SteamAppId": "7"},
                            exec_fn=lambda *args: selected.append(args))

    assert len(fake.sent) == 1
    assert selected == []


def test_missing_ack_aborts_committed_launch(monkeypatch):
    request_id = "request-456"
    fake = FakeSocket([frame({"version": 1, "status": "committed", "request_id": request_id,
                              "configuration": {"environment": {}, "wrappers": []}}), b""])
    install_socket(monkeypatch, fake)
    selected = []

    with pytest.raises(steam_bridge.BridgeError):
        steam_bridge.launch(["game"], "/broker", environment={}, exec_fn=lambda *args: selected.append(args))

    assert [json.loads(message) for message in fake.sent] == [
        {"version": 1, "app_id": None}, {"version": 1, "ack": request_id}
    ]
    assert selected == []


@pytest.mark.parametrize("configuration", [
    {},
    {"environment": {}, "wrappers": [], "other": 1},
    {"environment": {"BAD=KEY": "x"}, "wrappers": []},
    {"environment": {"KEY": 1}, "wrappers": []},
    {"environment": {}, "wrappers": [[]]},
    {"environment": {}, "wrappers": [["", "x"]]},
    {"environment": {}, "wrappers": [["tool", None]]},
])
def test_configuration_validation_rejects_invalid_structures(configuration):
    with pytest.raises(ValueError):
        steam_bridge.validate_configuration(configuration)


def test_configuration_validation_copies_input_and_allows_empty_and_unset_values():
    source = {"environment": {"EMPTY": "", "UNSET": None}, "wrappers": [["tool", ""]]}
    result = steam_bridge.validate_configuration(source)
    source["wrappers"][0][0] = "mutated"
    assert result == {"environment": {"EMPTY": "", "UNSET": None}, "wrappers": [["tool", ""]]}


def test_message_reader_rejects_duplicate_keys_and_trailing_data():
    class Reader:
        def __init__(self, payload):
            self.payload = payload

        def recv(self, size):
            payload, self.payload = self.payload[:size], self.payload[size:]
            return payload

    with pytest.raises(ValueError, match="duplicate"):
        steam_bridge.read_message(Reader(b'{"version":1,"version":1}\n'))
    with pytest.raises(ValueError, match="trailing"):
        steam_bridge.read_message(Reader(b'{"version":1}\nextra'))


def test_read_configuration_file_missing_returns_none():
    assert steam_bridge._read_configuration_file("/nonexistent/fallback.json") is None


def test_read_configuration_file_valid(tmp_path):
    p = tmp_path / "fallback.json"
    p.write_text('{"environment": {"TEST_VAR": "1"}, "wrappers": [["echo", "hi"]]}\n')
    conf = steam_bridge._read_configuration_file(str(p))
    assert conf == {"environment": {"TEST_VAR": "1"}, "wrappers": [["echo", "hi"]]}


def test_bridge_main_missing_fallback_runs_launch(monkeypatch):
    launched = []
    monkeypatch.setattr(steam_bridge, "launch", lambda cmd, sock, fb: launched.append((cmd, sock, fb)))
    exit_code = steam_bridge.main(["--socket", "/run/user/1000/fake.sock", "--fallback", "/nonexistent/fallback.json", "--", "echo", "test"])
    assert exit_code == 0
    assert len(launched) == 1
    assert launched[0] == (["echo", "test"], "/run/user/1000/fake.sock", None)

