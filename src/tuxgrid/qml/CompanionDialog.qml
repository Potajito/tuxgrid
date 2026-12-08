import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    modal: true
    width: 620
    height: 560
    anchors.centerIn: parent
    padding: 16

    background: Rectangle {
        color: "#181a24"
        border.color: "#282d40"
        border.width: 1
        radius: 8
    }

    property bool isEdit: false
    property int editIndex: -1
    property string targetList: "before" // "before" or "after"
    property string lastAutoName: ""
    property var ctrl: null
    property string adoptSource: ""
    property bool adopting: false
    property string appImageNote: ""

    function formatArgs(argList) {
        if (!argList || argList.length === 0) return ""
        if (root.ctrl && root.ctrl.joinArguments) {
            return root.ctrl.joinArguments(argList)
        }
        return argList.join(" ")
    }

    property alias stepName: nameField.text
    property alias executable: exeField.text
    property alias args: argsField.text
    property alias cwd: cwdField.text
    property string selectedStage: stageCombo.currentValue
    property alias readinessKind: readinessCombo.currentValue
    property alias readinessValue: readinessValueField.text
    property alias timeout: timeoutField.text
    property alias required: reqCheck.checked
    property alias stopOnEnd: stopCheck.checked
    property alias existingPath: existingPathField.text

    function setExecutable(path) {
        exeField.text = path
        if (controller && (nameField.text === "" || nameField.text === root.lastAutoName)) {
            var derived = controller.deriveCompanionName(path)
            nameField.text = derived
            root.lastAutoName = derived
        }
    }

    // Selecting an AppImage imports a managed copy with a stable path; the
    // original file stays in place. Files that are already managed are used as is.
    function adoptAppImage(path) {
        root.appImageNote = ""
        if (path.toLowerCase().endsWith(".appimage") && controller.adoptAppImage(path)) {
            root.adoptSource = path
            root.adopting = true
        }
    }

    function describeManaged(path) {
        var info = controller.inspectManagedAppImage(path)
        return info.repo ? "Imported to a managed path. Updates from GitHub are configured."
                         : "Imported to a managed path. No GitHub update source is set."
    }

    function openForAdd(target) {
        isEdit = false
        editIndex = -1
        targetList = target || "before"
        stageCombo.currentIndex = (targetList === "after") ? 1 : 0
        lastAutoName = ""
        nameField.text = ""
        exeField.text = ""
        argsField.text = ""
        cwdField.text = ""
        readinessCombo.currentIndex = 0
        readinessValueField.text = ""
        timeoutField.text = "30"
        reqCheck.checked = true
        stopCheck.checked = true
        existingPathField.text = ""
        open()
    }

    function openForAddWithApp(target, app) {
        openForAdd(target)
        if (app) {
            nameField.text = app.name || ""
            lastAutoName = app.name || ""
            exeField.text = app.executable || app.desktop_path || ""
            argsField.text = formatArgs(app.args)
            cwdField.text = app.cwd || ""
        }
    }

    function openForEdit(target, index, data) {
        isEdit = true
        editIndex = index
        targetList = target || (data && data.stage) || "before"
        stageCombo.currentIndex = (targetList === "after") ? 1 : 0
        lastAutoName = ""
        nameField.text = (data && data.name) || ""
        exeField.text = (data && data.command_executable) || ""
        argsField.text = formatArgs(data && data.command_args)
        cwdField.text = (data && data.command_cwd) || ""

        var kind = (data && data.readiness_kind) || "started"
        if (kind === "started") readinessCombo.currentIndex = 0
        else if (kind === "delay") readinessCombo.currentIndex = 1
        else if (kind === "path") readinessCombo.currentIndex = 2

        readinessValueField.text = data && data.readiness_value !== undefined && data.readiness_value !== null ? String(data.readiness_value) : ""
        timeoutField.text = String((data && data.readiness_timeout) || 30)
        reqCheck.checked = data && data.required !== undefined ? data.required : true
        stopCheck.checked = data && data.stop_on_end !== undefined ? data.stop_on_end : false
        existingPathField.text = (data && data.existing_path) || ""
        open()
    }

    header: Rectangle {
        width: root.width
        height: 56
        color: "#141722"
        border.color: "#282d40"
        border.width: 1

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 16
            anchors.rightMargin: 16

            Text {
                text: root.isEdit ? "Edit Companion Application" : "Add Companion Application"
                color: "#00b4d8"
                font.bold: true
                font.pixelSize: 18
                Layout.fillWidth: true
            }
        }
    }

    footer: Rectangle {
        width: root.width
        height: 56
        color: "#141722"
        border.color: "#282d40"
        border.width: 1

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 16
            anchors.rightMargin: 16
            spacing: 12

            SimButton {
                text: "Cancel"
                variant: "secondary"
                implicitHeight: 36
                onClicked: root.reject()
            }

            Item { Layout.fillWidth: true }

            SimButton {
                text: root.isEdit ? "Save Changes" : "Add Companion"
                variant: "primary"
                implicitHeight: 36
                enabled: !root.adopting
                onClicked: root.accept()
            }
        }
    }

    contentItem: ScrollView {
        clip: true
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

        ColumnLayout {
            width: root.availableWidth
            spacing: 12

            Text {
                text: "Companion Application Details"
                color: "#00b4d8"
                font.bold: true
                font.pixelSize: 15
            }

            // Launch Stage (Pre-launch vs Post-launch)
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Text { text: "Launch Stage:"; color: "#cbd5e1"; font.pixelSize: 14; Layout.preferredWidth: 120 }
                SimComboBox {
                    id: stageCombo
                    Layout.fillWidth: true
                    implicitHeight: 36
                    textRole: "text"
                    valueRole: "value"
                    model: [
                        { text: "Pre-launch (before simulator starts)", value: "before" },
                        { text: "Post-launch (after simulator starts)", value: "after" }
                    ]
                }
            }

            // Binary / Executable / Flatpak / AppImage
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Text { text: "Binary / App:"; color: "#cbd5e1"; font.pixelSize: 14; Layout.preferredWidth: 120 }
                TextField {
                    id: exeField
                    placeholderText: "Binary, AppImage, .desktop, or Flatpak command"
                    placeholderTextColor: "#64748b"
                    Layout.fillWidth: true
                    implicitHeight: 36
                    font.pixelSize: 14
                    leftPadding: 12
                    rightPadding: 12
                    verticalAlignment: Text.AlignVCenter
                    selectByMouse: true
                    color: "#f8fafc"
                    background: Rectangle {
                        color: "#212433"
                        border.color: exeField.activeFocus ? "#00b4d8" : "#373e54"
                        border.width: 1
                        radius: 4
                    }
                    onTextEdited: {
                        if (typeof controller !== "undefined" && controller) {
                            if (text.endsWith(".desktop")) {
                                var parsed = controller.parseDesktopFile(text)
                                if (parsed && parsed.name && (nameField.text === "" || nameField.text === root.lastAutoName)) {
                                    nameField.text = parsed.name
                                    root.lastAutoName = parsed.name
                                }
                            } else if (nameField.text === "" || nameField.text === root.lastAutoName) {
                                var derived = controller.deriveCompanionName(text)
                                nameField.text = derived
                                root.lastAutoName = derived
                            }
                        }
                    }
                }
                SimButton {
                    text: "Browse…"
                    variant: "secondary"
                    implicitHeight: 36
                    onClicked: {
                        if (typeof controller !== "undefined" && controller) {
                            var p = controller.browseFile("Select Application Executable, AppImage, or .desktop file", "All Files (*)")
                            if (p) {
                                if (p.endsWith(".desktop")) {
                                    var parsed = controller.parseDesktopFile(p)
                                    if (parsed && parsed.executable) {
                                        exeField.text = parsed.executable
                                        if (parsed.name && (nameField.text === "" || nameField.text === root.lastAutoName)) {
                                            nameField.text = parsed.name
                                            root.lastAutoName = parsed.name
                                        }
                                        if (parsed.args && parsed.args.length > 0 && argsField.text === "") {
                                            argsField.text = formatArgs(parsed.args)
                                        }
                                        if (parsed.cwd && cwdField.text === "") {
                                            cwdField.text = parsed.cwd
                                        }
                                    } else {
                                        exeField.text = p
                                        if (parsed && parsed.name && (nameField.text === "" || nameField.text === root.lastAutoName)) {
                                            nameField.text = parsed.name
                                            root.lastAutoName = parsed.name
                                        }
                                    }
                                } else {
                                    root.setExecutable(p)
                                    root.adoptAppImage(p)
                                }
                            }
                        }
                    }
                }

                SimButton {
                    text: "Known Apps…"
                    variant: "secondary"
                    implicitHeight: 36
                    onClicked: {
                        if (typeof knownAppsDialog !== "undefined" && knownAppsDialog) {
                            knownAppsDialog.openDialog(function(app) {
                                if (app) {
                                    nameField.text = app.name || ""
                                    root.lastAutoName = app.name || ""
                                    exeField.text = app.executable || app.desktop_path || ""
                                    argsField.text = formatArgs(app.args)
                                    if (app.cwd) {
                                        cwdField.text = app.cwd
                                    }
                                }
                            })
                        }
                    }
                }
            }

            SimButton {
                text: "Manage AppImage…"
                visible: exeField.text.toLowerCase().endsWith(".appimage")
                onClicked: managedAppImageDialog.openForPath(exeField.text, function(path) { exeField.text = path })
            }

            Text {
                visible: root.appImageNote !== ""
                text: root.appImageNote
                color: root.adopting ? "#cbd5e1" : "#94a3b8"
                font.pixelSize: 13
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }

            // Auto-generated name (can be changed)
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Text { text: "Name:"; color: "#cbd5e1"; font.pixelSize: 14; Layout.preferredWidth: 120 }
                TextField {
                    id: nameField
                    placeholderText: "Auto-derived from binary, or custom name"
                    placeholderTextColor: "#64748b"
                    Layout.fillWidth: true
                    implicitHeight: 36
                    font.pixelSize: 14
                    leftPadding: 12
                    rightPadding: 12
                    verticalAlignment: Text.AlignVCenter
                    selectByMouse: true
                    color: "#f8fafc"
                    background: Rectangle {
                        color: "#212433"
                        border.color: nameField.activeFocus ? "#00b4d8" : "#373e54"
                        border.width: 1
                        radius: 4
                    }
                }
            }

            // Arguments
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Text { text: "Arguments:"; color: "#cbd5e1"; font.pixelSize: 14; Layout.preferredWidth: 120 }
                TextField {
                    id: argsField
                    placeholderText: "Arguments separated by spaces (e.g. --tray --port 8080)"
                    placeholderTextColor: "#64748b"
                    Layout.fillWidth: true
                    implicitHeight: 36
                    font.pixelSize: 14
                    leftPadding: 12
                    rightPadding: 12
                    verticalAlignment: Text.AlignVCenter
                    selectByMouse: true
                    color: "#f8fafc"
                    background: Rectangle {
                        color: "#212433"
                        border.color: argsField.activeFocus ? "#00b4d8" : "#373e54"
                        border.width: 1
                        radius: 4
                    }
                }
            }

            // Working directory (optional)
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Text { text: "Working dir:"; color: "#cbd5e1"; font.pixelSize: 14; Layout.preferredWidth: 120 }
                TextField {
                    id: cwdField
                    placeholderText: "Optional working directory"
                    placeholderTextColor: "#64748b"
                    Layout.fillWidth: true
                    implicitHeight: 36
                    font.pixelSize: 14
                    leftPadding: 12
                    rightPadding: 12
                    verticalAlignment: Text.AlignVCenter
                    selectByMouse: true
                    color: "#f8fafc"
                    background: Rectangle {
                        color: "#212433"
                        border.color: cwdField.activeFocus ? "#00b4d8" : "#373e54"
                        border.width: 1
                        radius: 4
                    }
                }
                SimButton {
                    text: "Browse…"
                    variant: "secondary"
                    implicitHeight: 36
                    onClicked: {
                        if (typeof controller !== "undefined" && controller) {
                            var p = controller.browseDirectory("Select Working Directory")
                            if (p) cwdField.text = p
                        }
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                height: 1
                color: "#282d40"
                Layout.topMargin: 4
                Layout.bottomMargin: 4
            }

            Text {
                text: "Readiness & Lifecycle"
                color: "#00b4d8"
                font.bold: true
                font.pixelSize: 15
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Text { text: "Readiness:"; color: "#cbd5e1"; font.pixelSize: 14; Layout.preferredWidth: 120 }
                SimComboBox {
                    id: readinessCombo
                    Layout.fillWidth: true
                    implicitHeight: 36
                    textRole: "text"
                    valueRole: "value"
                    model: [
                        { text: "Process Spawned (started)", value: "started" },
                        { text: "Fixed Delay (seconds)", value: "delay" },
                        { text: "Path / Device Appears (path)", value: "path" }
                    ]
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                visible: readinessCombo.currentValue !== "started"
                Text {
                    text: readinessCombo.currentValue === "delay" ? "Delay (sec):" : "Path / Device:"
                    color: "#cbd5e1"
                    font.pixelSize: 14
                    Layout.preferredWidth: 120
                }
                TextField {
                    id: readinessValueField
                    placeholderText: readinessCombo.currentValue === "delay" ? "e.g. 2.5" : "e.g. /dev/input/irffb"
                    placeholderTextColor: "#64748b"
                    Layout.fillWidth: true
                    implicitHeight: 36
                    font.pixelSize: 14
                    leftPadding: 12
                    rightPadding: 12
                    verticalAlignment: Text.AlignVCenter
                    selectByMouse: true
                    color: "#f8fafc"
                    background: Rectangle {
                        color: "#212433"
                        border.color: readinessValueField.activeFocus ? "#00b4d8" : "#373e54"
                        border.width: 1
                        radius: 4
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Text { text: "Timeout (sec):"; color: "#cbd5e1"; font.pixelSize: 14; Layout.preferredWidth: 120 }
                TextField {
                    id: timeoutField
                    text: "30"
                    placeholderTextColor: "#64748b"
                    Layout.preferredWidth: 120
                    implicitHeight: 36
                    font.pixelSize: 14
                    leftPadding: 12
                    rightPadding: 12
                    verticalAlignment: Text.AlignVCenter
                    selectByMouse: true
                    color: "#f8fafc"
                    background: Rectangle {
                        color: "#212433"
                        border.color: timeoutField.activeFocus ? "#00b4d8" : "#373e54"
                        border.width: 1
                        radius: 4
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Text { text: "Presence marker:"; color: "#cbd5e1"; font.pixelSize: 14; Layout.preferredWidth: 120 }
                TextField {
                    id: existingPathField
                    placeholderText: "Optional path: if exists, skip step and do not own"
                    placeholderTextColor: "#64748b"
                    Layout.fillWidth: true
                    implicitHeight: 36
                    font.pixelSize: 14
                    leftPadding: 12
                    rightPadding: 12
                    verticalAlignment: Text.AlignVCenter
                    selectByMouse: true
                    color: "#f8fafc"
                    background: Rectangle {
                        color: "#212433"
                        border.color: existingPathField.activeFocus ? "#00b4d8" : "#373e54"
                        border.width: 1
                        radius: 4
                    }
                }
            }

            ColumnLayout {
                spacing: 8
                Layout.topMargin: 4

                CheckBox {
                    id: reqCheck
                    text: "Required step (abort launch if fails)"
                    checked: true
                    font.pixelSize: 14
                    contentItem: Text {
                        text: reqCheck.text
                        font: reqCheck.font
                        color: "#cbd5e1"
                        verticalAlignment: Text.AlignVCenter
                        leftPadding: reqCheck.indicator.width + 8
                    }
                }

                CheckBox {
                    id: stopCheck
                    text: "Stop application on session end"
                    checked: true
                    font.pixelSize: 14
                    contentItem: Text {
                        text: stopCheck.text
                        font: stopCheck.font
                        color: "#cbd5e1"
                        verticalAlignment: Text.AlignVCenter
                        leftPadding: stopCheck.indicator.width + 8
                    }
                }
            }
        }
    }

    Connections {
        target: controller
        function onAppImageAdopted(source, managedPath, ok, message, needsSource) {
            if (!root.visible || source !== root.adoptSource) return
            root.adopting = false
            root.appImageNote = message
            if (!ok) return
            root.setExecutable(managedPath)
            if (needsSource && typeof managedAppImageDialog !== "undefined" && managedAppImageDialog) {
                managedAppImageDialog.openForPath(managedPath, function(path) { root.setExecutable(path) })
            }
        }
    }
    Connections {
        target: typeof managedAppImageDialog !== "undefined" && managedAppImageDialog ? managedAppImageDialog : null
        function onClosed() {
            if (root.visible && exeField.text.toLowerCase().endsWith(".appimage") && root.appImageNote !== "") {
                root.appImageNote = root.describeManaged(exeField.text)
            }
        }
    }
}
