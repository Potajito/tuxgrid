import QtQuick
import QtQuick.Controls

ComboBox {
    id: control

    implicitHeight: 36
    font.pixelSize: 14

    contentItem: Text {
        leftPadding: 10
        rightPadding: control.indicator ? control.indicator.width + 12 : 12
        text: control.displayText
        font: control.font
        color: control.enabled ? "#f8fafc" : "#64748b"
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }

    background: Rectangle {
        implicitWidth: 140
        implicitHeight: control.implicitHeight
        color: "#1e2233"
        border.color: control.activeFocus ? "#00b4d8" : (control.hovered ? "#3b435e" : "#2c3147")
        border.width: 1
        radius: 5
    }

    indicator: Canvas {
        id: canvas
        x: control.width - width - 10
        y: (control.availableHeight - height) / 2
        width: 10
        height: 6
        contextType: "2d"
        Connections {
            target: control
            function onDownChanged() { canvas.requestPaint() }
        }
        Connections {
            target: control
            function onHoveredChanged() { canvas.requestPaint() }
        }
        onPaint: {
            context.reset()
            context.moveTo(0, 0)
            context.lineTo(width, 0)
            context.lineTo(width / 2, height)
            context.closePath()
            context.fillStyle = control.down ? "#00b4d8" : (control.hovered ? "#f8fafc" : "#94a3b8")
            context.fill()
        }
    }

    popup: Popup {
        y: control.height + 3
        width: Math.max(control.width, 160)
        implicitHeight: Math.min(contentItem.implicitHeight + 8, 240)
        padding: 4
        contentItem: ListView {
            clip: true
            implicitHeight: contentHeight
            model: control.popup.visible ? control.delegateModel : null
            currentIndex: control.highlightedIndex
            ScrollIndicator.vertical: ScrollIndicator { }
        }
        background: Rectangle {
            color: "#161822"
            border.color: "#2c3147"
            border.width: 1
            radius: 6
        }
    }

    delegate: ItemDelegate {
        width: control.popup.width - 8
        implicitHeight: 30
        highlighted: control.highlightedIndex === index
        contentItem: Text {
            text: {
                if (modelData !== undefined && modelData !== null) {
                    if (control.textRole && modelData[control.textRole] !== undefined) {
                        return modelData[control.textRole]
                    }
                    return String(modelData)
                }
                if (control.textRole && model && model[control.textRole] !== undefined) {
                    return model[control.textRole]
                }
                return ""
            }
            color: highlighted ? "#00b4d8" : "#f8fafc"
            font: control.font
            elide: Text.ElideRight
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            color: highlighted ? "#212738" : "transparent"
            radius: 4
        }
    }
}
