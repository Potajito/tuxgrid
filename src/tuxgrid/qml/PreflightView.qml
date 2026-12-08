import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root

    property var ctrl: null

    function levelColor(level) {
        if (level === "error") return "#ef4444"
        if (level === "warning") return "#f59e0b"
        return "#10b981"
    }

    ScrollView {
        anchors.fill: parent
        contentWidth: availableWidth
        clip: true

        ColumnLayout {
            width: parent.width
            spacing: 16

            // Header / Control card
            Rectangle {
                Layout.fillWidth: true
                color: "#161822"
                border.color: "#282c3f"
                border.width: 1
                radius: 8
                implicitHeight: headerLayout.implicitHeight + 28

                ColumnLayout {
                    id: headerLayout
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 12

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12

                        ColumnLayout {
                            spacing: 4
                            Text {
                                text: "Preflight System & Prerequisite Check"
                                color: "#f8fafc"
                                font.bold: true
                                font.pixelSize: 20
                            }
                            Text {
                                text: "Probes executables, bubblewrap binds, device nodes, and Steam configuration without launching."
                                color: "#94a3b8"
                                font.pixelSize: 14
                            }
                        }

                        Item { Layout.fillWidth: true }

                        SimButton {
                            text: "Run Preflight Check"
                            variant: "primary"
                            implicitHeight: 38
                            font.pixelSize: 15
                            onClicked: if (root.ctrl) root.ctrl.runPreflight()
                        }
                    }

                    // Result summary banner
                    Rectangle {
                        property string pStatus: (root.ctrl && root.ctrl.preflightStatus) ? root.ctrl.preflightStatus : "none"
                        Layout.fillWidth: true
                        visible: pStatus !== "none"
                        color: pStatus === "error" ? "#3b171c" :
                               pStatus === "warning" ? "#3b2912" : "#133127"
                        border.color: levelColor(pStatus)
                        border.width: 1
                        radius: 6
                        implicitHeight: summaryLayout.implicitHeight + 16

                        RowLayout {
                            id: summaryLayout
                            anchors.fill: parent
                            anchors.margins: 10
                            spacing: 10

                            Rectangle {
                                width: statusBadgeText.implicitWidth + 12
                                height: 22
                                radius: 4
                                color: parent.parent.pStatus === "error" ? "#dc2626" :
                                       parent.parent.pStatus === "warning" ? "#d97706" : "#059669"
                                Text {
                                    id: statusBadgeText
                                    anchors.centerIn: parent
                                    text: parent.parent.pStatus === "error" ? "FAIL" :
                                          parent.parent.pStatus === "warning" ? "WARN" : "PASS"
                                    color: "#ffffff"
                                    font.bold: true
                                    font.pixelSize: 11
                                }
                            }

                            Text {
                                text: (root.ctrl && root.ctrl.preflightSummary) ? root.ctrl.preflightSummary : ""
                                color: levelColor(parent.parent.pStatus)
                                font.bold: true
                                font.pixelSize: 15
                                Layout.fillWidth: true
                            }
                        }
                    }
                }
            }

            // Findings List Card
            Rectangle {
                Layout.fillWidth: true
                color: "#161822"
                border.color: "#282c3f"
                border.width: 1
                radius: 8
                implicitHeight: findingsLayout.implicitHeight + 28

                ColumnLayout {
                    id: findingsLayout
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 10

                    Text {
                        property int count: (root.ctrl && root.ctrl.preflightItems) ? root.ctrl.preflightItems.length : 0
                        text: "Check Results (" + count + " items)"
                        color: "#cbd5e1"
                        font.bold: true
                        font.pixelSize: 16
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        Repeater {
                            model: (root.ctrl && root.ctrl.preflightItems) ? root.ctrl.preflightItems : []
                            delegate: Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: itemCol.implicitHeight + 16
                                color: "#1c1f2e"
                                border.color: "#2c3147"
                                radius: 4

                                ColumnLayout {
                                    id: itemCol
                                    anchors.fill: parent
                                    anchors.margins: 8
                                    spacing: 4

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8

                                        Rectangle {
                                            color: Qt.rgba(
                                                parseInt(levelColor(modelData.level || "info").slice(1, 3), 16) / 255,
                                                parseInt(levelColor(modelData.level || "info").slice(3, 5), 16) / 255,
                                                parseInt(levelColor(modelData.level || "info").slice(5, 7), 16) / 255,
                                                0.2
                                            )
                                            border.color: levelColor(modelData.level || "info")
                                            radius: 3
                                            implicitWidth: levelText.implicitWidth + 8
                                            implicitHeight: 22
                                            Text {
                                                id: levelText
                                                anchors.centerIn: parent
                                                text: (modelData.level || "").toUpperCase()
                                                color: levelColor(modelData.level || "info")
                                                font.pixelSize: 12
                                                font.bold: true
                                            }
                                        }

                                        Rectangle {
                                            color: "#282d40"
                                            radius: 3
                                            implicitWidth: catText.implicitWidth + 8
                                            implicitHeight: 22
                                            Text {
                                                id: catText
                                                anchors.centerIn: parent
                                                text: modelData.category || ""
                                                color: "#94a3b8"
                                                font.pixelSize: 12
                                            }
                                        }

                                        Text {
                                            text: modelData.message || ""
                                            color: "#f8fafc"
                                            font.bold: true
                                            font.pixelSize: 14
                                            Layout.fillWidth: true
                                            wrapMode: Text.WordWrap
                                        }
                                    }

                                    Text {
                                        visible: modelData.detail !== undefined && modelData.detail !== ""
                                        text: modelData.detail || ""
                                        color: "#94a3b8"
                                        font.pixelSize: 13
                                        wrapMode: Text.WordWrap
                                        Layout.fillWidth: true
                                        Layout.leftMargin: 4
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
