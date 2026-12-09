import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    modal: true
    property var ctrl: (typeof controller !== "undefined" && controller !== null) ? controller : null
    readonly property bool updaterRunning: !!(ctrl && ctrl.iracingUpdaterRunning)
    closePolicy: updaterRunning ? Popup.NoAutoClose : Popup.CloseOnEscape
    width: Math.min(720, parent ? parent.width - 40 : 720)
    height: Math.min(600, parent ? parent.height - 40 : 600)
    anchors.centerIn: parent
    topPadding: 16
    bottomPadding: 16
    leftPadding: 24
    rightPadding: 24

    property bool inspectionReady: false
    property string runtimeEntryPoint: ""
    property string serviceStartLabel: "Unknown"
    property int serviceStartType: -1
    property var pendingPackages: []
    property var runningIracingPids: []
    property var runningServicePids: []
    property string lastLogSummary: ""
    property var inspectionIssues: []
    property string outcomeMessage: ""
    property bool outcomeOk: true

    function openHelper() {
        outcomeMessage = ""
        outcomeOk = true
        refreshInspection(false)
        open()
    }

    function refreshInspection(useFieldOverrides) {
        if (!ctrl) return
        var info = useFieldOverrides
            ? ctrl.inspectIracingUpdater(updaterField.text.trim(), compatField.text.trim(), protonField.text.trim())
            : ctrl.inspectIracingUpdater("", "", "")
        if (!useFieldOverrides || !updaterField.text.trim()) {
            updaterField.text = info.updater_exe || ""
        }
        if (!useFieldOverrides || !compatField.text.trim()) {
            compatField.text = info.compat_data_path || ""
        }
        if (!useFieldOverrides || !protonField.text.trim()) {
            protonField.text = info.proton_path || ""
        }
        inspectionReady = !!info.ready
        runtimeEntryPoint = info.runtime_entry_point || ""
        serviceStartType = (info.service_start_type !== undefined) ? info.service_start_type : -1
        serviceStartLabel = info.service_start_label || "Unknown"
        pendingPackages = info.pending_packages || []
        runningIracingPids = info.running_iracing_pids || []
        runningServicePids = info.running_service_pids || []
        lastLogSummary = info.last_log_summary || ""
        inspectionIssues = info.issues || []
    }

    background: Rectangle {
        color: "#141722"
        border.color: "#282d40"
        border.width: 1
        radius: 8
    }

    header: Rectangle {
        height: 56
        color: "#181c2b"
        border.color: "#282d40"
        border.width: 1

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 24
            anchors.rightMargin: 24
            spacing: 12

            Text {
                text: "iRacing Updater Helper"
                color: "#00b4d8"
                font.bold: true
                font.pixelSize: 18
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignVCenter
                verticalAlignment: Text.AlignVCenter
            }

            SimButton {
                objectName: "iracingUpdaterRefreshButton"
                text: "Refresh"
                variant: "secondary"
                implicitHeight: 34
                enabled: !root.updaterRunning
                Layout.alignment: Qt.AlignVCenter
                onClicked: root.refreshInspection(true)
            }
        }
    }

    footer: Rectangle {
        height: 56
        color: "#181c2b"
        border.color: "#282d40"
        border.width: 1

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 24
            anchors.rightMargin: 24
            spacing: 10

            SimButton {
                text: "Close"
                variant: "secondary"
                implicitHeight: 36
                enabled: !root.updaterRunning
                Layout.alignment: Qt.AlignVCenter
                onClicked: root.close()
            }

            Item { Layout.fillWidth: true }

            SimButton {
                objectName: "stopHungServiceButton"
                text: "Stop Hung Service"
                variant: "secondary"
                implicitHeight: 36
                enabled: !root.updaterRunning && !!root.ctrl
                Layout.alignment: Qt.AlignVCenter
                onClicked: {
                    if (!root.ctrl) return
                    var res = root.ctrl.stopHungIracingService()
                    root.outcomeOk = !!res.ok
                    root.outcomeMessage = res.message || ""
                    root.refreshInspection(true)
                }
            }

            SimButton {
                objectName: "cancelIracingUpdaterButton"
                text: "Cancel Update"
                variant: "danger"
                implicitHeight: 36
                visible: root.updaterRunning
                Layout.alignment: Qt.AlignVCenter
                onClicked: if (root.ctrl) root.ctrl.cancelIracingUpdater()
            }

            SimButton {
                objectName: "runIracingUpdaterButton"
                text: root.updaterRunning ? "Updating…" : "Run iRacing Updater"
                variant: "primary"
                implicitHeight: 36
                visible: !root.updaterRunning
                enabled: root.inspectionReady && root.runningIracingPids.length === 0 && !root.updaterRunning && !(root.ctrl && root.ctrl.sessionActive)
                Layout.alignment: Qt.AlignVCenter
                onClicked: {
                    if (!root.ctrl) return
                    root.outcomeMessage = ""
                    root.outcomeOk = true
                    root.ctrl.runIracingUpdater(
                        updaterField.text.trim(),
                        compatField.text.trim(),
                        protonField.text.trim(),
                        autoinstallCheck.checked,
                        manualServiceCheck.checked
                    )
                }
            }
        }
    }

    contentItem: ScrollView {
        clip: true
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

        ColumnLayout {
            width: root.availableWidth
            spacing: 12

            // Explanatory callout box
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: infoInnerCol.implicitHeight + 32
                color: "#182234"
                border.color: "#2563eb"
                border.width: 1
                radius: 6

                ColumnLayout {
                    id: infoInnerCol
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.topMargin: 16
                    anchors.leftMargin: 24
                    anchors.rightMargin: 24
                    spacing: 6

                    Text {
                        text: "Unblocks 'Stopping iRacingService' (dwCurrentState <3> / error 1073) under Proton"
                        color: "#f8fafc"
                        font.bold: true
                        font.pixelSize: 14
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }

                    Text {
                        text: "Temporarily switches iRacingService from auto-start (2) to manual (3) in system.reg so Wine does not auto-launch it before patching, runs iRacingUpdater.exe in your 266410 Proton prefix, and ensures Start=2 is restored afterward."
                        color: "#cbd5e1"
                        font.pixelSize: 13
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                }
            }

            // Active process / session warning banner
            Rectangle {
                Layout.fillWidth: true
                visible: root.runningIracingPids.length > 0 || (root.ctrl && root.ctrl.sessionActive)
                implicitHeight: alertInnerCol.implicitHeight + 24
                color: "#2a1e12"
                border.color: "#f59e0b"
                border.width: 1
                radius: 6

                ColumnLayout {
                    id: alertInnerCol
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.topMargin: 12
                    anchors.leftMargin: 16
                    anchors.rightMargin: 16
                    spacing: 4

                    Text {
                        text: root.ctrl && root.ctrl.sessionActive
                              ? "A TuxGrid simulator session is currently active. End the session before running the updater."
                              : "Running iRacing processes detected (PIDs: " + root.runningIracingPids.join(", ") + "). Close iRacing or click 'Stop Hung Service' before updating."
                        color: "#fde68a"
                        font.pixelSize: 13
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                }
            }

            // Outcome banner
            Rectangle {
                Layout.fillWidth: true
                visible: root.outcomeMessage !== ""
                implicitHeight: outcomeText.implicitHeight + 20
                color: root.outcomeOk ? "#102820" : "#2a1418"
                border.color: root.outcomeOk ? "#10b981" : "#ef4444"
                border.width: 1
                radius: 6

                Text {
                    id: outcomeText
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 10
                    text: root.outcomeMessage
                    color: root.outcomeOk ? "#a7f3d0" : "#fecaca"
                    font.pixelSize: 13
                    wrapMode: Text.WordWrap
                }
            }

            // Detected Paths Card
            Rectangle {
                Layout.fillWidth: true
                color: "#181d2c"
                border.color: "#282d40"
                border.width: 1
                radius: 6
                implicitHeight: pathsCol.implicitHeight + 24

                ColumnLayout {
                    id: pathsCol
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 12
                    spacing: 10

                    Text {
                        text: "Detected Installation & Proton Prefix"
                        color: "#f8fafc"
                        font.bold: true
                        font.pixelSize: 14
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        Text {
                            text: "iRacingUpdater.exe:"
                            color: "#cbd5e1"
                            font.pixelSize: 13
                            Layout.preferredWidth: 145
                            Layout.alignment: Qt.AlignVCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        UpdaterField {
                            id: updaterField
                            placeholderText: "Path to iRacingUpdater.exe"
                            enabled: !root.updaterRunning
                            onEditingFinished: root.refreshInspection(true)
                        }
                        SimButton {
                            text: "Browse…"
                            variant: "secondary"
                            implicitHeight: 34
                            enabled: !root.updaterRunning
                            Layout.alignment: Qt.AlignVCenter
                            onClicked: {
                                if (!root.ctrl) return
                                var p = root.ctrl.browseFile("Select iRacingUpdater.exe", "Executables (*.exe);;All Files (*)")
                                if (p) {
                                    updaterField.text = p
                                    root.refreshInspection(true)
                                }
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        Text {
                            text: "Proton Prefix:"
                            color: "#cbd5e1"
                            font.pixelSize: 13
                            Layout.preferredWidth: 145
                            Layout.alignment: Qt.AlignVCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        UpdaterField {
                            id: compatField
                            placeholderText: "Path to compatdata/266410"
                            enabled: !root.updaterRunning
                            onEditingFinished: root.refreshInspection(true)
                        }
                        SimButton {
                            text: "Browse…"
                            variant: "secondary"
                            implicitHeight: 34
                            enabled: !root.updaterRunning
                            Layout.alignment: Qt.AlignVCenter
                            onClicked: {
                                if (!root.ctrl) return
                                var p = root.ctrl.browseDirectory("Select iRacing Proton Prefix (compatdata/266410)")
                                if (p) {
                                    compatField.text = p
                                    root.refreshInspection(true)
                                }
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        Text {
                            text: "Proton Script:"
                            color: "#cbd5e1"
                            font.pixelSize: 13
                            Layout.preferredWidth: 145
                            Layout.alignment: Qt.AlignVCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        UpdaterField {
                            id: protonField
                            placeholderText: "Path to proton executable"
                            enabled: !root.updaterRunning
                            onEditingFinished: root.refreshInspection(true)
                        }
                        SimButton {
                            text: "Browse…"
                            variant: "secondary"
                            implicitHeight: 34
                            enabled: !root.updaterRunning
                            Layout.alignment: Qt.AlignVCenter
                            onClicked: {
                                if (!root.ctrl) return
                                var p = root.ctrl.browseFile("Select Proton Executable", "All Files (*)")
                                if (p) {
                                    protonField.text = p
                                    root.refreshInspection(true)
                                }
                            }
                        }
                    }
                }
            }

            // Prefix Diagnostics Card
            Rectangle {
                Layout.fillWidth: true
                color: "#181d2c"
                border.color: "#282d40"
                border.width: 1
                radius: 6
                implicitHeight: diagCol.implicitHeight + 24

                ColumnLayout {
                    id: diagCol
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 12
                    spacing: 6

                    Text {
                        text: "Prefix & Package Status"
                        color: "#f8fafc"
                        font.bold: true
                        font.pixelSize: 14
                    }

                    Text {
                        text: "Steam Runtime: " + (root.runtimeEntryPoint ? root.runtimeEntryPoint : "None (will invoke Proton directly)")
                        color: "#94a3b8"
                        font.pixelSize: 12
                        wrapMode: Text.WrapAnywhere
                        Layout.fillWidth: true
                    }

                    Text {
                        text: "iRacingService Start Mode: " + root.serviceStartLabel
                        color: root.serviceStartType === 2 ? "#38bdf8" : "#cbd5e1"
                        font.pixelSize: 13
                        Layout.fillWidth: true
                    }

                    Text {
                        text: "Pending Packages (" + root.pendingPackages.length + "): " +
                              (root.pendingPackages.length > 0 ? root.pendingPackages.join(", ") : "None queued in downloads/updates")
                        color: root.pendingPackages.length > 0 ? "#fbbf24" : "#94a3b8"
                        font.pixelSize: 13
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }

                    Text {
                        visible: root.lastLogSummary !== ""
                        text: "Last Updater Log: " + root.lastLogSummary
                        color: "#cbd5e1"
                        font.pixelSize: 13
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }

                    Text {
                        visible: root.inspectionIssues.length > 0 && root.runningIracingPids.length === 0
                        text: "[WARN] " + root.inspectionIssues.join(" ")
                        color: "#fbbf24"
                        font.pixelSize: 13
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                }
            }

            // Options
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4

                CheckBox {
                    id: autoinstallCheck
                    checked: true
                    enabled: !root.updaterRunning
                    text: "Pass -autoinstall to unpack downloaded packages immediately"
                    font.pixelSize: 13
                    contentItem: Text {
                        text: autoinstallCheck.text
                        font: autoinstallCheck.font
                        color: "#cbd5e1"
                        leftPadding: autoinstallCheck.indicator.width + 8
                        verticalAlignment: Text.AlignVCenter
                        wrapMode: Text.WordWrap
                    }
                }

                CheckBox {
                    id: manualServiceCheck
                    checked: true
                    enabled: !root.updaterRunning
                    text: "Temporarily set iRacingService to manual start during update (restores Start=2)"
                    font.pixelSize: 13
                    contentItem: Text {
                        text: manualServiceCheck.text
                        font: manualServiceCheck.font
                        color: "#cbd5e1"
                        leftPadding: manualServiceCheck.indicator.width + 8
                        verticalAlignment: Text.AlignVCenter
                        wrapMode: Text.WordWrap
                    }
                }
            }

            // Live Log Output
            Rectangle {
                Layout.fillWidth: true
                color: "#10121a"
                border.color: "#282d40"
                border.width: 1
                radius: 6
                implicitHeight: 160

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 6

                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            text: "Updater Output"
                            color: "#cbd5e1"
                            font.bold: true
                            font.pixelSize: 13
                            Layout.alignment: Qt.AlignVCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        Item { Layout.fillWidth: true }
                        SimButton {
                            text: "Clear"
                            variant: "secondary"
                            implicitHeight: 28
                            enabled: !root.updaterRunning
                            Layout.alignment: Qt.AlignVCenter
                            onClicked: if (root.ctrl) root.ctrl.clearIracingUpdaterLogs()
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        color: "#0b0c10"
                        border.color: "#202330"
                        radius: 4

                        ListView {
                            id: updaterLogList
                            anchors.fill: parent
                            anchors.margins: 8
                            clip: true
                            model: (root.ctrl && root.ctrl.iracingUpdaterLogs) ? root.ctrl.iracingUpdaterLogs : []
                            delegate: Text {
                                text: modelData
                                color: modelData.indexOf("ERROR") !== -1 || modelData.indexOf("Failed") !== -1 ? "#f87171" :
                                       modelData.indexOf("Restored") !== -1 || modelData.indexOf("reinstalled") !== -1 ? "#34d399" :
                                       "#cbd5e1"
                                font.family: "Monospace"
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                                width: updaterLogList.width - 16
                            }
                            onCountChanged: updaterLogList.positionViewAtEnd()
                        }
                    }
                }
            }
        }
    }

    component UpdaterField: TextField {
        Layout.fillWidth: true
        Layout.alignment: Qt.AlignVCenter
        implicitHeight: 36
        font.pixelSize: 13
        color: "#f8fafc"
        placeholderTextColor: "#64748b"
        leftPadding: 12
        rightPadding: 12
        topPadding: 0
        bottomPadding: 0
        verticalAlignment: TextInput.AlignVCenter
        selectByMouse: true
        background: Rectangle {
            color: "#212433"
            border.color: parent.activeFocus ? "#00b4d8" : "#373e54"
            border.width: 1
            radius: 4
        }
    }

    Connections {
        target: root.ctrl
        function onIracingUpdaterFinished(ok, message) {
            if (!root.visible) return
            root.outcomeOk = ok
            root.outcomeMessage = message
            root.refreshInspection(true)
        }
    }
}
