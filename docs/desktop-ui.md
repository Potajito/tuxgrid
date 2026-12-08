# Desktop UI and profile management (milestone 3 completed)

TuxGrid Sim Launcher provides a modern, motorsport-themed desktop interface built with PySide6 and QtQuick. It manages multi-profile collections, preflight checks, guided Steam bridge setup, and asynchronous launch sessions without blocking the UI event loop.

## Running the application

With Python 3.13 and PySide6 installed (including `QtQuick` and `QtQml`), install the checkout in editable mode:

```sh
python3 -m pip install -e '.[desktop]'
tuxgrid
```

Or run directly from the checkout:

```sh
PYTHONPATH=src python3 -m tuxgrid.ui
```

A graphical desktop environment is required. For testing in headless or container environments, set `QT_QPA_PLATFORM=offscreen`.

## Features

### 1. Profile Configuration Wizard (`Setup Wizard`)
- Can be invoked at will via the top navigation bar or from the profile editor sidebar, and can be cancelled at any time to return to manual input or JSON import.
- **Step 1: Steam Game Discovery:**
  - Automatically discovers all installed Steam games (both Linux-native games and Proton titles, unlike tools such as Protontricks which exclude native games).
  - Displays human-readable titles, Steam App IDs, and tool/runtime badges.
  - Interactive search and filter-as-you-type bar with an optional toggle to show/hide Steam runtime tools.
  - Manual entry override for custom or unlisted App IDs.
- **Step 2: Companion Applications:**
  - Add companion binaries, AppImages, or Flatpaks via file picker or manual entry.
  - Companion name is auto-derived from the binary basename (with extension stripping) and remains fully user-editable.
  - Support for command arguments and customizable (optional) working directory.
  - Selection of launch stage: **Pre-launch** (starts before simulator request) or **Post-launch** (starts after Steam bridge acknowledgment).
- **Step 3: Simulator Wrappers:**
  - Add wrapper binaries/AppImages and argument vectors.
  - Clear visual callout explaining outermost-to-innermost wrapper nesting order (`Wrapper #1` wraps `Wrapper #2`, which wraps the simulator executable).
  - Reordering controls to adjust execution hierarchy.
- **Step 4: Environment Variables:**
  - Key-value variable editor with Unset checkbox and delete controls.
  - Recommended popular gaming & sim racing presets (e.g., `RADV_PERFMODE=high`, `DXVK_ASYNC=1`, `PROTON_LOG=1`, `WINEDEBUG=+timestamp,fixme-all`, `LD_PRELOAD=""`, `MANGOHUD=1`, `PROTON_ENABLE_NVAPI=1`, `WINE_FULLSCREEN_FSR=1`).
- **Step 5: Review & Save:**
  - Summary of target game, companions, wrapper hierarchy, and environment variables.
  - Customizable profile name (pre-populated from the chosen game title).
  - One-click profile creation into the repository and immediate activation in the editor.

### 2. Profile management and multi-profile storage
- Profiles are stored under `$XDG_CONFIG_HOME/tuxgrid/profiles/<id>.json` as version 1 JSON documents.
- Full backward compatibility with the single legacy profile at `$XDG_CONFIG_HOME/tuxgrid/steam-profile.json` (listed as the default profile).
- Actions to create, edit, duplicate, and delete profiles.
- Direct JSON view/editor tab synchronized two-way with the visual form controls.

### 3. Simulator wrappers and companion applications
- **Unified Companions Tab:** pre-launch and post-launch companions are merged into a single list with clear stage badges (`[Pre-launch]` and `[Post-launch]`), reordering controls (▲/▼), and direct stage toggling.
- **Simulator Wrappers:** ordered outermost first (e.g., `bwrap` hosts bind, followed by `irffb-proton`).
- **Simulator Environment:** key-value editor preserving empty strings (`""`) distinct from unset (`null`) variables with one-click popular preset chips.
- Companion lifecycle configuration includes readiness policy (`started`, `delay`, `path`), timeouts, required vs. optional failures, cleanup on session end, and presence markers (`existing_path`).

### 4. iRacing template
- Configures reference iRacing environment and wrapper hierarchy (`bwrap` with `--ro-bind` for `/etc/hosts` and `irffb-proton`).
- Prompts the user to select their local hosts file and `irffb-proton` wrapper executable, avoiding machine-specific hardcoded paths.

### 5. System preflight checks
- On-demand and pre-launch validation of system prerequisites:
  - Steam client executable reachability.
  - Wrapper executables and bubblewrap bound source paths (such as the hosts file).
  - Companion executables and readiness devices/paths (e.g., `/dev/input/irffb`).
  - Presence markers and permissions of private runtime directories (mode `0700`).
  - Shipped or host-installed Steam bridge executable status.
- Categorized findings with `PASS`, `WARNING`, and `ERROR` levels. Launch is blocked if required prerequisites fail.

### 6. Guided Steam bridge setup
- The AppImage includes a standalone bridge that can be installed or updated from Steam Setup. The Session view also offers installation when the configured bridge is missing. Installation is per-user and does not change Steam launch options.
- Automatically generates the one-time Steam Launch Options string:
  ```text
  "/path/to/tuxgrid-bridge" --socket "/run/user/1000/tuxgrid/bridge.sock" --fallback "/path/to/fallback.json" -- %command%
  ```
- One-click copy to system clipboard.
- Backup and review bundle generator: safely creates an isolated private directory with a byte-for-byte copy of the user's current launch options, proposed `fallback.json`, `steam-options.txt`, and a `READY` marker.
- Step-by-step instructions for pasting the options into Steam without altering system files.

### 7. Session orchestration and progress monitoring
- Coordinates `ObservableSteamSession` on a dedicated background thread running its own asyncio loop; the Qt GUI thread remains fully responsive.
- Visual execution pipeline showing real-time step states: `Pending`, `Running`, `Success`, `Failed`, or `Skipped`.
- Real-time diagnostics log console with clear and copy capabilities.
- Explicit status handling:
  - Startup cancellation cleanly halts unstarted processes and stops owned companions.
  - When Steam has been invoked, an uncertain state or bridge exit prompts the user with clear guidance: check Steam/game window, then click **End Session & Clean Up** to confirm game exit before owned companions are stopped.
  - Closing the window during an active session prompts for confirmation and gracefully coordinates cleanup before terminating.

### 8. Visual Design System and Component Styling
- **Custom Qt Quick Components:**
  - `SimButton`: Consistent motorsport-themed button supporting `primary` (cyan `#00b4d8`), `secondary` (`#1e2233`), `danger` (`#b91c1c`), and `outline` variants.
  - `SimComboBox`: Custom dropdown with dark styling, vector chevron indicator, and styled popup delegate list.
  - `SimTabBar` & `SimTabButton`: Modern dark tab navigation with active state highlights, eliminating native Qt Widgets / Fusion platform styling.
- **Iconography and Typography:**
  - Standardized vector SVG application icon (`wheel with arrow`) located at `src/tuxgrid/qml/tuxgrid.svg` and `packaging/appimage/tuxgrid.svg`.
  - Button and tab labels avoid leading emojis or whitespace to ensure clean rendering across diverse Linux font configurations.
- **Layout Robustness:**
  - Responsive down to the minimum supported window size of 850×680.
  - Layout elements specify explicit sizing or bounded scrollbars (`implicitWidth: 0`) to prevent vector assets or long rows from overrunning view bounds.
