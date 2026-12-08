"""In-memory state for a single Steam bridge request.

This is a building block, not a transport or a Steam adapter.  Callers must
surface uncertain delivery and must not infer game readiness from an ack.
"""

from __future__ import annotations

import json
import math
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from .steam_bridge import validate_configuration


class SteamRequest:
    """Serialize claims, expiry, cancellation and delivery for one app.

    The commit point is the successful call to claim(), before any response is
    sent. A failed or interrupted delivery after that point is uncertain and
    cannot be retried automatically.
    """

    def __init__(self, app_id: str, configuration: Mapping[str, Any], ttl: float,
                 *, clock: Callable[[], float] = time.monotonic) -> None:
        if not isinstance(app_id, str) or not app_id.isascii() or not app_id.isdecimal():
            raise ValueError("app ID must contain ASCII digits")
        if isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or not math.isfinite(ttl) or ttl <= 0:
            raise ValueError("TTL must be finite and positive")
        # A JSON snapshot prevents subsequent caller mutations changing an armed request.
        self._configuration = json.dumps(validate_configuration(configuration), allow_nan=False, separators=(",", ":"))
        if not isinstance(json.loads(self._configuration), dict):
            raise ValueError("configuration must be an object")
        self.app_id = app_id
        self.request_id = uuid.uuid4().hex
        self._clock = clock
        self._deadline = clock() + ttl
        self._state = "pending"
        self._lock = threading.Lock()

    def configuration_snapshot(self) -> dict[str, Any]:
        """Return a fresh copy of the immutable configuration."""
        return json.loads(self._configuration)

    def _expire(self) -> None:
        if self._state == "pending" and self._clock() >= self._deadline:
            self._state = "expired"

    @property
    def state(self) -> str:
        with self._lock:
            self._expire()
            return self._state

    def claim(self, app_id: str) -> dict[str, Any] | None:
        with self._lock:
            self._expire()
            if self._state != "pending" or app_id != self.app_id:
                return None
            self._state = "committed"
            return {"request_id": self.request_id, "configuration": json.loads(self._configuration)}

    def cancel(self) -> bool:
        """Cancel only before commitment; False means cancellation was too late or unnecessary."""
        with self._lock:
            self._expire()
            if self._state != "pending":
                return False
            self._state = "cancelled"
            return True

    def acknowledge(self, request_id: str) -> bool:
        with self._lock:
            if self._state != "committed" or request_id != self.request_id:
                return False
            self._state = "acknowledged"
            return True

    def delivery_failed(self) -> bool:
        """Mark a committed delivery uncertain, including a missing acknowledgement."""
        with self._lock:
            if self._state not in ("committed", "acknowledged"):
                return False
            self._state = "uncertain"
            return True
