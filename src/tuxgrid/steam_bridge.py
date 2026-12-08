"""Steam launch bridge for a configured, one-shot local request broker.

Run as ``python -m tuxgrid.steam_bridge --socket PATH [--fallback PATH]
-- COMMAND [ARG ...]``. A fallback is a trusted JSON object containing exactly
``environment`` and ``wrappers`` fields.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import socket
import sys
from collections.abc import Mapping
from typing import Any, Callable

MESSAGE_LIMIT = 65536


class BridgeError(RuntimeError):
    """The launch request was delivered or may have been delivered, but failed."""


def _object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def _reject_constant(_value: str) -> Any:
    raise ValueError("non-finite JSON number")


def encode_message(data: Mapping[str, Any]) -> bytes:
    """Encode one bounded JSON line for the local broker protocol."""
    try:
        result = json.dumps(data, ensure_ascii=True, allow_nan=False,
                            separators=(",", ":")).encode("utf-8") + b"\n"
    except (TypeError, ValueError) as error:
        raise ValueError("message is not valid JSON data") from error
    if len(result) > MESSAGE_LIMIT:
        raise ValueError("message too large")
    return result


def read_message(connection: socket.socket) -> Any:
    """Read exactly one bounded JSON line, rejecting trailing bytes."""
    data = bytearray()
    while b"\n" not in data:
        if len(data) > MESSAGE_LIMIT:
            raise ValueError("message too large")
        chunk = connection.recv(min(4096, MESSAGE_LIMIT + 1 - len(data)))
        if not chunk:
            raise ValueError("incomplete message")
        data.extend(chunk)
    message, remainder = bytes(data).split(b"\n", 1)
    if remainder:
        raise ValueError("unexpected trailing data")
    if len(message) + 1 > MESSAGE_LIMIT:
        raise ValueError("message too large")
    try:
        return json.loads(message.decode("utf-8"), object_pairs_hook=_object_pairs,
                          parse_constant=_reject_constant)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("invalid JSON message") from error


def validate_configuration(configuration: Any) -> dict[str, Any]:
    """Validate and copy bridge environment and ordered wrapper configuration."""
    if not isinstance(configuration, dict) or set(configuration) != {"environment", "wrappers"}:
        raise ValueError("configuration must contain environment and wrappers only")
    environment = configuration["environment"]
    wrappers = configuration["wrappers"]
    if not isinstance(environment, dict):
        raise ValueError("environment must be an object")
    clean_environment: dict[str, str | None] = {}
    for key, value in environment.items():
        if (not isinstance(key, str) or not key or "=" in key or "\0" in key
                or (value is not None and (not isinstance(value, str) or "\0" in value))):
            raise ValueError("invalid environment entry")
        clean_environment[key] = value
    if not isinstance(wrappers, list):
        raise ValueError("wrappers must be a list")
    clean_wrappers: list[list[str]] = []
    for wrapper in wrappers:
        if (not isinstance(wrapper, list) or not wrapper
                or not isinstance(wrapper[0], str) or not wrapper[0]
                or any(not isinstance(argument, str) or "\0" in argument for argument in wrapper)):
            raise ValueError("each wrapper must be a nonempty string argument list")
        clean_wrappers.append(list(wrapper))
    return {"environment": clean_environment, "wrappers": clean_wrappers}


def _read_configuration_file(path: str) -> dict[str, Any] | None:
    try:
        with open(path, "rb") as stream:
            raw = stream.read(MESSAGE_LIMIT + 1)
    except FileNotFoundError:
        print(f"tuxgrid-bridge: note: fallback configuration not found ({path}); continuing", file=sys.stderr)
        return None
    except OSError as error:
        raise ValueError("could not read fallback configuration") from error
    if len(raw) > MESSAGE_LIMIT:
        raise ValueError("fallback configuration is too large")
    try:
        configuration = json.loads(raw.decode("utf-8"), object_pairs_hook=_object_pairs,
                                   parse_constant=_reject_constant)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("fallback configuration is not valid JSON") from error
    return validate_configuration(configuration)


def _version_one(message: Any) -> bool:
    return isinstance(message, dict) and type(message.get("version")) is int and message["version"] == 1


def _request_profile(socket_path: str, app_id: str | None, timeout: float) -> dict[str, Any] | None:
    try:
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    except OSError:
        return None
    try:
        try:
            connection.settimeout(timeout)
            connection.connect(socket_path)
        except OSError:
            # No request bytes were sent, so fallback or plain pass-through is safe.
            return None
        with connection:
            claim_sent = False
            try:
                claim = encode_message({"version": 1, "app_id": app_id})
                # sendall can fail after a partial write; treat it as potentially delivered.
                claim_sent = True
                connection.sendall(claim)
                response = read_message(connection)
                if _version_one(response) and response == {"version": 1, "status": "pass"}:
                    return None
                if (not _version_one(response) or set(response) != {"version", "status", "request_id", "configuration"}
                        or response.get("status") != "committed"):
                    raise ValueError("invalid broker response")
                request_id = response["request_id"]
                if not isinstance(request_id, str) or not request_id or "\0" in request_id:
                    raise ValueError("invalid request identifier")
                configuration = validate_configuration(response["configuration"])
                connection.sendall(encode_message({"version": 1, "ack": request_id}))
                acknowledgement = read_message(connection)
                if (not _version_one(acknowledgement)
                        or acknowledgement != {"version": 1, "status": "acknowledged", "request_id": request_id}):
                    raise ValueError("invalid broker acknowledgement")
                return configuration
            except (OSError, ValueError, UnicodeError, json.JSONDecodeError) as error:
                if claim_sent:
                    raise BridgeError("Steam request outcome is uncertain; launch aborted") from error
                raise
    finally:
        connection.close()


def launch(command: list[str] | tuple[str, ...], socket_path: str,
           fallback: dict[str, Any] | None = None, *,
           environment: Mapping[str, str] | None = None,
           exec_fn: Callable[[str, list[str], dict[str, str]], Any] | None = None,
           timeout: float = 1.0) -> Any:
    """Resolve a broker request and replace this process with the selected command."""
    if (not isinstance(command, (list, tuple)) or not command or not isinstance(command[0], str)
            or not command[0] or any(not isinstance(value, str) or "\0" in value for value in command)):
        raise ValueError("command must be a nonempty argument list without NUL")
    if not isinstance(socket_path, str) or not socket_path or "\0" in socket_path:
        raise ValueError("socket path must be a nonempty string")
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or timeout <= 0):
        raise ValueError("timeout must be positive")
    selected_fallback = validate_configuration(fallback) if fallback is not None else None
    env = dict(os.environ if environment is None else environment)
    for key, value in env.items():
        if not isinstance(key, str) or not isinstance(value, str) or "=" in key or "\0" in key or "\0" in value:
            raise ValueError("environment must contain valid string entries")
    app_id = env.get("SteamAppId")
    configuration = _request_profile(socket_path, app_id, float(timeout))
    direct_profile = None
    if configuration is None and exec_fn is None:
        from .steam_direct import matching_profile
        direct_profile = matching_profile(app_id)
        if direct_profile is not None:
            configuration = direct_profile.bridge_configuration()
    if configuration is None:
        configuration = selected_fallback
    effective_environment = env.copy()
    effective_command = list(command)
    if configuration is not None:
        for key, value in configuration["environment"].items():
            if value is None:
                effective_environment.pop(key, None)
            else:
                effective_environment[key] = value
        for wrapper in reversed(configuration["wrappers"]):
            effective_command = wrapper + effective_command
    if direct_profile is not None:
        from .steam_direct import run
        return run(direct_profile, effective_command, effective_environment, socket_path)
    executor = os.execvpe if exec_fn is None else exec_fn
    return executor(effective_command[0], effective_command, effective_environment)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Steam launch bridge")
    parser.add_argument("--socket", required=True, help="private launcher broker socket")
    parser.add_argument("--fallback", help="trusted JSON baseline wrapper configuration")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    arguments = parser.parse_args(argv)
    command = arguments.command
    if not command or command[0] != "--" or len(command) < 2:
        parser.error("expected -- followed by Steam's command and arguments")
    try:
        fallback = _read_configuration_file(arguments.fallback) if arguments.fallback else None
        result = launch(command[1:], arguments.socket, fallback)
        if isinstance(result, int):
            return result if result >= 0 else 128 - result
    except BridgeError as error:
        print(f"tuxgrid-bridge: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError) as error:
        print(f"tuxgrid-bridge: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
