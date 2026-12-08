# UI Visual Consistency Rules

These rules govern UI development, styling, and Qt Quick layout practices in TuxGrid Sim Launcher.

## 1. Component Usage
- Never use unstyled standard controls (`QtQuick.Controls.Button`, `ComboBox`, `TabBar`, `TabButton`).
- Always use the custom components provided in `src/tuxgrid/qml/`:
  - `SimButton`: Unified button with `primary`, `secondary`, `danger`, and `outline` variants.
  - `SimComboBox`: Dark motorsport dropdown with styled indicator and popup list.
  - `SimTabBar` & `SimTabButton`: Dark styled tab container and tabs with active state highlights.
- Ensure `QQuickStyle.setStyle("Basic")` is initialized in `tuxgrid.ui` to prevent the host system from applying platform Qt Widgets / Fusion styles.

## 2. Text and Typography
- **Strict no emojis rule**: Zero emojis anywhere in the application UI (buttons, tab labels, headers, dialogs, badges, logs, placeholders, or messages).
- Due to varying Linux fontconfig installations, emojis frequently trigger fontconfig warnings, render as invisible glyphs, missing tofu boxes, or excessive whitespace gaps.
- Instead of emojis, use SVG vector icons, clean semantic text badges (e.g. `[PASS]`, `[WARN]`, `[FAIL]`, `INFO`), or styled geometric indicator shapes.
- Labels must start directly with clean text, proper capitalization, and standard padding.
- **Font scale and hierarchy**: Maintain the increased readable font scale across all controls (+2 points compared to initial defaults):
  - Base body and form inputs: 13–14px
  - View and section headers: 16–22px
  - Badges, pills, and secondary subtext: 11–13px
  - Buttons and tabs: 14–15px (with min height 34–36px)

## 3. Layout Bounding and Sizing
- All views, navigation bars, and headers must fit within the minimum window bounds of 850×680 without horizontal or vertical truncation.
- Vector `Image` items inside `RowLayout` or `ColumnLayout` must specify `Layout.preferredWidth`, `Layout.preferredHeight`, and `sourceSize` to prevent intrinsic SVG dimensions (e.g. 256px) from distorting the layout.
- Horizontal scrolling rows (e.g., preset chips in `ScrollView`) must specify `implicitWidth: 0` and use `Row` rather than `RowLayout` to prevent children's implicit widths from propagating to parent layouts.
- Long descriptive text items must use `wrapMode: Text.WordWrap`, `Layout.fillWidth: true`, and `elide: Text.ElideRight` where appropriate.

## 4. App Branding and Icons
- The application icon is the SVG wheel with arrow located at:
  - `src/tuxgrid/qml/tuxgrid.svg`
  - `packaging/appimage/tuxgrid.svg`
- Keep both files synchronized whenever branding changes are made.
