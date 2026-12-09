# TuxGrid — Trading Paints Integration Plan

This document specifies the plan and feasibility assessment for integrating Trading Paints custom livery downloading into **TuxGrid Sim Launcher** for iRacing profiles on Linux/Proton. The design is inspired by the protocol and minimalist workflow of [`DalySoftware/TPDownloader`](https://github.com/DalySoftware/TPDownloader) (`v0.13`) and incorporates the live-validated Linux/Proton IRSDK shared-memory findings from `/var/mnt/crucial/tinypedal-linux/`.

---

## 1. iRacing Simulator Detection & Paint Directory Resolution

### 1.1 Simulator Detection
- **Authoritative Steam detection:** Detect iRacing when `profile.app_id == "266410"` (`IRACING_STEAM_APP_ID = "266410"`).
- **Reactive UI visibility:** Update Trading Paints UI visibility dynamically whenever the user edits the Steam App ID or selects a game in the Setup Wizard (`ProfileEditorView.qml`, `ConfigWizardDialog.qml`). Note that newly created profiles currently default to `app_id = "266410"` in `src/tuxgrid/profile_repo.py` and `src/tuxgrid/ui.py`, so switching away from `266410` must immediately hide iRacing-specific controls unless explicitly overridden.
- **Non-Steam / custom fallback:** Provide an explicit opt-in override so non-Steam Wine/Proton iRacing profiles can still enable Trading Paints and specify their paint folder without breaking auto-detection for Steam profiles.

### 1.2 Paint Directory Resolution Order
Resolve the target iRacing `paint` directory in the following order:
1. **Explicit override:** `trading_paints.paint_dir` configured on the profile.
2. **Profile environment variables:**
   - `STEAM_COMPAT_DATA_PATH`: `<STEAM_COMPAT_DATA_PATH>/pfx/drive_c/users/steamuser/Documents/iRacing/paint`
   - `WINEPREFIX`: `<WINEPREFIX>/drive_c/users/<user>/Documents/iRacing/paint` (checking `steamuser` and current host username)
3. **Steam library discovery:** Look up `app_id == "266410"` via `steam_discovery.discover_steam_games()` and resolve `<library_path>/steamapps/compatdata/266410/pfx/drive_c/users/steamuser/Documents/iRacing/paint` (prefix path confirmed live in `tinypedal-linux/docs/iracing_support_plan.md`).

---

## 2. Architecture Decision: Option C (Hybrid Native Python + Pluggable Transport)

### Why not run Windows `TPDownloader.exe` inside Proton?
- **Runtime & UI risk:** `TPDownloader.exe` is a ~115 MB `.NET 9` WinForms tray application; running it inside Steam Linux Runtime's `pressure-vessel` container and sharing the exact `wineserver` is fragile, opaque, and harder to clean up cleanly on exit.
- **License constraint:** `TPDownloader` is licensed under **GPL-3.0**. Directly porting or embedding its C# code would impose GPL-3.0 obligations on TuxGrid. Implementing clean-room against the public Trading Paints HTTP endpoints and IRSDK binary format avoids copyleft entanglement while allowing us to fix several bugs in `TPDownloader`.

### Chosen Approach: Option C
1. **Native Python 3.13 core (`src/tuxgrid/trading_paints/`):**
   - Pure Python 3.13 stdlib (zero new PyPI dependencies; compatible with the `lapr-debian13` build environment and AppImage packaging).
   - AppImage-safe HTTPS/TLS using the explicit system CA bundle loader (`_ssl_context()` / `_CA_LOCATIONS`), extracted from `src/tuxgrid/appimage_manager.py` into a shared helper (`src/tuxgrid/http_tls.py`).
2. **Vendored MIT-licensed `pyIRacingSDK` reader (`src/tuxgrid/trading_paints/irsdk/`):**
   - Vendor `irsdk_data.py`, `irsdk_mmap.py`, `irsdk_yaml.py`, and `License.txt` from `/var/mnt/crucial/tinypedal-linux/thirdparty/pyIRacingSDK/` (MIT License, no `PyYAML` dependency).
   - Reads `/dev/shm/irsdk_mirror` (fixed `1,191,936` bytes / 1164 KiB, written by `wine2linux` / `winehub`) in strict read-only, non-blocking mode.
3. **Pluggable `IRSDKTransport` & Phase 4 host-invoked `ReloadTextures`:**
   - **Phases 1–3:** Consume `/dev/shm/irsdk_mirror` via `MMapControl` (already active in the reference `winehub` / `linux-simracing-utils` setup), with manual `Ctrl+R` in-sim fallback for mid-session texture reloads.
   - **Phase 4 (follow-up):** `tinypedal-linux` live-validated that Steam's `pressure-vessel` shares `/tmp/.wine-<uid>/` with the host, so running **the game's own Proton `wine` binary** from the host against `WINEPREFIX=<compatdata>/266410/pfx` connects to the exact same `wineserver` without container injection. A tiny (~15-line C, `user32`-only) one-shot Win32 executable (`tuxgrid-irsdk-reload.exe`) can therefore call `RegisterWindowMessageA("IRSDK_BROADCASTMSG")` + `SendNotifyMessageA(HWND_BROADCAST, msg, MAKELONG(irsdk_BroadcastReloadTextures, 0), 0)` after each download batch completes.

---

## 3. Protocol Details, Live Findings & Edge Cases

### 3.1 Trading Paints HTTP & XML Protocol
No user credentials or login tokens are required to fetch session liveries:
- **Individual sessions (`TeamRacing == 0`):**
  - `GET https://fetch.tradingpaints.gg/fetch_user.php?user={userId}` (or batched `fetch.php` with `team=0` if verified in Phase 0).
  - Filter returned `<Car>` items to `Helmet`, `Suit`, or case-insensitive `directory == driver.CarPath`.
- **Team sessions (`TeamRacing == 1`):**
  - `POST https://fetch.tradingpaints.gg/fetch.php` with `application/x-www-form-urlencoded` body:
    `list={userId}={directory}={teamId}={carNumber},...&series={SeriesId}&league={LeagueId}&team=1&user={DriverUserId}`
- **XML `<Car>` fields:** `<file>`, `<directory>`, `<type>` (`car`, `car_decal`, `car_spec`, `car_num`, `helmet`, `suit`), plus `<userid>` and `<teamid>` on team responses.
- **Target paths under `paint_dir`:**
  - `car`: `<directory>/car_<id>.tga` (or `car_team_<teamId>.tga` when `teamId > 0`)
  - `car_decal`: `<directory>/decal_<id>.tga` (or `decal_team_<teamId>.tga`)
  - `car_num`: `<directory>/car_num_<id>.tga` (or `car_num_team_<teamId>.tga`)
  - `car_spec`: `<directory>/car_spec_<id>.mip` (or `car_spec_team_<teamId>.mip`)
  - `suit`: `suit_<id>.tga` (or `suit_team_<teamId>.tga`)
  - `helmet`: `helmet_<userId>.tga`
- **Extraction & atomic writes:** Decompress `.bz2` payloads via stdlib `bz2`; write to a temporary file in the destination directory and atomically rename via `os.replace`.

### 3.2 Live-Validated Edge Cases & Improvements Over `TPDownloader`
1. **Stale `/dev/shm/irsdk_mirror` arming gate:** `wine2linux` leaves `/dev/shm/irsdk_mirror` on disk after iRacing exits. `MMapControl.update()` arms on the first observed tick and requires the tick counter to advance before reporting live data, preventing stale mirror files from triggering downloads.
2. **Glitch-frame & disconnect debounce (~5 s):** `tinypedal-linux` observed transient zeroed/glitched frames when multiple bridge senders (`winecarte-run` + `winehub`) are active. Require disconnect or stalled ticks to persist for ~5 seconds before treating a session as exited and cleaning up paints.
3. **Strictly read-only & one-sender rule:** TuxGrid must never create or write to `/dev/shm/irsdk_mirror`, and must never launch a second `wine2linux` sender alongside an existing `winehub` / `winecarte-run` bridge.
4. **Correct driver user ID (`DriverUserID`):** `TPDownloader` mistakenly reads `DriverInfo.DriverCarIdx` (car slot index) instead of `DriverInfo.DriverUserID`. Live captures confirm `DriverUserID` is present under `DriverInfo`.
5. **Preserve quoted `CarNumber` strings:** Live captures contain leading-zero car numbers such as `"003"`; keep `CarNumber` as a string (`str`), never coerce to `int`.
6. **Offline Test Drive (`SessionID == 0, SubSessionID == 0`) & mid-session joiners:** Do not use `(0, None)` as a null-session sentinel. Use `None` for no active session, key sessions on `(SessionID, SubSessionID, TrackName)`, and track seen `(user_id, team_id, car_path)` entries across `session_info_update` increments so Test Drive car swaps and late joiners both sync incrementally. Skip `UserID <= 0` and `CarIsPaceCar == 1`.
7. **cp1252 / `ISO_8859_1` YAML quirks:** Current iRacing builds emit `cp1252` session YAML with unquoted driver/team names and trailing nulls; `pyIRacingSDK`'s `irsdk_yaml.py` already handles `cp1252`, `UTF8`, and unquoted special characters.
8. **Path-traversal protection allowing spaces:** Live captures contain `CarPath` values with spaces (e.g., `mx5 mx52016`). Allow spaces in `<directory>` while rejecting `..`, `/`, `\`, leading `.`, and NUL bytes, and verify `target.resolve().is_relative_to(paint_dir.resolve())`.
9. **Preserve pre-existing local paints:** Track only files created by TuxGrid. When `preserve_existing_paints=True` (default), never overwrite or delete user-placed `.tga`/`.mip` files.
10. **Bounded HTTP concurrency & resource limits:** Use `asyncio.Semaphore(4)`, explicit request timeouts, response-size caps, and `User-Agent: tuxgrid`.

---

## 4. Phased Implementation Plan

### Phase 0 — Quick Pre-Implementation Checks
- Verify whether `https://fetch.tradingpaints.gg/fetch.php` accepts `team=0` for batched individual lookups (reducing ~60 per-driver requests to 1); otherwise use bounded concurrent `fetch_user.php` requests.
- Defer live `HWND_BROADCAST` (`IRSDK_BROADCASTMSG` / `ReloadTextures`) testing via host-invoked Proton `wine` to Phase 4.

### Phase 1 — Core Trading Paints Package (`src/tuxgrid/trading_paints/`)
1. **Shared TLS helper (`src/tuxgrid/http_tls.py`):**
   - Factor `_CA_LOCATIONS` and `_ssl_context()` out of `src/tuxgrid/appimage_manager.py` so both the AppImage updater and the Trading Paints HTTP client reuse the same distro-aware CA trust configuration.
2. **Vendored IRSDK reader (`src/tuxgrid/trading_paints/irsdk/`):**
   - Import `irsdk_data.py`, `irsdk_mmap.py`, `irsdk_yaml.py`, and `License.txt` from `tinypedal-linux/thirdparty/pyIRacingSDK/`.
3. **Core modules:**
   - `iracing.py`: `IRACING_STEAM_APP_ID = "266410"`, `is_iracing_profile()`, `resolve_paint_dir()`, `default_shm_path()`.
   - `watcher.py`: `IRSDKSessionWatcher` wrapping `MMapControl` with tick-advance arming, 5 s disconnect/stall debounce, `SessionSnapshot` extraction (`WeekendInfo` + `DriverInfo`), and delta tracking for mid-session joiners.
   - `client.py`: Clean-room async/threaded HTTP client for `fetch_user.php` and `fetch.php`, XML parsing (`xml.etree.ElementTree`), bounded concurrency, timeouts, and size limits.
   - `paint_manager.py`: Safe path validation, `.bz2` extraction, atomic file writes, pre-existing paint preservation, and owned-file cleanup.
   - `service.py`: `TradingPaintsService` coordinating the poll loop, downloads, cleanup on exit/cancel/session-switch, and progress/diagnostic callbacks + optional `reload_callback` hook.

### Phase 2 — Profile Schema, Session Orchestration & Preflight
1. **Profile schema (`src/tuxgrid/steam_profile.py`, `src/tuxgrid/profile_repo.py`):**
   - Add optional `TradingPaintsConfig` dataclass to `SteamProfile` (`enabled=False`, `clean_up_on_exit=True`, `preserve_existing_paints=True`, `paint_dir=None`, `shm_path=None`, `reload_textures="manual"`).
   - Maintain full backward compatibility with existing v1 JSON profiles (omitting or defaulting cleanly when absent); preserve `trading_paints` in `duplicate_profile()`.
2. **Session lifecycle (`src/tuxgrid/steam_session.py`, `src/tuxgrid/session_runner.py`, `src/tuxgrid/steam_direct.py`):**
   - Start `TradingPaintsService` when `trading_paints.enabled` is true for both UI-managed sessions and direct Steam launches (`tuxgrid-bridge`).
   - Stream step status and download counts into `diagnostics` / `SessionRunner`; guarantee paint cleanup on session end or cancellation.
3. **Preflight checks (`src/tuxgrid/preflight.py`):**
   - When Trading Paints is enabled: verify resolved `paint_dir` exists and is writable, check `/dev/shm/irsdk_mirror` presence (advisory info/warning if absent pre-launch since the bridge/game may start it later), and verify TLS CA bundle availability.

### Phase 3 — Desktop UI (`docs/ui-style-guide.md`)
All UI additions must follow the dark motorsport style guide (`SimButton`, `SimComboBox`, zero emojis, semantic badges, proper `RowLayout` vertical centering):
1. **Profile Editor (`src/tuxgrid/ui.py`, `src/tuxgrid/qml/ProfileEditorView.qml`):**
   - Automatically reveal an **iRacing / Trading Paints** configuration block when `currentProfileAppId === "266410"` (plus a subtle option for non-Steam iRacing profiles):
     - Enable Trading Paints toggle
     - Clean up downloaded paints on session exit toggle
     - Preserve pre-existing local paints toggle
     - Auto-detected paint directory + optional Browse override
     - Optional advanced `/dev/shm` mirror path override
2. **Setup Wizard & Template (`src/tuxgrid/qml/ConfigWizardDialog.qml`, `src/tuxgrid/qml/TemplateDialog.qml`):**
   - Offer a one-click checkbox to enable Trading Paints whenever iRacing (`266410`) is selected in the wizard or template dialog.
3. **Session View (`src/tuxgrid/qml/SessionView.qml`):**
   - Surface Trading Paints status in the Step Execution Pipeline (e.g., `WAITING FOR IRSDK`, `SYNCED <N> PAINTS`, `CLEANED UP`) and log activity in Diagnostics.

### Phase 4 — Optional Follow-Up: Automatic `ReloadTextures`
- Build a minimal (~15-line C, `user32`-only) Win32 one-shot helper (`tuxgrid-irsdk-reload.exe`) invoked from the host with iRacing's matching Proton `wine` binary and `WINEPREFIX` (discovered via `tuxgrid-bridge` / Steam Proton config) after each download batch completes.
- Keep `Ctrl+R` as the automatic fallback if the helper is disabled or the matching Proton `wine` binary cannot be resolved.

### Phase 5 — Verification & Documentation
- **Automated unit & UI tests (Python 3.13, offline/headless):**
  - Synthetic IRSDK binary buffers (including stale-file arming, 5 s glitch/disconnect debounce, Test Drive `SessionID=0`, `CarPath` spaces, `"003"` car numbers, `DriverUserID` parsing, mid-session joiners).
  - Mock HTTP Trading Paints server (`fetch_user.php` and `fetch.php`), `.bz2` and raw `.tga`/`.mip` extraction, path-traversal rejection, pre-existing paint preservation, cleanup on exit/cancel.
  - Profile v1 backward compatibility & `duplicate_profile()`, preflight checks, and Qt/QML reactive visibility tests.
- **Offline replay integration test:**
  - Replay real `.ibt` recordings from `tinypedal-linux` using `tools/iracing/replay_shm.py` into a private `/dev/shm/<prefix>irsdk_mirror` to test `TradingPaintsService` end-to-end without launching iRacing.
- **Live verification & docs:**
  - Test live with iRacing under Steam/Proton, verify files in `compatdata/266410/pfx/drive_c/users/steamuser/Documents/iRacing/paint/`, verify cleanup on session exit, and update `RELEASE_NOTES.md` before release.

---

## 5. First-Pass Scope & Defaults

- **First-pass scope:** Phases 1–4 plus Phase 5 automated tests are implemented.
- **Default configuration:**
  - `enabled`: `False` on existing profiles (opt-in via Profile Editor, Wizard, or iRacing Template)
  - `clean_up_on_exit`: `True`
  - `preserve_existing_paints`: `True`
  - `paint_dir`: `None` (auto-resolved)
  - `shm_path`: `None` (defaults to `/dev/shm/irsdk_mirror`)
  - `reload_textures`: `"auto"` (with `Ctrl+R` as fallback)

---

## 6. Implementation & Verification Status

- **Phases 0–4 (Core, Session Lifecycle, Preflight, Desktop UI, and Automatic `ReloadTextures`):** Implemented and verified with automated unit, integration, and offscreen Qt/QML UI tests under Python 3.13 (`lapr-debian13`).
- **`tuxgrid-irsdk-reload.exe` & `IRSDKTextureReloader`:** Implemented using zero-CRT C (`RegisterWindowMessageA("IRSDK_BROADCASTMSG")` + `SendNotifyMessageA(HWND_BROADCAST, msg, MAKELONG(7, mode), car_idx)`), `OkToReloadTextures` gating in `IRSDKSessionWatcher` / `TradingPaintsService`, active-`wineserver` detection and Proton `wine` resolution in `src/tuxgrid/trading_paints/reloader.py`, always-on automatic reload when Trading Paints is enabled (preserving v1 JSON compatibility with `reload_textures`), and PyInstaller/AppImage bundling. `Ctrl+R` remains available as manual fallback.
- **Phase 5 (Verification & Documentation):**
  - Automated edge-case coverage, reloader unit tests, and clean-room offline `.ibt` / private-`/dev/shm` replay tests (`tests/test_trading_paints_replay.py`) are implemented and passing.
  - User-facing documentation (`README.md`, `RELEASE_NOTES.md`, and this plan) is updated.
  - **Pending live verification:** End-to-end live run with Steam/Proton iRacing (confirming live `/dev/shm/irsdk_mirror` updates from the active bridge, real Trading Paints HTTPS downloads into `compatdata/266410/pfx/drive_c/users/steamuser/Documents/iRacing/paint/`, automatic in-sim texture reload without pressing `Ctrl+R`, and cleanup on session exit).
