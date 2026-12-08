from __future__ import annotations

import pytest
from tuxgrid.versioning import (
    Version,
    determine_release,
    find_highest_version,
)


def test_version_parse() -> None:
    v1 = Version.parse("0.1")
    assert v1 is not None
    assert v1.major == 0
    assert v1.minor == 1
    assert v1.patch is None
    assert v1.string == "0.1"
    assert v1.tag == "v0.1"

    v2 = Version.parse("v0.2")
    assert v2 is not None
    assert v2.major == 0
    assert v2.minor == 2
    assert v2.patch is None
    assert v2.string == "0.2"
    assert v2.tag == "v0.2"

    v3 = Version.parse("v1.2.3")
    assert v3 is not None
    assert v3.major == 1
    assert v3.minor == 2
    assert v3.patch == 3
    assert v3.string == "1.2.3"
    assert v3.tag == "v1.2.3"

    assert Version.parse("invalid") is None
    assert Version.parse("") is None


def test_version_bumps() -> None:
    v = Version(0, 1)
    assert v.bump_minor().string == "0.2"
    assert v.bump_minor().tag == "v0.2"

    v9 = Version(0, 9)
    assert v9.bump_minor().string == "0.10"
    assert v9.bump_minor().tag == "v0.10"

    assert v.bump_major().string == "1.0"
    assert v.bump_major().tag == "v1.0"

    assert v.bump_patch().string == "0.1.1"
    assert v.bump_patch().bump_patch().string == "0.1.2"


def test_find_highest_version() -> None:
    tags = ["v0.1", "0.1", "non-version-tag", "v0.2", "v0.1.5"]
    highest = find_highest_version(tags)
    assert highest is not None
    assert highest.string == "0.2"

    tags2 = ["v0.1", "v0.9", "v0.10", "v0.3"]
    highest2 = find_highest_version(tags2)
    assert highest2 is not None
    assert highest2.string == "0.10"

    assert find_highest_version([]) is None
    assert find_highest_version(["invalid", "random-tag"]) is None


def test_determine_release_default_bump() -> None:
    decision = determine_release(
        commit_message="feat: regular feature merge",
        tags=["v0.1", "0.1"],
        head_tags=[],
    )
    assert not decision.skip
    assert decision.version == "0.2"
    assert decision.tag == "v0.2"


def test_determine_release_no_existing_tags() -> None:
    decision = determine_release(
        commit_message="Initial commit",
        tags=[],
        head_tags=[],
    )
    assert not decision.skip
    assert decision.version == "0.1"
    assert decision.tag == "v0.1"


def test_determine_release_commit_directive_version() -> None:
    decision = determine_release(
        commit_message="feat: big milestone [version: 1.0]",
        tags=["v0.1", "v0.2"],
        head_tags=[],
    )
    assert not decision.skip
    assert decision.version == "1.0"
    assert decision.tag == "v1.0"

    decision2 = determine_release(
        commit_message="release: next gen [release v2.0]",
        tags=["v0.1"],
        head_tags=[],
    )
    assert not decision2.skip
    assert decision2.version == "2.0"
    assert decision2.tag == "v2.0"


def test_determine_release_commit_directive_bump_major() -> None:
    decision = determine_release(
        commit_message="refactor!: breaking overhaul [bump: major]",
        tags=["v0.3"],
        head_tags=[],
    )
    assert not decision.skip
    assert decision.version == "1.0"
    assert decision.tag == "v1.0"


def test_determine_release_commit_directive_bump_patch() -> None:
    decision = determine_release(
        commit_message="fix: small hotfix [bump: patch]",
        tags=["v0.3"],
        head_tags=[],
    )
    assert not decision.skip
    assert decision.version == "0.3.1"
    assert decision.tag == "v0.3.1"


def test_determine_release_commit_directive_skip() -> None:
    decision = determine_release(
        commit_message="docs: typo in readme [skip release]",
        tags=["v0.1"],
        head_tags=[],
    )
    assert decision.skip

    decision2 = determine_release(
        commit_message="ci: update test script [no-release]",
        tags=["v0.1"],
        head_tags=[],
    )
    assert decision2.skip


def test_determine_release_manual_override() -> None:
    decision = determine_release(
        manual_override="0.5",
        commit_message="whatever",
        tags=["v0.1"],
        head_tags=[],
    )
    assert not decision.skip
    assert decision.version == "0.5"
    assert decision.tag == "v0.5"


def test_determine_release_head_already_tagged() -> None:
    decision = determine_release(
        commit_message="Merge pull request #12",
        tags=["v0.1", "v0.5"],
        head_tags=["v0.5"],
    )
    assert not decision.skip
    assert decision.version == "0.5"
    assert decision.tag == "v0.5"


def test_packaged_build_version_takes_precedence_over_source_default(tmp_path, monkeypatch):
    import runpy
    from pathlib import Path

    monkeypatch.delenv("TUXGRID_VERSION", raising=False)
    init = tmp_path / "__init__.py"
    init.write_text((Path(__file__).parents[1] / "src/tuxgrid/__init__.py").read_text())
    (tmp_path / "_build_version.txt").write_text("0.6\n")
    assert runpy.run_path(str(init))["__version__"] == "0.6"
    monkeypatch.setenv("TUXGRID_VERSION", "1.2")
    assert runpy.run_path(str(init))["__version__"] == "1.2"


def test_source_checkout_uses_latest_reachable_release_tag(tmp_path, monkeypatch):
    import runpy
    import subprocess
    from pathlib import Path

    monkeypatch.delenv("TUXGRID_VERSION", raising=False)
    package = tmp_path / "src" / "tuxgrid"
    package.mkdir(parents=True)
    init = package / "__init__.py"
    init.write_text((Path(__file__).parents[1] / "src/tuxgrid/__init__.py").read_text())
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, "v0.8\n"))
    assert runpy.run_path(str(init))["__version__"] == "0.8"
