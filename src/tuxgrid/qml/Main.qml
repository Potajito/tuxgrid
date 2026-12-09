import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: root
    color: "#0e1015"
    anchors.fill: parent

    property var ctrl: (typeof controller !== "undefined" && controller !== null) ? controller : null

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        // Header Navigation Bar
        Rectangle {
            Layout.fillWidth: true
            height: 58
            color: "#141620"
            border.color: "#222636"
            border.width: 1

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 12
                anchors.rightMargin: 12
                spacing: 10

                // App Brand / Title
                RowLayout {
                    id: brandLayout
                    spacing: 8
                    Layout.alignment: Qt.AlignVCenter

                    Image {
                        source: "tuxgrid.svg"
                        Layout.preferredWidth: 28
                        Layout.preferredHeight: 28
                        sourceSize.width: 28
                        sourceSize.height: 28
                        fillMode: Image.PreserveAspectFit
                        Layout.alignment: Qt.AlignVCenter
                    }

                    ColumnLayout {
                        spacing: 0
                        Layout.alignment: Qt.AlignVCenter

                        Text {
                            id: appTitleText
                            text: "TUXGRID"
                            color: "#f8fafc"
                            font.bold: true
                            font.pixelSize: 15
                            font.letterSpacing: 1.0
                            verticalAlignment: Text.AlignVCenter
                        }

                        Text {
                            id: versionText
                            objectName: "versionText"
                            property string versionNumber: (root.ctrl && root.ctrl.appVersion) ? root.ctrl.appVersion.replace(/^v/, "") : ""
                            text: "v" + versionNumber
                            color: "#94a3b8"
                            font.pixelSize: 11
                            font.bold: false
                            verticalAlignment: Text.AlignVCenter
                        }
                    }
                }

                Rectangle { width: 1; height: 24; color: "#2d3348"; Layout.alignment: Qt.AlignVCenter }

                // Quick Profile Selector & Wizard Trigger
                RowLayout {
                    spacing: 8
                    Text {
                        text: "Profile:"
                        color: "#94a3b8"
                        font.pixelSize: 14
                    }
                    SimComboBox {
                        id: quickProfileCombo
                        Layout.preferredWidth: 150
                        Layout.maximumWidth: 180
                        Layout.minimumWidth: 100
                        textRole: "name"
                        valueRole: "id"
                        model: root.ctrl ? root.ctrl.profilesList : []
                        currentIndex: root.ctrl ? root.ctrl.currentProfileIndex : 0
                        onActivated: function(index) {
                            if (!root.ctrl) return
                            var item = model[index]
                            if (item && item.id) {
                                root.ctrl.loadProfileById(item.id)
                            }
                        }
                    }

                    SimButton {
                        text: "Setup Wizard"
                        variant: "outline"
                        onClicked: configWizardDialog.openWizard()
                    }
                }

                Item { Layout.fillWidth: true; Layout.minimumWidth: 6 }

                // Main Navigation Tabs
                RowLayout {
                    spacing: 4

                    Repeater {
                        model: ["Session", "Profiles", "Preflight", "Steam Setup"]
                        delegate: Rectangle {
                            id: tabDelegate
                            width: tabLabel.implicitWidth + 20
                            height: 36
                            radius: 6
                            color: mainStack.currentIndex === index ? "#00b4d8" :
                                   tabMouse.containsMouse ? "#212536" : "transparent"

                            MouseArea {
                                id: tabMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                onClicked: mainStack.currentIndex = index
                            }

                            Text {
                                id: tabLabel
                                anchors.centerIn: parent
                                text: modelData
                                color: mainStack.currentIndex === index ? "#ffffff" :
                                       tabMouse.containsMouse ? "#f1f5f9" : "#94a3b8"
                                font.bold: mainStack.currentIndex === index
                                font.pixelSize: 15
                            }
                        }
                    }
                }
            }
        }

        // View Content Area
        StackLayout {
            id: mainStack
            objectName: "mainStack"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.margins: 16
            currentIndex: 0

            SessionView { id: sessionTab; ctrl: root.ctrl }
            ProfileEditorView { id: profileTab; ctrl: root.ctrl }
            PreflightView { id: preflightTab; ctrl: root.ctrl }
            SetupView { id: setupTab; ctrl: root.ctrl }
        }
    }

    // Modal Dialogs
    CompanionDialog {
        id: companionDialog
        ctrl: root.ctrl
        onAccepted: {
            if (!root.ctrl) return
            var stepData = {
                name: stepName,
                command_executable: executable,
                command_args: (root.ctrl && root.ctrl.splitArguments) ? root.ctrl.splitArguments(args) : (args ? args.trim().split(/\s+/) : []),
                command_cwd: cwd || null,
                readiness_kind: readinessKind,
                readiness_value: readinessKind === "delay" ? (parseFloat(readinessValue) || 0) : (readinessValue || null),
                readiness_timeout: parseFloat(timeout) || 30.0,
                required: required,
                stop_on_end: stopOnEnd,
                existing_path: existingPath || null
            }
            if (isEdit) {
                root.ctrl.updateCompanion(targetList, editIndex, selectedStage, stepData)
            } else {
                root.ctrl.addCompanion(selectedStage, stepData)
            }
        }
    }

    WrapperDialog {
        id: wrapperDialog
        ctrl: root.ctrl
        onAccepted: {
            if (!root.ctrl) return
            var wData = {
                executable: executable,
                args: (root.ctrl && root.ctrl.splitArguments) ? root.ctrl.splitArguments(args) : (args ? args.trim().split(/\s+/) : [])
            }
            if (isEdit) {
                root.ctrl.updateWrapper(editIndex, wData)
            } else {
                root.ctrl.addWrapper(wData)
            }
        }
    }

    TemplateDialog {
        id: templateDialog
        objectName: "templateDialog"
        onAccepted: {
            if (root.ctrl) {
                root.ctrl.applyIracingTemplate(hostsPath, wrapperPath, profileName, enableTradingPaints)
            }
        }
    }

    ReviewBundleDialog {
        id: reviewBundleDialog
        onAccepted: {
            if (root.ctrl) {
                root.ctrl.generateReviewBundle(bundleDir, originalOptions)
            }
        }
    }

    ConfigWizardDialog {
        id: configWizardDialog
        objectName: "configWizardDialog"
    }

    ManagedAppImageDialog { id: managedAppImageDialog }

    IracingUpdaterDialog {
        id: iracingUpdaterDialog
        objectName: "iracingUpdaterDialog"
        ctrl: root.ctrl
    }

    KnownAppsDialog {
        id: knownAppsDialog
    }
}
