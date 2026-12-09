import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root

    property var ctrl: null

    RowLayout {
        anchors.fill: parent
        spacing: 16

        // Left sidebar: Profile List
        Rectangle {
            Layout.preferredWidth: 220
            Layout.minimumWidth: 190
            Layout.maximumWidth: 240
            Layout.fillHeight: true
            color: "#161822"
            border.color: "#282c3f"
            border.width: 1
            radius: 8

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 12
                spacing: 10

                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        text: "Profiles"
                        color: "#f8fafc"
                        font.bold: true
                        font.pixelSize: 17
                    }
                    Item { Layout.fillWidth: true }
                    SimButton {
                        text: "+ New"
                        variant: "secondary"
                        implicitHeight: 28
                        onClicked: if (root.ctrl) root.ctrl.newProfile("New Profile")
                    }
                }

                ListView {
                    id: profileListView
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    model: (root.ctrl && root.ctrl.profilesList) ? root.ctrl.profilesList : []
                    spacing: 4

                    delegate: Rectangle {
                        width: profileListView.width
                        height: 54
                        property bool isSelected: root.ctrl && modelData.id === root.ctrl.currentProfileId
                        color: isSelected ? "#24293d" :
                               profileMouse.containsMouse ? "#1c2030" : "transparent"
                        border.color: isSelected ? "#00b4d8" : "#282c3f"
                        border.width: isSelected ? 1 : 0
                        radius: 6

                        MouseArea {
                            id: profileMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            onClicked: if (root.ctrl) root.ctrl.loadProfileById(modelData.id)
                        }

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 8
                            spacing: 2

                            RowLayout {
                                Layout.fillWidth: true
                                Text {
                                    text: modelData.name || ""
                                    color: "#f8fafc"
                                    font.bold: root.ctrl && modelData.id === root.ctrl.currentProfileId
                                    font.pixelSize: 15
                                    elide: Text.ElideRight
                                    Layout.fillWidth: true
                                }
                                Rectangle {
                                    visible: modelData.is_legacy || false
                                    color: "#312e81"
                                    radius: 3
                                    implicitWidth: 50
                                    implicitHeight: 18
                                    Text {
                                        anchors.centerIn: parent
                                        text: "Default"
                                        color: "#a5b4fc"
                                        font.pixelSize: 11
                                        font.bold: true
                                    }
                                }
                            }

                            Text {
                                text: "Steam App: " + (modelData.app_id || "none")
                                color: "#64748b"
                                font.pixelSize: 13
                            }
                        }
                    }
                }

                // Setup Wizard trigger button
                SimButton {
                    text: "Profile Wizard…"
                    variant: "outline"
                    Layout.fillWidth: true
                    onClicked: {
                        if (typeof configWizardDialog !== "undefined" && configWizardDialog) {
                            configWizardDialog.openWizard()
                        }
                    }
                }

                // Profile action buttons
                RowLayout {
                    Layout.fillWidth: true
                    SimButton {
                        text: "Duplicate"
                        variant: "secondary"
                        Layout.fillWidth: true
                        onClicked: if (root.ctrl) root.ctrl.duplicateCurrentProfile("")
                    }
                    SimButton {
                        text: "Delete"
                        variant: "danger"
                        Layout.fillWidth: true
                        onClicked: if (root.ctrl) root.ctrl.deleteCurrentProfile()
                    }
                }

                SimButton {
                    text: "iRacing Template…"
                    variant: "secondary"
                    Layout.fillWidth: true
                    onClicked: templateDialog.openTemplate()
                }
            }
        }

        // Right Main Area: Profile Configuration
        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true
            color: "#161822"
            border.color: "#282c3f"
            border.width: 1
            radius: 8

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 14
                spacing: 12

                // Top Editor Bar
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10

                    Text {
                        text: (root.ctrl && root.ctrl.currentProfileName) ? root.ctrl.currentProfileName : "Profile Editor"
                        color: "#f8fafc"
                        font.bold: true
                        font.pixelSize: 20
                        Layout.maximumWidth: 240
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                    }

                    Rectangle {
                        visible: root.ctrl ? root.ctrl.isDirty : false
                        color: "#78350f"
                        radius: 4
                        implicitWidth: dirtyText.implicitWidth + 8
                        implicitHeight: 22
                        Text {
                            id: dirtyText
                            anchors.centerIn: parent
                            text: "Unsaved changes"
                            color: "#fde68a"
                            font.pixelSize: 13
                        }
                    }

                    Item { Layout.fillWidth: true; Layout.minimumWidth: 4 }

                    SimButton {
                        text: "Save Profile"
                        variant: (root.ctrl && root.ctrl.isDirty) ? "primary" : "secondary"
                        Layout.preferredWidth: 115
                        Layout.minimumWidth: 105
                        onClicked: if (root.ctrl) root.ctrl.saveCurrentProfile()
                    }
                }

                // Status banner
                Text {
                    text: (root.ctrl && root.ctrl.statusMessage) ? root.ctrl.statusMessage : ""
                    color: {
                        var msg = (root.ctrl && root.ctrl.statusMessage) ? root.ctrl.statusMessage : ""
                        if (msg.indexOf("Saved") !== -1) return "#34d399"
                        if (msg.indexOf("not saved") !== -1 || msg.indexOf("Error") !== -1) return "#f87171"
                        return "#94a3b8"
                    }
                    font.pixelSize: 14
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                }

                SimTabBar {
                    id: editorTabs
                    objectName: "editorTabs"
                    Layout.fillWidth: true
                    Layout.preferredWidth: 0
                    SimTabButton { text: "General" }
                    SimTabButton { text: "Companions" }
                    SimTabButton { text: "Wrappers" }
                    SimTabButton { text: "Environment" }
                    SimTabButton { text: "Raw JSON" }
                }

                StackLayout {
                    id: editorStack
                    currentIndex: editorTabs.currentIndex
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.preferredWidth: 0

                    // 1. General Tab
                    ScrollView {
                        id: generalScroll
                        contentWidth: availableWidth
                        clip: true
                        ColumnLayout {
                            width: generalScroll.availableWidth
                            spacing: 16

                            // Profile Name
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 6

                                Text {
                                    text: "Profile Name"
                                    color: "#e2e8f0"
                                    font.bold: true
                                    font.pixelSize: 14
                                }
                                TextField {
                                    text: (root.ctrl && root.ctrl.currentProfileName) ? root.ctrl.currentProfileName : ""
                                    placeholderText: "e.g. iRacing"
                                    Layout.fillWidth: true
                                    implicitHeight: 36
                                    font.pixelSize: 14
                                    leftPadding: 12
                                    rightPadding: 12
                                    topPadding: 0
                                    bottomPadding: 0
                                    verticalAlignment: TextInput.AlignVCenter
                                    selectByMouse: true
                                    color: "#f8fafc"
                                    background: Rectangle { color: "#212433"; border.color: parent.activeFocus ? "#00b4d8" : "#373e54"; radius: 5 }
                                    onTextEdited: if (root.ctrl) root.ctrl.updateGeneral(text, root.ctrl.currentProfileAppId, root.ctrl.currentProfileSteamExe, root.ctrl.currentProfileTimeout)
                                }
                            }

                            // Steam App ID
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 6

                                Text {
                                    text: "Steam App ID"
                                    color: "#e2e8f0"
                                    font.bold: true
                                    font.pixelSize: 14
                                }
                                TextField {
                                    id: appIdField
                                    objectName: "profileAppIdField"
                                    text: (root.ctrl && root.ctrl.currentProfileAppId) ? root.ctrl.currentProfileAppId : ""
                                    placeholderText: "e.g. 266410 for iRacing"
                                    Layout.fillWidth: true
                                    implicitHeight: 36
                                    font.pixelSize: 14
                                    leftPadding: 12
                                    rightPadding: 12
                                    topPadding: 0
                                    bottomPadding: 0
                                    verticalAlignment: TextInput.AlignVCenter
                                    selectByMouse: true
                                    color: "#f8fafc"
                                    background: Rectangle { color: "#212433"; border.color: appIdField.activeFocus ? "#00b4d8" : "#373e54"; radius: 5 }
                                    onTextEdited: if (root.ctrl) root.ctrl.updateGeneral(root.ctrl.currentProfileName, text, root.ctrl.currentProfileSteamExe, root.ctrl.currentProfileTimeout)
                                }
                            }

                            // Steam Executable
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 6

                                Text {
                                    text: "Steam Executable"
                                    color: "#e2e8f0"
                                    font.bold: true
                                    font.pixelSize: 14
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8

                                    TextField {
                                        text: (root.ctrl && root.ctrl.currentProfileSteamExe) ? root.ctrl.currentProfileSteamExe : ""
                                        placeholderText: "steam (or full path to Steam binary)"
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
                                        background: Rectangle { color: "#212433"; border.color: parent.activeFocus ? "#00b4d8" : "#373e54"; radius: 5 }
                                        onTextEdited: if (root.ctrl) root.ctrl.updateGeneral(root.ctrl.currentProfileName, root.ctrl.currentProfileAppId, text, root.ctrl.currentProfileTimeout)
                                    }
                                    SimButton {
                                        text: "Browse…"
                                        variant: "secondary"
                                        implicitHeight: 36
                                        Layout.alignment: Qt.AlignVCenter
                                        onClicked: {
                                            if (!root.ctrl) return
                                            var p = root.ctrl.browseFile("Select Steam Executable", "")
                                            if (p) root.ctrl.updateGeneral(root.ctrl.currentProfileName, root.ctrl.currentProfileAppId, p, root.ctrl.currentProfileTimeout)
                                        }
                                    }
                                }
                            }

                            // Request Timeout
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 6

                                Text {
                                    text: "Launch Request Timeout (seconds)"
                                    color: "#e2e8f0"
                                    font.bold: true
                                    font.pixelSize: 14
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 12

                                    TextField {
                                        text: (root.ctrl && root.ctrl.currentProfileTimeout !== undefined) ? String(root.ctrl.currentProfileTimeout) : "30"
                                        Layout.preferredWidth: 120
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
                                        background: Rectangle { color: "#212433"; border.color: parent.activeFocus ? "#00b4d8" : "#373e54"; radius: 5 }
                                        onTextEdited: {
                                            if (!root.ctrl) return
                                            if (text.endsWith(".")) return
                                            var val = parseFloat(text)
                                            if (!isNaN(val) && val > 0) {
                                                root.ctrl.updateGeneral(root.ctrl.currentProfileName, root.ctrl.currentProfileAppId, root.ctrl.currentProfileSteamExe, val)
                                            }
                                        }
                                    }
                                    Text {
                                        text: "Seconds before unconsumed Steam bridge request expires (default: 30)"
                                        color: "#64748b"
                                        font.pixelSize: 13
                                        Layout.fillWidth: true
                                        Layout.alignment: Qt.AlignVCenter
                                        verticalAlignment: Text.AlignVCenter
                                        elide: Text.ElideRight
                                    }
                                }
                            }

                            // Clean Up Companions on Exit
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 6
                                Layout.topMargin: 4

                                CheckBox {
                                    id: cleanUpOnExitCheck
                                    text: "Clean up companions when simulator ends"
                                    checked: (root.ctrl && root.ctrl.currentProfileCleanUpOnExit !== undefined) ? root.ctrl.currentProfileCleanUpOnExit : true
                                    font.bold: true
                                    font.pixelSize: 14
                                    contentItem: Text {
                                        text: cleanUpOnExitCheck.text
                                        font: cleanUpOnExitCheck.font
                                        color: "#e2e8f0"
                                        verticalAlignment: Text.AlignVCenter
                                        leftPadding: cleanUpOnExitCheck.indicator.width + 8
                                    }
                                    onToggled: {
                                        if (root.ctrl) root.ctrl.updateCleanUpOnExit(checked)
                                    }
                                }

                                Text {
                                    text: "Automatically terminate owned companion applications when the simulator exits without requiring manual confirmation (recommended)."
                                    color: "#64748b"
                                    font.pixelSize: 13
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    leftPadding: cleanUpOnExitCheck.indicator.width + 8
                                }
                            }

                            // Inhibit Screensaver / Display Sleep
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 6
                                Layout.topMargin: 4

                                CheckBox {
                                    id: inhibitScreensaverCheck
                                    objectName: "inhibitScreensaverCheck"
                                    text: "Prevent screen locking and display sleep while running"
                                    checked: (root.ctrl && root.ctrl.currentProfileInhibitScreensaver !== undefined) ? root.ctrl.currentProfileInhibitScreensaver : true
                                    font.bold: true
                                    font.pixelSize: 14
                                    contentItem: Text {
                                        text: inhibitScreensaverCheck.text
                                        font: inhibitScreensaverCheck.font
                                        color: "#e2e8f0"
                                        verticalAlignment: Text.AlignVCenter
                                        leftPadding: inhibitScreensaverCheck.indicator.width + 8
                                    }
                                    onToggled: {
                                        if (root.ctrl) root.ctrl.updateInhibitScreensaver(checked)
                                    }
                                }

                                Text {
                                    text: "Holds a desktop D-Bus idle/screensaver inhibition during active sessions so steering wheel, pedal, or controller input does not trigger screen lock or monitor sleep."
                                    color: "#64748b"
                                    font.pixelSize: 13
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    leftPadding: inhibitScreensaverCheck.indicator.width + 8
                                }
                            }

                            // Subtle Non-Steam iRacing opt-in override when App ID != 266410
                            ColumnLayout {
                                id: tradingPaintsOverrideSection
                                objectName: "tradingPaintsOverrideSection"
                                Layout.fillWidth: true
                                visible: root.ctrl ? !root.ctrl.isCurrentProfileIracing : false
                                spacing: 4
                                Layout.topMargin: 2

                                CheckBox {
                                    id: tpOverrideCheck
                                    objectName: "tradingPaintsOverrideCheck"
                                    text: "Non-Steam iRacing profile (show Trading Paints options)"
                                    checked: root.ctrl ? root.ctrl.tradingPaintsOverrideDetection : false
                                    font.pixelSize: 13
                                    contentItem: Text {
                                        text: tpOverrideCheck.text
                                        font: tpOverrideCheck.font
                                        color: "#94a3b8"
                                        verticalAlignment: Text.AlignVCenter
                                        leftPadding: tpOverrideCheck.indicator.width + 8
                                    }
                                    onToggled: {
                                        if (root.ctrl) root.ctrl.setTradingPaintsOverrideDetection(checked)
                                    }
                                }
                            }

                            // iRacing / Trading Paints Configuration Card
                            Rectangle {
                                id: tradingPaintsCard
                                objectName: "tradingPaintsCard"
                                Layout.fillWidth: true
                                Layout.topMargin: 4
                                Layout.bottomMargin: 12
                                visible: root.ctrl ? root.ctrl.tradingPaintsVisible : false
                                color: "#181d2c"
                                border.color: "#2e3346"
                                border.width: 1
                                radius: 6
                                implicitHeight: tpCardCol.implicitHeight + 28

                                ColumnLayout {
                                    id: tpCardCol
                                    anchors.top: parent.top
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.margins: 14
                                    spacing: 10

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8

                                        Text {
                                            text: "iRacing / Trading Paints"
                                            color: "#00b4d8"
                                            font.bold: true
                                            font.pixelSize: 15
                                            Layout.fillWidth: true
                                            Layout.alignment: Qt.AlignVCenter
                                            verticalAlignment: Text.AlignVCenter
                                        }

                                        Rectangle {
                                            Layout.alignment: Qt.AlignVCenter
                                            color: (root.ctrl && root.ctrl.isCurrentProfileIracing) ? "#0e3b43" : "#282d40"
                                            border.color: (root.ctrl && root.ctrl.isCurrentProfileIracing) ? "#00b4d8" : "#3b425f"
                                            border.width: 1
                                            radius: 4
                                            implicitWidth: tpBadgeText.implicitWidth + 12
                                            implicitHeight: 22

                                            Text {
                                                id: tpBadgeText
                                                anchors.centerIn: parent
                                                text: (root.ctrl && root.ctrl.isCurrentProfileIracing) ? "AUTO-DETECTED" : "MANUAL OVERRIDE"
                                                color: (root.ctrl && root.ctrl.isCurrentProfileIracing) ? "#38bdf8" : "#cbd5e1"
                                                font.pixelSize: 11
                                                font.bold: true
                                            }
                                        }
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 4

                                        CheckBox {
                                            id: tpEnabledCheck
                                            objectName: "tradingPaintsEnabledCheck"
                                            text: "Enable Trading Paints automatic livery downloads"
                                            checked: root.ctrl ? root.ctrl.tradingPaintsEnabled : false
                                            font.bold: true
                                            font.pixelSize: 14
                                            contentItem: Text {
                                                text: tpEnabledCheck.text
                                                font: tpEnabledCheck.font
                                                color: "#e2e8f0"
                                                verticalAlignment: Text.AlignVCenter
                                                leftPadding: tpEnabledCheck.indicator.width + 8
                                            }
                                            onToggled: {
                                                if (root.ctrl) root.ctrl.setTradingPaintsEnabled(checked)
                                            }
                                        }

                                        Text {
                                            text: "Monitors the IRSDK shared-memory mirror in read-only mode, syncs session car, suit, and helmet liveries, and automatically triggers an in-sim texture reload (Ctrl+R remains available as fallback)."
                                            color: "#94a3b8"
                                            font.pixelSize: 13
                                            wrapMode: Text.WordWrap
                                            Layout.fillWidth: true
                                            leftPadding: tpEnabledCheck.indicator.width + 8
                                        }
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 10
                                        enabled: root.ctrl ? root.ctrl.tradingPaintsEnabled : false
                                        opacity: enabled ? 1.0 : 0.55

                                        CheckBox {
                                            id: tpCleanUpCheck
                                            objectName: "tradingPaintsCleanUpCheck"
                                            text: "Clean up downloaded paints on session exit"
                                            checked: root.ctrl ? root.ctrl.tradingPaintsCleanUpOnExit : true
                                            font.pixelSize: 14
                                            contentItem: Text {
                                                text: tpCleanUpCheck.text
                                                font: tpCleanUpCheck.font
                                                color: "#e2e8f0"
                                                verticalAlignment: Text.AlignVCenter
                                                leftPadding: tpCleanUpCheck.indicator.width + 8
                                            }
                                            onToggled: {
                                                if (root.ctrl) root.ctrl.setTradingPaintsCleanUpOnExit(checked)
                                            }
                                        }

                                        CheckBox {
                                            id: tpPreserveCheck
                                            objectName: "tradingPaintsPreserveCheck"
                                            text: "Preserve pre-existing local paints"
                                            checked: root.ctrl ? root.ctrl.tradingPaintsPreserveExisting : true
                                            font.pixelSize: 14
                                            contentItem: Text {
                                                text: tpPreserveCheck.text
                                                font: tpPreserveCheck.font
                                                color: "#e2e8f0"
                                                verticalAlignment: Text.AlignVCenter
                                                leftPadding: tpPreserveCheck.indicator.width + 8
                                            }
                                            onToggled: {
                                                if (root.ctrl) root.ctrl.setTradingPaintsPreserveExisting(checked)
                                            }
                                        }

                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 4

                                            Text {
                                                text: "Resolved Paint Directory:"
                                                color: "#cbd5e1"
                                                font.pixelSize: 13
                                                font.bold: true
                                            }

                                            Text {
                                                objectName: "tradingPaintsResolvedDirText"
                                                text: (root.ctrl && root.ctrl.tradingPaintsResolvedPaintDir)
                                                    ? root.ctrl.tradingPaintsResolvedPaintDir
                                                    : "Not auto-detected (set Paint Dir Override below or install iRacing in Steam)"
                                                color: (root.ctrl && root.ctrl.tradingPaintsResolvedPaintDir) ? "#38bdf8" : "#f59e0b"
                                                font.family: "Monospace"
                                                font.pixelSize: 12
                                                wrapMode: Text.WrapAnywhere
                                                Layout.fillWidth: true
                                            }
                                        }

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 10

                                            Text {
                                                text: "Paint Dir Override:"
                                                color: "#cbd5e1"
                                                font.pixelSize: 14
                                                Layout.preferredWidth: 135
                                                Layout.alignment: Qt.AlignVCenter
                                                verticalAlignment: Text.AlignVCenter
                                            }

                                            TextField {
                                                id: tpPaintDirField
                                                objectName: "tradingPaintsPaintDirField"
                                                text: (root.ctrl && root.ctrl.tradingPaintsPaintDir) ? root.ctrl.tradingPaintsPaintDir : ""
                                                placeholderText: "Auto-detected when empty"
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
                                                    border.color: tpPaintDirField.activeFocus ? "#00b4d8" : "#373e54"
                                                    border.width: 1
                                                    radius: 4
                                                }
                                                onTextEdited: if (root.ctrl) root.ctrl.setTradingPaintsPaintDir(text)
                                            }

                                            SimButton {
                                                text: "Browse…"
                                                variant: "secondary"
                                                implicitHeight: 36
                                                Layout.alignment: Qt.AlignVCenter
                                                onClicked: if (root.ctrl) root.ctrl.browseTradingPaintsDir()
                                            }

                                            SimButton {
                                                text: "Clear"
                                                variant: "secondary"
                                                implicitHeight: 36
                                                Layout.alignment: Qt.AlignVCenter
                                                visible: tpPaintDirField.text !== ""
                                                onClicked: if (root.ctrl) root.ctrl.setTradingPaintsPaintDir("")
                                            }
                                        }

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 10

                                            Text {
                                                text: "IRSDK Mirror Path:"
                                                color: "#cbd5e1"
                                                font.pixelSize: 14
                                                Layout.preferredWidth: 135
                                                Layout.alignment: Qt.AlignVCenter
                                                verticalAlignment: Text.AlignVCenter
                                            }

                                            TextField {
                                                id: tpShmPathField
                                                objectName: "tradingPaintsShmPathField"
                                                text: (root.ctrl && root.ctrl.tradingPaintsShmPath) ? root.ctrl.tradingPaintsShmPath : ""
                                                placeholderText: (root.ctrl && root.ctrl.tradingPaintsDefaultShmPath)
                                                    ? (root.ctrl.tradingPaintsDefaultShmPath + " (default)")
                                                    : "/dev/shm/irsdk_mirror (default)"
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
                                                    border.color: tpShmPathField.activeFocus ? "#00b4d8" : "#373e54"
                                                    border.width: 1
                                                    radius: 4
                                                }
                                                onTextEdited: if (root.ctrl) root.ctrl.setTradingPaintsShmPath(text)
                                            }

                                            SimButton {
                                                text: "Clear"
                                                variant: "secondary"
                                                implicitHeight: 36
                                                Layout.alignment: Qt.AlignVCenter
                                                visible: tpShmPathField.text !== ""
                                                onClicked: if (root.ctrl) root.ctrl.setTradingPaintsShmPath("")
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // 2. Merged Companions Tab (Pre & Post-launch in unified order)
                    ColumnLayout {
                        spacing: 8

                        Text {
                            text: "Companion Applications (ordered by execution):"
                            color: "#cbd5e1"
                            font.bold: true
                            font.pixelSize: 14
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            SimButton {
                                text: "+ Add Companion"
                                variant: "primary"
                                implicitHeight: 34
                                onClicked: companionDialog.openForAdd("before")
                            }
                            SimButton {
                                text: "+ Add Known App…"
                                variant: "secondary"
                                implicitHeight: 34
                                onClicked: {
                                    if (typeof knownAppsDialog !== "undefined" && knownAppsDialog) {
                                        knownAppsDialog.openDialog(function(app) {
                                            companionDialog.openForAddWithApp("before", app)
                                        })
                                    }
                                }
                            }
                            Item { Layout.fillWidth: true }
                        }

                        ListView {
                            id: mergedCompanionsList
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            clip: true
                            spacing: 4
                            model: (root.ctrl && root.ctrl.currentProfileCompanions) ? root.ctrl.currentProfileCompanions : []
                            delegate: Rectangle {
                                width: mergedCompanionsList.width
                                height: 50
                                color: "#1e2233"
                                border.color: "#2c3147"
                                radius: 4

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.margins: 8
                                    spacing: 8

                                    // Stage Badge (Clickable to toggle stage)
                                    Rectangle {
                                        color: modelData.stage === "before" ? "#0e3b43" : "#2e1b4d"
                                        border.color: modelData.stage === "before" ? "#00b4d8" : "#818cf8"
                                        border.width: 1
                                        radius: 4
                                        implicitWidth: stageText.implicitWidth + 12
                                        implicitHeight: 24

                                        MouseArea {
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: {
                                                if (root.ctrl) root.ctrl.toggleCompanionStage(modelData.stage, modelData.stage_index)
                                            }
                                        }

                                        Text {
                                            id: stageText
                                            anchors.centerIn: parent
                                            text: modelData.stage === "before" ? "Pre-launch" : "Post-launch"
                                            color: modelData.stage === "before" ? "#38bdf8" : "#c084fc"
                                            font.pixelSize: 12
                                            font.bold: true
                                        }
                                    }

                                    // Companion Name
                                    Text {
                                        text: modelData.name || ""
                                        color: "#f8fafc"
                                        font.bold: true
                                        Layout.preferredWidth: 130
                                        elide: Text.ElideRight
                                    }

                                    // Executable & Args
                                    Text {
                                        text: (modelData.command_executable || "") + ((modelData.command_args && modelData.command_args.length) ? (" " + (root.ctrl && root.ctrl.joinArguments ? root.ctrl.joinArguments(modelData.command_args) : modelData.command_args.join(" "))) : "")
                                        color: "#cbd5e1"
                                        font.family: "Monospace"
                                        font.pixelSize: 13
                                        elide: Text.ElideRight
                                        Layout.fillWidth: true
                                    }

                                    // Required / Optional
                                    Rectangle {
                                        color: modelData.required ? "#3b1e22" : "#212a3d"
                                        radius: 3
                                        implicitWidth: reqMergedText.implicitWidth + 8
                                        implicitHeight: 22
                                        Text {
                                            id: reqMergedText
                                            anchors.centerIn: parent
                                            text: modelData.required ? "Required" : "Optional"
                                            color: modelData.required ? "#fca5a5" : "#93c5fd"
                                            font.pixelSize: 12
                                        }
                                    }

                                    // Reordering buttons: Move Up / Down
                                    SimButton {
                                        text: "▲"
                                        implicitWidth: 32
                                        implicitHeight: 28
                                        enabled: index > 0
                                        onClicked: if (root.ctrl) root.ctrl.moveCompanionInUnifiedList(index, -1)
                                    }

                                    SimButton {
                                        text: "▼"
                                        implicitWidth: 32
                                        implicitHeight: 28
                                        enabled: root.ctrl && index < (root.ctrl.currentProfileCompanions.length - 1)
                                        onClicked: if (root.ctrl) root.ctrl.moveCompanionInUnifiedList(index, 1)
                                    }

                                    SimButton {
                                        text: "Edit"
                                        implicitHeight: 28
                                        onClicked: companionDialog.openForEdit(modelData.stage, modelData.stage_index, modelData)
                                    }

                                    SimButton {
                                        text: "Delete"
                                        variant: "danger"
                                        implicitHeight: 28
                                        onClicked: if (root.ctrl) root.ctrl.removeCompanion(modelData.stage, modelData.stage_index)
                                    }
                                }
                            }
                        }
                    }

                    // 3. Wrappers Tab (With clear execution order explanation)
                    ColumnLayout {
                        spacing: 8

                        // Explanation Banner
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: wrapperHelpCol.implicitHeight + 16
                            implicitWidth: 0
                            color: "#182234"
                            border.color: "#2563eb"
                            border.width: 1
                            radius: 6

                            ColumnLayout {
                                id: wrapperHelpCol
                                anchors.fill: parent
                                anchors.margins: 10
                                spacing: 4

                                RowLayout {
                                    spacing: 6
                                    Rectangle {
                                        width: 18
                                        height: 18
                                        radius: 9
                                        color: "#2563eb"
                                        Text {
                                            anchors.centerIn: parent
                                            text: "i"
                                            color: "#ffffff"
                                            font.bold: true
                                            font.pixelSize: 12
                                        }
                                    }
                                    Text {
                                        text: "Wrapper Execution Order (Outermost to Innermost):"
                                        color: "#60a5fa"
                                        font.bold: true
                                        font.pixelSize: 14
                                    }
                                }

                                Text {
                                    text: "Wrappers nest in order. Wrapper #1 runs first and wraps Wrapper #2, which wraps Wrapper #3, which ultimately executes the simulator binary.\nExample: #1 'bwrap' (sandbox) → #2 'irffb-proton' (input/FFB) → Simulator (iRacingSim64DX11.exe)."
                                    color: "#cbd5e1"
                                    font.pixelSize: 13
                                    wrapMode: Text.WordWrap
                                    Layout.fillWidth: true
                                }
                            }
                        }

                        Text {
                            text: "Configured Wrappers:"
                            color: "#cbd5e1"
                            font.bold: true
                            font.pixelSize: 14
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            SimButton {
                                text: "+ Add Wrapper"
                                variant: "primary"
                                implicitHeight: 34
                                onClicked: wrapperDialog.openForAdd()
                            }
                            Item { Layout.fillWidth: true }
                        }

                        ListView {
                            id: wrapperList
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            clip: true
                            spacing: 4
                            model: (root.ctrl && root.ctrl.currentProfileWrappers) ? root.ctrl.currentProfileWrappers : []
                            delegate: Rectangle {
                                width: wrapperList.width
                                height: 48
                                color: "#1e2233"
                                border.color: "#2c3147"
                                radius: 4

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.margins: 8
                                    spacing: 8

                                    // Outermost / Innermost badge
                                    Rectangle {
                                        color: index === 0 ? "#1e3a8a" : "#282d40"
                                        border.color: index === 0 ? "#3b82f6" : "transparent"
                                        border.width: 1
                                        radius: 3
                                        implicitWidth: wrapNumText.implicitWidth + 10
                                        implicitHeight: 24
                                        Text {
                                            id: wrapNumText
                                            anchors.centerIn: parent
                                            text: index === 0 ? "#1 (Outermost)" :
                                                  (root.ctrl && index === root.ctrl.currentProfileWrappers.length - 1) ? ("#" + (index + 1) + " (Innermost)") : ("#" + (index + 1))
                                            color: index === 0 ? "#93c5fd" : "#94a3b8"
                                            font.bold: true
                                            font.pixelSize: 12
                                        }
                                    }

                                    Text {
                                        text: modelData.executable || ""
                                        color: "#f8fafc"
                                        font.bold: true
                                        Layout.preferredWidth: 160
                                        elide: Text.ElideRight
                                    }

                                    Text {
                                        text: (modelData.args && modelData.args.length) ? (root.ctrl && root.ctrl.joinArguments ? root.ctrl.joinArguments(modelData.args) : modelData.args.join(" ")) : "—"
                                        color: "#cbd5e1"
                                        font.family: "Monospace"
                                        font.pixelSize: 13
                                        elide: Text.ElideRight
                                        Layout.fillWidth: true
                                    }

                                    // Move Up / Down
                                    SimButton {
                                        text: "▲"
                                        implicitWidth: 32
                                        implicitHeight: 28
                                        enabled: index > 0
                                        onClicked: if (root.ctrl) root.ctrl.moveWrapperStep(index, -1)
                                    }

                                    SimButton {
                                        text: "▼"
                                        implicitWidth: 32
                                        implicitHeight: 28
                                        enabled: root.ctrl && index < (root.ctrl.currentProfileWrappers.length - 1)
                                        onClicked: if (root.ctrl) root.ctrl.moveWrapperStep(index, 1)
                                    }

                                    SimButton {
                                        text: "Edit"
                                        implicitHeight: 28
                                        onClicked: wrapperDialog.openForEdit(index, modelData)
                                    }

                                    SimButton {
                                        text: "Delete"
                                        variant: "danger"
                                        implicitHeight: 28
                                        onClicked: if (root.ctrl) root.ctrl.removeWrapper(index)
                                    }
                                }
                            }
                        }
                    }

                    // 4. Environment Tab (With popular recommended presets)
                    ColumnLayout {
                        spacing: 10

                        // Recommended Presets (2 Columns)
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 6

                            Text {
                                text: "Recommended popular environment variables (click to add/apply):"
                                color: "#00b4d8"
                                font.pixelSize: 14
                                font.bold: true
                            }

                            GridLayout {
                                columns: 2
                                columnSpacing: 8
                                rowSpacing: 6
                                Layout.fillWidth: true

                                Repeater {
                                    model: (root.ctrl && root.ctrl.recommendedEnvVars) ? root.ctrl.recommendedEnvVars : []
                                    delegate: SimButton {
                                        Layout.fillWidth: true
                                        implicitHeight: 32
                                        font.pixelSize: 12
                                        text: "+ " + modelData.key + "=" + (modelData.value === "" ? "\"\"" : modelData.value)
                                        ToolTip.visible: hovered
                                        ToolTip.text: modelData.desc || ""
                                        ToolTip.delay: 300
                                        onClicked: if (root.ctrl) root.ctrl.applyEnvPreset(modelData.key, modelData.value)
                                    }
                                }
                            }
                        }

                        Text {
                            text: "Configured Environment Variables:"
                            color: "#cbd5e1"
                            font.bold: true
                            font.pixelSize: 14
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            SimButton {
                                text: "+ Add Variable"
                                variant: "primary"
                                implicitHeight: 34
                                onClicked: if (root.ctrl) root.ctrl.addEnvVar("NEW_VAR", "")
                            }
                            Item { Layout.fillWidth: true }
                        }

                        ListView {
                            id: envList
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            clip: true
                            spacing: 4
                            model: (root.ctrl && root.ctrl.currentProfileEnv) ? root.ctrl.currentProfileEnv : []
                            delegate: Rectangle {
                                width: envList.width
                                height: 44
                                color: "#1e2233"
                                border.color: "#2c3147"
                                radius: 4

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.margins: 6
                                    spacing: 8

                                    TextField {
                                        text: modelData.key || ""
                                        Layout.preferredWidth: 160
                                        Layout.minimumWidth: 100
                                        implicitHeight: 32
                                        font.pixelSize: 13
                                        leftPadding: 8
                                        rightPadding: 8
                                        color: "#f8fafc"
                                        background: Rectangle { color: "#282d40"; radius: 3 }
                                        onEditingFinished: if (root.ctrl) root.ctrl.updateEnvKey(index, text)
                                    }

                                    Text { text: "="; color: "#64748b"; font.bold: true }

                                    TextField {
                                        text: modelData.value !== null && modelData.value !== undefined ? String(modelData.value) : ""
                                        enabled: !modelData.is_unset
                                        placeholderText: modelData.is_unset ? "(Unset from environment)" : "Value (empty string if blank)"
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 80
                                        implicitHeight: 32
                                        font.pixelSize: 13
                                        leftPadding: 8
                                        rightPadding: 8
                                        color: "#f8fafc"
                                        placeholderTextColor: "#cbd5e1"
                                        background: Rectangle { color: "#282d40"; radius: 3 }
                                        onEditingFinished: if (root.ctrl) root.ctrl.updateEnvValue(index, text, false)
                                    }

                                    CheckBox {
                                        id: unsetCheckBox
                                        text: "Unset"
                                        checked: modelData.is_unset || false
                                        contentItem: Text {
                                            leftPadding: unsetCheckBox.indicator.width + unsetCheckBox.spacing
                                            text: unsetCheckBox.text
                                            font: unsetCheckBox.font
                                            color: "#f8fafc"
                                            verticalAlignment: Text.AlignVCenter
                                            elide: Text.ElideRight
                                        }
                                        onToggled: if (root.ctrl) root.ctrl.updateEnvValue(index, "", checked)
                                    }

                                    SimButton {
                                        text: "Delete"
                                        variant: "danger"
                                        implicitHeight: 28
                                        onClicked: if (root.ctrl) root.ctrl.removeEnvVar(index)
                                    }
                                }
                            }
                        }
                    }

                    // 5. Raw JSON Tab
                    ColumnLayout {
                        spacing: 8
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10
                            Text {
                                text: "Direct JSON representation (edits synchronize with visual tabs):"
                                color: "#94a3b8"
                                font.pixelSize: 14
                                Layout.fillWidth: true
                                elide: Text.ElideRight
                            }
                            SimButton {
                                text: "Apply JSON"
                                variant: "primary"
                                Layout.preferredWidth: 105
                                Layout.minimumWidth: 100
                                onClicked: if (root.ctrl) root.ctrl.setProfileJson(jsonEditor.text)
                            }
                        }

                        ScrollView {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            clip: true
                            TextArea {
                                id: jsonEditor
                                text: (root.ctrl && root.ctrl.currentProfileJson) ? root.ctrl.currentProfileJson : ""
                                font.family: "Monospace"
                                font.pixelSize: 13
                                color: "#f8fafc"
                                background: Rectangle { color: "#0f1118"; border.color: "#282d40"; radius: 4 }
                            }
                        }
                    }
                }
            }
        }
    }
}
