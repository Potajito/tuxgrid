import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    modal: true
    closePolicy: busy ? Popup.NoAutoClose : Popup.CloseOnEscape
    width: Math.min(650, parent ? parent.width - 40 : 650)
    height: Math.min(570, parent ? parent.height - 40 : 570)
    anchors.centerIn: parent
    topPadding: 16; bottomPadding: 16; leftPadding: 24; rightPadding: 24
    property string path: ""
    property bool managed: false
    property bool busy: false
    property bool updateAvailable: false
    property var onPathSelected: null

    function openForPath(source, callback) {
        path = source
        onPathSelected = callback
        busy = false
        updateAvailable = false
        var info = controller.inspectManagedAppImage(path)
        managed = !!info.managed
        nameField.text = info.name || ""
        repoField.text = info.repo || ""
        patternField.text = info.pattern || ""
        releaseField.text = info.release || "latest"
        prerelease.checked = !!info.prerelease
        status.text = info.error || (managed ? "Managed AppImage. Review the update source below." :
                      "Import a copy to a stable path. The original file stays in place.")
        open()
    }
    function config() {
        return {repo: repoField.text.trim(), pattern: patternField.text.trim(), prerelease: prerelease.checked, release: releaseField.text.trim() || "latest"}
    }
    background: Rectangle { color: "#141722"; border.color: "#282d40"; radius: 8 }
    header: Rectangle {
        height: 56; color: "#181c2b"; border.color: "#282d40"
        Text { anchors.verticalCenter: parent.verticalCenter; anchors.left: parent.left; anchors.leftMargin: 24
            text: "Manage Companion AppImage"; color: "#00b4d8"; font.bold: true; font.pixelSize: 18 }
    }
    footer: Rectangle {
        height: 56; color: "#181c2b"; border.color: "#282d40"
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 24; anchors.rightMargin: 24
            SimButton { text: "Close"; enabled: !root.busy; onClicked: root.close() }
            Item { Layout.fillWidth: true }
            SimButton {
                text: root.managed ? "Save Source" : "Import AppImage"
                variant: "primary"; enabled: !root.busy && root.path !== ""
                onClicked: {
                    root.busy = root.managed ? controller.saveManagedAppImageSource(root.path, root.config())
                                             : controller.importManagedAppImage(root.path, nameField.text, root.config())
                    if (root.busy) status.text = root.managed ? "Saving source…" : "Importing AppImage…"
                    root.updateAvailable = false
                }
            }
        }
    }
    contentItem: ScrollView {
        clip: true
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ColumnLayout {
            width: root.availableWidth; spacing: 12
            Text { text: root.path; color: "#94a3b8"; font.pixelSize: 13; wrapMode: Text.WrapAnywhere; Layout.fillWidth: true }
            Text { text: "Stable name"; color: "#cbd5e1"; font.pixelSize: 14 }
            AppField { id: nameField; enabled: !root.managed; placeholderText: "e.g. irFFB" }
            Text { text: "GitHub repository (owner/repository)"; color: "#cbd5e1"; font.pixelSize: 14 }
            AppField { id: repoField; placeholderText: "Leave blank to disable update checks"; onTextEdited: root.updateAvailable = false }
            Text { text: "Release asset pattern"; color: "#cbd5e1"; font.pixelSize: 14 }
            AppField { id: patternField; placeholderText: "e.g. irFFB-*-x86_64.AppImage"; onTextEdited: root.updateAvailable = false }
            Text { text: "Release selector"; color: "#cbd5e1"; font.pixelSize: 14 }
            AppField { id: releaseField; placeholderText: "latest, latest-all, latest-pre, or a tag"; onTextEdited: root.updateAvailable = false }
            CheckBox {
                id: prerelease; text: "Include pre-releases"; font.pixelSize: 14
                onToggled: root.updateAvailable = false
                contentItem: Text { text: prerelease.text; font: prerelease.font; color: "#cbd5e1"; leftPadding: prerelease.indicator.width + 8; verticalAlignment: Text.AlignVCenter }
            }
            Text { text: "Detected settings are suggestions. Check the repository and asset pattern before saving."; color: "#94a3b8"; font.pixelSize: 13; wrapMode: Text.WordWrap; Layout.fillWidth: true }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                SimButton { text: "Check for Update"; enabled: root.managed && !root.busy && controller && !controller.sessionActive; onClicked: { root.updateAvailable = false; root.busy = controller.checkManagedAppImage(root.path, root.config()); if (root.busy) status.text = "Checking for an update…" } }
                SimButton { text: "Install Update"; variant: "primary"; enabled: root.updateAvailable && !root.busy && controller && !controller.sessionActive; onClicked: { root.busy = controller.updateManagedAppImage(root.path); if (root.busy) status.text = "Downloading update…" } }
                SimButton { text: "Restore Previous"; enabled: root.managed && !root.busy && controller && !controller.sessionActive; onClicked: { root.busy = controller.rollbackManagedAppImage(root.path); if (root.busy) status.text = "Restoring previous version…"; root.updateAvailable = false } }
            }
            Text { id: status; color: "#cbd5e1"; font.pixelSize: 13; wrapMode: Text.WordWrap; Layout.fillWidth: true }
            Text { visible: controller && controller.sessionActive; text: "Updates are unavailable during an active session."; color: "#fbbf24"; font.pixelSize: 13; wrapMode: Text.WordWrap; Layout.fillWidth: true }
        }
    }
    component AppField: TextField {
        Layout.fillWidth: true; implicitHeight: 36; font.pixelSize: 14
        color: "#f8fafc"; placeholderTextColor: "#64748b"; leftPadding: 12; rightPadding: 12
        topPadding: 0; bottomPadding: 0; verticalAlignment: TextInput.AlignVCenter; selectByMouse: true
        background: Rectangle { color: "#212433"; border.color: parent.activeFocus ? "#00b4d8" : "#373e54"; radius: 4 }
    }
    Connections {
        target: controller
        function onManagedAppImageFinished(path, operation, ok, message, available) {
            if (!root.visible || (operation !== "import" && path !== root.path)) return
            root.busy = false
            root.updateAvailable = ok && operation === "check" && available
            status.text = message
            if (ok && operation === "import") {
                root.path = path
                root.managed = true
                if (root.onPathSelected) root.onPathSelected(path)
            }
        }
    }
}
