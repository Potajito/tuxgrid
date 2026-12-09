# TuxGrid Sim Launcher

TuxGrid Sim Launcher gets your simulator and the other apps you use for a session going from one place. Set up a profile once, choose what should start and when, and let the launcher handle the routine next time. It is built for Steam games on Linux, with an iRacing template to help you get started.

## What you can do

- Create, edit and switch between profiles for different games or setups. The setup wizard can find installed Steam games, or you can enter an App ID yourself.
- Start companion apps before or after the Steam launch handoff. Give each app its own arguments and working directory, choose whether a failure should stop startup, and optionally wait for a delay or a path to appear.
- Selecting a companion AppImage imports it to a stable managed path and configures GitHub release updates from its embedded update information; when there is none, the AppImage manager opens so you can add a source.
- Configure wrappers and environment variables for the simulator. You can set a variable to an empty value or explicitly unset it.
- Run preflight checks for things like Steam, executables, paths and the bridge before launching.
- Follow session progress and diagnostics, cancel startup, and choose which companion apps started by the launcher should be stopped during cleanup. Already-running apps are left alone.
- Automatically inhibit desktop screensavers, screen locking, and display sleep while a simulator session is active (configurable per profile), preventing idle timeouts during wheel, pedal, or controller sessions on Wayland and X11.
- Use the iRacing template as a starting point for a setup with a hosts file and an irFFB Proton wrapper. Review the suggested settings and paths for your own system.
- Optionally sync Trading Paints custom liveries (car, decal, number, spec map, suit, and helmet paints) during iRacing sessions on Linux/Proton while preserving existing local paints.

## Getting started

1. Start `tuxgrid` or the AppImage. In the AppImage, click **Install Steam Bridge** on the Session screen or **Install Bridge** in Steam Setup. For a source install, follow the bridge instructions below.
2. Open the **Setup Wizard**, pick a Steam game and add any companions, wrappers and environment settings you need. Save your profile. You can edit it later under **Profiles**.
3. Open **Steam Setup** and check the bridge path. Back up your game's existing Steam Launch Options and use the review bundle to inspect the proposed settings. If you already have launch options, carry their wrapper and environment settings into your profile and review the fallback configuration; replacing the old options without doing this can change how the game runs.
4. Copy the generated launch options into Steam: right-click the game in your Library, select **Properties**, and paste them into **Launch Options** under **General**. TuxGrid Sim Launcher does not change this field for you.
5. Run **Preflight**, fix any errors, and launch from the **Session** view.

The bridge is the small program in Steam's launch options that passes your selected profile's simulator settings to the game. When there is no matching launcher request, it can use a saved fallback configuration, or pass Steam's command through if no fallback is available. Keep your original Steam options somewhere safe so you can restore them if needed.

After Steam has been asked to launch, a handoff does not guarantee that the game is ready. Post-launch companions start after the bridge accepts the request, so use a delay or path readiness check where appropriate. If the session state is uncertain, check Steam and the game window before choosing **End Session & Clean Up**. Automatic cleanup is available, but a wrapper or game process may exit or detach in a way that makes lifetime detection unreliable; use manual confirmation if your setup needs it.

### Companion AppImage updates

When you browse for a companion and pick an AppImage, TuxGrid Sim Launcher imports it automatically: it copies the file to a stable path under `$XDG_DATA_HOME/tuxgrid/companions` (or `~/.local/share/tuxgrid/companions`), makes the copy executable and uses that path for the companion; the original stays in place. The companion name comes from the file name without version and architecture, so `irFFB-0.3-x86_64(2).AppImage` becomes `irFFB`. When the AppImage embeds GitHub update information, that release source is saved as is. When it does not, **Manage AppImage** opens for the imported copy: review the suggested release asset pattern or enter the GitHub repository and pattern manually, then save the source, or leave it blank. Typing an AppImage path by hand does not import it; choose **Manage AppImage** there to do so. The pattern uses glob syntax such as `irFFB-*-x86_64.AppImage`. When no source is configured, the managed copy can still be launched normally.

Use **Check for Update**, review the proposed release, then choose **Install Update**. The previous managed file is retained for **Restore Previous**. Updates are manual, and require network access; launching the current file does not. Checks may not determine whether a manually imported file already matches the release. GitHub-provided SHA-256 digests are checked when available; a digest is not a publisher signature. AppImage process detection is best effort; close the companion before updating or restoring it, including copies started outside TuxGrid Sim Launcher. Importing changes the executable's location, which may affect apps that store settings beside their AppImage; review the app's own behavior before switching.

## Wrappers: getting the order right

A wrapper is a program that starts another program with some extra behavior. For example, `gamemoderun` can run a game under GameMode, while `bwrap` can set up a sandbox or bind a file. Wrappers are different from companion apps: a companion runs alongside the simulator; a wrapper is part of the command used to start it.

In your profile's **Wrappers** tab, add one entry per wrapper:

1. Put the wrapper program name or full executable path in **Executable**. The program must be installed and accessible from the Steam launch environment.
2. Put only that wrapper's options in **Arguments**. Separate arguments with spaces and quote paths containing spaces, for example `--ro-bind "/path with spaces/hosts" /etc/hosts`.
3. Use the arrows to order wrappers from **outermost to innermost**. The first wrapper starts the second, the second starts the next, and the last starts Steam's game command. You do not need to add `%command%` or the game executable to the wrapper arguments; the launcher supplies the next command.

For example, to run GameMode around a `taskset` CPU affinity wrapper, configure:

| Order | Executable | Arguments |
| --- | --- | --- |
| 1 | `gamemoderun` | Leave empty |
| 2 | `taskset` | `-c 0-3` |

The resulting chain is `gamemoderun taskset -c 0-3 <Steam game command>`. Change the order when your tools require a different nesting. Check each tool's own instructions: it must accept the next command as arguments, and its options and paths need to suit your machine. Arguments are split into a list; they are not run through a shell, so shell expansion, pipes and redirects do not happen automatically. Use the **Environment** tab for environment variables rather than adding `NAME=value` as a wrapper.

You can leave the wrappers list empty if you do not need any. The iRacing template provides a more involved example using `bwrap` and irFFB; select your own paths and review it before launching.

## Trading Paints (iRacing)

TuxGrid Sim Launcher includes built-in Trading Paints livery downloads for iRacing on Linux/Proton, without needing `TPDownloader.exe` or a Trading Paints login:

- **Where to enable it:** Open **Profiles** and select a profile with Steam App ID `266410` (iRacing) to reveal the **iRacing / Trading Paints** card, or enable **Non-Steam iRacing profile (show Trading Paints options)** for custom Wine/Proton setups. You can also opt in with one click in the **Setup Wizard** or the **iRacing Template**.
- **Telemetry mirror requirement:** An external IRSDK shared-memory bridge (such as `winehub` or `wine2linux`) must publish `/dev/shm/irsdk_mirror` while iRacing runs. TuxGrid Sim Launcher opens the mirror strictly read-only and never starts a duplicate bridge alongside your existing setup. You can set a custom **IRSDK Mirror Path** in the profile editor if needed.
- **Paint directory detection:** When **Paint Dir Override** is left empty, TuxGrid Sim Launcher resolves iRacing's `paint` folder from your profile's `STEAM_COMPAT_DATA_PATH` or `WINEPREFIX`, or falls back to your discovered Steam library (`compatdata/266410/pfx/drive_c/users/steamuser/Documents/iRacing/paint`).
- **Safe defaults:** **Preserve pre-existing local paints** (on by default) leaves user-placed `.tga`/`.mip` files untouched, and **Clean up downloaded paints on session exit** (on by default) removes only files downloaded by TuxGrid Sim Launcher when switching sessions or exiting.
- **Preflight & live status:** **Preflight** checks paint folder writability, TLS certificate availability, and `/dev/shm/irsdk_mirror` status before launch. During a session—whether started from the UI or directly from Steam via the host bridge—the **Session** view pipeline and diagnostics show live Trading Paints sync status.
- **Automatic in-sim texture reload:** After each paint download batch completes (and when iRacing reports `OkToReloadTextures`), TuxGrid Sim Launcher automatically signals iRacing via `IRSDK_BROADCASTMSG` (`ReloadTextures`) inside the active Proton prefix so paints appear without pressing `Ctrl+R` (`Ctrl+R` remains available as a manual fallback).

## Updating the AppImage

Starting with 0.7, the AppImage carries update information, and every release publishes a `.zsync` control file beside it. Update managers that understand AppImage update information, such as Gear Lever, find the latest release of this repository on their own and can replace an installed copy with it. Tools built on the same mechanism, such as AppImageUpdate, read the same files. Update information says where to look for a new release; it is not a publisher signature.

Releases 0.6 and earlier do not carry update information. Download the current release from the [releases page](https://github.com/Potajito/tuxgrid/releases) and replace the old file, or, in Gear Lever, set a GitHub Releases update source for the installed AppImage with `Potajito/tuxgrid` as the repository and `TuxGrid-*-x86_64.AppImage` as the release file name.

## Install and build from source

You need Linux, Python 3.13 with `venv` and `pip`, and a graphical desktop. From a checkout:

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[desktop]'
tuxgrid
```

Steam also needs a stable host bridge. Install it from the checkout using a host Python with `venv` and `ensurepip` available:

```sh
python3.13 tools/install_bridge.py
```

The installer prints the bridge path and does not change Steam's launch options. Re-running it installs an updated bridge. See [bridge installation and rollback](docs/steam-integration.md#host-bridge-installation) for details.

### Build an AppImage

On x86_64 Linux, install Python 3.13 with its shared library and `venv` module, plus Git, `curl`, `sha256sum` and `zsyncmake` (from the `zsync` package), then run from a checkout with release tags available:

```sh
./tools/build_appimage.sh
./dist/TuxGrid-0.8-x86_64.AppImage
```

When `zsyncmake` is installed, the build also writes `TuxGrid-0.8-x86_64.AppImage.zsync` beside the AppImage. This is the control file update managers compare with an installed copy, so publish it together with the AppImage. The update information inside the AppImage names the GitHub releases of the checkout's `origin` remote; set `TUXGRID_RELEASE_REPOSITORY=owner/repository` to name another one. `python3 tools/appimage_release.py verify` checks a built AppImage, its control file and the desktop entry extracted from it with `--appimage-extract tuxgrid.desktop`; see its help for the arguments.

The filename above is an example; use the version printed by the build. The build creates an isolated environment, installs its pinned dependencies and downloads a checksum-verified appimagetool. It uses the latest reachable release tag for the displayed version; fetch tags if needed, or set `TUXGRID_BUILD_VERSION` explicitly when building without them. Set `PYTHON` to a Python 3.13 executable or `APPIMAGETOOL` to an existing executable if needed. The AppImage can install its bundled bridge to a stable location in your user account; installing or updating the bridge does not change Steam's launch options. Compatibility with older distributions depends on the build system's libraries; if FUSE is unavailable, try `--appimage-extract-and-run`.

## Acknowledgment

This tool was created with the help of AI.
