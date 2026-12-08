# TuxGrid Sim Launcher UI Style Guide & Visual Consistency Rules

This document defines the visual design system, layout conventions, component rules, and interaction patterns for the TuxGrid Sim Launcher Linux desktop application. All contributors and automated agents must adhere to these rules to maintain a coherent, high-performance, dark motorsport aesthetic across the entire application.

---

## 1. Visual Theme & Dark Motorsport Aesthetic

TuxGrid Sim Launcher uses a modern dark motorsport aesthetic inspired by racing telemetry systems and sim-racing dashboards.

### 1.1 Color Palette

| Role | Color Code | Usage |
| :--- | :--- | :--- |
| **Main Background** | `#141722` | Root window background, dialog background |
| **Header Surface** | `#181c2b` | Top navigation bar, dialog headers, footers |
| **Form / Card Surface** | `#181d2c` | Form cards, input containers, review cards |
| **List Surface** | `#10121a` | Nested list container background (games, companions, env vars) |
| **Item Row Delegate** | `#1e2233` | Individual list item rows, preset chips |
| **Item Hover** | `#282e42` | Row hover state |
| **Item Active / Pressed** | `#161925` | Row pressed / selected state |
| **Input Background** | `#212433` | Text inputs, dropdown backgrounds |
| **Info Callout Box** | `#182234` | Explanation and guidance boxes (e.g. wrapper ordering) |
| **Alert / Warning Box** | `#2a1e12` | Session uncertain state and preflight warnings |

### 1.2 Borders & Structural Lines

| Role | Color Code | Usage |
| :--- | :--- | :--- |
| **Subtle Border** | `#282d40` / `#2e3346` | Standard 1px container and dialog borders |
| **Active / Focus Border** | `#00b4d8` | Focused text inputs, active list selection |
| **Info Border** | `#2563eb` | Border on informative callout containers |
| **Alert Border** | `#f59e0b` | Border on warning and uncertain state banners |

### 1.3 Accents & Semantic Status

| Role | Color Code | Hover / Pressed | Usage |
| :--- | :--- | :--- | :--- |
| **Primary CTA (Cyan)** | `#00b4d8` | `#38bdf8` / `#0284c7` | Launch, Create, Save, Run buttons |
| **Danger (Red)** | `#b91c1c` / `#dc2626` | `#dc2626` / `#7f1d1d` | Delete, Cancel, Discard, Remove buttons |
| **Success (Emerald)** | `#059669` / `#10b981` | `#10b981` / `#047857` | End session, Pass badges, Success markers |
| **Warning (Amber)** | `#f59e0b` / `#fbbf24` | — | Warning badges, caution indicators |

### 1.4 Typography & Text Colors

| Role | Color Code | Font Size | Font Weight / Style |
| :--- | :--- | :--- | :--- |
| **Window / Page Title** | `#f8fafc` | 18–22px | Bold |
| **Section Header** | `#00b4d8` / `#f8fafc` | 15–18px | Bold |
| **Field Label** | `#cbd5e1` | 14px | Normal / Medium |
| **Body / Input Text** | `#f8fafc` | 14px | Normal |
| **Muted / Subtext** | `#94a3b8` | 13–14px | Normal |
| **Placeholders / Hints** | `#64748b` | 13–14px | Normal |
| **Badges / Indicators** | `#cbd5e1` / `#38bdf8` | 11–13px | Bold |
| **Code / App ID / Path** | `#38bdf8` / `#f8fafc` | 12–13px | Monospace |

---

## 2. Strict No Emojis Rule

> [!IMPORTANT]
> **Zero Emojis Anywhere in the UI**: Do NOT use Unicode emojis in button labels, tabs, headers, dialogs, badges, logs, placeholders, or messages.

### Why:
Linux desktop font configurations vary wildly. Many systems lack color emoji fonts or fail fontconfig emoji fallback in Qt Quick / QML. As a result, emojis render as broken square "tofu" glyphs (missing character boxes) or create unpredictable horizontal spacing and layout clipping.

### Approved Alternatives:
1. **Semantic Text Badges**: `[PASS]`, `[WARN]`, `[FAIL]`, `[Pre-launch]`, `[Post-launch]`, `INFO`, `(Unset)`.
2. **Standard Geometric Text Indicators**: `▲`, `▼`, `•`, `+`, `=`.
3. **Clean Vector SVGs**: Standard SVG icons constrained with explicit dimensions.

---

## 3. Custom Component Architecture

All UI controls must use the project's custom Qt Quick components. Never instantiate bare, unstyled Qt Quick Controls.

```
src/tuxgrid/qml/
├── SimButton.qml        # Styled button with primary, secondary, danger, and outline variants
├── SimComboBox.qml      # Styled dropdown with custom popup and vector chevron indicator
├── SimTabBar.qml        # Dark tab bar container
└── SimTabButton.qml     # Styled tab button with cyan active highlight line
```

### 3.1 Button Variants (`SimButton`)

| Variant | Appearance | Primary Use Cases |
| :--- | :--- | :--- |
| `primary` | Cyan `#00b4d8` fill, white text, bold font | Primary call-to-action (Launch Simulator, Save Profile, Create Profile, Add) |
| `secondary` | Dark `#1e2233` fill with `#2c3147` border, `#f1f5f9` text | Standard actions (Cancel, Previous, Browse…, Discard) |
| `danger` | Red `#b91c1c` fill, white text, bold font | Destructive actions (Delete Profile, Cancel Launch, Remove) |
| `outline` | Transparent fill, `#00b4d8` border, `#00b4d8` text | Secondary triggers and toggle actions |

- **Custom Colors**: `SimButton` supports `customColor` (e.g. for emerald green "End Session & Clean Up" button).
- **Heights**:
  - `implicitHeight: 34` (standard list/inline button)
  - `implicitHeight: 36` (standard form button, matching `TextField`)
  - `implicitHeight: 44` (prominent action bar button, e.g. Launch Simulator)

### 3.2 Dropdown (`SimComboBox`)
- Always use `SimComboBox` for select fields.
- Specifies `implicitHeight: 36`, `leftPadding: 12`, dark `#212433` background, and custom delegate list with dark hover effects.

---

## 4. Input Fields & Vertical Alignment Standards

When pairing labels, text inputs, checkboxes, and buttons in a `RowLayout`, follow these strict alignment rules:

### 4.1 `TextField` Specification
```qml
TextField {
    id: myField
    placeholderText: "Enter value…"
    placeholderTextColor: "#64748b"
    Layout.fillWidth: true
    Layout.alignment: Qt.AlignVCenter
    implicitHeight: 36
    font.pixelSize: 14
    leftPadding: 12
    rightPadding: 12
    topPadding: 0
    bottomPadding: 0
    verticalAlignment: TextInput.AlignVCenter
    selectByMouse: true
    color: "#f8fafc"
    background: Rectangle {
        color: "#212433"
        border.color: myField.activeFocus ? "#00b4d8" : "#373e54"
        border.width: 1
        radius: 4
    }
}
```

### 4.2 Pairing Labels with Fields in `RowLayout`
Default alignment in `RowLayout` is `Qt.AlignTop`. When a single-line `Text` (~18px tall) sits alongside a 36px `TextField`, the label clings to the top edge unless vertically centered.

**Always apply:**
```qml
RowLayout {
    Layout.fillWidth: true
    Layout.topMargin: 8
    Layout.bottomMargin: 8
    Layout.leftMargin: 8
    Layout.rightMargin: 8
    spacing: 12

    Text {
        text: "Profile Name:"
        color: "#cbd5e1"
        font.pixelSize: 14
        Layout.preferredWidth: 120
        Layout.alignment: Qt.AlignVCenter
        verticalAlignment: Text.AlignVCenter
    }

    TextField {
        Layout.alignment: Qt.AlignVCenter
        verticalAlignment: TextInput.AlignVCenter
        topPadding: 0
        bottomPadding: 0
        // ...
    }
}
```

---

## 5. Dialogs, Popups & Padding Architecture

### 5.1 Custom `Dialog` Content Item Framing
When creating dialogs with custom `header: Rectangle` (height 56–64px) and `footer: Rectangle` (height 54–56px):

```qml
Dialog {
    id: root
    width: 760
    height: 640
    anchors.centerIn: parent
    topPadding: 16
    bottomPadding: 16
    leftPadding: 24
    rightPadding: 24

    header: Rectangle {
        id: wizHeader
        height: 64
        // ...
    }

    contentItem: StackLayout {
        // IMPORTANT: Do NOT use anchors.fill: parent here!
        currentIndex: root.currentStep
        // ...
    }

    footer: Rectangle {
        id: wizFooter
        height: 54
        // ...
    }
}
```

> [!CAUTION]
> **Never set `anchors.fill: parent` on `contentItem` inside `Dialog`**:
> Qt Quick `Dialog` calculates `contentItem.y` and `contentItem.height` based on `header.height + topPadding` and `footer.height + bottomPadding`. Setting `anchors.fill: parent` overrides this and forces the content item to position at `(0, 0)`, placing the top 64px directly underneath the header.

### 5.2 Explanatory / Callout Info Boxes
Boxes providing explanations (such as wrapper nesting order) must calculate their implicit height from child content without being constrained to `anchors.fill: parent`:

```qml
Rectangle {
    Layout.fillWidth: true
    Layout.topMargin: 14
    Layout.bottomMargin: 10
    Layout.leftMargin: 8
    Layout.rightMargin: 8
    implicitHeight: innerCol.implicitHeight + 32
    color: "#182234"
    border.color: "#2563eb"
    border.width: 1
    radius: 6

    ColumnLayout {
        id: innerCol
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.topMargin: 16
        anchors.leftMargin: 24
        anchors.rightMargin: 24
        spacing: 8

        // Content ...
    }
}
```

---

## 6. List Views & Internal Padding Hierarchy

To prevent horizontal clipping and ensure clean borders:

```
[Outer ColumnLayout / Step]
   └─ Container Rectangle (Layout.leftMargin: 8, Layout.rightMargin: 8, Layout.bottomMargin: 6)
         └─ ListView (anchors.fill: parent, anchors.margins: 8, anchors.leftMargin: 12, anchors.rightMargin: 12)
               └─ Row Delegate (width: listView.width)
                     └─ RowLayout (anchors.fill: parent, anchors.leftMargin: 16, anchors.rightMargin: 16)
```

1. **Outer Container**: 8px margin from the dialog edge.
2. **ListView**: 12px horizontal inset inside the container rectangle.
3. **Item Row**: 16px internal padding for labels and action buttons.

---

## 7. Window Sizing & Responsive Constraints

- **Minimum Window Resolution**: `850 × 680`. All views, tabs, and wizard steps must fit comfortably within these bounds without horizontal scrollbars or truncation.
- **Image Constraints**: Vector SVG icons inside layouts must ALWAYS declare `Layout.preferredWidth`, `Layout.preferredHeight`, and `sourceSize` to prevent expanding to full viewBox dimensions.
- **Horizontal Flow & Preset Grids**:
  - Use `GridLayout { columns: 2 }` or wrapping flows for chip presets rather than single wide horizontal rows that overrun dialog widths.
  - Wrap long text with `wrapMode: Text.WordWrap`, `Layout.fillWidth: true`.
- **Button Row Wrapping**: If multiple action buttons appear in a compact toolbar (e.g. Add Companion, Add Wrapper), use multi-line or grid layouts rather than overflowing horizontally.

---

## 8. Native System Dialogs & Platform Integration

- **No Unstyled `QMessageBox`**: Never show standard Qt Widgets `QMessageBox`. Use custom styled dialogs adhering to the dark palette (`ConfirmDiscardDialog`, `ActiveSessionCloseDialog`).
- **File Pickers**:
  - Prefer modern native desktop portal pickers.
  - On KDE Plasma: invoke `kdialog` with `--attach <winId>` and proper filter strings so users get full Dolphin bookmarks, previews, and places.
  - On GNOME: invoke `zenity`.
  - Fallback: portal-enabled `QFileDialog` with `QT_USE_PORTAL=1`.
- **Application Icon**: The official vector SVG icon (`wheel with arrow`) must be kept synchronized between `src/tuxgrid/qml/tuxgrid.svg` and `packaging/appimage/tuxgrid.svg`.
