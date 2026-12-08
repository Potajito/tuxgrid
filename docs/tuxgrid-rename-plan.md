# TuxGrid Sim Launcher — Full Rename Plan

This document specifies the complete rename of **Sim Launcher** (`sim-launcher-linux` / `sim-launcher` / `sim_launcher`) to **TuxGrid Sim Launcher** (`tuxgrid`) across the repository, Python package, CLI entry points, XDG runtime/config/data paths, AppImage packaging, GitHub Actions release workflow, automated tests, and documentation.

---

## 1. Canonical Naming Map

| Surface | Current | Target |
| --- | --- | --- |
| Pretty / display name (window title, `.desktop` `Name`, docs) | `Sim Launcher` / `Sim Launcher for Linux` | `TuxGrid Sim Launcher` |
| Header bar brand text (`Main.qml`) | `SIM LAUNCHER` | `TUXGRID` |
| GitHub repository | `Potajito/sim-launcher-linux` | `Potajito/tuxgrid` |
| Python distribution name (`pyproject.toml`) | `sim-launcher-linux` | `tuxgrid` |
| Python package directory | `src/sim_launcher/` | `src/tuxgrid/` |
| CLI entry points | `sim-launcher`, `sim-launcher-bridge` | `tuxgrid`, `tuxgrid-bridge` |
| AppImage release asset & glob | `Sim_Launcher-<version>-x86_64.AppImage` (`Sim_Launcher-*-x86_64.AppImage`) | `TuxGrid-<version>-x86_64.AppImage` (`TuxGrid-*-x86_64.AppImage`) |
| AppDir, desktop entry, icon | `SimLauncher.AppDir`, `sim-launcher.desktop`, `sim-launcher.svg` | `TuxGrid.AppDir`, `tuxgrid.desktop`, `tuxgrid.svg` |
| XDG config directory (`$XDG_CONFIG_HOME`) | `~/.config/sim-launcher/` (`profile.json`, `steam-profile.json`, `profiles/`) | `~/.config/tuxgrid/` (`profile.json`, `steam-profile.json`, `profiles/`) |
| XDG data directory (`$XDG_DATA_HOME`) | `~/.local/share/sim-launcher/` (`bridge`, `releases/<id>/bin/sim-launcher-bridge`, `companions/`) | `~/.local/share/tuxgrid/` (`bridge`, `releases/<id>/bin/tuxgrid-bridge`, `companions/`) |
| XDG runtime/state socket | `$XDG_RUNTIME_DIR/sim-launcher/bridge.sock` (fallback `$XDG_STATE_HOME/sim-launcher/bridge.sock`) | `$XDG_RUNTIME_DIR/tuxgrid/bridge.sock` (fallback `$XDG_STATE_HOME/tuxgrid/bridge.sock`) |
| Managed AppImage metadata | `*.sim-launcher.json`, `"managed_by": "sim-launcher"`, `USER_AGENT = "sim-launcher-linux"`, temp prefix `.sim-launcher-appimage-` | `*.tuxgrid.json`, `"managed_by": "tuxgrid"`, `USER_AGENT = "tuxgrid"`, temp prefix `.tuxgrid-appimage-` |
| Environment variables | `SIM_LAUNCHER_VERSION`, `SIM_LAUNCHER_BUILD_VERSION`, `SIM_LAUNCHER_RELEASE_REPOSITORY`, `SIM_LAUNCHER_ORIGIN_URL` | `TUXGRID_VERSION`, `TUXGRID_BUILD_VERSION`, `TUXGRID_RELEASE_REPOSITORY`, `TUXGRID_ORIGIN_URL` |
| Internal runtime hooks & log/temp prefixes | `sys._sim_launcher_qt_environment`, `sim-launcher-bridge:`, `sim-launcher-smoke-` | `sys._tuxgrid_qt_environment`, `tuxgrid-bridge:`, `tuxgrid-smoke-` |

---

## 2. Decisions & Compatibility Defaults

Unless overridden when starting the implementation, follow these defaults:

1. **Existing user data (`~/.config/sim-launcher`, `~/.local/share/sim-launcher`) — Clean break**:
   - Do **not** silently move, mutate, or delete `~/.config/sim-launcher` or `~/.local/share/sim-launcher`.
   - Document the one-time upgrade steps clearly in `RELEASE_NOTES.md`:
     - Copying saved profiles from `~/.config/sim-launcher/` to `~/.config/tuxgrid/` if desired.
     - Re-installing the host bridge (**Install Bridge** / `tools/install_bridge.py`) and updating Steam Launch Options to point at `~/.local/share/tuxgrid/bridge` and the new socket path.
     - Downloading the first `TuxGrid-*-x86_64.AppImage` release so Gear Lever tracks the new asset name.
   - *(Optional override)*: If backward-compatible reading of legacy profiles or `.sim-launcher.json` markers is requested at implementation time, read-only fallback is acceptable as long as legacy directories are never silently overwritten or deleted.
2. **Header bar text (`src/tuxgrid/qml/Main.qml`) — `TUXGRID`**:
   - Keep the top-bar brand text compact as `TUXGRID` so the header fits cleanly at the 850×680 minimum window size while the window title (`MainWindow.setWindowTitle`) and desktop entry (`Name=`) display `TuxGrid Sim Launcher`.
3. **Custom QML component filenames — Keep `Sim*`**:
   - Keep `SimButton.qml`, `SimComboBox.qml`, `SimTabBar.qml`, and `SimTabButton.qml` as `Sim*` (these describe the simulator UI theme per `docs/ui-style-guide.md` and `tests/test_ui_style_guide.py`, not the old project name).
4. **Historical evidence & experiments — Leave untouched**:
   - Leave `docs/evidence/2026-11-21-*.md` and `experiments/steam-handoff/` unchanged so past probe logs and experiment records remain historically accurate.

---

## 3. Execution Phases

### Phase 0 — Pre-flight Git Hygiene
1. Run `git status` before moving any directories.
2. Ensure any in-progress local edits under `src/sim_launcher/`, `tests/`, or `docs/` are committed, stashed, or explicitly carried into the branch before executing `git mv src/sim_launcher src/tuxgrid`.
3. Work on a dedicated branch (e.g. `rename/tuxgrid`) or `main` as directed, keeping commits clean and atomic.

### Phase 1 — Python Package, Entry Points & Runtime Paths
1. Rename the package directory with git history preserved:
   - `git mv src/sim_launcher src/tuxgrid`
2. Update `pyproject.toml`:
   - `name = "tuxgrid"`
   - `description = "TuxGrid Sim Launcher — Linux simulator and companion launcher"`
   - `[project.scripts]`:
     - `tuxgrid = "tuxgrid.ui:main"`
     - `tuxgrid-bridge = "tuxgrid.steam_bridge:main"`
   - `[tool.setuptools.package-data]`:
     - `tuxgrid = ["qml/*.qml", "qml/*.svg"]`
3. Update runtime paths, identifiers, and environment variables across `src/tuxgrid/`:
   - `src/tuxgrid/__init__.py`: `TUXGRID_VERSION`
   - `src/tuxgrid/profile.py`: `default_profile_path()` -> `Path(base) / "tuxgrid" / "profile.json"`
   - `src/tuxgrid/profile_repo.py`: module docstrings (`$XDG_CONFIG_HOME/tuxgrid/profiles/`, `$XDG_CONFIG_HOME/tuxgrid/steam-profile.json`)
   - `src/tuxgrid/session_runner.py`: `default_socket_path()` -> `$XDG_RUNTIME_DIR/tuxgrid/bridge.sock` (fallback `$XDG_STATE_HOME/tuxgrid/bridge.sock`)
   - `src/tuxgrid/bridge_install.py`:
     - `_link_target()` -> `Path("releases") / release_id / "bin" / "tuxgrid-bridge"`
     - `_verify_existing_link()` -> check `("bin", "tuxgrid-bridge")`
     - `_smoke()` -> `tempfile.TemporaryDirectory(prefix="tuxgrid-smoke-")`
     - `install_bundled()` -> `binary_dir / "tuxgrid-bridge"`
     - `main()` -> `--root` default `data_dir / "tuxgrid"`
   - `src/tuxgrid/preflight.py`: default bridge check path `Path(data_home) / "tuxgrid" / "bridge"`
   - `src/tuxgrid/steam_bridge.py` & `src/tuxgrid/steam_direct.py`:
     - module usage docstring `python -m tuxgrid.steam_bridge`
     - stderr prefix `tuxgrid-bridge:`
   - `src/tuxgrid/appimage_manager.py`:
     - `USER_AGENT = "tuxgrid"`
     - `_MARKER_SUFFIX = ".tuxgrid.json"`
     - `_default_managed_dir()` -> `base / "tuxgrid" / "companions"`
     - temp prefix `.tuxgrid-appimage-`
     - `"managed_by": "tuxgrid"` in both writer and validator
   - `src/tuxgrid/appimage_release.py`:
     - `APPIMAGE_GLOB = "TuxGrid-*-x86_64.AppImage"`
     - module docstring referencing `TuxGrid Sim Launcher`
   - `src/tuxgrid/versioning.py`: module docstring

### Phase 2 — Desktop UI, QML & Icon Synchronization
1. Rename both icon copies (preserving git history and keeping them byte-for-byte identical):
   - `git mv src/tuxgrid/qml/sim-launcher.svg src/tuxgrid/qml/tuxgrid.svg`
   - `git mv packaging/appimage/sim-launcher.svg packaging/appimage/tuxgrid.svg`
2. Update `src/tuxgrid/ui.py`:
   - `self.setWindowTitle("TuxGrid Sim Launcher")`
   - icon lookup paths -> `tuxgrid.svg`
   - `_find_default_bridge()` -> `base / "tuxgrid" / "bridge"`
   - `_find_bundled_bridge()` -> `tuxgrid-bridge`
   - in `main()`: set `app.setApplicationName("tuxgrid")`, `app.setApplicationDisplayName("TuxGrid Sim Launcher")`, and `app.setDesktopFileName("tuxgrid")`
3. Update QML files under `src/tuxgrid/qml/`:
   - `Main.qml`: `source: "tuxgrid.svg"`, header text `text: "TUXGRID"` (keep layout comfortable within 850×680 minimum window bounds)
   - `SetupView.qml`: `Sim Launcher` -> `TuxGrid Sim Launcher`
   - `ReviewBundleDialog.qml`: placeholder `e.g. ~/.config/tuxgrid/steam-review`

### Phase 3 — Packaging, Build Scripts & CI Release Workflow
1. Rename desktop entry:
   - `git mv packaging/appimage/sim-launcher.desktop packaging/appimage/tuxgrid.desktop`
   - Contents: `Name=TuxGrid Sim Launcher`, `Exec=tuxgrid`, `Icon=tuxgrid`
2. Update AppImage entry & runtime hooks:
   - `packaging/appimage/launcher.py`: `from tuxgrid.ui import main`, `sys._tuxgrid_qt_environment`
   - `packaging/appimage/restore_library_path.py`: `sys._tuxgrid_qt_environment`
   - `packaging/appimage/bridge_launcher.py`: `from tuxgrid.steam_bridge import main`
3. Update `tools/build_appimage.sh`:
   - `TUXGRID_BUILD_VERSION`, `TUXGRID_RELEASE_REPOSITORY`
   - `output="$root/dist/TuxGrid-${build_version}-x86_64.AppImage"`
   - PyInstaller `--name tuxgrid` with `--add-data "$root/src/tuxgrid/qml:tuxgrid/qml"` and `--add-data "$work/_build_version.txt:tuxgrid"`
   - PyInstaller bridge `--name tuxgrid-bridge`
   - `appdir="$work/TuxGrid.AppDir"`
   - copy `tuxgrid`, `tuxgrid-bridge`, `tuxgrid.desktop`, `tuxgrid.svg` into `$appdir`
   - update `AppRun` to `exec "$here/usr/bin/tuxgrid" "$@"`
4. Update `build_appimage_distrobox.sh` (preserve `tools/build_appimage_distrobox.sh -> ../build_appimage_distrobox.sh` symlink):
   - `TUXGRID_BUILD_VERSION`, `TUXGRID_RELEASE_REPOSITORY`, `TUXGRID_ORIGIN_URL`
5. Update helper scripts in `tools/`:
   - `tools/appimage_release.py`: `from tuxgrid ...`, `TUXGRID_ORIGIN_URL`, `TUXGRID_RELEASE_REPOSITORY`, docstrings
   - `tools/determine_release_version.py`: `from tuxgrid.versioning import main`, docstring
   - `tools/install_bridge.py`: `from tuxgrid.bridge_install import main`, docstring
6. Update `.github/workflows/appimage-release.yml` (must stay in exact 3-way agreement with `tools/build_appimage.sh` and `src/tuxgrid/appimage_release.py`):
   - `TUXGRID_BUILD_VERSION`
   - `build/appimage/TuxGrid.AppDir/usr/bin/_internal/tuxgrid/_build_version.txt`
   - `dist/TuxGrid-${build_version}-x86_64.AppImage` and `.zsync`
   - `"$RELEASE_ASSET" --appimage-extract tuxgrid.desktop >/dev/null`
   - `python3 tools/appimage_release.py verify "$RELEASE_ASSET" "$RELEASE_ZSYNC" squashfs-root/tuxgrid.desktop --version "$BUILD_VERSION"`

### Phase 4 — Tests
Update imports (`from tuxgrid...`), expected XDG/bridge/companion paths, `TUXGRID_*` environment variable names, repository/glob strings (`Potajito/tuxgrid`, `TuxGrid-*-x86_64.AppImage`), desktop/icon filenames (`tuxgrid.desktop`, `tuxgrid.svg`), and marker metadata (`.tuxgrid.json`, `"managed_by": "tuxgrid"`) across all test files under `tests/`, paying special attention to:
- `tests/test_appimage_release.py`
- `tests/test_appimage_manager.py`
- `tests/test_build_appimage_distrobox.py`
- `tests/test_bridge_installer.py` & `tests/test_bridge_install_ui.py`
- `tests/test_ui.py` & `tests/test_ui_style_guide.py`
- All remaining `tests/test_*.py` modules

### Phase 5 — Documentation, Project Rules & Release Notes
1. Update active documentation and project rules:
   - `README.md` (title, CLI commands, GitHub links `Potajito/tuxgrid`, XDG paths, AppImage filenames, Gear Lever instructions)
   - `AGENTS.md` (icon synchronization paths, project descriptions)
   - `.antigravity/rules/versioning.md` (product name, `TuxGrid-<version>-x86_64.AppImage`, `src/tuxgrid/versioning.py`)
   - `.antigravity/rules/visual-consistency.md` (product name, `src/tuxgrid/qml/`, `tuxgrid.ui`, `tuxgrid.svg` paths)
   - `docs/architecture.md`, `docs/build-plan.md`, `docs/desktop-ui.md`, `docs/orchestration-core.md`, `docs/steam-integration.md`, `docs/ui-style-guide.md`
2. Update `RELEASE_NOTES.md` with clear, user-facing notes for the rename release:
   - Announce the rename from **Sim Launcher** to **TuxGrid Sim Launcher** (`tuxgrid`).
   - Explain one-time migration steps for existing users: re-installing the host bridge, updating Steam Launch Options, copying existing profiles from `~/.config/sim-launcher` to `~/.config/tuxgrid` if desired, and downloading the first `TuxGrid` AppImage for Gear Lever updates.

### Phase 6 — External GitHub & Local Workspace Rename (Manual Post-Merge Steps)
1. On GitHub (**Settings → General → Repository name**): rename `Potajito/sim-launcher-linux` to `Potajito/tuxgrid` (GitHub preserves automatic HTTP/git redirects from the old slug).
2. Update the local checkout's git remote:
   ```sh
   git remote set-url origin https://github.com/Potajito/tuxgrid.git
   ```
3. Rename the local workspace directory when convenient (`/var/mnt/crucial/sim-launcher-linux` → `/var/mnt/crucial/tuxgrid`) and recreate any local `.venv` so `tuxgrid` / `tuxgrid-bridge` console scripts resolve cleanly.

---

## 4. Verification Checklist & Known Pitfalls

### Verification Checklist
1. **Reference sweep**:
   ```sh
   git grep -inE 'sim[_ -]?launcher|simlauncher'
   ```
   Confirm zero unintended references remain outside historical `docs/evidence/`, `experiments/`, `RELEASE_NOTES.md` migration notes, and this plan document.
2. **Full Python 3.13 test suite (inside `lapr-debian13`)**:
   ```sh
   QT_QPA_PLATFORM=offscreen pytest
   ```
   Verify every test passes with no skipped or relaxed assertions, including `tests/test_ui_style_guide.py` (byte-identical `tuxgrid.svg` icons, `QQuickStyle == "Basic"`, 850×680 minimum layout, zero QML load errors) and `tests/test_appimage_release.py`.
3. **x86_64 AppImage build, smoke test & metadata verification**:
   ```sh
   TUXGRID_RELEASE_REPOSITORY=Potajito/tuxgrid ./build_appimage_distrobox.sh
   ```
   Then verify the built artifact and `.zsync`:
   - Offscreen AppImage smoke run (`timeout 15s env HOME="$test_home" QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software dist/TuxGrid-*-x86_64.AppImage --appimage-extract-and-run`) exits with `124` and zero QML/traceback errors.
   - Extract `tuxgrid.desktop` (`--appimage-extract tuxgrid.desktop`) and verify with:
     ```sh
     python3 tools/appimage_release.py verify dist/TuxGrid-<ver>-x86_64.AppImage dist/TuxGrid-<ver>-x86_64.AppImage.zsync squashfs-root/tuxgrid.desktop --repository Potajito/tuxgrid --version <ver>
     ```

### Known Pitfalls
- **Pre-existing dirty working tree**: Check `git status` before `git mv src/sim_launcher src/tuxgrid` so unstaged edits aren't orphaned or accidentally swept up.
- **Symlinked build wrapper**: `tools/build_appimage_distrobox.sh` is a symlink to `../build_appimage_distrobox.sh`; edit the root file and keep the symlink intact.
- **3-way release asset alignment**: `tools/build_appimage.sh`, `src/tuxgrid/appimage_release.py`, and `.github/workflows/appimage-release.yml` must agree byte-for-byte on `TuxGrid-<ver>-x86_64.AppImage`, `.zsync`, `TuxGrid.AppDir`, and `tuxgrid.desktop`.
- **Minimum window layout**: Check `Main.qml` at 850×680 in `tests/test_ui_style_guide.py` to confirm the header bar has no clipping or truncation.
- **User upgrade impact**: Existing Gear Lever installations will not auto-switch from `Sim_Launcher-*` to `TuxGrid-*` assets, and Steam Launch Options pointing to `~/.local/share/sim-launcher/bridge` must be updated manually by the user after clicking **Install Bridge**.
