import QtQuick
import QtQuick.Shapes
import QtMultimedia

// The quick viewer's player for a video clip (QuickView.qml loads it only for a clip, so a photo's launch never loads Qt Multimedia).
// It opens paused on the first frame, as the library's viewer does: Space or P plays, a click on the picture plays and pauses,
// , and . step a frame, the bar along the bottom scrubs. Its colours come from the window (`win`).
Item {
    id: clip
    objectName: "quickViewClip"
    property string url: ""
    property var win
    // paused as it loads, a clip shows no picture in a live window until it plays: it opens playing, silently, and pauses on its
    // first frame (`priming`; the same as the library's VideoStage.qml)
    property bool priming: false
    readonly property bool playing: mp.playbackState === MediaPlayer.PlayingState && !priming
    readonly property real position: mp.position
    readonly property real duration: mp.duration
    readonly property bool ready: mp.mediaStatus === MediaPlayer.LoadedMedia || mp.mediaStatus === MediaPlayer.BufferedMedia
                                  || mp.mediaStatus === MediaPlayer.BufferingMedia || mp.mediaStatus === MediaPlayer.EndOfMedia
    readonly property bool failed: mp.mediaStatus === MediaPlayer.InvalidMedia
    readonly property size resolution: { var r = mp.metaData.value(MediaMetaData.Resolution); return r ? r : Qt.size(0, 0) }
    readonly property real frameMs: { var f = mp.metaData.value(MediaMetaData.VideoFrameRate); return f > 0 ? 1000 / f : 1000 / 30 }
    signal shown()

    function endPriming() { if (priming) { priming = false; primeLimit.stop(); mp.pause() } }
    function toggle() {
        if (!ready) return
        if (priming) { priming = false; primeLimit.stop(); if (mp.playbackState !== MediaPlayer.PlayingState) mp.play(); return }   // it plays on, with sound
        if (playing) mp.pause(); else { if (mp.mediaStatus === MediaPlayer.EndOfMedia) mp.setPosition(0); mp.play() }
    }
    function seek(ms) { if (!ready) return; endPriming(); mp.setPosition(Math.max(0, Math.min(mp.duration, Math.round(ms)))) }
    function step(n) { if (!ready) return; endPriming(); mp.pause(); seek(mp.position + n * frameMs) }
    function stop() { priming = false; primeLimit.stop(); mp.stop(); mp.source = "" }
    function timecode(ms) {
        ms = Math.max(0, Math.round(ms || 0))
        var m = Math.floor(ms / 60000), s = Math.floor(ms % 60000 / 1000), milli = ms % 1000
        return (m < 10 ? "0" : "") + m + ":" + (s < 10 ? "0" : "") + s + "." + (milli < 100 ? (milli < 10 ? "00" : "0") : "") + milli
    }

    onUrlChanged: { priming = false; mp.stop(); mp.source = url }
    Component.onDestruction: mp.stop()
    MediaPlayer {
        id: mp
        videoOutput: out
        audioOutput: AudioOutput { id: sound; property bool userMuted: false; muted: userMuted || clip.priming }
        onMediaStatusChanged: {
            if (mediaStatus === MediaPlayer.LoadedMedia && playbackState === MediaPlayer.StoppedState) {      // its first frame, then paused
                clip.priming = true
                primeLimit.restart()
                mp.play()
            }
            if (clip.ready) clip.shown()
        }
    }
    Timer { id: primeLimit; interval: 3000; onTriggered: clip.endPriming() }
    Connections {
        target: out.videoSink
        function onVideoFrameChanged() { if (clip.priming && clip.ready) { clip.endPriming(); mp.setPosition(0) } }   // back to the first frame
    }
    VideoOutput {
        id: out
        objectName: "quickViewVideo"
        anchors.fill: parent; anchors.bottomMargin: transport.height
        fillMode: VideoOutput.PreserveAspectFit
        TapHandler { onTapped: clip.toggle() }
    }
    Text {
        anchors.centerIn: out; visible: clip.failed; width: Math.min(parent.width - 80, 520); wrapMode: Text.WordWrap
        horizontalAlignment: Text.AlignHCenter; text: "This clip could not be played. " + mp.errorString; color: clip.win.cFg2; font.pixelSize: 15
    }

    // play, where it is, the whole clip to scrub, its length and the sound
    Rectangle {
        id: transport
        objectName: "quickViewTransport"
        anchors.bottom: parent.bottom; width: parent.width; height: 52
        color: clip.win.cGlass
        Rectangle { width: parent.width; height: 1; color: Qt.rgba(1, 1, 1, 0.06) }
        Rectangle {
            id: play
            objectName: "quickViewPlay"
            x: 16; anchors.verticalCenter: parent.verticalCenter; width: 32; height: 32; radius: 16
            color: clip.playing ? clip.win.cAccent : (ph.hovered ? clip.win.cHover : clip.win.cBtn)
            Shape {
                anchors.centerIn: parent; width: 12; height: 12; preferredRendererType: Shape.CurveRenderer
                ShapePath { strokeWidth: 0; fillColor: clip.playing ? "#0e1624" : clip.win.cFg
                    PathSvg { path: clip.playing ? "M1 0h3.5v12H1zM7.5 0H11v12H7.5z" : "M2 0l10 6-10 6z" } }
            }
            HoverHandler { id: ph; cursorShape: Qt.PointingHandCursor }
            TapHandler { onTapped: clip.toggle() }
            Accessible.role: Accessible.Button; Accessible.name: clip.playing ? "Pause" : "Play"
        }
        Text {
            id: now
            x: play.x + play.width + 12; anchors.verticalCenter: parent.verticalCenter; width: 82
            text: clip.timecode(clip.position); color: clip.win.cFg; font.pixelSize: 13; font.family: "Consolas"
        }
        Item {
            id: scrub
            objectName: "quickViewScrub"
            x: now.x + now.width + 8; width: parent.width - x - total.width - mute.width - 40; height: parent.height
            readonly property real frac: clip.duration > 0 ? clip.position / clip.duration : 0
            Rectangle { anchors.verticalCenter: parent.verticalCenter; width: parent.width; height: 4; radius: 2; color: clip.win.cLine }
            Rectangle { anchors.verticalCenter: parent.verticalCenter; width: parent.width * scrub.frac; height: 4; radius: 2; color: clip.win.cAccent }
            Rectangle { anchors.verticalCenter: parent.verticalCenter; x: parent.width * scrub.frac - width / 2; width: 12; height: 12; radius: 6; color: clip.win.cFg }
            MouseArea {
                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                property bool resume: false
                function to(x) { clip.seek(Math.max(0, Math.min(1, x / width)) * clip.duration) }
                onPressed: (m) => { clip.endPriming(); resume = clip.playing; mp.pause(); to(m.x) }
                onPositionChanged: (m) => { if (pressed) to(m.x) }
                onReleased: if (resume) mp.play()
            }
            Accessible.role: Accessible.Slider; Accessible.name: "Position in the clip"
        }
        Text {
            id: total
            anchors.right: mute.left; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter
            text: clip.timecode(clip.duration); color: clip.win.cFg3; font.pixelSize: 13; font.family: "Consolas"
        }
        Rectangle {
            id: mute
            anchors.right: parent.right; anchors.rightMargin: 14; anchors.verticalCenter: parent.verticalCenter
            width: 32; height: 32; radius: 8; color: mh.hovered ? clip.win.cHover : "transparent"
            Shape {   // a speaker, crossed out when muted
                anchors.centerIn: parent; width: 18; height: 16; preferredRendererType: Shape.CurveRenderer
                ShapePath { strokeWidth: 0; fillColor: clip.win.cFg2; PathSvg { path: "M1 5h4l5-4v14l-5-4H1z" } }
                ShapePath { strokeWidth: 1.6; strokeColor: clip.win.cFg2; fillColor: "transparent"; capStyle: ShapePath.RoundCap
                    PathSvg { path: sound.userMuted ? "M12.5 5.5l5 5M17.5 5.5l-5 5" : "M12.5 5a4.5 4.5 0 010 6M14.8 2.8a7.6 7.6 0 010 10.4" } }
            }
            HoverHandler { id: mh; cursorShape: Qt.PointingHandCursor }
            TapHandler { onTapped: sound.userMuted = !sound.userMuted }
            Accessible.role: Accessible.Button; Accessible.name: sound.userMuted ? "Unmute" : "Mute"
        }
    }
}
