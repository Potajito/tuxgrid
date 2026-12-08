import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    modal: true
    width: 540
    height: 320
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
    property var ctrl: null

    function formatArgs(argList) {
        if (!argList || argList.length === 0) return ""
        if (root.ctrl && root.ctrl.joinArguments) {
            return root.ctrl.joinArguments(argList)
        }
        return argList.join(" ")
    }

    property alias executable: exeField.text
    property alias args: argsField.text

    function openForAdd() {
        isEdit = false
        editIndex = -1
        exeField.text = ""
        argsField.text = ""
        open()
    }

    function openForEdit(index, data) {
        isEdit = true
        editIndex = index
        exeField.text = (data && data.executable) || ""
        argsField.text = formatArgs(data && data.args)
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
                text: root.isEdit ? "Edit Simulator Wrapper" : "Add Simulator Wrapper"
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
                text: root.isEdit ? "Save Changes" : "Add Wrapper"
                variant: "primary"
                implicitHeight: 36
                onClicked: root.accept()
            }
        }
    }

    contentItem: ColumnLayout {
        spacing: 14

        Text {
            text: "Wrappers wrap the simulator execution outermost first (e.g. bwrap, taskset, gamemoderun)."
            color: "#94a3b8"
            font.pixelSize: 14
            wrapMode: Text.WordWrap
            Layout.fillWidth: true
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Text { text: "Executable:"; color: "#cbd5e1"; font.pixelSize: 14; Layout.preferredWidth: 100 }
            TextField {
                id: exeField
                placeholderText: "e.g. bwrap or /path/to/irffb-proton"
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
            }
            SimButton {
                text: "Browse…"
                variant: "secondary"
                implicitHeight: 36
                onClicked: {
                    if (typeof controller !== "undefined" && controller) {
                        var p = controller.browseFile("Select Wrapper Executable", "")
                        if (p) exeField.text = p
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Text { text: "Arguments:"; color: "#cbd5e1"; font.pixelSize: 14; Layout.preferredWidth: 100 }
            TextField {
                id: argsField
                placeholderText: "Arguments separated by spaces"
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
    }
}
