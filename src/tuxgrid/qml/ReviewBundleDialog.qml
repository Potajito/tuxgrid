import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    modal: true
    width: 620
    height: 520
    anchors.centerIn: parent
    padding: 16

    background: Rectangle {
        color: "#181a24"
        border.color: "#282d40"
        border.width: 1
        radius: 8
    }

    property alias originalOptions: originalField.text
    property alias bundleDir: bundleDirField.text

    function openBundle() {
        originalField.text = ""
        bundleDirField.text = ""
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
                text: "Prepare Steam Setup Review Bundle"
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
                text: "Create Bundle"
                variant: "primary"
                implicitHeight: 36
                onClicked: root.accept()
            }
        }
    }

    contentItem: ColumnLayout {
        spacing: 12

        Text {
            text: "This creates a private, isolated directory containing a byte-for-byte backup of your current Steam launch options, the generated fallback.json, and the new steam-options.txt to review before touching Steam."
            color: "#94a3b8"
            font.pixelSize: 13
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }

        Text {
            text: "Current Steam Launch Options:"
            color: "#cbd5e1"
            font.bold: true
            font.pixelSize: 14
        }

        ScrollView {
            Layout.fillWidth: true
            Layout.preferredHeight: 120
            clip: true

            TextArea {
                id: originalField
                placeholderText: "Paste your existing Steam Launch Options here exactly..."
                placeholderTextColor: "#64748b"
                color: "#f8fafc"
                font.pixelSize: 13
                wrapMode: TextArea.Wrap
                selectByMouse: true
                background: Rectangle {
                    color: "#212433"
                    border.color: originalField.activeFocus ? "#00b4d8" : "#373e54"
                    border.width: 1
                    radius: 4
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Text { text: "Bundle Directory:"; color: "#cbd5e1"; font.pixelSize: 14; Layout.preferredWidth: 125 }
            TextField {
                id: bundleDirField
                placeholderText: "e.g. ~/.config/tuxgrid/steam-review"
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
                    border.color: bundleDirField.activeFocus ? "#00b4d8" : "#373e54"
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
                        var p = controller.browseDirectory("Select Directory for Review Bundle")
                        if (p) bundleDirField.text = p
                    }
                }
            }
        }

        Text {
            text: "Note: The parent directory must be user-owned and private (0700). The target bundle directory must not already exist."
            color: "#64748b"
            font.pixelSize: 12
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }
    }
}
