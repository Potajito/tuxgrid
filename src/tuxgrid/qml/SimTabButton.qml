import QtQuick
import QtQuick.Controls

TabButton {
    id: control

    implicitHeight: 36
    font.pixelSize: 14
    font.bold: control.checked
    leftPadding: 6
    rightPadding: 6

    contentItem: Text {
        text: control.text
        font: control.font
        color: control.checked ? "#ffffff" : (control.hovered ? "#f1f5f9" : "#94a3b8")
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }

    background: Rectangle {
        color: control.checked ? "#00b4d8" : (control.hovered ? "#1e2333" : "transparent")
        radius: 5
    }
}
