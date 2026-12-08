import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: root
    modal: true
    width: 660
    height: 520
    anchors.centerIn: parent
    padding: 16
    topPadding: 16
    bottomPadding: 16
    leftPadding: 20
    rightPadding: 20

    background: Rectangle {
        color: "#181a24"
        border.color: "#282d40"
        border.width: 1
        radius: 8
    }

    property var selectCallback: null
    property int selectedIndex: -1
    property var allApps: []
    property var filteredModel: []
    property alias searchText: searchField.text

    signal appSelected(var app)

    function openDialog(callback) {
        selectCallback = callback || null
        selectedIndex = -1
        searchField.text = ""
        if (typeof controller !== "undefined" && controller && controller.getKnownApplications) {
            allApps = controller.getKnownApplications()
        } else {
            allApps = []
        }
        updateFilter()
        open()
    }

    function updateFilter() {
        var query = (searchField.text || "").trim().toLowerCase()
        if (!query) {
            filteredModel = allApps
        } else {
            var res = []
            for (var i = 0; i < allApps.length; i++) {
                var app = allApps[i]
                var name = (app.name || "").toLowerCase()
                var exe = (app.executable || "").toLowerCase()
                var comment = (app.comment || "").toLowerCase()
                var fn = (app.filename || "").toLowerCase()
                if (name.indexOf(query) !== -1 || exe.indexOf(query) !== -1 || comment.indexOf(query) !== -1 || fn.indexOf(query) !== -1) {
                    res.push(app)
                }
            }
            filteredModel = res
        }
        selectedIndex = (filteredModel.length > 0) ? 0 : -1
    }

    function chooseApp(app) {
        if (!app) return
        var cb = selectCallback
        selectCallback = null
        if (cb) {
            cb(app)
        }
        appSelected(app)
        accept()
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
            spacing: 12

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2

                Text {
                    text: "Installed Applications"
                    color: "#00b4d8"
                    font.bold: true
                    font.pixelSize: 18
                }

                Text {
                    text: "Known applications discovered from ~/.local/share/applications"
                    color: "#94a3b8"
                    font.pixelSize: 12
                }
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
                onClicked: {
                    root.selectCallback = null
                    root.reject()
                }
            }

            Item { Layout.fillWidth: true }

            SimButton {
                text: "Select Application"
                variant: "primary"
                implicitHeight: 36
                enabled: root.selectedIndex >= 0 && root.selectedIndex < root.filteredModel.length
                onClicked: {
                    if (root.selectedIndex >= 0 && root.selectedIndex < root.filteredModel.length) {
                        root.chooseApp(root.filteredModel[root.selectedIndex])
                    }
                }
            }
        }
    }

    contentItem: ColumnLayout {
        spacing: 10

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            TextField {
                id: searchField
                placeholderText: "Search applications by name or executable…"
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
                    border.color: searchField.activeFocus ? "#00b4d8" : "#373e54"
                    border.width: 1
                    radius: 4
                }
                onTextChanged: root.updateFilter()
            }

            SimButton {
                text: "Clear"
                variant: "secondary"
                implicitHeight: 36
                visible: searchField.text.length > 0
                onClicked: {
                    searchField.text = ""
                }
            }
        }

        Text {
            text: root.filteredModel.length + " application(s) found"
            color: "#94a3b8"
            font.pixelSize: 12
            Layout.leftMargin: 2
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true
            color: "#10121a"
            border.color: "#282d40"
            border.width: 1
            radius: 6
            clip: true

            ListView {
                id: appsList
                anchors.fill: parent
                anchors.margins: 6
                clip: true
                spacing: 4
                model: root.filteredModel
                ScrollBar.vertical: ScrollBar {
                    policy: ScrollBar.AsNeeded
                }

                delegate: Rectangle {
                    id: rowDelegate
                    width: appsList.width - 12
                    height: 52
                    radius: 4
                    property bool isSelected: root.selectedIndex === index
                    color: isSelected ? "#242a3e" : (delegateMouse.containsMouse ? "#1e2233" : "#141724")
                    border.color: isSelected ? "#00b4d8" : "#282d40"
                    border.width: 1

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 12
                        anchors.rightMargin: 12
                        spacing: 12

                        ColumnLayout {
                            Layout.fillWidth: true
                            Layout.alignment: Qt.AlignVCenter
                            spacing: 2

                            Text {
                                text: modelData.name || ""
                                color: rowDelegate.isSelected ? "#00b4d8" : "#f8fafc"
                                font.bold: true
                                font.pixelSize: 14
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }

                            Text {
                                text: (modelData.comment ? (modelData.comment + "  -  ") : "") + (modelData.executable || modelData.filename || "")
                                color: "#94a3b8"
                                font.pixelSize: 12
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                        }

                        SimButton {
                            text: "Select"
                            variant: rowDelegate.isSelected ? "primary" : "secondary"
                            implicitHeight: 28
                            Layout.alignment: Qt.AlignVCenter
                            onClicked: root.chooseApp(modelData)
                        }
                    }

                    MouseArea {
                        id: delegateMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        acceptedButtons: Qt.LeftButton
                        onClicked: {
                            root.selectedIndex = index
                        }
                        onDoubleClicked: {
                            root.chooseApp(modelData)
                        }
                    }
                }
            }

            Text {
                anchors.centerIn: parent
                text: "No matching applications found."
                color: "#64748b"
                font.pixelSize: 14
                visible: root.filteredModel.length === 0
            }
        }
    }
}
