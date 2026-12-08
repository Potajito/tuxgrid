# Architecture

## Proposed stack

Use Python 3.13 and a compatible PySide6 release with Qt Widgets for the desktop interface. Keep profile validation, launch orchestration and adapters independent of widgets so they can be tested without a display. Qt's QProcess can launch a program with separate arguments and environment and report process events; a non-Qt core is also acceptable if it simplifies lifecycle handling. Use a versioned, human-readable configuration under the XDG config directory and session logs under an appropriate XDG state directory. Use the `lapr-debian13` Distrobox for builds when useful, whose default Python was 3.13.5 when checked. Start with a native Linux installation; decide on additional packaging after host and Steam access have been tested.

## Components

```text
Qt UI: profile editor, preflight, session status, logs
                       |
Session controller: validation, sequencing, readiness, cleanup
       |                         |                         |
Companion runner          Direct launch adapter       Steam adapter
       |                         |                         |
   applications             wrappers → app        Steam → bridge → wrappers → game
```

- **Profile repository:** read, validate, version and safely write profiles. Preserve unknown or invalid data for recovery; migrations need tests.
- **Managed companion AppImages:** retain a stable executable path and an adjacent update configuration independent of the profile. Picking an AppImage in a file browser imports it automatically and saves the embedded GitHub update source; an AppImage without one leaves the source for the user to set in the manager. GitHub release checks and downloads run separately from preflight and session launch, and load the system CA bundle explicitly because the bundled OpenSSL's default trust directory is not present on every distribution.
- **AppImage release metadata:** the AppImage names its GitHub releases through embedded update information and a desktop entry key, and each release ships a `.zsync` control file whose SHA-1 update managers compare with the installed file. `tools/appimage_release.py` composes and verifies them.
- **Session controller:** manage one active session initially; record per-step results, owned processes, timeouts and errors. UI closure and controller crash behavior must be explicit and tested.
- **Adapters:** encapsulate Steam launch requests and direct commands. Requesting a Steam launch is not proof the game started; Steam client/launcher PID lifetime is not the game lifetime.
- **Bridge:** a stable, user-accessible executable installed on the host and invoked in Steam launch options as `"/path/to/tuxgrid-bridge" %command%`. Receive Steam's actual argument vector, obtain the intended profile's immutable per-session launch configuration, then execute the wrapper chain and command without flattening arguments into a shell string.
- **Readiness and process services:** run checks without blocking the UI; separate process spawned, ready, failed and exited states. Record ownership only when established.

## Steam handoff

Steam owns the command that starts its runtime and Proton. Wrapping a request to an already-running Steam client does not establish that the wrapper or environment reaches the game. An experimental bridge has reached the iRacing UI through the installed Steam/runtime with the expected wrappers; an explicit no-profile pass-through also launched successfully; full equivalence, automatic no-request handling and session tracking remain unverified. See [milestone 0 evidence](evidence/2026-11-21-steam-handoff.md). It lets the user maintain a short, one-time Steam setting while editing wrapper and environment choices in the app. [Valve's Proton documentation](https://github.com/ValveSoftware/Proton) describes per-game launch-option configuration; [Valve's debugging guide](https://github.com/ValveSoftware/Proton/blob/proton_11.0/docs/DEBUGGING-LINUX.md) illustrates the Steam runtime launch context.

Proposed sequence:

1. Preflight the profile and launch required preceding apps; wait for configured readiness.
2. Create an immutable, user-private, short-lived launch request associated with the expected app ID and a unique session. Arrange a handshake and timeout, then request the Steam launch.
3. The bridge receives Steam's command, matches and atomically consumes the valid request, reports that it was reached, applies the configured environment and executes the ordered wrapper chain. Without a pending request, the bridge runs the uniquely matching saved Steam profile, including its companion steps; otherwise it uses the configured fallback or passes through the original command. An ambiguous broker delivery still aborts.
4. Track game startup and eventual end using a method proven for the target Steam/runtime. If reliable detection is unavailable, expose an uncertain state and manual end control; do not claim success or automatically clean up based on the short-lived Steam request process.
5. On cancellation or failure, invalidate the request and clean up only processes owned by the session according to policy.

The exact IPC mechanism and how the bridge identifies the Steam app are implementation decisions for the proof of concept. Test filesystem permissions, atomic consumption, stale requests, simultaneous manual launches, GUI shutdown, and launch timeouts. Block concurrent sessions for the same profile initially. Avoid claiming the bridge prevents every race until tested.

## Command and lifecycle semantics

The current direct-command implementation and its precise ownership and shutdown limits are documented in [orchestration-core.md](orchestration-core.md). An experimental Steam broker, bridge and handoff adapter are described in [steam-integration.md](steam-integration.md); a conservative session coordinator is present, while multi-profile management, session controls and validated game-lifetime integration remain planned. An initial single-Steam-profile editor is described in [desktop profile editor](desktop-ui.md).

- Represent commands as executable plus argument list; expand no shell syntax implicitly. Wrapper order is explicit, outermost first. Each wrapper receives the next command as separate arguments. Environment values distinguish unset from empty.
- Advanced shell commands are deliberate and clearly marked; they are user-authored code. Never turn imported configuration into executable shell code implicitly.
- States: idle, preflight, starting, running, stopping, finished and failed, with individual step states. A Steam request, bridge handshake, game readiness and game exit are distinct events.
- Pre-existing companion apps are not launcher-owned. On failure or exit, stop only known owned processes configured to stop, using graceful termination and bounded escalation. Avoid killing by broad name matching or killing Steam.
- Log commands and failures without unnecessarily recording environment secrets. Bound and rotate logs. Clearly distinguish launcher logs from Proton logs.
- Paths, dependencies and variables belong to profiles or templates; no user's home directory is hard-coded as a product default.

## Suggested layout

```text
src/tuxgrid/
  domain/          profiles, validation, session states
  orchestration/   sequencing, readiness, lifecycle
  adapters/        steam, direct commands, process access
  bridge/          Steam handoff entry point
  ui/              PySide6 widgets and view models
  persistence/     profile and session storage
 tests/            unit, integration and opt-in live tests
```

This is a starting boundary, not a requirement to build a plugin framework. Use existing abstractions only where they simplify the first vertical slice.
