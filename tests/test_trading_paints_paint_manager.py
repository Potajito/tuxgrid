from __future__ import annotations

import bz2
from pathlib import Path

import pytest

from tuxgrid.trading_paints.client import PaintAsset
from tuxgrid.trading_paints.paint_manager import (
    PaintExtractionError,
    PaintManager,
    PaintPathError,
    extract_paint_payload,
    resolve_target_path,
)


@pytest.mark.parametrize(
    ("paint_type", "directory", "user_id", "team_id", "expected_rel"),
    [
        ("car", "mx5 mx52016", 540207, 0, "mx5 mx52016/car_540207.tga"),
        ("car", "mx5 mx52016", 540207, 99, "mx5 mx52016/car_team_99.tga"),
        ("car_decal", "porsche9922cup", 123, 0, "porsche9922cup/decal_123.tga"),
        ("car_decal", "porsche9922cup", 123, 45, "porsche9922cup/decal_team_45.tga"),
        ("car_num", "porsche9922cup", 123, 0, "porsche9922cup/car_num_123.tga"),
        ("car_num", "porsche9922cup", 123, 45, "porsche9922cup/car_num_team_45.tga"),
        ("car_spec", "porsche9922cup", 123, 0, "porsche9922cup/car_spec_123.mip"),
        ("car_spec", "porsche9922cup", 123, 45, "porsche9922cup/car_spec_team_45.mip"),
        ("suit", "porsche9922cup", 123, 0, "suit_123.tga"),
        ("suit", "porsche9922cup", 123, 45, "suit_team_45.tga"),
        ("helmet", "porsche9922cup", 123, 45, "helmet_123.tga"),
    ],
)
def test_resolve_target_path_all_types_individual_and_team(
    tmp_path, paint_type, directory, user_id, team_id, expected_rel
):
    asset = PaintAsset(
        file_url="https://cdn.example/paint.tga",
        directory=directory,
        paint_type=paint_type,
        user_id=user_id,
        team_id=team_id,
    )
    assert resolve_target_path(tmp_path, asset) == tmp_path / expected_rel


@pytest.mark.parametrize(
    "bad_dir",
    [
        "",
        "..",
        "../outside",
        "mx5/sub",
        "mx5\\sub",
        ".hidden",
        "mx5\x00bad",
        "mx5\nbad",
        " leading",
    ],
)
def test_resolve_target_path_rejects_traversal_and_unsafe_dirs(tmp_path, bad_dir):
    asset = PaintAsset(
        file_url="https://cdn.example/car.tga",
        directory=bad_dir,
        paint_type="car",
        user_id=100,
    )
    with pytest.raises(PaintPathError):
        resolve_target_path(tmp_path, asset)


def test_resolve_target_path_rejects_symlinks(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    paint_dir = tmp_path / "paint"
    paint_dir.mkdir()
    (paint_dir / "mx5 mx52016").symlink_to(outside)

    asset = PaintAsset(
        file_url="https://cdn.example/car.tga",
        directory="mx5 mx52016",
        paint_type="car",
        user_id=100,
    )
    with pytest.raises(PaintPathError):
        resolve_target_path(paint_dir, asset)

    real_car_dir = paint_dir / "porsche9922cup"
    real_car_dir.mkdir()
    (real_car_dir / "car_100.tga").symlink_to(outside / "escape.tga")
    symlink_asset = PaintAsset(
        file_url="https://cdn.example/car.tga",
        directory="porsche9922cup",
        paint_type="car",
        user_id=100,
    )
    with pytest.raises(PaintPathError):
        resolve_target_path(paint_dir, symlink_asset)


def test_extract_paint_payload_bz2_raw_and_limits():
    raw_tga = b"TGA-RAW-DATA" * 100
    compressed = bz2.compress(raw_tga)

    assert extract_paint_payload(compressed, source_url="https://cdn/car.tga.bz2") == raw_tga
    assert extract_paint_payload(raw_tga, source_url="https://cdn/car.tga") == raw_tga

    with pytest.raises(PaintExtractionError, match="size limit"):
        extract_paint_payload(
            compressed,
            source_url="https://cdn/car.tga.bz2",
            max_decompressed_bytes=64,
        )

    with pytest.raises(PaintExtractionError):
        extract_paint_payload(b"")

    with pytest.raises(PaintExtractionError):
        extract_paint_payload(b"BZh9corrupt", source_url="https://cdn/car.tga.bz2")


def test_paint_manager_preserves_existing_and_cleans_only_owned(tmp_path):
    paint_dir = tmp_path / "paint"
    car_dir = paint_dir / "mx5 mx52016"
    car_dir.mkdir(parents=True)
    user_paint = car_dir / "car_111.tga"
    user_paint.write_bytes(b"USER_CUSTOM_PAINT")

    existing_asset = PaintAsset(
        file_url="https://cdn/car_111.tga.bz2",
        directory="mx5 mx52016",
        paint_type="car",
        user_id=111,
    )
    owned_asset = PaintAsset(
        file_url="https://cdn/car_222.tga.bz2",
        directory="mx5 mx52016",
        paint_type="car",
        user_id=222,
    )

    manager = PaintManager(paint_dir, preserve_existing_paints=True)
    assert manager.should_skip(existing_asset) is True
    skipped = manager.install_paint(existing_asset, bz2.compress(b"OVERWRITE"))
    assert skipped.status == "skipped_existing"
    assert user_paint.read_bytes() == b"USER_CUSTOM_PAINT"

    written = manager.install_paint(owned_asset, bz2.compress(b"DOWNLOADED_PAINT"))
    assert written.status == "written"
    assert written.path.read_bytes() == b"DOWNLOADED_PAINT"

    # TuxGrid can update its own file in the same session, and cleans only owned files
    updated = manager.install_paint(owned_asset, bz2.compress(b"BZ2_UPDATED"))
    assert updated.status == "written"
    assert written.path.read_bytes() == b"BZ2_UPDATED"

    removed = manager.cleanup()
    assert removed == 1
    assert not written.path.exists()
    assert user_paint.read_bytes() == b"USER_CUSTOM_PAINT"


def test_paint_manager_can_overwrite_when_preserve_disabled(tmp_path):
    paint_dir = tmp_path / "paint"
    car_dir = paint_dir / "porsche9922cup"
    car_dir.mkdir(parents=True)
    target = car_dir / "car_333.tga"
    target.write_bytes(b"OLD")

    asset = PaintAsset(
        file_url="https://cdn/car_333.tga",
        directory="porsche9922cup",
        paint_type="car",
        user_id=333,
    )
    manager = PaintManager(paint_dir, preserve_existing_paints=False)
    assert manager.should_skip(asset) is False
    result = manager.install_paint(asset, b"NEW")
    assert result.status == "written"
    assert target.read_bytes() == b"NEW"
    assert manager.cleanup() == 1
    assert not target.exists()
