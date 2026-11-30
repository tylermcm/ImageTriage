import QtQuick
import QtMultimedia

// A video clip on the viewer's stage (Viewer.qml shows it in place of the photo when the row is a clip). It opens paused on its first
// frame, so moving through a folder never starts sound; K or the play button plays it. `step(n)` moves n frames (pausing first),
// `seek(ms)` jumps, and `stop()` lets go of the file when the viewer moves on. The frame rate comes from `clips.info` (clips.py).
Item {
    id: vs
    objectName: "videoStage"
    property string path: ""
    property real fps: 0
    property bool muted: false
    property real volume: 1.0
    readonly property alias player: mp
    // A clip paused as it loads never puts a picture on screen in a live window (the backend hands its first frame over, but it is
    // not drawn until playback starts: only a click that played it showed anything). So it opens playing, silently, and pauses as
    // soon as its first frame is in: `priming` while that lasts (the controls show it paused), `hasFrame` once a picture is up.
    property bool priming: false
    property bool hasFrame: false
    readonly property bool playing: mp.playbackState === MediaPlayer.PlayingState && !priming
    readonly property real position: mp.position
    readonly property real duration: mp.duration
    readonly property bool ready: mp.mediaStatus === MediaPlayer.LoadedMedia || mp.mediaStatus === MediaPlayer.BufferedMedia
                                  || mp.mediaStatus === MediaPlayer.BufferingMedia || mp.mediaStatus === MediaPlayer.EndOfMedia
    readonly property bool failed: mp.mediaStatus === MediaPlayer.InvalidMedia
    readonly property string error: mp.errorString
    readonly property real frameMs: fps > 0 ? 1000 / fps : 1000 / 30
    property bool resumeAfterScrub: false

    function endPriming() { if (priming) { priming = false; primeLimit.stop(); mp.pause() } }
    // Play during priming keeps it playing, now with its sound
    function toggle() {
        if (!ready) return
        if (priming) { priming = false; primeLimit.stop(); if (mp.playbackState !== MediaPlayer.PlayingState) mp.play(); return }
        if (playing) mp.pause(); else { if (mp.mediaStatus === MediaPlayer.EndOfMedia) mp.setPosition(0); mp.play() }
    }
    function pause() { endPriming(); if (playing) mp.pause() }
    function seek(ms) { if (!ready) return; endPriming(); mp.setPosition(Math.max(0, Math.min(mp.duration, Math.round(ms)))) }
    function step(frames) { if (!ready) return; endPriming(); mp.pause(); seek(mp.position + frames * frameMs) }
    function skip(seconds) { seek(mp.position + seconds * 1000) }
    // a drag on the scrub bar: it pauses while it lasts, and plays on afterwards when it was playing
    function beginScrub() { endPriming(); resumeAfterScrub = playing; mp.pause() }
    function endScrub() { if (resumeAfterScrub) mp.play(); resumeAfterScrub = false }
    function stop() { priming = false; primeLimit.stop(); mp.stop() }

    onPathChanged: {
        stop()
        hasFrame = false
        mp.source = path ? clips.url(path) : ""
    }
    MediaPlayer {
        id: mp
        videoOutput: out
        // the slider's 0..1 as loudness is heard (a straight line would be nearly all loud): squared
        audioOutput: AudioOutput { muted: vs.muted || vs.priming; volume: vs.volume * vs.volume }
        onMediaStatusChanged: {
            if (mediaStatus === MediaPlayer.LoadedMedia && playbackState === MediaPlayer.StoppedState) {      // its first frame, then paused
                vs.priming = true
                primeLimit.restart()
                mp.play()
            }
        }
    }
    // a clip whose frames never come (sound only, or a decoder that fails) is not left playing silently
    Timer { id: primeLimit; interval: 3000; onTriggered: vs.endPriming() }
    Connections {
        target: out.videoSink
        function onVideoFrameChanged() {
            if (vs.path === "" || !vs.ready) return          // the old clip's last frame, or the blank one stop() leaves
            vs.hasFrame = true
            if (vs.priming) { vs.endPriming(); mp.setPosition(0) }      // a frame or two went by meanwhile: back to the first
        }
    }
    // The clip's look (its color table, clip_lut.py: "" for none), on every frame as it plays, and on the paused one as it is edited
    property string table: ""
    // a frame edited on its own (clip_edits.py), developed: shown over the video while it is paused on that frame ("" for none)
    property string still: ""
    Image {
        id: lut
        source: vs.table
        visible: false
        smooth: true                                   // between the table's entries: the shader's trilinear needs it
        asynchronous: false
        cache: false
    }
    VideoOutput {
        id: out
        anchors.fill: parent
        fillMode: VideoOutput.PreserveAspectFit
        layer.enabled: vs.table !== ""                 // the table loads at once (asynchronous: false), so no frame goes by without it
        layer.effect: ShaderEffect {
            property var table: lut
            property real size: lut.sourceSize.height
            fragmentShader: "shaders/clip_lut.frag.qsb"
        }
    }
    Image {
        objectName: "videoStageStill"
        anchors.fill: parent
        source: vs.still
        visible: vs.still !== "" && !vs.playing && status === Image.Ready
        fillMode: Image.PreserveAspectFit
        asynchronous: true; cache: false; smooth: true
    }
}
