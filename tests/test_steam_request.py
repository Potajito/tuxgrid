from concurrent.futures import ThreadPoolExecutor

import pytest

from tuxgrid.steam_request import SteamRequest


def test_claim_is_one_shot_and_snapshot_is_immutable():
    config = {"environment": {"LD_PRELOAD": ""}, "wrappers": [["outer", "a b"]]}
    request = SteamRequest("266410", config, 10)
    config["wrappers"][0][1] = "changed"
    assert request.claim("42") is None
    with ThreadPoolExecutor(max_workers=12) as pool:
        claims = list(pool.map(request.claim, ["266410"] * 30))
    claimed = [claim for claim in claims if claim is not None]
    assert len(claimed) == 1
    assert claimed[0]["configuration"]["wrappers"] == [["outer", "a b"]]
    assert claimed[0]["configuration"]["environment"]["LD_PRELOAD"] == ""
    assert request.state == "committed"
    assert not request.cancel()
    assert not request.acknowledge("wrong")
    assert request.acknowledge(claimed[0]["request_id"])
    assert request.state == "acknowledged"


def test_expiry_and_cancellation_prevent_claim():
    now = [100.0]
    request = SteamRequest("1", {"environment": {}, "wrappers": []}, 5, clock=lambda: now[0])
    now[0] = 105.0
    assert request.claim("1") is None
    assert request.state == "expired"
    assert not request.cancel()
    cancelled = SteamRequest("1", {"environment": {}, "wrappers": []}, 5)
    assert cancelled.cancel()
    assert cancelled.claim("1") is None
    assert cancelled.state == "cancelled"


def test_lost_delivery_is_uncertain_and_cannot_be_reclaimed():
    request = SteamRequest("1", {"environment": {}, "wrappers": []}, 5)
    claim = request.claim("1")
    assert request.delivery_failed()
    assert request.state == "uncertain"
    assert request.claim("1") is None
    assert not request.acknowledge(claim["request_id"])
    assert not request.cancel()


@pytest.mark.parametrize("app_id,ttl", [("", 1), ("１２", 1), ("1", 0), ("1", float("inf")), ("1", True)])
def test_invalid_request_parameters(app_id, ttl):
    with pytest.raises(ValueError):
        SteamRequest(app_id, {"environment": {}, "wrappers": []}, ttl)
