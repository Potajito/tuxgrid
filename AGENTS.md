# Project instructions

## Luna worker delegation

- When the user requests `luna_worker`, delegate a useful, bounded part of the task to that custom agent if it is available and higher-priority instructions allow delegation.
- Give the worker relevant context and clear file ownership. The lead remains responsible for coordinating shared edits, verifying the result, and completing the overall task.
- If the requested custom agent is unavailable, explain that limitation instead of claiming that a differently configured worker is Luna.

## AppImage release automation and versioning

- A push or merge to `main` builds the x86_64 AppImage and publishes a GitHub release for that commit. Keep the workflow's asset path aligned with `tools/build_appimage.sh`.
- The release version follows `.antigravity/rules/versioning.md`: baseline is `0.1` (`v0.1`), and every merge/release to `main` automatically bumps the version by `0.1` (e.g. `0.1` -> `0.2` -> `0.3`) unless told otherwise.
- Overrides include commit message directives (`[version: X.Y]`, `[bump: major]`, `[bump: patch]`, `[skip release]`), pre-existing git tags on HEAD, or manual `workflow_dispatch` inputs.
- The workflow uses the repository's `GITHUB_TOKEN` with `contents: write`; do not add long-lived credentials. Tag format is `v<MAJOR>.<MINOR>` and release title is `<MAJOR>.<MINOR>`.
- Each release publishes the `.zsync` control file together with the AppImage. Update managers such as Gear Lever follow the `gh-releases-zsync` update information embedded in the AppImage and need that file, so keep `tools/build_appimage.sh`, `tools/appimage_release.py` and the workflow's asset list in agreement; the workflow verifies them before publishing.
- Before each release, including pushes or merges to `main` and manual releases, update `RELEASE_NOTES.md` with a brief, user-facing list of features added and fixes since the previous release. Replace stale notes, include all changes in the release, and omit internal implementation details. The release workflow publishes this file as the GitHub release notes.

## Purpose and scope

This project is a Linux desktop launcher for starting a simulator and its companion applications with minimal repeated interaction. Read [README.md](README.md), [docs/product.md](docs/product.md), [docs/architecture.md](docs/architecture.md), [docs/iracing-reference.md](docs/iracing-reference.md) and [docs/build-plan.md](docs/build-plan.md) before undertaking relevant implementation work. These documents describe the planned design, not existing functionality or proven behavior. Keep them current when decisions or verified behavior change.

Prioritize the first working iRacing profile and the milestones in the build plan. Keep the architecture reusable for other simulators without prematurely building a plugin framework. Preserve the user's existing Steam, simulator, device and companion-app settings; do not silently overwrite launch options or modify unrelated system configuration.

## Development environment

- Target **Python 3.13**. Write and test code and select dependencies compatible with Python 3.13; do not depend on newer Python syntax or APIs.
- Use the `lapr-debian13` Distrobox for builds and development when useful. The user referred to it as `lapr-debia13`; the locally listed container is `lapr-debian13`.
- The container's `python3` reported Python 3.13.5 when checked. Verify the interpreter and dependencies before builds or tests.
- Proposed UI stack: PySide6 and Qt Widgets, with core orchestration independent of UI widgets. Choose a PySide6 release that supports Python 3.13.
- Run relevant checks in a Python 3.13 environment and report their results. Distinguish automated checks from tests using real Steam, Proton, simulators, devices and companion apps.

## Implementation principles

- Prove the Steam handoff and wrapper ordering on the target setup before treating them as reliable. A Steam launch request is not proof that a game has started or exited.
- Preserve executable arguments as argument lists and distinguish an empty environment value from an unset one. Make shell execution an explicit advanced choice.
- Keep paths and machine-specific settings configurable; do not hard-code a user's home directory. Avoid logging secrets.
- Handle failures, readiness, timeouts, cancellation and cleanup explicitly. Only automatically stop processes the launcher can establish it owns and that the user configured it to stop; leave Steam and pre-existing apps alone.
- Provide a safe Steam bridge pass-through when no valid launch request exists. Protect against stale requests and document any limits identified during testing.
- Make focused changes, add meaningful tests for behavior and run checks appropriate to the work. Do not claim live device or gameplay verification without performing it.

## UI visual consistency and styling principles

Read and follow [docs/ui-style-guide.md](docs/ui-style-guide.md) as the authoritative specification for all desktop UI implementation and styling.

- **Authoritative Style Guide**: Always consult [docs/ui-style-guide.md](docs/ui-style-guide.md) before implementing or modifying UI views, controls, or dialogs.
- **Consistent Qt Quick theme**: Always use the project's custom Qt Quick components (`SimButton`, `SimComboBox`, `SimTabBar`, `SimTabButton`) instead of unstyled standard controls (`Button`, `ComboBox`, `TabBar`, `TabButton`). Keep `QQuickStyle.setStyle("Basic")` active to prevent native platform Qt Widgets / Fusion skins from overriding dark motorsport aesthetics.
- **Semantic button variants**: Style buttons according to their role (`variant: "primary"` for primary calls-to-action like Launch/Save/Run/Create in cyan `#00b4d8`, `"secondary"` for general actions in `#1e2233` with `#2c3147` border, `"danger"` for destructive actions like Delete/Cancel/Remove in `#b91c1c`, and `"outline"` for triggers).
- **Strict no emojis rule**: Zero emojis anywhere in the application UI (buttons, tab labels, headers, dialogs, badges, logs, placeholders, or messages). Linux desktop font configurations often lack emoji fonts or fail fontconfig resolution, rendering emojis as missing square tofu boxes or wide blank spaces. Use SVG vector icons, clean semantic text badges (e.g. `[PASS]`, `[WARN]`, `[FAIL]`, `INFO`), or styled geometric indicators instead.
- **Font scale and readability**: Maintain the increased readable font scale across the entire UI (+2 points on all controls and text: base body text 13-14px, headers 16-22px, badges and subtext 11-12px) while ensuring all views fit comfortably within the 850×680 minimum window bounds.
- **Vertical centering in RowLayout**: In `RowLayout` rows combining `Text` labels and `TextField`s or buttons, always apply `Layout.alignment: Qt.AlignVCenter` to all items, `verticalAlignment: Text.AlignVCenter` on labels, and `topPadding: 0`, `bottomPadding: 0`, `verticalAlignment: TextInput.AlignVCenter` on `TextField`s to prevent vertical drift.
- **Dialog framing and padding**: When implementing dialogs with custom headers and footers, specify `topPadding: 16`, `bottomPadding: 16`, `leftPadding: 24`, `rightPadding: 24` on `Dialog`. Never place `anchors.fill: parent` directly on `contentItem: StackLayout`, as it overrides the dialog's header/footer offset and clips top controls behind the header.
- **Callout and info box sizing**: Sizing of explanation/callout boxes must be driven by inner content (`implicitHeight: innerCol.implicitHeight + 32` with anchored top/left/right), avoiding `anchors.fill: parent` so text wrapping does not clip or overflow.
- **Layout bounds and minimum window size**: Design and verify all views and navigation bars for the minimum supported window size of 850×680 without horizontal or vertical truncation.
- **Prevent layout blowout from child elements**:
  - Always constrain `Image` elements in `RowLayout` or `ColumnLayout` with `Layout.preferredWidth`, `Layout.preferredHeight`, and `sourceSize` so vector SVGs do not expand to their viewBox dimensions (e.g. 256px).
  - Horizontal scroll containers (e.g., preset chips in `ScrollView`) must specify `implicitWidth: 0` (or a bounded width) and use a simple `Row` rather than `RowLayout` to prevent children from inflating parent layouts.
  - Descriptive text rows must specify `wrapMode: Text.WordWrap`, `Layout.fillWidth: true`, and `elide: Text.ElideRight` where applicable.
- **No unstyled QMessageBox**: Never use native `QMessageBox` popups. Use custom styled modal dialogs adhering to the dark palette (`ConfirmDiscardDialog`, `ActiveSessionCloseDialog`).
- **Branding and icon synchronization**: Keep the official vector SVG icon (wheel with arrow) synchronized between `src/tuxgrid/qml/tuxgrid.svg` and `packaging/appimage/tuxgrid.svg`. Maintain `MainWindow.setWindowIcon`.
