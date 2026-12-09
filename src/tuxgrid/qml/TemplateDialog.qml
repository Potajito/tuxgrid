import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    modal: true
    width: 560
    height: 430
    anchors.centerIn: parent
    topPadding: 16
    bottomPadding: 16
    leftPadding: 24
    rightPadding: 24

    background: Rectangle {
        color: "#181a24"
        border.color: "#282d40"
        border.width: 1
        radius: 8
    }

    property alias hostsPath: hostsField.text
    property alias wrapperPath: wrapperField.text
    property alias profileName: nameField.text
    property alias enableTradingPaints: tradingPaintsCheck.checked

    function openTemplate() {
        nameField.text = "iRacing"
        hostsField.text = ""
        wrapperField.text = ""
        tradingPaintsCheck.checked = false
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
                text: "Apply iRacing Template"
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
                text: "Apply Template"
                variant: "primary"
                implicitHeight: 36
                onClicked: root.accept()
            }
        }
    }

    contentItem: ColumnLayout {
        spacing: 12

        Text {
            text: "This template configures the reference iRacing environment (RADV_PERFMODE=high, DXVK_ASYNC=1, PROTON_LOG=1, WINEDEBUG=+timestamp,fixme-all, LD_PRELOAD=\"\") with nested bwrap hosts binding and irFFB wrapper."
            color: "#94a3b8"
            font.pixelSize: 13
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Text {
                text: "Profile Name:"
                color: "#cbd5e1"
                font.pixelSize: 14
                Layout.preferredWidth: 110
                Layout.alignment: Qt.AlignVCenter
                verticalAlignment: Text.AlignVCenter
            }
            TextField {
                id: nameField
                text: "iRacing"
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
                    border.color: nameField.activeFocus ? "#00b4d8" : "#373e54"
                    border.width: 1
                    radius: 4
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Text {
                text: "Hosts File:"
                color: "#cbd5e1"
                font.pixelSize: 14
                Layout.preferredWidth: 110
                Layout.alignment: Qt.AlignVCenter
                verticalAlignment: Text.AlignVCenter
            }
            TextField {
                id: hostsField
                placeholderText: "e.g. ~/.config/lapzero/hosts"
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
                    border.color: hostsField.activeFocus ? "#00b4d8" : "#373e54"
                    border.width: 1
                    radius: 4
                }
            }
            SimButton {
                text: "Browse…"
                variant: "secondary"
                implicitHeight: 36
                Layout.alignment: Qt.AlignVCenter
                onClicked: {
                    if (typeof controller !== "undefined" && controller) {
                        var p = controller.browseFile("Select Hosts File", "")
                        if (p) hostsField.text = p
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Text {
                text: "irFFB Wrapper:"
                color: "#cbd5e1"
                font.pixelSize: 14
                Layout.preferredWidth: 110
                Layout.alignment: Qt.AlignVCenter
                verticalAlignment: Text.AlignVCenter
            }
            TextField {
                id: wrapperField
                placeholderText: "e.g. ~/.local/bin/irffb-proton"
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
                    border.color: wrapperField.activeFocus ? "#00b4d8" : "#373e54"
                    border.width: 1
                    radius: 4
                }
            }
            SimButton {
                text: "Browse…"
                variant: "secondary"
                implicitHeight: 36
                Layout.alignment: Qt.AlignVCenter
                onClicked: {
                    if (typeof controller !== "undefined" && controller) {
                        var p = controller.browseFile("Select irFFB Proton Wrapper", "")
                        if (p) wrapperField.text = p
                    }
                }
            }
        }

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2

            CheckBox {
                id: tradingPaintsCheck
                objectName: "templateTradingPaintsCheck"
                text: "Enable Trading Paints automatic livery downloads"
                checked: false
                font.bold: true
                font.pixelSize: 14
                contentItem: Text {
                    text: tradingPaintsCheck.text
                    font: tradingPaintsCheck.font
                    color: "#e2e8f0"
                    verticalAlignment: Text.AlignVCenter
                    leftPadding: tradingPaintsCheck.indicator.width + 8
                }
            }

            Text {
                text: "Automatically downloads session liveries into your iRacing paint folder and cleans up on exit."
                color: "#94a3b8"
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
                leftPadding: tradingPaintsCheck.indicator.width + 8
            }
        }
    }
}
