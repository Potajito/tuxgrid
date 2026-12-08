# Release Versioning Rules

These rules govern version numbering, git tag conventions, and automated release generation for TuxGrid Sim Launcher.

## 1. Release Cadence & Automated Bumping
- **Baseline**: Initial release is `0.1` (`v0.1`).
- **Merge-Driven Releases**: Every push or merge to the `main` branch builds the AppImage and publishes a GitHub release.
- **Default Bump (+0.1)**: Unless told otherwise, each release automatically bumps the minor version component by `0.1`:
  - `0.1` -> `0.2` -> `0.3` ... -> `0.9` -> `0.10` ...
- **Naming Conventions**:
  - Git tag format: `v<MAJOR>.<MINOR>` (e.g. `v0.1`, `v0.2`, `v1.0`).
  - GitHub release title: `<MAJOR>.<MINOR>` (e.g. `0.1`, `0.2`, `1.0`).
  - GitHub release assets: `TuxGrid-<version>-x86_64.AppImage` and its `.zsync` control file, published together.

## 2. Override Mechanisms ("Unless Told Otherwise")
The automated `+0.1` bump can be overridden through any of the following mechanisms:

1. **Commit Message Directives**:
   - `[version: X.Y]` or `[release: X.Y]`: Forces the release version directly to `X.Y` (e.g. `[version: 1.0]`).
   - `[bump: major]`: Bumps the major version and resets minor to `0` (e.g. `0.4` -> `1.0`).
   - `[bump: patch]`: Increments a patch version component (e.g. `0.2` -> `0.2.1`).
   - `[skip release]` or `[no release]`: Builds and smoke-tests the AppImage in CI, but skips publishing a release to GitHub.
2. **Pre-Existing Git Tag on HEAD**:
   - If the commit pushed to `main` already has an associated version tag (e.g. manually tagged `v1.0` or `v0.5`), that tag is honored directly.
3. **Manual Workflow Dispatch**:
   - When triggering `appimage-release.yml` manually via `workflow_dispatch`, an explicit version can be provided in the `version` input.

## 3. Implementation and Verification
- Logic is implemented in `src/tuxgrid/versioning.py` and wrapped by `tools/determine_release_version.py`.
- Automated test coverage is maintained in `tests/test_versioning.py`.
