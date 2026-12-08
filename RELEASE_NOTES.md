- Renamed **Sim Launcher** to **TuxGrid Sim Launcher** (`tuxgrid`), with updated package/CLI commands (`tuxgrid`, `tuxgrid-bridge`), `TuxGrid-<version>-x86_64.AppImage` release assets, and `~/.config/tuxgrid` / `~/.local/share/tuxgrid` paths.
- Steam-started sessions now clean up opted-in companion process groups even after a companion's launch wrapper exits early.
- Improved contrast for environment variable value placeholders and the `Unset` checkbox label in the profile editor.

### One-time upgrade steps for existing users

This release makes a clean break from the previous `sim-launcher` paths and does not automatically modify or delete `~/.config/sim-launcher` or `~/.local/share/sim-launcher`:

1. **Profiles (optional):** Copy any saved profiles you want to keep from `~/.config/sim-launcher/` to `~/.config/tuxgrid/` (`profiles/` and/or `steam-profile.json`).
2. **Host bridge & Steam Launch Options:** Click **Install Bridge** in **Steam Setup** (or run `python3 tools/install_bridge.py` from source) to install `~/.local/share/tuxgrid/bridge`, then update each game's Steam **Launch Options** with the new bridge and socket path shown in **Steam Setup**.
3. **AppImage updates (Gear Lever):** Download the first `TuxGrid-*-x86_64.AppImage` release manually and replace the old entry in Gear Lever so automatic updates track the new `TuxGrid` asset name and `Potajito/tuxgrid` repository.
