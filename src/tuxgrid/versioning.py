"""Release version determination and bumping logic for TuxGrid Sim Launcher."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from typing import Optional, Sequence

VERSION_TAG_REGEX = re.compile(r"^v?([0-9]+)\.([0-9]+)(?:\.([0-9]+))?$")
DIRECTIVE_VERSION_REGEX = re.compile(
    r"\[(?:version|release)[:\s]+v?([0-9]+(?:\.[0-9]+)+)\]", re.IGNORECASE
)
DIRECTIVE_BUMP_REGEX = re.compile(
    r"\[bump[:\s]+(major|minor|patch)\]", re.IGNORECASE
)
DIRECTIVE_SKIP_REGEX = re.compile(
    r"\[(?:skip[\s_-]release|no[\s_-]release)\]", re.IGNORECASE
)


@dataclass(frozen=True)
class Version:
    major: int
    minor: int
    patch: Optional[int] = None

    @classmethod
    def parse(cls, tag_or_version: str) -> Optional[Version]:
        cleaned = tag_or_version.strip()
        match = VERSION_TAG_REGEX.match(cleaned)
        if not match:
            return None
        major = int(match.group(1))
        minor = int(match.group(2))
        patch = int(match.group(3)) if match.group(3) is not None else None
        return cls(major=major, minor=minor, patch=patch)

    def bump_minor(self) -> Version:
        """Bump minor version by 1 (0.1 -> 0.2, 0.9 -> 0.10)."""
        return Version(major=self.major, minor=self.minor + 1, patch=None)

    def bump_major(self) -> Version:
        """Bump major version (0.3 -> 1.0)."""
        return Version(major=self.major + 1, minor=0, patch=None)

    def bump_patch(self) -> Version:
        """Bump patch version (0.2 -> 0.2.1, 0.2.1 -> 0.2.2)."""
        current_patch = self.patch or 0
        return Version(major=self.major, minor=self.minor, patch=current_patch + 1)

    @property
    def string(self) -> str:
        if self.patch is not None:
            return f"{self.major}.{self.minor}.{self.patch}"
        return f"{self.major}.{self.minor}"

    @property
    def tag(self) -> str:
        return f"v{self.string}"


def get_git_tags() -> list[str]:
    try:
        output = subprocess.check_output(
            ["git", "tag", "-l"], text=True, stderr=subprocess.DEVNULL
        )
        return [line.strip() for line in output.splitlines() if line.strip()]
    except Exception:
        return []


def get_head_tags() -> list[str]:
    try:
        output = subprocess.check_output(
            ["git", "tag", "--points-at", "HEAD"], text=True, stderr=subprocess.DEVNULL
        )
        return [line.strip() for line in output.splitlines() if line.strip()]
    except Exception:
        return []


def get_head_commit_message() -> str:
    try:
        return subprocess.check_output(
            ["git", "log", "-1", "--pretty=%B"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        return ""


def find_highest_version(tags: Sequence[str]) -> Optional[Version]:
    parsed: list[tuple[int, int, int, Version]] = []
    for tag in tags:
        v = Version.parse(tag)
        if v is not None:
            parsed.append((v.major, v.minor, v.patch or 0, v))
    if not parsed:
        return None
    parsed.sort(key=lambda item: (item[0], item[1], item[2]))
    return parsed[-1][3]


@dataclass
class ReleaseDecision:
    version: str
    tag: str
    skip: bool
    reason: str


def determine_release(
    *,
    manual_override: Optional[str] = None,
    commit_message: Optional[str] = None,
    tags: Optional[Sequence[str]] = None,
    head_tags: Optional[Sequence[str]] = None,
) -> ReleaseDecision:
    if commit_message is None:
        commit_message = get_head_commit_message()
    if tags is None:
        tags = get_git_tags()
    if head_tags is None:
        head_tags = get_head_tags()

    # 1. Check for explicit skip directive in commit message
    if DIRECTIVE_SKIP_REGEX.search(commit_message):
        return ReleaseDecision(
            version="",
            tag="",
            skip=True,
            reason="Release skipped via commit message directive ([skip release])",
        )

    # 2. Check for manual override (CLI argument or workflow_dispatch input)
    if manual_override and manual_override.strip():
        parsed_override = Version.parse(manual_override)
        if parsed_override:
            return ReleaseDecision(
                version=parsed_override.string,
                tag=parsed_override.tag,
                skip=False,
                reason=f"Explicit manual version specified: {parsed_override.string}",
            )
        clean = manual_override.strip().lstrip("v")
        return ReleaseDecision(
            version=clean,
            tag=f"v{clean}",
            skip=False,
            reason=f"Explicit manual version specified: {clean}",
        )

    # 3. Check for version override directive in commit message
    version_match = DIRECTIVE_VERSION_REGEX.search(commit_message)
    if version_match:
        target_version_str = version_match.group(1)
        parsed_directive = Version.parse(target_version_str)
        if parsed_directive:
            return ReleaseDecision(
                version=parsed_directive.string,
                tag=parsed_directive.tag,
                skip=False,
                reason=f"Version directive in commit message: {parsed_directive.string}",
            )

    # 4. Check if HEAD is already tagged with a version
    for tag in head_tags:
        v = Version.parse(tag)
        if v:
            return ReleaseDecision(
                version=v.string,
                tag=v.tag,
                skip=False,
                reason=f"HEAD commit already tagged with {v.tag}",
            )

    # 5. Check for bump directive in commit message
    bump_match = DIRECTIVE_BUMP_REGEX.search(commit_message)
    bump_type = bump_match.group(1).lower() if bump_match else "minor"

    # 6. Find current highest version from tags
    highest = find_highest_version(tags)
    if highest is None:
        base = Version(major=0, minor=1)
        return ReleaseDecision(
            version=base.string,
            tag=base.tag,
            skip=False,
            reason="No existing release tags found; starting at base 0.1",
        )

    # 7. Apply bump
    if bump_type == "major":
        next_version = highest.bump_major()
        reason = f"Bumped major version from {highest.string} to {next_version.string}"
    elif bump_type == "patch":
        next_version = highest.bump_patch()
        reason = f"Bumped patch version from {highest.string} to {next_version.string}"
    else:
        next_version = highest.bump_minor()
        reason = f"Bumped minor version (+0.1) from {highest.string} to {next_version.string}"

    return ReleaseDecision(
        version=next_version.string,
        tag=next_version.tag,
        skip=False,
        reason=reason,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Determine next release version based on tags, commits, and overrides."
    )
    parser.add_argument(
        "--override",
        type=str,
        default=os.environ.get("MANUAL_VERSION"),
        help="Explicit version override (e.g. 0.2, 1.0)",
    )
    parser.add_argument(
        "--commit-message",
        type=str,
        default=None,
        help="Commit message to check for directives (defaults to HEAD commit message)",
    )

    args = parser.parse_args()
    decision = determine_release(
        manual_override=args.override,
        commit_message=args.commit_message,
    )

    print(f"Version: {decision.version}")
    print(f"Tag:     {decision.tag}")
    print(f"Skip:    {decision.skip}")
    print(f"Reason:  {decision.reason}")

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"version={decision.version}\n")
            f.write(f"tag={decision.tag}\n")
            f.write(f"skip={'true' if decision.skip else 'false'}\n")
            f.write(f"reason={decision.reason}\n")


if __name__ == "__main__":
    main()
