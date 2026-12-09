import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root

    property var ctrl: null

    ScrollView {
        anchors.fill: parent
        contentWidth: availableWidth
        clip: true

        ColumnLayout {
            width: parent.width
            spacing: 16

            // Overview Card
            Rectangle {
                Layout.fillWidth: true
                color: "#161822"
                border.color: "#282c3f"
                border.width: 1
                radius: 8
                implicitHeight: overviewLayout.implicitHeight + 28

                ColumnLayout {
                    id: overviewLayout
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 8

                    Text {
                        text: "Guided Steam Bridge Setup"
                        color: "#f8fafc"
                        font.bold: true
                        font.pixelSize: 20
                    }

                    Text {
                        text: "Steam requires configuring Launch Options once per game. The bridge acts as a safe wrapper:\n" +
                              "• When launched from TuxGrid Sim Launcher: It atomically consumes the profile's wrappers and environment.\n" +
                              "• When launched directly from Steam: A uniquely matching saved profile starts its companion chain.\n" +
                              "• TuxGrid Sim Launcher never silently alters or overwrites your Steam configuration."
                        color: "#cbd5e1"
                        font.pixelSize: 14
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                }
            }

            // Configuration Paths Card
            Rectangle {
                Layout.fillWidth: true
                color: "#161822"
                border.color: "#282c3f"
                border.width: 1
                radius: 8
                implicitHeight: configPathsLayout.implicitHeight + 28

                ColumnLayout {
                    id: configPathsLayout
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 12

                    Text {
                        text: "Bridge & IPC Paths"
                        color: "#f8fafc"
                        font.bold: true
                        font.pixelSize: 17
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            text: root.ctrl && root.ctrl.bridgeInstalled ? "Bridge installed" : "Bridge not installed"
                            color: root.ctrl && root.ctrl.bridgeInstalled ? "#10b981" : "#fbbf24"
                            font.pixelSize: 14
                            Layout.fillWidth: true
                            Layout.alignment: Qt.AlignVCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        SimButton {
                            objectName: "installBridgeSetupButton"
                            text: root.ctrl && root.ctrl.bridgeInstalling ? "Installing…" : (root.ctrl && root.ctrl.bridgeInstalled ? "Update Bridge" : "Install Bridge")
                            variant: "primary"
                            Layout.alignment: Qt.AlignVCenter
                            enabled: root.ctrl && !root.ctrl.bridgeInstalling
                            onClicked: root.ctrl.installBridge()
                        }
                    }
                    Text {
                        text: root.ctrl ? root.ctrl.bridgeInstallStatus : ""
                        visible: text !== ""
                        color: "#cbd5e1"
                        font.pixelSize: 13
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "Bridge Executable:"; color: "#cbd5e1"; Layout.preferredWidth: 140 }
                        TextField {
                            id: bridgeField
                            text: (root.ctrl && root.ctrl.bridgePath) ? root.ctrl.bridgePath : ""
                            Layout.fillWidth: true
                            color: "#f8fafc"
                            background: Rectangle { color: "#212433"; border.color: "#373e54"; radius: 4 }
                            onTextEdited: if (root.ctrl) root.ctrl.setBridgePath(text)
                        }
                        SimButton {
                            text: "Browse…"
                            variant: "secondary"
                            onClicked: {
                                if (!root.ctrl) return
                                var p = root.ctrl.browseFile("Select Installed Bridge Executable", "")
                                if (p) bridgeField.text = p
                            }
                        }
                        SimButton {
                            text: "Detect"
                            variant: "secondary"
                            onClicked: {
                                if (!root.ctrl) return
                                var d = root.ctrl.detectBridge()
                                if (d) bridgeField.text = d
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "Broker Socket:"; color: "#cbd5e1"; Layout.preferredWidth: 140 }
                        TextField {
                            id: sockField
                            text: (root.ctrl && root.ctrl.socketPath) ? root.ctrl.socketPath : ""
                            Layout.fillWidth: true
                            color: "#f8fafc"
                            background: Rectangle { color: "#212433"; border.color: "#373e54"; radius: 4 }
                            onTextEdited: if (root.ctrl) root.ctrl.setSocketPath(text)
                        }
                        SimButton {
                            text: "Reset Default"
                            variant: "secondary"
                            onClicked: if (root.ctrl) root.ctrl.resetSocketPath()
                        }
                    }
                }
            }

            // Launch Options Generator Card
            Rectangle {
                Layout.fillWidth: true
                color: "#161822"
                border.color: "#282c3f"
                border.width: 1
                radius: 8
                implicitHeight: launchOptLayout.implicitHeight + 28

                ColumnLayout {
                    id: launchOptLayout
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            text: "Generated Steam Launch Options"
                            color: "#00b4d8"
                            font.bold: true
                            font.pixelSize: 17
                        }
                        Item { Layout.fillWidth: true }
                        SimButton {
                            text: "Copy to Clipboard"
                            variant: "primary"
                            onClicked: if (root.ctrl) root.ctrl.copyToClipboard(root.ctrl.steamLaunchOptions)
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: optText.implicitHeight + 20
                        color: "#0b0c10"
                        border.color: "#282c3f"
                        radius: 4

                        Text {
                            id: optText
                            anchors.fill: parent
                            anchors.margins: 10
                            text: (root.ctrl && root.ctrl.steamLaunchOptions) ? root.ctrl.steamLaunchOptions : ""
                            color: "#34d399"
                            font.family: "Monospace"
                            font.pixelSize: 14
                            wrapMode: Text.WrapAnywhere
                        }
                    }

                    Text {
                        text: "Instructions to apply in Steam:\n" +
                              "1. Open Steam and right-click the game (e.g. iRacing) in your Library.\n" +
                              "2. Click Properties, then navigate to General.\n" +
                              "3. Paste the line above into the 'Launch Options' field.\n" +
                              "4. Launch either from TuxGrid Sim Launcher or directly from Steam!"
                        color: "#94a3b8"
                        font.pixelSize: 14
                        lineHeight: 1.4
                    }
                }
            }

            // Review Bundle Card
            Rectangle {
                Layout.fillWidth: true
                color: "#161822"
                border.color: "#282c3f"
                border.width: 1
                radius: 8
                implicitHeight: bundleLayout.implicitHeight + 28

                ColumnLayout {
                    id: bundleLayout
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 10

                    Text {
                        text: "Backup & Review Bundle Generator"
                        color: "#f8fafc"
                        font.bold: true
                        font.pixelSize: 17
                    }

                    Text {
                        text: "Before replacing existing Steam Launch Options, you can generate a formal review bundle. It creates an exact byte-for-byte backup of your current options, fallback.json, and steam-options.txt in an isolated directory."
                        color: "#cbd5e1"
                        font.pixelSize: 14
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }

                    SimButton {
                        text: "Prepare Review Bundle…"
                        variant: "secondary"
                        onClicked: reviewBundleDialog.openBundle()
                    }
                }
            }

            // iRacing Updater Helper Card
            Rectangle {
                Layout.fillWidth: true
                color: "#161822"
                border.color: "#282c3f"
                border.width: 1
                radius: 8
                implicitHeight: iracingUpdaterCardLayout.implicitHeight + 28

                ColumnLayout {
                    id: iracingUpdaterCardLayout
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 10

                    Text {
                        text: "iRacing Updater Helper"
                        color: "#f8fafc"
                        font.bold: true
                        font.pixelSize: 17
                    }

                    Text {
                        text: "Fixes iRacing updates that stall on 'Stopping iRacingService' (dwCurrentState <3> / error 1073) under Proton by temporarily switching iRacingService to manual start and running iRacingUpdater.exe directly in your 266410 prefix."
                        color: "#cbd5e1"
                        font.pixelSize: 14
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }

                    SimButton {
                        objectName: "setupIracingUpdaterButton"
                        text: "Open iRacing Updater Helper…"
                        variant: "secondary"
                        onClicked: iracingUpdaterDialog.openHelper()
                    }
                }
            }
        }
    }
}
