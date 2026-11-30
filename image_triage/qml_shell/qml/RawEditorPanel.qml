import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs

Rectangle {
    id: panel
    required property var model
    property string photoPath: ""
    property var capture: null
    property var metadata: ({})
    property bool before: false
    property bool whiteBalancePicking: false
    // The Point Color dropper is armed: the next click on the photo picks a colour (the viewer routes it).
    readonly property bool pointColorPicking: !!model && model.pointColor.picking
    // The Light Depth dropper is armed: the next click on the photo picks the depth under it.
    readonly property bool lightDepthPicking: !!model && model.lightDepthEditor.picking
    signal photoFocusRequested()
    // a video clip's frame is being edited (Viewer.qml): Save… offers the frame as a photo and the clip with its edits
    property bool videoClip: false
    property bool clipCanSave: true
    property bool clipCanSaveFrame: true
    signal clipSaveRequested(string what)          // "frame", "copy" or "clip"
    property string tool: "Adjust"
    readonly property string displaySource: visible && model ? model.preview : ""
    readonly property color surface: theme.s1
    readonly property color raised: theme.s2
    readonly property color line: theme.line
    readonly property color ink: theme.fg
    readonly property color muted: theme.fg2
    readonly property color subtle: theme.fg3
    readonly property color well: theme.base
    readonly property bool editable: !!model && model.loaded && !model.saving
    readonly property var groups: [
        {label: "Light", fields: []},
        {label: "Color", fields: []},
        {label: "Curve", fields: []},
        {label: "Color Mixer", fields: []},
        {label: "Color Grading", fields: []},
        {label: "Effects", fields: []},
        {label: "Detail", fields: []},
        {label: "Optics", fields: []},
        {label: "Lens Blur", fields: []},
        {label: "Calibration", fields: []}
    ]
    color: surface
    clip: true
    Loader {
        id: proofPicker; active: false
        sourceComponent: FileDialog {
            title: "Proof profile"; nameFilters: ["ICC profiles (*.icc *.icm)"]
            Component.onCompleted: open()
            onAccepted: { panel.model.softProof.set("profileFile", decodeURIComponent(String(selectedFile).replace(/^file:\/\/\/?/, Qt.platform.os === "windows" ? "" : "/"))); proofPicker.active = false }
            onRejected: proofPicker.active = false
        }
    }
    Rectangle { width: 1; height: parent.height; color: panel.line }
    function refreshCapture() {
        if (capture) { metadata = capture; return }
        metadata = photoPath && visible ? captureData.get(photoPath) : ({})
        if (photoPath && visible && !metadata.ready && !metadata.failed) captureData.request(photoPath)
    }
    onPhotoPathChanged: refreshCapture()
    onCaptureChanged: refreshCapture()
    onVisibleChanged: {
        if (!visible) { before = false; whiteBalancePicking = false; tool = "Adjust"; if (model) { model.pointColor.setPicking(false); model.lightDepthEditor.setPicking(false) } }
        else refreshCapture()
        if (model) { model.setCropEditing(visible && tool === "Crop"); model.setSourceView(visible && sourceTool) }
    }
    Connections { target: captureData; function onReady(path) { if (path === panel.photoPath) panel.refreshCapture() } }
    // The straighten slider is being dragged: the finished picture is shown instead of the frame with the rectangle, to level it by eye.
    property bool straightening: false
    // The masks, retouching and red eye are drawn on the picture as the camera recorded it, so those tools show it not turned.
    readonly property bool sourceTool: ["Mask", "Remove", "Red Eye"].indexOf(tool) >= 0
    onStraighteningChanged: if (model) model.setCropEditing(visible && tool === "Crop" && !straightening)
    onSourceToolChanged: if (model) model.setSourceView(visible && sourceTool)
    onToolChanged: {
        straightening = false
        if (model) model.setCropEditing(visible && tool === "Crop")
        whiteBalancePicking = false
        if (scroll.contentItem) scroll.contentItem.contentY = 0
    }

    component Copy: Text {
        color: panel.ink
        font.pixelSize: 13
        renderType: Text.NativeRendering
    }
    component Action: Button {
        id: action
        property string glyph: ""
        property bool primary: false
        property bool quiet: true
        property bool selected: false
        property bool pending: false
        implicitWidth: glyph ? 32 : Math.ceil(contentItem.implicitWidth) + 22
        implicitHeight: 35
        padding: 0
        hoverEnabled: true
        contentItem: Item {
            implicitWidth: action.glyph ? 16 : caption.implicitWidth
            Copy {
                id: caption
                visible: !action.glyph
                anchors.centerIn: parent; text: action.text
                color: action.primary ? theme.onAccent : action.selected ? theme.accentFg : panel.ink
                font.weight: action.primary ? Font.DemiBold : Font.Normal
            }
            Icon { visible: !!action.glyph; anchors.centerIn: parent; size: 16; path: action.glyph; color: panel.ink }
        }
        background: Rectangle {
            radius: 8
            color: action.selected ? Qt.alpha(theme.accent, 0.22) : action.primary ? theme.accent : action.hovered ? theme.s3 : action.quiet ? "transparent" : panel.raised
            border.color: action.selected ? Qt.alpha(theme.accent, 0.5) : action.primary ? theme.accent : panel.line
        }
        opacity: enabled || pending ? 1 : 0.35
        Accessible.name: text
    }
    component Field: Item {
        id: field
        property string label: ""
        property string key: label.toLowerCase()
        readonly property var bounds: ({
            "exposure": [-5, 5, 0.05, 0],
            "grain": [0, 100, 1, 0], "glow": [0, 100, 1, 0],
            "sharpening": [0, 150, 1, 0], "radius": [0, 3, 0.1, 1],
            "noise reduction": [0, 100, 1, 0], "color noise": [0, 100, 1, 0],
            "defringe": [0, 100, 1, 0], "blur amount": [0, 100, 1, 0],
            "focus range": [0, 100, 1, 50], "size": [4, 100, 1, 28],
            "opacity": [0, 100, 1, 100], "pupil size": [0, 100, 1, 50],
            "darken": [0, 100, 1, 50], "amount": [0, 100, 1, 100],
            "scale": [50, 150, 1, 100]
        })[key] || [-100, 100, 1, 0]
        property real low: bounds[0]
        property real high: bounds[1]
        property real step: bounds[2]
        property real initialValue: bounds[3]
        readonly property bool wired: !!panel.model && panel.model.values[key] !== undefined
        width: parent.width; height: 28
        Copy { x: 0; anchors.verticalCenter: parent.verticalCenter; text: field.label; font.pixelSize: 12 }
        Slider {
            id: slider
            objectName: "rawSlider_" + field.key
            x: 89; width: Math.max(20, parent.width - 145); height: 28; padding: 0
            enabled: panel.editable && field.wired
            from: field.low; to: field.high; stepSize: field.step
            value: field.wired ? panel.model.values[field.key] : field.initialValue
            onPressedChanged: if (!pressed && enabled) { panel.before = false; panel.model.adjust(field.key, value) }
            onMoved: if (!pressed && enabled) { panel.before = false; panel.model.adjust(field.key, value) }
            background: Rectangle { y: 12.5; width: parent.width; height: 3; radius: 1.5; color: theme.s3 }
            handle: Rectangle {
                x: slider.visualPosition * (slider.width - width)
                y: 9; width: 10; height: 10; radius: 5
                color: slider.hovered ? Qt.lighter(theme.accentFg, 1.12) : theme.accentFg
            }
        }
        Rectangle {
            anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
            width: 49; height: 21; radius: 4; color: panel.well
            Copy {
                anchors.right: parent.right; anchors.rightMargin: 4; anchors.verticalCenter: parent.verticalCenter
                font.pixelSize: 12; color: panel.muted
                text: field.key === "exposure" ? (slider.value >= 0 ? "+" : "") + slider.value.toFixed(2) : slider.value.toFixed(0)
            }
        }
        HoverHandler { id: fieldHover }
        ToolTip.visible: !wired && fieldHover.hovered
        ToolTip.text: "This adjustment is not connected yet."
        ToolTip.delay: 500
    }
    component Section: RawAdjustmentSection {}
    // A choice the renderer has no setting for yet (the RAW profile): shown as unavailable, as the Technical panel's are, never as a
    // live control that does nothing.
    component Choice: Row {
        id: choice
        property string label: ""
        property var choices: []
        width: parent.width; height: 35; spacing: label ? 8 : 0
        Copy { id: choiceLabel; anchors.verticalCenter: parent.verticalCenter; text: parent.label; color: Qt.alpha(theme.fg3, 0.7) }
        ComboBox {
            objectName: "rawUnavailableChoice"
            model: parent.choices
            enabled: false
            width: Math.min(160, choice.width - choiceLabel.implicitWidth - (choice.label ? choice.spacing : 0)); height: 30
            font.pixelSize: 12
            contentItem: Copy { text: parent.displayText; leftPadding: 11; rightPadding: 22; verticalAlignment: Text.AlignVCenter; color: Qt.alpha(theme.fg3, 0.7) }
            indicator: Icon { x: parent.width - 20; anchors.verticalCenter: parent.verticalCenter; size: 12; path: "m6 9 6 6 6-6"; color: Qt.alpha(theme.fg3, 0.45) }
            background: Rectangle { color: "transparent"; radius: 8; border.color: Qt.alpha(theme.fg3, 0.3) }
            Accessible.name: (choice.label || "RAW profile") + ", unavailable"
        }
        HoverHandler { id: choiceHover }
        ToolTip.text: "Not available yet."
        ToolTip.visible: choiceHover.hovered
        ToolTip.delay: 500
    }
    component Check: Row {
        property string label: ""
        property bool checked: false
        width: parent.width; height: 28; topPadding: 9; spacing: 7
        Rectangle { width: 12; height: 12; anchors.verticalCenter: parent.verticalCenter; radius: 2; color: parent.checked ? theme.accent : panel.raised; border.color: panel.subtle
            Copy { anchors.centerIn: parent; text: "\u2713"; color: panel.well; font.pixelSize: 11; visible: parent.parent.checked }
        }
        Copy { text: parent.label; color: panel.muted; anchors.verticalCenter: parent.verticalCenter }
    }
    component PageTitle: Copy {
        width: parent.width; height: 29.03
        font.pixelSize: 15; font.weight: Font.Bold
    }
    component Pending: Copy {
        width: parent.width
        topPadding: 10; bottomPadding: 10
        text: "This tool is not available yet."
        font.pixelSize: 11; color: panel.subtle
        wrapMode: Text.WordWrap
    }

    Item {
        id: header
        objectName: "rawEditorHeader"
        x: 1; width: parent.width - 1; height: 161.78
        Item {
            x: 14; y: 13; width: parent.width - 28; height: 35
            Copy { text: "Adjustments"; font.pixelSize: 15; font.weight: Font.Bold; anchors.verticalCenter: parent.verticalCenter }
            Row {
                anchors.right: parent.right; spacing: 8
                Action {
                    id: proofButton
                    objectName: "rawSoftProof"; text: "Proof"
                    selected: !!panel.model && panel.model.softProof.enabled
                    enabled: !!panel.model && panel.model.loaded
                    onClicked: proofMenu.opened ? proofMenu.close() : proofMenu.open()
                    ToolTip.text: "Soft proof: see the photo as it will print or export"; ToolTip.visible: hovered
                    Popover {
                        id: proofMenu; objectName: "rawSoftProofMenu"; placement: 2; minWidth: 268
                        readonly property var sp: panel.model ? panel.model.softProof : null
                        Item {
                            width: 268; height: 34
                            Copy { x: 6; anchors.verticalCenter: parent.verticalCenter; text: "Soft proof"; color: theme.fg; font.weight: Font.DemiBold }
                            SSwitch { objectName: "rawSoftProofOn"; x: parent.width - width - 6; anchors.verticalCenter: parent.verticalCenter
                                      checked: !!proofMenu.sp && proofMenu.sp.enabled; onToggled: (v) => proofMenu.sp.set("enabled", v) }
                        }
                        Column {
                            x: 6; width: 256; spacing: 6; bottomPadding: 6
                            Copy { text: "Profile" }
                            SSelect { objectName: "rawSoftProofProfile"; width: parent.width; menuMax: 260
                                      options: proofMenu.sp ? proofMenu.sp.options("profile") : []
                                      current: { void (proofMenu.sp && proofMenu.sp.revision); return proofMenu.sp ? proofMenu.sp.get("profile") : "" }
                                      onPicked: (v) => proofMenu.sp.set("profile", v) }
                            Row {
                                visible: { void (proofMenu.sp && proofMenu.sp.revision); return !!proofMenu.sp && proofMenu.sp.get("profile") === "file" } spacing: 6
                                FInput { id: proofFile; width: 256 - 6 - 78; placeholder: "Profile file (.icc)"
                                         text: { void (proofMenu.sp && proofMenu.sp.revision); return proofMenu.sp ? proofMenu.sp.get("profileFile") : "" }
                                         onEdited: (t) => proofMenu.sp.set("profileFile", t) }
                                SButton { text: "Browse…"; variant: "ghost"; h: 32; hpad: 10; radius: 10; width: 78; onClicked: proofPicker.active = true }
                            }
                            Copy { text: "Rendering intent" }
                            SSelect { width: parent.width; menuMax: 200
                                      options: proofMenu.sp ? proofMenu.sp.options("intent") : []
                                      current: { void (proofMenu.sp && proofMenu.sp.revision); return proofMenu.sp ? proofMenu.sp.get("intent") : "" }
                                      onPicked: (v) => proofMenu.sp.set("intent", v) }
                            Repeater {
                                model: [["bpc", "Black point compensation"], ["paper", "Simulate paper and ink"], ["gamut", "Gamut warning"]]
                                delegate: Item {
                                    required property var modelData
                                    width: 256; height: 30
                                    Copy { anchors.verticalCenter: parent.verticalCenter; text: modelData[1] }
                                    SSwitch { objectName: "rawSoftProof_" + modelData[0]; x: parent.width - width; anchors.verticalCenter: parent.verticalCenter
                                              checked: { void (proofMenu.sp && proofMenu.sp.revision); return !!proofMenu.sp && proofMenu.sp.get(modelData[0]) }
                                              onToggled: (v) => proofMenu.sp.set(modelData[0], v) }
                                }
                            }
                            Copy { visible: !!proofMenu.sp && proofMenu.sp.problem !== ""; width: parent.width; wrapMode: Text.WordWrap
                                   text: proofMenu.sp ? proofMenu.sp.problem : ""; color: theme.rej; font.pixelSize: 11 }
                            Copy { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: panel.subtle
                                   text: "Only the picture on screen is proofed; the edit and exports are unchanged." }
                        }
                    }
                }
                Action {
                    objectName: "rawUndo"; text: "Undo"; width: 32; height: 32
                    glyph: "M8 5l-5 5 5 5m-5-5h12a5 5 0 0 1 0 10"
                    enabled: !!panel.model && panel.model.canUndo
                    onClicked: { panel.before = false; panel.model.undo() }
                    ToolTip.text: text; ToolTip.visible: hovered
                }
                Action {
                    objectName: "rawRedo"; text: "Redo"; width: 32; height: 32
                    glyph: "m16 5 5 5-5 5m5-5H9a5 5 0 0 0 0 10"
                    enabled: !!panel.model && panel.model.canRedo
                    onClicked: { panel.before = false; panel.model.redo() }
                    ToolTip.text: text; ToolTip.visible: hovered
                }
                Action {
                    objectName: "rawReset"; text: "Reset"
                    enabled: panel.editable
                    onClicked: { panel.before = false; panel.model.reset() }
                }
            }
        }
        Rectangle {
            x: 14; y: 55; width: parent.width - 28; height: 77; radius: 7
            color: theme.base; border.color: panel.line
            Histogram {
                objectName: "rawHistogram"
                anchors.fill: parent; anchors.margins: 1; three: true; scopeStyle: true
                service: panel.model ? panel.model.histograms : null
                path: panel.visible && panel.model ? (panel.before ? panel.model.baselinePath : panel.model.histogramPath) : ""
            }
        }
        Item {
            x: 14; y: 138; width: parent.width - 28; height: 16
            readonly property real gap: Math.max(0, (width - isoText.width - focalText.width - apertureText.width - shutterText.width) / 3)
            Copy {
                id: isoText
                text: panel.metadata.ready ? panel.metadata.iso || "\u2014" : "\u2014"
                color: panel.muted; font.pixelSize: 11
            }
            Copy {
                id: focalText; x: isoText.width + parent.gap
                text: panel.metadata.ready ? panel.metadata.focal || "\u2014" : "\u2014"
                color: panel.muted; font.pixelSize: 11
            }
            Copy {
                id: apertureText; x: focalText.x + focalText.width + parent.gap
                text: panel.metadata.ready ? panel.metadata.aperture || "\u2014" : "\u2014"
                color: panel.muted; font.pixelSize: 11
            }
            Copy {
                id: shutterText; anchors.right: parent.right
                text: panel.metadata.ready ? panel.metadata.shutter || "\u2014" : "\u2014"
                color: panel.muted; font.pixelSize: 11
            }
        }
    }
    Row {
        id: tools
        objectName: "rawToolRow"
        x: 8; y: header.height; width: parent.width - 15; height: 59.05; spacing: 1
        Repeater {
            model: [
                {label: "Adjust", path: "M4 6h16M4 12h16M4 18h16M8 4v4m8 2v4m-6 2v4"},
                {label: "Crop", path: "M7 3v14h14M3 7h14v14"},
                {label: "Mask", path: "M12 3a9 9 0 1 0 0 18 9 9 0 1 0 0-18m0 0v18"},
                {label: "Remove", path: "m4 15 9-10a2 2 0 0 1 3 0l4 4a2 2 0 0 1 0 3l-7 8H8zM8 11l8 7"},
                {label: "Creative", path: "M12 3l2 5 5 .5-3.8 3.4L16.4 17 12 14.2 7.6 17l1.2-5.1L5 8.5 10 8z"},
                {label: "Red Eye", path: "M2 12s4-6 10-6 10 6 10 6-4 6-10 6S2 12 2 12zm10-3a3 3 0 1 0 0 6 3 3 0 0 0 0-6z"},
                {label: "Presets", path: "m12 2 2.6 6.4L21 11l-6.4 2.6L12 20l-2.6-6.4L3 11l6.4-2.6z"},
                {label: "History", path: "M4 12a8 8 0 1 1 2 5m-2-5V5m0 7h6m2-5v5l3 2"}
            ]
            delegate: Rectangle {
                id: tab
                required property var modelData
                objectName: "rawTool_" + modelData.label
                y: 5; width: (tools.width - 6) / 8; height: 46; radius: 8
                color: panel.tool === modelData.label ? Qt.alpha(theme.accent, 0.22) : tabHover.hovered ? panel.raised : "transparent"
                border.color: panel.tool === modelData.label ? Qt.alpha(theme.accent, 0.5) : "transparent"
                Icon { anchors.horizontalCenter: parent.horizontalCenter; y: 7; size: 15; path: tab.modelData.path; color: panel.tool === tab.modelData.label ? theme.accentFg : panel.muted }
                Copy { y: 25; width: parent.width; text: tab.modelData.label; horizontalAlignment: Text.AlignHCenter; font.pixelSize: 9; color: panel.tool === tab.modelData.label ? theme.accentFg : panel.muted }
                HoverHandler { id: tabHover; cursorShape: Qt.PointingHandCursor }
                TapHandler { onTapped: panel.tool = tab.modelData.label }
                Accessible.role: Accessible.Button; Accessible.name: modelData.label
                Accessible.onPressAction: panel.tool = modelData.label
            }
        }
    }
    Rectangle { x: 1; y: tools.y + tools.height - 1; width: parent.width - 1; height: 1; color: panel.line }
    ScrollView {
        id: scroll
        objectName: "rawEditorScroll"
        x: 1; y: tools.y + tools.height
        width: parent.width - 1; height: footer.y - y
        clip: true
        contentWidth: availableWidth
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ScrollBar.vertical.policy: ScrollBar.AlwaysOn
        ScrollBar.vertical.contentItem: Rectangle { implicitWidth: 4; radius: 2; color: theme.fg3; opacity: parent.active ? 1 : 0.5 }
        Column {
            width: scroll.availableWidth - 10
            Column {
                visible: panel.tool === "Adjust"; width: parent.width
                Item {
                    width: parent.width; height: 52
                    Copy { x: 13; text: "RAW PROFILE"; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 1.2; color: panel.muted }
                    Choice { x: parent.width - 127; width: 114; anchors.verticalCenter: parent.verticalCenter; choices: ["Embedded", "Neutral", "Vivid", "Monochrome"] }
                    Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: panel.line }
                }
                Repeater {
                    model: panel.groups
                    delegate: Section {
                        required property var modelData
                        title: modelData.label
                        expanded: title === "Light" || title === "Color"
                        Loader {
                            id: basicLoader
                            width: parent.width
                            active: parent.parent.expanded && ["Light", "Color", "Effects"].indexOf(parent.parent.title) >= 0
                            visible: active
                            sourceComponent: RawBasicAdjustments {
                                model: panel.model; section: basicLoader.parent.parent.title
                                picking: panel.whiteBalancePicking
                                onPickerToggled: {
                                    panel.before = false
                                    panel.whiteBalancePicking = !panel.whiteBalancePicking
                                    panel.photoFocusRequested()
                                }
                            }
                        }
                        Loader {
                            id: technicalLoader
                            width: parent.width
                            active: parent.parent.expanded && ["Detail", "Optics", "Lens Blur", "Calibration"].indexOf(parent.parent.title) >= 0
                            visible: active
                            sourceComponent: RawTechnicalAdjustments { model: panel.model; section: technicalLoader.parent.parent.title }
                        }
                        Loader {
                            width: parent.width
                            active: parent.parent.expanded && parent.parent.title === "Curve"
                            visible: active
                            sourceComponent: RawCurve { model: panel.model }
                        }
                        Loader {
                            width: parent.width
                            active: parent.parent.expanded && parent.parent.title === "Color Mixer"
                            visible: active
                            sourceComponent: RawColorMixer { model: panel.model }
                        }
                        Loader {
                            width: parent.width
                            active: parent.parent.expanded && parent.parent.title === "Color Grading"
                            visible: active
                            sourceComponent: RawColorGrading { model: panel.model }
                        }
                        Repeater { model: modelData.fields; delegate: Field { required property string modelData; label: modelData } }
                    }
                }
            }
            Column {
                visible: panel.tool === "Crop"; x: 13; width: parent.width - 26; topPadding: 12
                PageTitle { text: "Crop & Expand" }
                Copy { width: parent.width; text: "Drag on the photo to draw a crop. Hold Ctrl for a free crop. Drag inside to move it, or drag a corner to resize."; wrapMode: Text.WordWrap; color: panel.muted; font.pixelSize: 12; bottomPadding: 12 }
                SSelect { objectName: "rawCropRatio"; width: parent.width; options: ["Original", "Free", "1:1", "4:5", "3:2", "16:9"].map(function (v) { return {label: v, value: v} }); current: panel.model.values.hostCrop.ratio; enabled: panel.editable; onPicked: (value) => panel.model.setCropRatio(value) }
                Action { text: "Reset crop"; enabled: panel.editable; onClicked: panel.model.resetCrop() }
                RawColorSlider {
                    objectName: "rawCropAngle"
                    width: parent.width; controlHeight: 34
                    label: "Straighten"; from: -45; to: 45; step: 0.1; decimals: 1
                    enabled: panel.editable
                    value: panel.model.cropAngle
                    onCommitted: (next) => panel.model.setCropAngle(next)
                    // While it is dragged the finished picture is shown, with a grid, instead of the frame and its rectangle.
                    editModel: panel.model
                    onPressedChanged: panel.straightening = pressed
                }
                Grid {
                    width: parent.width; columns: 2; spacing: 6
                    Action { objectName: "rawCropRotateLeft"; text: "\u21b6 Rotate left"; quiet: false; width: (parent.width - 6) / 2; enabled: panel.editable; onClicked: panel.model.rotateCrop(-1) }
                    Action { objectName: "rawCropRotateRight"; text: "\u21b7 Rotate right"; quiet: false; width: (parent.width - 6) / 2; enabled: panel.editable; onClicked: panel.model.rotateCrop(1) }
                    Action { objectName: "rawCropFlipH"; text: "Flip horizontal"; quiet: false; width: (parent.width - 6) / 2; enabled: panel.editable; onClicked: panel.model.flipCrop(true) }
                    Action { objectName: "rawCropFlipV"; text: "Flip vertical"; quiet: false; width: (parent.width - 6) / 2; enabled: panel.editable; onClicked: panel.model.flipCrop(false) }
                }
                Copy { width: parent.width; topPadding: 6; text: "Straightening keeps the largest upright picture of the same shape inside the crop. Masks, retouching and red eye are placed on the picture before it is turned."; wrapMode: Text.WordWrap; color: panel.subtle; font.pixelSize: 11 }
                Section {
                    objectName: "rawTransform"
                    inset: 0; topPadding: 8
                    title: "Transform"; expanded: true
                    Copy { width: parent.width; text: "Correct converging lines: Vertical for buildings, Horizontal for walls seen at an angle."; wrapMode: Text.WordWrap; color: panel.muted; font.pixelSize: 12; bottomPadding: 6 }
                    Copy { text: "Upright"; color: panel.ink; bottomPadding: 4 }
                    SSelect {
                        objectName: "rawUpright"; width: parent.width; enabled: panel.editable
                        options: [{label: "Off", value: "off"}, {label: "Auto", value: "auto"}, {label: "Level", value: "level"},
                                  {label: "Vertical", value: "vertical"}, {label: "Full", value: "full"}, {label: "Guided", value: "guided"}]
                        current: panel.model.values.hostCrop.upright || "off"
                        onPicked: (value) => panel.model.setUpright(value)
                    }
                    Item {
                        visible: panel.model.values.hostCrop.upright === "guided"
                        width: parent.width; height: visible ? guideHint.implicitHeight + 34 : 0
                        Copy { id: guideHint; width: parent.width; topPadding: 6; wrapMode: Text.WordWrap; color: panel.muted; font.pixelSize: 12
                               text: "Drag along two to four lines in the photo that should be vertical or horizontal. " + panel.model.uprightGuides.length + " of 4 drawn." }
                        Action { objectName: "rawClearGuides"; anchors.bottom: parent.bottom; text: "Clear guides"; enabled: panel.editable && panel.model.uprightGuides.length > 0; onClicked: panel.model.clearGuides() }
                    }
                    Repeater {
                        model: [["vertical", "Vertical", -100, 100], ["horizontal", "Horizontal", -100, 100], ["aspect", "Aspect", -100, 100],
                                ["scale", "Scale", 50, 150], ["offsetX", "Offset X", -100, 100], ["offsetY", "Offset Y", -100, 100]]
                        delegate: RawColorSlider {
                            required property var modelData
                            objectName: "rawTransform_" + modelData[0]
                            width: parent.width; controlHeight: 34
                            label: modelData[1]; from: modelData[2]; to: modelData[3]
                            enabled: panel.editable
                            value: panel.model.values.hostCrop[modelData[0]] === undefined ? (modelData[0] === "scale" ? 100 : 0) : panel.model.values.hostCrop[modelData[0]]
                            onCommitted: (next) => panel.model.setTransform(modelData[0], next)
                            editModel: panel.model
                            // as with Straighten: the finished picture, with a grid, while the slider is held
                            onPressedChanged: panel.straightening = pressed
                        }
                    }
                    Item {
                        width: parent.width; height: 32
                        Copy { anchors.verticalCenter: parent.verticalCenter; text: "Constrain crop"; color: panel.ink }
                        SSwitch { objectName: "rawTransformConstrain"; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                  checked: panel.model.values.hostCrop.constrain !== false; onToggled: (v) => panel.model.setTransform("constrain", v ? 1 : 0) }
                    }
                    Action { objectName: "rawTransformReset"; text: "Reset transform"; enabled: panel.editable; onClicked: panel.model.resetTransform() }
                }
                Section {
                    inset: 0; topPadding: 8; title: "Anamorphic"; Field { label: "Squeeze" } }
                Section {
                    inset: 0; topPadding: 8; title: "Generative Expand"; Pending {} }
                Section {
                    inset: 0; topPadding: 8; title: "Trim"; Pending {} }
                Copy { width: parent.width; text: "Crop, straighten, rotate, flip and transform are ready. Expansion is not available yet."; wrapMode: Text.WordWrap; color: panel.subtle; font.pixelSize: 11; topPadding: 12 }
            }
            Copy {
                objectName: "rawSourceViewNote"
                visible: panel.sourceTool && !!panel.model && panel.model.cropTurned
                x: 13; width: parent.width - 26; topPadding: 10
                text: "Shown before rotation, flip and straightening while this tool is open."
                wrapMode: Text.WordWrap; color: panel.subtle; font.pixelSize: 11
            }
            RawMaskPanel {
                objectName: "rawMaskPanel"
                visible: panel.tool === "Mask"; x: 13; width: parent.width-26; topPadding: 12
                model: panel.model.maskEditor; raw: panel.model
            }
            RawRetouchPanel {
                objectName: "rawRetouchPanel"
                visible: panel.tool === "Remove"; x: 13; width: parent.width-26; topPadding: 12
                model: panel.model.retouchEditor; raw: panel.model
            }
            // Creative tools: collapsible sections in the Adjust tab's own style (a tool's body is only built while it is open).
            Section {
                id: lightDepthPage
                objectName: "rawLightDepthPage"
                visible: panel.tool === "Creative"; title: "Light Depth"
                Loader {
                    width: parent.width
                    active: lightDepthPage.expanded
                    visible: active
                    sourceComponent: RawLightDepth { model: panel.model.lightDepthEditor; raw: panel.model }
                }
            }
            Section {
                id: atmospherePage
                objectName: "rawAtmospherePage"
                visible: panel.tool === "Creative"; title: "Atmosphere"
                Loader {
                    width: parent.width
                    active: atmospherePage.expanded
                    visible: active
                    sourceComponent: RawAtmosphere { model: panel.model.atmosphereEditor; raw: panel.model }
                }
            }
            Section {
                id: bokehPage
                objectName: "rawBokehPage"
                visible: panel.tool === "Creative"; title: "Bokeh"
                Loader {
                    width: parent.width
                    active: bokehPage.expanded
                    visible: active
                    sourceComponent: RawBokeh { model: panel.model.bokehEditor; raw: panel.model }
                }
            }
            Section {
                id: skyPage
                objectName: "rawSkyPage"
                visible: panel.tool === "Creative"; title: "Sky Replacement"
                Loader {
                    width: parent.width
                    active: skyPage.expanded
                    visible: active
                    sourceComponent: RawSkyPanel { objectName: "rawSkyPanel"; model: panel.model.skyEditor; raw: panel.model }
                }
            }
            RawRedEyePanel {
                objectName: "rawRedEyePanel"
                visible: panel.tool === "Red Eye"; x: 13; width: parent.width-26; topPadding: 12
                model: panel.model.redEyeEditor; raw: panel.model
            }
            Column {
                id: presetsPage
                objectName: "rawPresetsPage"
                visible: panel.tool === "Presets"; x: 13; width: parent.width - 26; topPadding: 12; spacing: 6
                PageTitle { text: "Presets" }
                Copy { width: parent.width; text: "Move a look between photos. Masks, retouching, red eye, crop and Light Depth stay with each photo."; wrapMode: Text.WordWrap; color: panel.muted; font.pixelSize: 12; bottomPadding: 6 }
                Row {
                    width: parent.width; spacing: 6
                    Action { objectName: "rawCopySettings"; text: "Copy settings"; quiet: false; width: (parent.width - 6) / 2; enabled: panel.editable; onClicked: panel.model.copySettings() }
                    Action { objectName: "rawPasteSettings"; text: "Paste settings"; quiet: false; width: (parent.width - 6) / 2; enabled: !!panel.model && panel.model.canPaste; onClicked: { panel.before = false; panel.model.pasteSettings() } }
                }
                Column {
                    id: syncBox
                    objectName: "rawSyncBox"
                    width: parent.width; spacing: 6; topPadding: 8
                    // The photos picked in the grid, other than the one open here.
                    readonly property var picked: {
                        photos.picked; photos.revision      // follows the selection and the list
                        var rows = photos.selectionRows(-1), out = []
                        for (var i = 0; i < rows.length; ++i) { var d = photos.get(rows[i]); if (d && d.path) out.push(d.path) }
                        return out
                    }
                    readonly property int count: { panel.photoPath; return panel.model ? panel.model.sync.eligible(picked) : 0 }
                    Action {
                        objectName: "rawSyncSettings"; quiet: false; width: parent.width
                        text: panel.model && panel.model.sync.running ? "Stop" : syncBox.count > 0 ? "Apply to " + syncBox.count + " selected RAW photo" + (syncBox.count === 1 ? "" : "s") : "Apply to selected photos"
                        enabled: !!panel.model && (panel.model.sync.running || (panel.editable && syncBox.count > 0))
                        onClicked: panel.model.sync.running ? panel.model.sync.cancel() : panel.model.sync.start(syncBox.picked)
                    }
                    Copy {
                        objectName: "rawSyncStatus"
                        width: parent.width; wrapMode: Text.WordWrap; color: panel.subtle; font.pixelSize: 11
                        text: !panel.model ? "" : panel.model.sync.running ? (panel.model.sync.done + 1) + " of " + panel.model.sync.total + (panel.model.sync.current ? " \u00b7 " + panel.model.sync.current : "")
                            : panel.model.sync.summary || (syncBox.count > 0 ? "Each photo is developed and saved with this look and keeps its own masks, retouching and crop." : "Select other RAW photos in the grid to give them this look.")
                    }
                }
                Copy { text: "SAVED PRESETS"; topPadding: 12; font.pixelSize: 10; font.weight: Font.Bold; font.letterSpacing: 1.2; color: panel.muted }
                Row {
                    width: parent.width; spacing: 6
                    FInput {
                        id: presetName
                        objectName: "rawPresetName"
                        width: parent.width - savePreset.width - 6
                        placeholder: "Name for the current settings"
                        onEdited: (value) => text = value
                        input.maximumLength: 64
                        input.onAccepted: savePreset.clicked()
                    }
                    Action {
                        id: savePreset
                        objectName: "rawSavePreset"; text: "Save"; quiet: false; height: 34
                        enabled: panel.editable && presetName.text.trim() !== ""
                        onClicked: { panel.model.savePreset(presetName.text); if (!panel.model.error) presetName.text = "" }
                    }
                }
                Copy {
                    visible: !!panel.model && panel.model.presets.length === 0
                    width: parent.width; wrapMode: Text.WordWrap; topPadding: 6
                    text: "No presets yet. Adjust a photo, name the look above and save it."
                    color: panel.subtle; font.pixelSize: 11
                }
                Repeater {
                    model: panel.model ? panel.model.presets : []
                    delegate: Row {
                        id: presetRow
                        required property string modelData
                        width: presetsPage.width; spacing: 6
                        Action {
                            objectName: "rawPreset_" + presetRow.modelData
                            text: presetRow.modelData; width: parent.width - 38; quiet: false
                            enabled: panel.editable
                            onClicked: { panel.before = false; panel.model.applyPreset(presetRow.modelData) }
                            ToolTip.text: "Apply \u201c" + presetRow.modelData + "\u201d"; ToolTip.visible: hovered; ToolTip.delay: 600
                        }
                        Action {
                            text: "Delete preset " + presetRow.modelData; width: 32
                            glyph: "M5 7h14M10 7V5h4v2m-7 0 1 12h8l1-12"
                            onClicked: panel.model.deletePreset(presetRow.modelData)
                            ToolTip.text: "Delete this preset"; ToolTip.visible: hovered; ToolTip.delay: 600
                        }
                    }
                }
            }
            Column {
                visible: panel.tool === "History"; x: 13; width: parent.width - 16; topPadding: 12
                PageTitle { text: "History" }
                Copy { width: parent.width; text: "Return to a previous adjustment on this photo."; color: panel.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; bottomPadding: 10 }
                Action { text: "Current state"; selected: true; width: parent.width }
                Repeater {
                    model: panel.model ? panel.model.history : []
                    delegate: Action {
                        required property string modelData
                        required property int index
                        text: "Before " + modelData; width: parent.width
                        enabled: panel.editable
                        onClicked: { panel.before = false; panel.model.restoreHistory(index) }
                    }
                }
            }
        }
    }
    Rectangle {
        id: footer
        objectName: "rawEditorFooter"
        x: 1; width: parent.width - 1; height: 55.84
        anchors.bottom: parent.bottom
        color: panel.surface
        Rectangle { width: parent.width; height: 1; color: panel.line }
        Copy {
            x: 10; width: Math.max(0, actions.x - 17)
            anchors.verticalCenter: parent.verticalCenter
            font.pixelSize: 11; color: panel.model && panel.model.error ? theme.rej : panel.subtle
            text: !panel.model ? "" : panel.model.error || panel.model.notice || (panel.model.saving ? "Saving edits\u2026" : panel.model.detailPending ? "Refining full-resolution detail\u2026" : panel.model.busy ? "Rendering preview\u2026" : panel.model.autoSaving ? "Saving edits in the background\u2026" : panel.model.dirty ? "Edited \u00b7 saved when you leave the photo" : "Saved")
            elide: Text.ElideRight
            HoverHandler { id: statusHover }
            ToolTip.text: text; ToolTip.visible: statusHover.hovered
        }
        Row {
            id: actions
            anchors.right: parent.right; anchors.rightMargin: 10
            anchors.verticalCenter: parent.verticalCenter; spacing: 7
            Action { text: "Cancel"; enabled: !!panel.model && !panel.model.saving; onClicked: panel.model.cancel() }
            // Save: a new file with the edits applied (Batch Export for this photo), anywhere; the edit itself is kept as always
            // a video clip's frame: Save… is a menu (the frame as a photo, or the clip with its edits), which the viewer carries out
            Action { id: saveAction; objectName: "rawSaveCopy"; text: "Save…"; enabled: panel.editable
                     onClicked: {
                         if (panel.videoClip) { panel.model.commit(); clipSaveMenu.open(); return }
                         var path = panel.model.photoPath; panel.model.commit(); UiState.quickOnly = path; UiState.quickExportOpen = true
                     }
                     Popover {
                         id: clipSaveMenu; objectName: "rawClipSaveMenu"; placement: 0; minWidth: 210
                         x: saveAction.width - width
                         PopItem { objectName: "rawClipSaveFrame"; label: "Save frame as photo"; enabled: panel.clipCanSaveFrame
                                   onClicked: { clipSaveMenu.close(); panel.clipSaveRequested("frame") } }
                         PopItem { objectName: "rawClipSaveCopy"; label: "Save clip as copy"; enabled: panel.clipCanSave
                                   onClicked: { clipSaveMenu.close(); panel.clipSaveRequested("copy") } }
                         PopItem { objectName: "rawClipSaveInPlace"; label: "Save clip"; enabled: panel.clipCanSave
                                   onClicked: { clipSaveMenu.close(); panel.clipSaveRequested("clip") } }
                     } }
            Action { text: "Done"; primary: true; enabled: panel.editable; onClicked: panel.model.done() }
        }
    }
}
