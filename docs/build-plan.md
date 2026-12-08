# Build plan

## Milestone 0 — establish the baseline and prove Steam handoff

**Status (21 November 2026): conditional go for milestone 2 development; no go for unattended production use. The bridge reached iRacing through Steam with the expected wrapper chain, and the user reports that gameplay, wheel, force feedback and telemetry work; an explicit no-profile Steam pass-through also launched with the wheel working through irFFB. A harmless Steam probe also preserved selected arguments with spaces, special characters and an empty value. A one-shot socket broker passes local concurrency and failure tests and received a live Steam bridge connection; one live pidfd observation followed the bridge through simulator start, return and exit. An unavailable-broker baseline fallback reached the UI through Steam with the expected wrappers and device masks; the user confirmed the wheel and irFFB worked, and local abort-on-ambiguous-reply experiments passed; production delivery handling and abnormal lifecycle behavior for the [candidate IPC and session-tracking design](steam-handoff-design.md) remain open.** The running baseline and a harmless local wrapper comparison are recorded in [milestone 0 evidence](evidence/2026-11-21-steam-handoff.md). The existing direct-command core was developed early and does not satisfy this milestone.

**Work**

- Inventory the existing Steam installation, iRacing app ID, current launch options, wrapper version, companion commands and expected wheel/telemetry behavior. Preserve existing configuration and record the baseline; ask only for details that cannot be established locally.
- Prototype a minimal bridge using a harmless observable command first. Test with Steam already running, the installed Steam runtime and Proton, and arguments containing spaces and special characters. Confirm where the bridge executes and what information identifies the app.
- Prototype profile-driven environment and ordered nested wrappers. Compare with the current iRacing command, including empty versus unset `LD_PRELOAD` and the hosts bind.
- Investigate game/session lifetime, including iRacing UI-to-race transitions, and readiness of the virtual wheel and companion apps. Try a zero-Steam-option approach only as a bounded experiment; do not make it a dependency of the bridge.
- Record evidence, limitations and a go/no-go decision for the proposed handoff, IPC and session-tracking approach.

**Done when:** a repeatable live test demonstrates the actual wrapper receives Steam's command with equivalent environment and intended device/hosts behavior, or documents precisely what failed and the next viable design. Confirm direct Steam launch passes through without a pending request. No implementation milestone may assume this proof passed if it did not.

## Milestone 1 — orchestration core

The headless direct-command core and automated tests are implemented; see [core usage and limits](orchestration-core.md). This does not establish the Steam handoff or live iRacing behavior from milestone 0.

**Work**

- Implement versioned profile persistence and validation; model commands, environment, ordered wrappers, readiness, failure policy and shutdown policy.
- Implement session state machine and a direct-command adapter; run startup steps asynchronously, with timeouts, cancellation and bounded diagnostics.
- Track only processes the session owns, preserve pre-existing apps, and implement configured cleanup. Define behavior after UI closure or crash.
- Add focused tests for argument and environment preservation, wrapper order, required/optional failures, timeouts, cancellation, persistence and cleanup.

**Done when:** automated tests exercise a complete direct-command session and failure paths without Steam or a graphical display.

## Milestone 2 — Steam integration

**Status:** Acceptance checks met: fake integration tests pass, the installed bridge was exercised through the running Steam client with and without an active request, and a live iRacing UI launch and manual end used the integrated controller. Steam profiles, a reviewable setup bundle, host installation/rollback, cancellation and one-request delivery handling are implemented. A per-app lock covers cooperating session and adapter requests sharing the private runtime directory. PID-based observation remains a candidate signal; automatic cleanup still requires explicit confirmation. Abnormal behavior is covered by fake-process tests and retains the limits in [Steam integration status](steam-integration.md). Later live runs verified a simulator transition, cleanup policies using test-created companions, and cancellation after acknowledgment without prematurely stopping the game or test companion. Real companion ownership and cleanup, abnormal live lifecycle behavior and production setup validation remain milestone 4 end-to-end work and are not claimed as verified.

**Work**

- Implement the bridge and Steam adapter using the mechanism validated in milestone 0. Provide stable installation and guided setup; never silently overwrite the user's existing launch options.
- Implement short-lived per-session requests, matching and atomic consumption, handshake, timeout, cancellation and unchanged pass-through without a valid request.
- Implement the best verified session tracking; represent uncertainty and offer manual end if necessary. Handle Steam already running and duplicate launches.
- Add integration tests with a fake Steam command for argv, environment, wrapper order, stale requests and failure paths; retain opt-in live tests for the actual runtime.

**Done when:** fake integration tests pass and an actual Steam launch demonstrates bridge and session behavior, including a normal Steam launch without an active profile.

## Milestone 3 — desktop UI and first profile

**Status:** Completed. A QtQuick desktop interface provides profile list management, an interactive 5-step Configuration Wizard (with full Steam game discovery across Proton and native titles, unified companion apps, wrapper ordering explanations, and popular environment variables), companion and wrapper controls, system preflight verification, guided Steam setup, and non-blocking session execution; see [desktop UI](desktop-ui.md). Multiple profiles are supported under `$XDG_CONFIG_HOME/tuxgrid/profiles/` alongside the legacy single profile. An asynchronous background runner streams launch progress and diagnostics without blocking the Qt event loop, with explicit handling for cancellation and uncertain game states.

**Work**

- Build PySide6 profile list/editor, companion and wrapper controls, preflight, setup guidance, launch progress, error display and logs.
- Provide an iRacing template without hard-coded personal paths. Preserve the existing environment and wrapper sequence in the user's configured profile.
- Make failure, cancellation, uncertain game state and cleanup choices understandable. Avoid blocking the event loop.

**Done when:** a user can configure the profile and launch the simulator and selected companion apps through the GUI without editing launch options after the one-time setup.

## Milestone 4 — end-to-end validation and packaging

**Work**

- Test the real iRacing setup against the checks in [the reference](iracing-reference.md), including actual wheel, telemetry and session transitions where available.
- Exercise missing executables, hosts file and virtual wheel; optional versus required failure; startup cancellation; stale request; pre-existing app; and direct Steam launch.
- Document installation, bridge setup, configuration, troubleshooting and recovery. Package a native Linux install with a stable bridge location; evaluate AppImage/Flatpak only after checking host executable, Steam and input-device access.

**Done when:** the documented install works on the target machine, live results and limitations are recorded, and cleanup does not terminate pre-existing apps or Steam.

## First-release acceptance criteria

- One button launches the configured profile after setup; the existing iRacing wrapper behavior is preserved and verified, not merely assumed.
- Profile editing covers apps, order, environment and wrappers without a long Steam command. Advanced fields support the actual setup.
- Failures and timeouts are visible and actionable; the app does not misrepresent a Steam launch request as a running game.
- Normal Steam launches still work with no active request; stale or cancelled requests cannot be applied later in tested scenarios.
- Session cleanup respects ownership and user policy. No silent Steam, system or unrelated application changes.
- Focused automated tests pass; live tests clearly distinguish observed behavior from unverified cases.

## Open design choices

Select the exact profile format, IPC transport, Steam app identification and process-lifetime mechanism after the proof. Determine how to migrate an existing nonempty Steam launch-options field without destroying it: show the current value where feasible, offer copy/backup instructions and require an explicit user change. Establish default shutdown policies and how the launcher behaves when its UI closes before finalizing the interface.

### AppImage build

An x86_64 AppImage builder is available as `tools/build_appimage.sh`; see the README for requirements and usage. It packages the desktop launcher and its Qt/QML dependencies, while the Steam bridge remains a separate stable host installation. Live Steam, simulator and device access through the AppImage are not yet verified; building the image does not complete milestone 4.

The build embeds `gh-releases-zsync` update information for the checkout's GitHub releases and writes a `.zsync` control file beside the AppImage. `tools/appimage_release.py` composes the information and verifies that the AppImage, the control file and the desktop entry agree; the release workflow runs this check before publishing. The formats follow the AppImage specification and the parsing code of Gear Lever and the project's own companion updater. Gear Lever and AppImageUpdate have not been run against a live release.
