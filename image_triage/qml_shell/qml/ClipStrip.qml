import QtQuick

// Frames mode's strip: the viewer's filmstrip turned into the whole clip (Viewer.qml shows it in place of the files while a clip is
// being trimmed). Frames from end to end, the part kept between two amber handles, the playhead, keyframe marks and a time ruler.
//
// Drag a handle to move In or Out; the stage shows the frame under it. Hold a handle still for a moment and the strip zooms to single
// frames around it: each tile one frame with its number, a drag moves the handle a frame at a time, and letting go zooms back out.
// A click or a drag anywhere else on the frames moves the playhead. In and Out are whole frames: In is the first frame kept, Out the
// end of the last (the clip's length when nothing is cut from the end).
Item {
    id: cs
    objectName: "clipStrip"

    property var view                          // the viewer: its colours
    property string path: ""
    property real duration: 0                  // ms
    property real fps: 30
    property real aspect: 16 / 9
    property real position: 0                  // the playhead, ms
    property var keyframes: []                 // ms
    property real trimIn: 0                    // ms, the first frame kept
    property real trimOut: duration            // ms, the end of the last frame kept
    property string table: ""                  // the clip's look as a color table (clips.lookTable): drawn on every frame shown
    property var editedFrames: []              // ms of the frames edited on their own: marked on the strip

    signal seekRequested(real ms)
    signal scrubStarted()
    signal scrubEnded()
    signal trimMoved(real inMs, real outMs)
    signal filesRequested()

    readonly property color amber: "#f2b33d"
    readonly property real frameMs: 1000 / Math.max(1, fps)
    readonly property int frameCount: Math.max(1, Math.round(duration / frameMs))
    function frameOf(ms) { return Math.max(0, Math.min(frameCount - 1, Math.floor(ms / frameMs + 0.001))) }
    function timeOf(f) { return f >= frameCount ? duration : Math.max(0, f * frameMs) }
    readonly property int inFrame: frameOf(trimIn)
    readonly property int outFrame: trimOut >= duration - 0.5 ? frameCount : Math.max(inFrame + 1, Math.round(trimOut / frameMs))

    // "in" or "out" while a handle is held still: the strip shows single frames
    property string holding: ""
    readonly property bool zoomedIn: holding !== ""
    property int zoomStart: 0                  // the first frame the zoomed strip shows
    readonly property int heldFrame: holding === "in" ? inFrame : outFrame - 1

    // layout: a label row, the frames, the ruler (Files is on the transport row above)
    readonly property real gutter: 0
    readonly property real labelH: 20
    readonly property real rulerH: 18
    readonly property real trackX: gutter + 18
    readonly property real trackW: Math.max(40, width - trackX - 22)
    readonly property real tilesY: labelH + 4
    readonly property real tilesH: Math.max(24, height - tilesY - rulerH - 6)
    readonly property real handleW: 12

    // the whole clip
    function xOf(ms) { return trackX + (duration > 0 ? ms / duration : 0) * trackW }
    function msAt(x) { return Math.max(0, Math.min(duration, (x - trackX) / trackW * duration)) }
    // The tile count and the frames' sizes go in steps, not with every pixel: a strip being resized asks again for its frames only
    // when it crosses a step, and most of what it shows is already made (each frame is a seek in the clip, slow on a long one).
    readonly property real tileStepH: Math.max(32, Math.round(tilesH / 40) * 40)
    readonly property int tiles: Math.max(1, Math.ceil(trackW / Math.max(16, tileStepH * aspect)))
    // single frames
    readonly property real zoomTileW: Math.max(48, tilesH * aspect)
    readonly property int zoomTiles: Math.max(3, Math.floor(trackW / zoomTileW))
    readonly property real zoomTileShown: trackW / zoomTiles
    function zoomFollow() {
        var f = heldFrame
        if (f < zoomStart + 1) zoomStart = Math.max(0, f - 1)
        else if (f > zoomStart + zoomTiles - 2) zoomStart = Math.min(Math.max(0, frameCount - zoomTiles), f - zoomTiles + 2)
    }
    function holdOn(which) {
        var f = which === "in" ? inFrame : outFrame - 1
        zoomStart = Math.max(0, Math.min(Math.max(0, frameCount - zoomTiles), f - Math.floor(zoomTiles / 2)))     // before holding: the
        holding = which                                                                                              // handle stays in view
    }

    function sizeStep(px) { var steps = [160, 240, 360, 540, 800, 1200]; for (var i = 0; i < steps.length; i++) if (steps[i] >= px) return steps[i]; return 1600 }
    function frameUrl(ms, longest) { void clips.frameRevision; return path ? clips.frameUrl(path, Math.round(ms), sizeStep(longest)) : "" }
    function tc(ms) {
        var s = Math.max(0, ms) / 1000, m = Math.floor(s / 60)
        return (m < 10 ? "0" : "") + m + ":" + ((s % 60) < 10 ? "0" : "") + (s % 60).toFixed(3)
    }
    function short(ms) { var s = Math.round(ms / 1000), m = Math.floor(s / 60); return m + ":" + ((s % 60) < 10 ? "0" : "") + (s % 60) }

    // ---- the clip's look on its frames: the same color table the stage draws the video through (clips.lookTable) ----
    Image { id: lut; objectName: "clipStripLut"; source: cs.table; visible: false; smooth: true; asynchronous: false; cache: false }
    Component {
        id: lookEffect
        ShaderEffect { property var table: lut; property real size: lut.sourceSize.height; fragmentShader: "shaders/clip_lut.frag.qsb" }
    }

    // ---- the label row: In and Out over their handles, or what holding a handle does ----
    Text {
        visible: !cs.zoomedIn
        x: Math.max(cs.trackX, Math.min(outLabel.x - width - 8, cs.xOf(cs.trimIn) - width / 2)); y: 3
        text: cs.tc(cs.trimIn); color: cs.amber; font.pixelSize: 11; font.family: "Consolas"
    }
    Text {
        id: outLabel
        visible: !cs.zoomedIn
        x: Math.min(cs.trackX + cs.trackW - width, Math.max(cs.trackX + 60, cs.xOf(cs.trimOut) - width / 2)); y: 3
        text: cs.tc(cs.trimOut); color: cs.amber; font.pixelSize: 11; font.family: "Consolas"
    }
    Row {
        visible: cs.zoomedIn
        x: cs.trackX; y: 2; spacing: 10
        Text { id: holdName; text: cs.holding === "in" ? "Holding In" : "Holding Out"; color: cs.amber; font.pixelSize: 12; font.weight: Font.DemiBold }
        Text { text: "drag to move it a frame at a time · let go to zoom back out"; color: cs.view.cFg2; font.pixelSize: 12
               elide: Text.ElideRight; width: Math.max(0, cs.trackW - holdName.width - Math.min(220, cs.trackW * 0.25) - 30) }
    }
    Item {   // where the zoomed frames are in the whole clip
        visible: cs.zoomedIn
        x: cs.trackX + cs.trackW - width; y: 7; width: Math.min(220, cs.trackW * 0.25); height: 6
        Rectangle { anchors.fill: parent; radius: 3; color: cs.view.cLine }
        Rectangle { x: parent.width * cs.trimIn / Math.max(1, cs.duration); width: Math.max(2, parent.width * (cs.trimOut - cs.trimIn) / Math.max(1, cs.duration)); height: parent.height; radius: 3; color: Qt.alpha(cs.amber, 0.45) }
        Rectangle { x: parent.width * cs.timeOf(cs.zoomStart) / Math.max(1, cs.duration) - 1; y: -3; width: Math.max(3, parent.width * cs.zoomTiles * cs.frameMs / Math.max(1, cs.duration)); height: 12; radius: 2; color: cs.amber }
    }

    // ---- the whole clip ----
    Item {
        id: overview
        objectName: "clipStripOverview"
        visible: !cs.zoomedIn
        x: cs.trackX; y: cs.tilesY; width: cs.trackW; height: cs.tilesH
        Rectangle { anchors.fill: parent; radius: 4; color: cs.view.cDeep }
        Row {
            id: tilesRow
            anchors.fill: parent
            clip: true
            Repeater {
                model: cs.path ? cs.tiles : 0
                delegate: Image {
                    required property int index
                    width: overview.width / cs.tiles; height: overview.height
                    fillMode: Image.PreserveAspectCrop; asynchronous: true; cache: true
                    source: cs.frameUrl(cs.timeOf(cs.frameOf((index + 0.5) * cs.duration / cs.tiles)) + 1, Math.round(Math.max(160, cs.tileStepH * cs.aspect) * 1.5))
                    opacity: status === Image.Ready ? 1 : 0
                    Behavior on opacity { NumberAnimation { duration: 160 } }
                }
            }
        }
        ShaderEffectSource { id: tilesTexture; sourceItem: cs.table !== "" ? tilesRow : null; hideSource: cs.table !== ""; visible: false; live: true }
        ShaderEffect {   // the frames through the look
            anchors.fill: tilesRow
            visible: cs.table !== ""
            property var source: tilesTexture
            property var table: lut
            property real size: lut.sourceSize.height
            fragmentShader: "shaders/clip_lut.frag.qsb"
        }
        // what is cut: dimmed
        Rectangle { x: 0; width: Math.max(0, cs.xOf(cs.trimIn) - cs.trackX); height: parent.height; color: Qt.rgba(0, 0, 0, 0.62) }
        Rectangle { x: cs.xOf(cs.trimOut) - cs.trackX; width: Math.max(0, parent.width - x); height: parent.height; color: Qt.rgba(0, 0, 0, 0.62) }
        // keyframes: a small mark on the bottom edge of the frames (left out when they are too close together to read)
        Repeater {
            model: cs.keyframes.length > 0 && cs.keyframes.length < overview.width / 5 ? cs.keyframes : []
            delegate: Rectangle {
                required property var modelData
                objectName: "clipKeyframeMark"
                x: cs.xOf(modelData) - cs.trackX - 1; y: overview.height - 7; width: 2; height: 6; radius: 1
                color: Qt.rgba(1, 1, 1, 0.75)
            }
        }
        // the frames edited on their own: a mark on the top edge (their edit is not in the look drawn over the strip)
        Repeater {
            model: cs.editedFrames
            delegate: Rectangle {
                required property var modelData
                objectName: "clipEditedFrameMark"
                x: cs.xOf(modelData) - cs.trackX - 3; y: 2; width: 6; height: 6; radius: 3
                color: theme.accent; border.color: Qt.rgba(0, 0, 0, 0.5)
            }
        }
    }
    MouseArea {   // a click or a drag on the frames moves the playhead
        id: scrubArea
        objectName: "clipStripScrub"
        visible: !cs.zoomedIn
        x: cs.trackX; y: cs.tilesY - 4; width: cs.trackW; height: cs.tilesH + cs.rulerH + 8
        cursorShape: Qt.PointingHandCursor
        onPressed: (m) => { cs.scrubStarted(); cs.seekRequested(cs.msAt(m.x + cs.trackX)) }
        onPositionChanged: (m) => { if (pressed) cs.seekRequested(cs.msAt(m.x + cs.trackX)) }
        onReleased: cs.scrubEnded()
        onCanceled: cs.scrubEnded()
    }

    // ---- single frames, while a handle is held ----
    Item {
        id: zoomed
        objectName: "clipStripFrames"
        visible: cs.zoomedIn
        x: cs.trackX; y: cs.tilesY; width: cs.trackW; height: cs.tilesH + cs.rulerH
        Repeater {
            model: cs.zoomedIn ? cs.zoomTiles : 0
            delegate: Item {
                id: zt
                required property int index
                readonly property int frame: cs.zoomStart + index
                readonly property bool kept: frame >= cs.inFrame && frame < cs.outFrame
                readonly property bool isKey: cs.keyframes.length > 0 && cs.isKeyframe(frame)
                visible: frame < cs.frameCount
                x: index * cs.zoomTileShown; width: cs.zoomTileShown; height: zoomed.height
                Rectangle { x: 2; width: parent.width - 4; height: cs.tilesH; radius: 3; color: cs.view.cDeep }
                Image {
                    x: 2; width: parent.width - 4; height: cs.tilesH
                    fillMode: Image.PreserveAspectCrop; asynchronous: true
                    source: zt.visible ? cs.frameUrl(cs.timeOf(zt.frame) + 1, Math.round(Math.max(160, cs.zoomTileShown) * 1.5)) : ""
                    opacity: status === Image.Ready ? 1 : 0
                    layer.enabled: cs.table !== ""
                    layer.effect: lookEffect
                }
                Rectangle { x: 2; width: parent.width - 4; height: cs.tilesH; color: Qt.rgba(0, 0, 0, zt.kept ? 0 : 0.55) }
                Rectangle {
                    visible: zt.isKey
                    x: 8; y: 6; width: kt.implicitWidth + 12; height: 18; radius: 4; color: Qt.rgba(0, 0, 0, 0.6)
                    Text { id: kt; anchors.centerIn: parent; text: "Keyframe"; color: "white"; font.pixelSize: 10 }
                }
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter; y: cs.tilesH + 3
                    text: zt.frame === cs.heldFrame ? zt.frame + "  ·  " + (cs.timeOf(zt.frame) / 1000).toFixed(3) : zt.frame
                    color: zt.frame === cs.heldFrame ? cs.view.cFg : cs.view.cFg3; font.pixelSize: 11; font.family: "Consolas"
                    font.weight: zt.frame === cs.heldFrame ? Font.DemiBold : Font.Normal
                }
            }
        }
        // the kept range's top and bottom edges over the zoomed frames
        Rectangle {
            readonly property real a: Math.max(0, (cs.inFrame - cs.zoomStart) * cs.zoomTileShown)
            readonly property real b: Math.min(zoomed.width, (cs.outFrame - cs.zoomStart) * cs.zoomTileShown)
            visible: b > a; x: a; y: -3; width: b - a; height: 3; color: cs.amber
        }
        Rectangle {
            readonly property real a: Math.max(0, (cs.inFrame - cs.zoomStart) * cs.zoomTileShown)
            readonly property real b: Math.min(zoomed.width, (cs.outFrame - cs.zoomStart) * cs.zoomTileShown)
            visible: b > a; x: a; y: cs.tilesH; width: b - a; height: 3; color: cs.amber
        }
    }
    function isKeyframe(frame) {
        var t = timeOf(frame), half = frameMs / 2
        var lo = 0, hi = keyframes.length - 1
        while (lo <= hi) {
            var mid = (lo + hi) >> 1, k = keyframes[mid]
            if (k < t - half) lo = mid + 1
            else if (k > t + half) hi = mid - 1
            else return true
        }
        return false
    }

    // ---- the ruler under the whole clip ----
    Item {
        id: ruler
        visible: !cs.zoomedIn
        x: cs.trackX; y: cs.tilesY + cs.tilesH + 4; width: cs.trackW; height: cs.rulerH
        readonly property real step: {
            var steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600]
            for (var i = 0; i < steps.length; i++) if (steps[i] * 1000 / Math.max(1, cs.duration) * cs.trackW >= 64) return steps[i] * 1000
            return 3600000
        }
        Repeater {
            model: cs.duration > 0 ? Math.floor(cs.duration / ruler.step) + 1 : 0
            delegate: Item {
                required property int index
                x: cs.xOf(index * ruler.step) - cs.trackX
                Rectangle { width: 1; height: 5; color: cs.view.cFg3 }
                Text { x: index === 0 ? 0 : -width / 2; y: 5; text: cs.short(index * ruler.step); color: cs.view.cFg3; font.pixelSize: 10; font.family: "Consolas" }
            }
        }
    }

    // ---- the kept range: an amber frame with a handle at each end ----
    Item {
        visible: !cs.zoomedIn
        x: cs.xOf(cs.trimIn) - cs.handleW; y: cs.tilesY - 3
        width: cs.xOf(cs.trimOut) - cs.xOf(cs.trimIn) + 2 * cs.handleW; height: cs.tilesH + 6
        Rectangle { x: cs.handleW; width: parent.width - 2 * cs.handleW; height: 3; color: cs.amber }
        Rectangle { x: cs.handleW; y: parent.height - 3; width: parent.width - 2 * cs.handleW; height: 3; color: cs.amber }
    }

    // ---- the playhead ----
    Item {
        objectName: "clipStripPlayhead"
        visible: !cs.zoomedIn
        x: cs.xOf(cs.position); y: cs.tilesY - 12; width: 1; height: cs.tilesH + 16
        Rectangle { x: -1; width: 2; height: parent.height; color: "white" }
        Canvas {
            x: -6; y: 0; width: 12; height: 8
            onPaint: { var c = getContext("2d"); c.reset(); c.fillStyle = "white"; c.beginPath(); c.moveTo(0, 0); c.lineTo(12, 0); c.lineTo(6, 8); c.closePath(); c.fill() }
        }
    }

    // ---- the two handles: drag to trim, hold still to zoom to single frames ----
    Repeater {
        model: ["in", "out"]
        delegate: Item {
            id: hd
            required property string modelData
            readonly property bool isIn: modelData === "in"
            readonly property bool held: cs.holding === modelData
            objectName: isIn ? "clipHandleIn" : "clipHandleOut"
            z: 5
            // zoomed in, the held handle sits on the edge between frames; the other one stays where it was or leaves the view
            readonly property real edgeX: cs.zoomedIn ? cs.trackX + ((isIn ? cs.inFrame : cs.outFrame) - cs.zoomStart) * cs.zoomTileShown
                                                      : cs.xOf(isIn ? cs.trimIn : cs.trimOut)
            visible: held || !cs.zoomedIn || (edgeX >= cs.trackX - 1 && edgeX <= cs.trackX + cs.trackW + 1)     // a held one never hides (that would let go of it)
            x: isIn ? edgeX - cs.handleW : edgeX
            y: cs.tilesY - 3; width: cs.handleW; height: cs.tilesH + 6
            Rectangle {
                anchors.fill: parent; color: cs.amber
                radius: 3
                Rectangle { anchors.centerIn: parent; width: 2; height: Math.min(16, parent.height * 0.35); radius: 1; color: Qt.rgba(0, 0, 0, 0.55) }
            }
            MouseArea {
                id: hm
                anchors.fill: parent; anchors.leftMargin: -6; anchors.rightMargin: -6
                cursorShape: Qt.SizeHorCursor
                preventStealing: true
                property real pressX: 0
                property bool moved: false
                property int baseFrame: 0
                function place(x) {
                    if (cs.zoomedIn) {
                        var f = baseFrame + Math.round((x - pressX) / cs.zoomTileShown)
                        if (hd.isIn) cs.trimMoved(cs.timeOf(Math.max(0, Math.min(cs.outFrame - 1, f))), cs.trimOut)
                        else cs.trimMoved(cs.trimIn, cs.timeOf(Math.max(cs.inFrame + 1, Math.min(cs.frameCount, f))))
                        cs.zoomFollow()
                    } else {
                        var ms = cs.msAt(x)
                        if (hd.isIn) cs.trimMoved(cs.timeOf(Math.min(cs.outFrame - 1, cs.frameOf(ms))), cs.trimOut)
                        else cs.trimMoved(cs.trimIn, cs.timeOf(Math.max(cs.inFrame + 1, Math.min(cs.frameCount, Math.round(ms / cs.frameMs)))))
                    }
                    cs.seekRequested(cs.timeOf(hd.isIn ? cs.inFrame : cs.outFrame - 1) + 1)
                }
                onPressed: (m) => {
                    pressX = mapToItem(cs, m.x, m.y).x; moved = false
                    baseFrame = hd.isIn ? cs.inFrame : cs.outFrame
                    cs.scrubStarted()
                    cs.seekRequested(cs.timeOf(hd.isIn ? cs.inFrame : cs.outFrame - 1) + 1)
                    holdTimer.restart()
                }
                onPositionChanged: (m) => {
                    if (!pressed) return
                    var x = mapToItem(cs, m.x, m.y).x
                    if (!moved && !cs.zoomedIn && Math.abs(x - pressX) < 5) return
                    if (!cs.zoomedIn) { moved = true; holdTimer.stop() }
                    place(x)
                }
                onReleased: finish()
                onCanceled: finish()
                function finish() { holdTimer.stop(); cs.holding = ""; cs.scrubEnded() }
                Timer { id: holdTimer; interval: 380; onTriggered: if (hm.pressed && !hm.moved) { hm.baseFrame = hd.isIn ? cs.inFrame : cs.outFrame; cs.holdOn(hd.modelData) } }
            }
            Accessible.role: Accessible.Slider; Accessible.name: isIn ? "In: drag to trim the start, hold for single frames" : "Out: drag to trim the end, hold for single frames"
        }
    }
}
