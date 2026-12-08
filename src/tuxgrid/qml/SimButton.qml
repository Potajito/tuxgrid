import QtQuick
import QtQuick.Controls

Button {
    id: control

    // Variants: "primary", "secondary", "danger", "outline"
    property string variant: "secondary"
    property color customColor: "transparent"

    implicitHeight: 34
    font.pixelSize: 14
    font.bold: variant === "primary" || variant === "danger"
    leftPadding: 12
    rightPadding: 12

    contentItem: Text {
        text: control.text
        font: control.font
        color: !control.enabled ? "#64748b" :
               control.variant === "primary" ? "#ffffff" :
               control.variant === "danger" ? "#ffffff" :
               control.variant === "outline" ? (control.hovered ? "#38bdf8" : "#00b4d8") :
               (control.hovered ? "#38bdf8" : "#f1f5f9")
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }

    background: Rectangle {
        radius: 5
        color: {
            if (!control.enabled) return "#181a24"
            if (control.customColor !== "transparent" && control.customColor != "#00000000") return control.customColor
            if (control.variant === "primary") {
                return control.down ? "#0284c7" : (control.hovered ? "#0ea5e9" : "#00b4d8")
            }
            if (control.variant === "danger") {
                return control.down ? "#7f1d1d" : (control.hovered ? "#dc2626" : "#b91c1c")
            }
            if (control.variant === "outline") {
                return control.down ? "#0f172a" : (control.hovered ? "#1e293b" : "#141e2e")
            }
            // "secondary"
            return control.down ? "#161925" : (control.hovered ? "#282e42" : "#1e2233")
        }
        border.color: {
            if (!control.enabled) return "#242838"
            if (control.variant === "primary" || control.variant === "danger") return "transparent"
            if (control.variant === "outline") return "#00b4d8"
            return control.hovered ? "#00b4d8" : "#2c3147"
        }
        border.width: (control.variant === "primary" || control.variant === "danger") ? 0 : 1
    }
}
