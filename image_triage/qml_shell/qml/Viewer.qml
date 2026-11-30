import QtQuick
import QtQuick.Effects
import QtQuick.Shapes
import "Wheel.js" as Wheel

// The popout: one photo at full size over the whole window, a floating action bar and a full-width filmstrip that keeps the photo you are on in
// the middle (mockup: scripts/qml_parity/viewer.dc.html). The host is viewer_host.py (`popout`); the grid, the rail and the menus open it with
// popout.open(row). The stage and controls use the active theme's surfaces.
FocusScope {
    id: v
    objectName: "viewer"
    anchors.fill: parent
    z: 90
    readonly property bool shown: popout.qml === true && popout.isOpen
    visible: opacity > 0.01
    opacity: shown ? 1 : 0
    Behavior on opacity { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
    onShownChanged: { if (shown) { zen = false; zoomed = false; collOpen = false; refocus() } else { grip.dragging = false } }
    Item { id: keyboardTarget; objectName: "viewerKeyboardFocus"; focus: true }

    // ---- state ----
    property bool zen: false
    property bool zoomed: false
    property real zoomScale: 1
    readonly property real minZoomScale: Math.min(1, pan.fitScale * 0.5)
    readonly property real maxZoomScale: Math.max(64, pan.fitScale * 32)
    onZoomedChanged: {
        if (!zoomed) zoomScale = 1
        if (rawEditor) rawEditor.setDetailMode(zoomed)
    }
    property bool collOpen: false
    property bool opening: false          // the "Opening in PhotoCraft" screen (set while PhotoCraft starts and opens the photo)
    property bool slow: false             // the loading look held on (checks only)
    readonly property int row: popout.row
    readonly property int fh: popout.stripHeight
    readonly property bool dimRejected: { void settings.revision; return settings.value("dimRejects") === true }
    // Both the filmstrip group and navigator follow this exact animated offset.
    property real controlsSlide: zen ? fh + bh + 16 : 0
    Behavior on controlsSlide { NumberAnimation { duration: 300; easing.type: Easing.OutCubic } }
    readonly property var cur: { if (!photos) return ({}); void photos.revision; return row >= 0 ? photos.get(row) : ({}) }
    readonly property string curPath: cur.path || ""
    readonly property var rawEditor: popout.rawEditor || null
    readonly property bool rawEditing: rawEditor !== null && rawEditor.active
    // what part of the photo is in view while zoomed: Super Resolution upscales that part
    readonly property var superResView: [pan.viewLeft, pan.viewTop, pan.viewRight, pan.viewBottom, zoomed, rawEditing]
    onSuperResViewChanged: if (rawEditor && rawEditing) rawEditor.superResEditor.setView(pan.viewLeft, pan.viewTop, pan.viewRight, pan.viewBottom, zoomed)
    // the editor's AI tool that is working now ({tool, title}), or null: its overlay sweeps over the photo until it is done
    readonly property var aiJob: {
        if (!rawEditing) return null
        var e = rawEditor
        var jobs = [[e.denoiseEditor, "AI Denoise"], [e.skyEditor, "Sky Replacement"], [e.eraseEditor, "AI Erase"],
                    [e.lightDepthEditor, "Light Depth"], [e.atmosphereEditor, "Atmosphere"], [e.bokehEditor, "Bokeh"],
                    [e.maskEditor ? e.maskEditor.ai : null, "AI Masking"], [e.superResEditor, "Super Resolution"]]
        for (var i = 0; i < jobs.length; ++i)
            if (jobs[i][0] && jobs[i][0].busy && !jobs[i][0].background) return {"tool": jobs[i][0], "title": jobs[i][1]}
        return null
    }
    onRawEditingChanged: Qt.callLater(function() { if (v.rawEditor) v.rawEditor.setDetailMode(v.rawEditing && v.zoomed) })
    property bool rawOverlay: true
    // the row's name already is the file's name with its extension; only a name without one gets the extension added
    readonly property string fileName: {
        var n = cur.name || "", e = info.ext ? "." + info.ext : "";
        return e && n.toLowerCase().lastIndexOf(e.toLowerCase()) !== n.length - e.length ? n + e : n
    }
    readonly property string curDec: cur.decision || ""
    readonly property int curRating: cur.rating || 0
    readonly property var info: popout.info
    readonly property var flag: { if (!cull) return ({}); void cull.view; if (UiState.vwScene === "flagged") return ({ label: "Blurry", color: "#e0b04a" }); return row >= 0 ? popout.flagFor(row) : ({}) }
    // the burst this photo was taken in ({} for a photo taken on its own): its number, this photo's place in it and how many it has
    readonly property var burst: { void popout.bursts.revision; return shown && row >= 0 ? popout.bursts.info(row) : ({}) }
    readonly property bool loading: slow || popout.loading
    // the action bar is put away (Tab, or the arrow at its end); Frames mode has none, unless the clip is being edited (its
    // Whole clip | This frame switch is on it)
    readonly property bool barAllowed: !framing || clipEditing
    readonly property bool barOff: popout.barHidden === true || !barAllowed
    readonly property real bh: barOff ? 0 : 64                       // what the bar and its gap take above the filmstrip
    // a video clip (photos.py `video`): it plays on the stage (VideoStage.qml) and a transport row sits just above the filmstrip
    readonly property bool isClip: cur.video === true
    readonly property real tvh: isClip ? 40 : 0
    // Frames mode (T, or Frames on the transport row): the filmstrip becomes the whole clip, with drag handles to trim it (ClipStrip.qml)
    // and the Clip panel on the right (In, Out, length; Save frame). Esc, Files or Done goes back to the files.
    property bool framing: false
    property real trimIn: 0
    property real trimOut: 0
    readonly property real clipLength: clipStage.duration > 0 ? clipStage.duration : 0
    readonly property real trimEnd: trimOut > 0 ? trimOut : clipLength
    readonly property int frameNo: Math.floor(clipStage.position / clipStage.frameMs + 0.001)
    readonly property int frameTotal: Math.max(1, Math.round(clipLength / clipStage.frameMs))
    property string frameFormat: "JPEG"
    readonly property real sideW: rawPanel.visible ? rawPanel.width : clipPanel.visible ? clipPanel.width : 0
    onCurPathChanged: framing = false
    readonly property bool canCut: framing && clips.canCut(curPath)
    readonly property real keyBefore: canCut ? clips.keyframeBefore(curPath, trimIn) : trimIn
    onFramingChanged: {
        if (framing) { var t = clips.trim(curPath); trimIn = t["in"] || 0; trimOut = t["out"] > 0 ? t["out"] : 0 }
    }
    function setTrim(a, b) {
        trimIn = Math.max(0, a); trimOut = b >= clipLength - 0.5 ? 0 : b
        clips.setTrim(curPath, Math.round(trimIn), trimOut > 0 ? Math.round(trimOut) : -1)
    }
    function markIn() { var f = Math.floor(clipStage.position / clipStage.frameMs + 0.001); setTrim(Math.min(f * clipStage.frameMs, trimEnd - clipStage.frameMs), trimOut) }
    function markOut() { var f = Math.floor(clipStage.position / clipStage.frameMs + 0.001) + 1; setTrim(trimIn, Math.max(trimIn + clipStage.frameMs, Math.min(clipLength, f * clipStage.frameMs))) }
    // Frames mode plays the part kept: from In (or the playhead, when it is inside), stopping at Out
    function playTrimmed() {
        if (!clipStage.playing && (clipStage.position < trimIn - 1 || clipStage.position >= trimEnd - clipStage.frameMs)) clipStage.seek(trimIn + 1)
        clipStage.toggle()
    }
    function saveFrame() {
        if (!isClip || clips.saving) return
        clipStage.pause()
        // a frame being edited on its own is the one saved, wherever the playhead is
        var ms = clipStill ? clipEditMs : Math.round(frameNo * clipStage.frameMs + 1)
        var no = clipStill ? Math.round((clipEditMs - 1) / clipStage.frameMs) : frameNo
        clips.saveFrame(curPath, ms, no, frameFormat)
    }
    // A clip's edits (clip_edits.py), made in the editor on the frame on show: its look on every frame ("clip"), or this frame on its
    // own ("frame"; it starts from the look). They stay with the clip until Save options writes them into it (clips.saveEdited).
    readonly property bool clipEditing: { void clips.editsRevision; return rawEditing && isClip && clips.isEditOf(rawEditor.photoPath, curPath) }
    readonly property string clipEditScope: clipEditing ? clips.editScopeOf(rawEditor.photoPath) : ""
    readonly property int clipEditMs: clipEditing ? clips.editFrameMs(rawEditor.photoPath) : -1
    // The whole clip is edited on its video, which plays on with the look on it (clips.lookTable); a frame on its own, on its picture
    readonly property bool clipLive: clipEditing && clipEditScope === "clip"
    readonly property bool clipStill: clipEditing && !clipLive
    readonly property var clipEdits: { void clips.editsRevision; return isClip ? clips.edits(curPath) : ({ look: false, frames: [], any: false }) }
    property bool clipEditOpening: false
    function editClip(scope) {
        if (!isClip || rawEditor === null || clips.looking || clipEditOpening) return
        clipStage.pause()
        framing = true                     // the filmstrip becomes the clip: the edit is seen across it (ClipStrip's look)
        // "frame" while editing a frame keeps that frame; otherwise the frame on show
        var ms = scope === "frame" && clipEditScope === "frame" ? clipEditMs : Math.round(frameNo * clipStage.frameMs + 1)
        clipEditOpening = true
        clips.prepareEdit(curPath, ms, scope)
    }
    readonly property bool trimmed: trimIn > 0 || trimOut > 0
    function saveClip(inPlace) {
        if (clipEdits.any) clips.saveEdited(curPath, trimIn, trimOut > 0 ? trimOut : 0, inPlace)
        else if (inPlace) clips.saveTrim(curPath, trimIn, trimEnd)
        else clips.exportTrim(curPath, trimIn, trimEnd)
    }
    Connections {
        target: clipStage
        function onPositionChanged() {
            if (v.framing && clipStage.playing && v.trimOut > 0 && clipStage.position >= v.trimOut) { clipStage.pause(); clipStage.seek(v.trimOut - clipStage.frameMs + 1) }
        }
    }
    Connections {
        target: clips
        function onFrameSaved(clip, photo) { popout.notice("Saved " + photo.replace(/^.*[\\/]/, "") + " beside the clip") }
        function onFrameFailed(why) { popout.notice(why) }
        function onTrimExported(clip, made) { popout.notice("Saved " + made.replace(/^.*[\\/]/, "") + " beside the clip") }
        function onTrimFailed(why) { popout.notice(why) }
        function onLookMade(clip, made, note) { popout.notice("Saved " + made.replace(/^.*[\\/]/, "") + " with its edits, beside the clip." + note) }
        function onLookFailed(why) { popout.notice(why) }
        function onTrimSaved(clip) {
            if (clip === v.curPath) { v.trimIn = 0; v.trimOut = 0 }       // the clip is now the part that was kept
            popout.notice("Saved " + clip.replace(/^.*[\\/]/, "") + " trimmed. The original is in the Recycle Bin.")
        }
        function onEditSaved(clip, now, note) {
            if (clip === v.curPath) { v.trimIn = 0; v.trimOut = 0 }
            popout.notice("Saved " + now.replace(/^.*[\\/]/, "") + " with its edits. The original is in the Recycle Bin." + note)
        }
        function onEditReady(clip, scope, path) {
            v.clipEditOpening = false
            if (!v.shown || clip !== v.curPath || v.rawEditor === null) return
            popout.compare.close()
            v.rawEditor.open(path)
        }
        function onEditFailed(why) { v.clipEditOpening = false; popout.notice(why) }
    }
    readonly property real dpr: Screen.devicePixelRatio
    readonly property int filmCenterRow: film.indexAt(film.contentX + film.width / 2, film.height / 2)     // which thumbnail is in the middle of the strip

    // ---- the viewer's palette: shared surfaces keep every dark tone and Light consistent with the library ----
    readonly property color cStage: theme.base
    readonly property color cGlass: theme.s1
    readonly property color cCard: theme.s1
    readonly property color cScrim: Qt.alpha(cStage, 0.9)                 // over the photo behind a panel
    readonly property color cS2: theme.s2
    readonly property color cLine: theme.line
    readonly property color cLineSoft: theme.lineSoft
    readonly property color cFg: theme.fg
    readonly property color cFg2: theme.fg2
    readonly property color cFg3: theme.fg3
    readonly property color cBtn: theme.s2
    readonly property color cBtnHover: theme.s3
    readonly property color cHover: theme.s3
    readonly property color cDeep: theme.base

    function decColor(d) { if (!theme) return "transparent"; return d === "win" ? theme.win : d === "keep" ? theme.keep : d === "rej" ? theme.rej : d === "rev" ? theme.rev : "transparent" }
    signal moveRequested(int row)
    function refocus() { if (shown) keyboardTarget.forceActiveFocus() }
    function close() { popout.close() }
    // Stepping keeps the zoom and the part of the photo being looked at (as a fraction of the photo, so a photo of another size shows the
    // matching place), so focus can be compared across a burst. The place is taken when the host changes row, not in go(): a decision that
    // moves on, a photo that is deleted and the filmstrip all change row without go(). The RAW editor's detail view still starts each photo
    // fitted. The next photo's size may arrive later (a RAW is read on a worker), so the place is put back when it is known.
    property var keepCentre: null
    function holdCentre() {
        if (!zoomed) { keepCentre = null; return }
        if (keepCentre || popout.pixelWidth <= 0) return        // a place still waiting for its photo outlives the photos stepped past meanwhile
        keepCentre = Qt.point((pan.contentX + pan.width / 2 - pan.imageLeft) / pan.drawWidth, (pan.contentY + pan.height / 2 - pan.imageTop) / pan.drawHeight)
    }
    function restoreCentre() {
        if (!keepCentre || !zoomed) { keepCentre = null; return }
        if (popout.pixelWidth <= 0) return
        pan.cancelFlick()
        pan.contentX = Math.max(0, Math.min(pan.contentWidth - pan.width, pan.imageLeft + keepCentre.x * pan.drawWidth - pan.width / 2))
        pan.contentY = Math.max(0, Math.min(pan.contentHeight - pan.height, pan.imageTop + keepCentre.y * pan.drawHeight - pan.height / 2))
        keepCentre = null
    }
    Connections {
        target: popout
        // rowChanged comes before imageChanged, so the view still has the photo being left
        function onRowChanged() { if (!v.rawEditing) { v.holdCentre(); Qt.callLater(v.restoreCentre) } }
        function onImageChanged() { if (v.keepCentre) Qt.callLater(v.restoreCentre) }
    }
    function go(r) { rawPanel.whiteBalancePicking = false; if (rawEditing) zoomed = false; popout.go(r); refocus() }
    function step(n) { go(popout.row + n) }
    function decide(d) { popout.decide(row, d) }
    // Compare: the stage shows two to four photos side by side (CompareView.qml); the photo the viewer is on is the active pane's
    readonly property bool comparing: popout.compare.active
    onComparingChanged: { if (comparing) { zoomed = false; collOpen = false } }
    function toggleCompare() {
        if (comparing) popout.compare.close()
        else if (!opening) popout.compare.openFor(row)
        refocus()
    }
    // Export this photo alone (Quick Export): its saved edit goes with it, so an unsaved one is saved first (Done)
    function exportThis() {
        if (curPath === "") return
        if (rawEditing) rawEditor.commit()            // saved in the background; the export waits for it
        UiState.quickOnly = curPath
        UiState.quickExportOpen = true
    }
    // Edit open on `path` once the viewer shows it (the quick viewer's Edit): true when that is done or there is nothing to edit, false to try again.
    // The same as the Edit RAW (Edit) button: a RAW, or a JPEG, TIFF, PNG or WebP.
    function startEdit(path) {
        if (!shown || opening || curPath === "" || curPath !== path || rawEditor === null) return false
        if (isClip) { framing = true; clipStage.pause(); return true }      // a clip's Edit (the quick viewer's Trim): Frames mode
        if (rawEditing) return true
        var picture = ["JPG", "JPEG", "JPE", "PNG", "TIF", "TIFF", "WEBP"].indexOf(String(cur.ext || "").toUpperCase()) >= 0
        if (cur.raw !== true && !picture) return true
        popout.compare.close()
        rawEditor.open(curPath)
        return true
    }
    // 00:12.417: a clip's time, to the millisecond (video.format_timecode)
    function timecode(ms) {
        ms = Math.max(0, Math.round(ms || 0))
        var m = Math.floor(ms / 60000), sec = Math.floor(ms % 60000 / 1000), milli = ms % 1000
        return (m < 10 ? "0" : "") + m + ":" + (sec < 10 ? "0" : "") + sec + "." + ("00" + milli).slice(-3)
    }
    function keepBest() { popout.keepBest(row); refocus() }      // this photo wins its burst, the rest are rejected (one undo step)
    function openEditor() {
        if (!popout.canEdit || UiState.vwScene === "noedit") return
        if (rawEditing && (rawEditor.dirty || rawEditor.saving || rawEditor.autoSaving)) {
            rawEditor.commit()
            popout.notice("Saving the RAW edit first. Open it in PhotoCraft again in a few seconds.")
            return
        }
        if (!editor.available) { popout.notice("PhotoCraft is not installed. Install it from Settings › Editor."); return }
        if (rawEditing) rawEditor.cancel()
        if (curPath !== "") { opening = true; editor.openFullEditor(curPath) }
    }
    Connections {
        target: editor
        function onOpened() { v.opening = false }
        function onFailed(message) { v.opening = false; popout.notice(message) }
        // The save on close failed (a share that went away): without a way to leave, the editor could not be closed at all.
        function onToolBlocked(message) { popout.notice(message) }
        function onCloseFailed(message) { v.opening = false; closeFailedCard.body = message; closeFailedCard.open() }
        function onClosed() { v.opening = false; popout.close() }
        function onRecipeSetAside(path, message) { v.offerRecipeRecovery(path, message) }
        function onRecipeRecovery(path, recovered, message) {
            popout.notice(recovered && v.rawEditing ? message + " Reopen Edit RAW to continue from it." : message)
        }
    }
    Connections {
        target: v.rawEditor
        ignoreUnknownSignals: true
        function onRecipeSetAside(path, message) { v.offerRecipeRecovery(path, message) }
        function onSaveFailed(path, message) {
            popout.notice("The edit of " + path.split(/[\/]/).pop() + " could not be saved: " + message + " It is kept and comes back when you edit the photo again.")
        }
    }
    // A photo's saved Camera Raw settings could not be read and were set aside: say so once, and offer to salvage them.
    function offerRecipeRecovery(path, message) {
        recipeSetAsideCard.path = path; recipeSetAsideCard.body = message; recipeSetAsideCard.open()
    }
    ConfirmCard {
        id: recipeSetAsideCard; objectName: "recipeSetAsideCard"; warn: true
        property string path: ""
        title: "The previous edit could not be read"
        confirmText: "Try to recover the previous edit"; cancelText: "Start from the original"
        onAboutToShow: editor.setPresentationBlocked(true)
        onClosed: editor.setPresentationBlocked(false)
        onAccepted: editor.recoverRecipe(path)
    }
    ConfirmCard {   // Save options › Save: the clip itself is trimmed
        id: saveTrimCard; objectName: "saveTrimCard"
        title: v.clipEdits.any ? "Save the edits into the clip?" : "Save the trimmed clip over the original?"
        body: (v.clipEdits.any
               ? v.fileName + " is written again with its edits" + (v.trimmed ? ", from " + v.timecode(v.trimIn) + " to " + v.timecode(v.trimEnd) : "")
                 + (/\.(mp4|m4v|mov)$/i.test(v.fileName) ? "" : ", as an MP4")
               : v.fileName + " becomes " + v.timecode(v.trimEnd - v.trimIn) + " long, from " + v.timecode(v.trimIn) + " to " + v.timecode(v.trimEnd))
              + ". The original goes to the Recycle Bin, where it can be brought back. Save as copy keeps it as it is."
        confirmText: "Save"; cancelText: "Cancel"
        onAccepted: { clipStage.pause(); v.saveClip(true) }
        onClosed: Qt.callLater(v.refocus)      // after the popup has handed the focus back
    }
    ConfirmCard {
        id: closeFailedCard; objectName: "editorCloseFailedCard"; warn: true
        title: "The edit could not be saved"
        confirmText: "Close without saving"; cancelText: "Keep editing"
        onAboutToShow: editor.setPresentationBlocked(true)
        onClosed: editor.setPresentationBlocked(false)
        onAccepted: editor.closeWithoutSaving()
    }
    Connections {
        target: rawPanel
        function onToolChanged() { if (rawPanel.tool === "Crop") v.zoomed = false }
    }
    function setZoom(scale, px, py) {
        if (rawPanel.visible && (rawPanel.tool === "Crop" || rawPanel.tool === "Remove" && !v.rawEditor.retouchEditor.zoomable || rawPanel.tool === "Mask" && v.rawEditor.maskEditor.tool)) return
        if (comparing) return
        var fx = (pan.contentX + px - pan.imageLeft) / pan.drawWidth
        var fy = (pan.contentY + py - pan.imageTop) / pan.drawHeight
        pan.cancelFlick()
        zoomScale = Math.max(minZoomScale, Math.min(maxZoomScale, scale))
        zoomed = true
        pan.contentX = Math.max(0, Math.min(pan.contentWidth - pan.width, pan.imageLeft + fx * pan.drawWidth - px))
        pan.contentY = Math.max(0, Math.min(pan.contentHeight - pan.height, pan.imageTop + fy * pan.drawHeight - py))
    }
    function toggleZoom() {
        if (zoomed && Math.abs(zoomScale - 1) < 0.001) zoomed = false
        else setZoom(1, pan.width / 2, pan.height / 2)
    }

    Keys.onPressed: (e) => {
        if (!opening && (settings.keyIs("accept_selection", e.key, e.modifiers) || settings.keyIs("keep_at_cursor", e.key, e.modifiers) || settings.keyIs("reject_selection", e.key, e.modifiers))) {
            decide(settings.keyIs("accept_selection", e.key, e.modifiers) ? "win" : settings.keyIs("keep_at_cursor", e.key, e.modifiers) ? "keep" : "rej"); e.accepted = true; return
        }
        if (!opening && settings.keyIs("delete_selection", e.key, e.modifiers)) { popout.delete(row); e.accepted = true; return }      // the key Settings > Shortcuts has for Delete
        if (e.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)) {
            if (e.key === Qt.Key_Z && (e.modifiers & Qt.ControlModifier)) {
                if (rawEditing) {
                    rawPanel.before = false
                    if (e.modifiers & Qt.ShiftModifier) rawEditor.redo()
                    else rawEditor.undo()
                } else popout.undo()
                e.accepted = true
            } else if (rawEditing && e.key === Qt.Key_Y && (e.modifiers & Qt.ControlModifier)) {
                rawPanel.before = false; rawEditor.redo(); e.accepted = true
            } else if (rawEditing && (e.modifiers & Qt.ControlModifier) && (e.modifiers & Qt.ShiftModifier) && e.key === Qt.Key_C) {
                rawEditor.copySettings(); e.accepted = true      // Ctrl+Shift+C / Ctrl+Shift+V: the look, not the picture
            } else if (rawEditing && (e.modifiers & Qt.ControlModifier) && (e.modifiers & Qt.ShiftModifier) && e.key === Qt.Key_V) {
                rawPanel.before = false; rawEditor.pasteSettings(); e.accepted = true
            }
            return
        }
        var k = e.key
        if (opening) { e.accepted = true; return }      // the editor is starting and cannot be stopped from here: keys wait for it to open or fail
        e.accepted = true
        if (comparing && !collOpen && compareView.key(k, e.modifiers)) return      // the panes' own keys: which pane, the next photos, their zoom, Esc
        if (k === Qt.Key_Escape) {
            if (rawPanel.pointColorPicking) v.rawEditor.pointColor.setPicking(false)
            else if (rawPanel.lightDepthPicking) v.rawEditor.lightDepthEditor.setPicking(false)
            else if (rawPanel.whiteBalancePicking) rawPanel.whiteBalancePicking = false
            else if (rawEditing && rawPanel.tool === "Mask" && rawEditor.maskEditor.tool) rawEditor.maskEditor.stop()
            else if (collOpen) collOpen = false
            else if (framing) framing = false
            else close()
        }
        else if (k === Qt.Key_Tab) { if (barAllowed) popout.setBarHidden(!barOff) }
        // a clip: P plays and pauses (K is Keep, Space closes the viewer); , . or Shift+arrows step a frame; J L a second;
        // T opens Frames mode, where I and O set In and Out at the playhead
        else if (isClip && !clipStill && k === Qt.Key_P) { if (framing) playTrimmed(); else clipStage.toggle() }
        else if (isClip && !clipEditing && k === Qt.Key_T) { framing = !framing; if (framing) clipStage.pause() }
        else if (framing && k === Qt.Key_I) markIn()
        else if (framing && k === Qt.Key_O) markOut()
        // Frames mode is the clip, not the folder: Left and Right step a frame there (Shift: a second), where they otherwise go to the next file
        // (a frame being edited on its own stays that frame)
        else if (framing && (k === Qt.Key_Left || k === Qt.Key_Right)) {
            var back = k === Qt.Key_Left
            if (clipStill) {}
            else if (e.modifiers & Qt.ShiftModifier) clipStage.skip(back ? -1 : 1); else clipStage.step(back ? -1 : 1)
        }
        else if (isClip && !clipStill && (k === Qt.Key_Comma || (k === Qt.Key_Left && (e.modifiers & Qt.ShiftModifier)))) clipStage.step(-1)
        else if (isClip && !clipStill && (k === Qt.Key_Period || (k === Qt.Key_Right && (e.modifiers & Qt.ShiftModifier)))) clipStage.step(1)
        else if (isClip && !clipStill && k === Qt.Key_J) clipStage.skip(-1)
        else if (isClip && !clipStill && k === Qt.Key_L) clipStage.skip(1)
        else if (k === Qt.Key_Left || k === Qt.Key_A || k === Qt.Key_Up || k === Qt.Key_PageUp) step(-1)
        else if (k === Qt.Key_Right || k === Qt.Key_D || k === Qt.Key_Down || k === Qt.Key_PageDown) step(1)
        else if (k === Qt.Key_Home) go(0)
        else if (k === Qt.Key_End) go(photos.rowCount() - 1)
        else if (k === Qt.Key_U) { if (curDec !== "") decide(curDec) }
        else if (k >= Qt.Key_1 && k <= Qt.Key_5) popout.rate(row, k - Qt.Key_0)
        else if (k === Qt.Key_Z) { if (!isClip) toggleZoom() }
        else if (k === Qt.Key_0) { zoomed = false }
        else if (k === Qt.Key_F) { if (e.modifiers & Qt.ShiftModifier) popout.cycleAssistColor(); else popout.toggleAssist() }
        else if (k === Qt.Key_H) zen = !zen
        else if (k === Qt.Key_B || k === Qt.Key_G) collOpen = !collOpen
        else if (k === Qt.Key_M) moveRequested(row)
        else if (k === Qt.Key_E) openEditor()
        else if (k === Qt.Key_C) toggleCompare()
        else if (k === Qt.Key_X && !(e.modifiers & Qt.ControlModifier)) exportThis()
        else e.accepted = false
    }

    // Space closes the viewer wherever the focus is. A held key repeats, and the repeats used to land on the grid the viewer had just
    // handed the focus back to (where Space opens a photo), so the viewer closed and reopened.
    Shortcut { sequence: "Space"; context: Qt.WindowShortcut; autoRepeat: false; enabled: v.shown && !editor.active && editor.state !== "closing"; onActivated: { if (v.comparing) popout.compare.close(); else v.close() } }
    Shortcut {
        sequence: "Escape"; context: Qt.WindowShortcut; autoRepeat: false
        enabled: v.shown && (rawPanel.whiteBalancePicking || rawPanel.pointColorPicking || rawPanel.lightDepthPicking)
        onActivated: { rawPanel.whiteBalancePicking = false; if (v.rawEditor) { v.rawEditor.pointColor.setPicking(false); v.rawEditor.lightDepthEditor.setPicking(false) } v.refocus() }
    }

    // test hook: --ui "vwScene=zoom" opens the viewer on the photo `vwRow` and sets the scene the mockup calls by that name
    Connections {
        target: UiState
        function onVwSceneChanged() { v.runScene() }
    }
    property bool scenePending: false
    Connections { target: photos; function onCountsChanged() { if (v.scenePending && photos.rowCount() > 0) v.runScene() } }
    function runScene() {
        var s = UiState.vwScene
        if (s === "") return
        if (photos.rowCount() === 0) { scenePending = true; return }    // the sample photos are read after the startup settings are applied
        scenePending = false
        popout.open(UiState.vwRow >= 0 ? UiState.vwRow : 1)
        if (UiState.vwFh > 0) popout.setStripHeight(UiState.vwFh)
        zen = s === "zen"; zoomed = s === "zoom"; collOpen = s === "collect"
        opening = s === "opening"; slow = s === "loading"
        if (s === "focus" && !popout.assistOn) popout.toggleAssist()
        if (s === "baroff") popout.setBarHidden(true)
    }

    // ---- the stage ----
    readonly property real photoPadding: v.zen || rawPanel.visible ? 12 : 18
    Rectangle { anchors.fill: parent; color: v.cStage }
    // what the photo's shape leaves empty is filled with a blurred, dimmed copy of the photo instead of plain black bars
    ThumbImage {
        anchors.fill: parent
        path: v.curPath; bucket: 240; fillMode: Image.PreserveAspectCrop
        layer.enabled: true
        layer.effect: MultiEffect { blurEnabled: true; blur: 1.0; blurMax: 48; brightness: -0.28; saturation: -0.1 }
    }
    // the popout covers the window: nothing under it (the grid, the rail, the drives) may see the pointer where the stage has no control of its own
    MouseArea { anchors.fill: parent; acceptedButtons: Qt.AllButtons; hoverEnabled: true; onWheel: (w) => { w.accepted = true }
                 onClicked: { if (v.zen) v.zen = false } }
    Item {
        id: stage
        objectName: "viewerPhotoStage"
        anchors.fill: parent
        anchors.leftMargin: v.photoPadding
        anchors.rightMargin: v.photoPadding + v.sideW
        anchors.topMargin: (v.zen ? 0 : 52) + v.photoPadding
        // comparing in a narrow window, the zoom pill sits a row higher (bar.pillLifted): the panes' name rows stay clear of it
        anchors.bottomMargin: v.zen ? v.photoPadding : v.fh + (v.barOff ? 30 : v.bh) + v.tvh + v.photoPadding + (v.comparing && bar.pillLifted ? 44 : 0)
        Behavior on anchors.leftMargin { NumberAnimation { duration: 350; easing.type: Easing.OutCubic } }
        Behavior on anchors.rightMargin { NumberAnimation { duration: 350; easing.type: Easing.OutCubic } }
        Behavior on anchors.topMargin { NumberAnimation { duration: 350; easing.type: Easing.OutCubic } }
        Behavior on anchors.bottomMargin { enabled: !grip.dragging; NumberAnimation { duration: 350; easing.type: Easing.OutCubic } }
        clip: true

        // a clip plays here, over the picture layer (which keeps the poster as a placeholder until the first frame is in)
        VideoStage {
            id: clipStage
            anchors.fill: parent
            z: 2
            visible: v.isClip && !v.comparing && !v.clipStill               // a frame edited on its own: the editor shows its picture
            // a closed viewer, or a photo, lets the clip go (no sound left playing); so does Save while it rewrites the clip
            path: v.shown && v.isClip && clips.replacing !== v.curPath ? v.curPath : ""
            fps: { if (!v.isClip) return 0; void clips.revision; return clips.info(v.curPath).fps || 0 }
            TapHandler { enabled: !v.clipStill; onTapped: { if (v.framing) v.playTrimmed(); else clipStage.toggle() } }
            // the look on every frame (as it is being edited, too), and a frame edited on its own when paused on it
            table: { void clips.tablesRevision; void clips.editsRevision; return v.isClip ? clips.lookTable(v.curPath) : "" }
            still: { void clips.tablesRevision; void clips.editsRevision
                     return v.isClip && !clipStage.playing ? clips.frameStill(v.curPath, clipStage.position, clipStage.frameMs) : "" }
        }
        Rectangle {   // Frames mode: which frame is on show, or which handle is being held
            objectName: "viewerFrameLabel"
            visible: v.framing && !v.comparing; z: 3
            x: 12; y: 10; width: fl.implicitWidth + 20; height: 26; radius: 7; color: Qt.rgba(0, 0, 0, 0.55)
            Row {
                id: fl; x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                Rectangle { visible: clipStrip.holding !== ""; anchors.verticalCenter: parent.verticalCenter; width: 8; height: 8; radius: 2; color: clipStrip.amber }
                Text {
                    color: "white"; font.pixelSize: 12
                    text: clipStrip.holding === "in" ? "In \u00b7 frame " + clipStrip.inFrame + " \u00b7 " + v.timecode(clipStrip.timeOf(clipStrip.inFrame))
                        : clipStrip.holding === "out" ? "Out \u00b7 frame " + (clipStrip.outFrame - 1) + " \u00b7 " + v.timecode(clipStrip.timeOf(clipStrip.outFrame - 1))
                        : (clipStage.playing ? "Playing" : "Paused") + " \u00b7 frame " + v.frameNo + " of " + v.frameTotal
                }
            }
        }
        Flickable {
            id: pan
            objectName: "viewerZoomPan"
            anchors.fill: parent
            visible: !v.comparing
            readonly property real nw: Math.max(1, v.rawEditing && v.rawEditor.fullWidth > 0 ? v.rawEditor.fullWidth : popout.pixelWidth) / v.dpr
            readonly property real nh: Math.max(1, v.rawEditing && v.rawEditor.fullHeight > 0 ? v.rawEditor.fullHeight : popout.pixelHeight) / v.dpr
            readonly property real fitScale: Math.min(width / nw, height / nh)
            readonly property real effectiveScale: v.zoomed ? v.zoomScale : fitScale
            readonly property real drawWidth: Math.max(1, nw * effectiveScale)
            readonly property real drawHeight: Math.max(1, nh * effectiveScale)
            readonly property real imageLeft: (contentWidth - drawWidth) / 2
            readonly property real imageTop: (contentHeight - drawHeight) / 2
            readonly property real viewLeft: Math.max(0, Math.min(1, (contentX - imageLeft) / drawWidth))
            readonly property real viewTop: Math.max(0, Math.min(1, (contentY - imageTop) / drawHeight))
            readonly property real viewRight: Math.max(0, Math.min(1, (contentX + width - imageLeft) / drawWidth))
            readonly property real viewBottom: Math.max(0, Math.min(1, (contentY + height - imageTop) / drawHeight))
            contentWidth: Math.max(width, drawWidth)
            contentHeight: Math.max(height, drawHeight)
            boundsBehavior: Flickable.StopAtBounds
            interactive: v.zoomed && !rawPanel.whiteBalancePicking && !rawPanel.pointColorPicking && !rawPanel.lightDepthPicking
            clip: true
            function centerOn(fx, fy) { contentX = Math.max(0, Math.min(contentWidth - width, fx * contentWidth - width / 2)); contentY = Math.max(0, Math.min(contentHeight - height, fy * contentHeight - height / 2)) }
            Item {
                id: canvas
                width: pan.contentWidth; height: pan.contentHeight
                // the grid's thumbnail, blurred, until the real picture is there
                ThumbImage {
                    id: holder
                    objectName: "viewerPhotoPlaceholder"
                    anchors.centerIn: parent
                    width: v.zoomed ? pan.drawWidth : parent.width; height: v.zoomed ? pan.drawHeight : parent.height
                    path: v.curPath; bucket: 800
                    fillMode: Image.PreserveAspectFit
                    fadeIn: false
                    opacity: (v.isClip ? clipStage.hasFrame : photoImg.status === Image.Ready && !v.loading) ? 0 : 1
                    visible: opacity > 0.01
                    layer.enabled: v.loading
                    layer.effect: MultiEffect { blurEnabled: true; blur: 0.42; blurMax: 14; saturation: -0.2 }
                }
                Image {
                    id: photoImg
                    objectName: "viewerPhotoImage"
                    x: rawPanel.visible && rawPanel.before ? parent.width / 2 + 7 : v.zoomed ? pan.imageLeft : 0
                    y: v.zoomed ? pan.imageTop : 0
                    width: rawPanel.visible && rawPanel.before ? parent.width / 2 - 7 : v.zoomed ? pan.drawWidth : parent.width
                    height: v.zoomed ? pan.drawHeight : parent.height
                    sourceClipRect: {
                        var c = v.rawEditing && v.rawEditor.preview.indexOf("image://") !== 0 ? v.rawEditor.previewClip : ({x:0,y:0,w:0,h:0})
                        return Qt.rect(c.x,c.y,c.w,c.h)
                    }
                    source: rawPanel.displaySource || popout.src
                    asynchronous: true; cache: false; autoTransform: true
                    retainWhileLoading: v.rawEditing
                    property string readyPath: ""
                    onStatusChanged: if (status === Image.Ready) readyPath = v.curPath
                    fillMode: Image.PreserveAspectFit
                    smooth: true; mipmap: pan.effectiveScale < 1
                    opacity: (!v.isClip || v.clipStill) && !v.loading && (status === Image.Ready || (v.rawEditing && readyPath === v.curPath)) ? 1 : 0
                }
                Item {
                    // A levelling grid over the finished picture while the straighten slider is dragged.
                    objectName: "rawStraightenGrid"
                    visible: rawPanel.visible && rawPanel.straightening && photoImg.status === Image.Ready
                    x: photoImg.x + (photoImg.width - photoImg.paintedWidth) / 2
                    y: photoImg.y + (photoImg.height - photoImg.paintedHeight) / 2
                    width: photoImg.paintedWidth; height: photoImg.paintedHeight
                    Repeater {
                        model: 5
                        Item {
                            required property int index
                            anchors.fill: parent
                            Rectangle { x: parent.width * (index + 1) / 6; width: 1; height: parent.height; color: "#66ffffff" }
                            Rectangle { y: parent.height * (index + 1) / 6; height: 1; width: parent.width; color: "#66ffffff" }
                        }
                    }
                }
                MouseArea {
                    objectName: "rawWhiteBalanceSample"
                    visible: rawPanel.visible && (rawPanel.whiteBalancePicking || rawPanel.pointColorPicking || rawPanel.lightDepthPicking) && photoImg.status === Image.Ready
                    x: photoImg.x + (photoImg.width - photoImg.paintedWidth) / 2
                    y: photoImg.y + (photoImg.height - photoImg.paintedHeight) / 2
                    width: photoImg.paintedWidth; height: photoImg.paintedHeight
                    cursorShape: Qt.CrossCursor
                    onClicked: (mouse) => {
                        if (rawPanel.pointColorPicking) v.rawEditor.pointColor.pick(mouse.x / width, mouse.y / height)
                        else if (rawPanel.lightDepthPicking) v.rawEditor.lightDepthEditor.pick(mouse.x / width, mouse.y / height)
                        else {
                            rawPanel.whiteBalancePicking = false
                            v.rawEditor.pickWhiteBalance(mouse.x / width, mouse.y / height)
                        }
                        v.refocus()
                    }
                }
                Image {
                    visible: rawPanel.visible && rawPanel.before
                    width: parent.width / 2 - 7; height: parent.height
                    sourceClipRect: {
                        var c = v.rawEditing && v.rawEditor.baseline.indexOf("image://") !== 0 ? v.rawEditor.baselineClip : ({x:0,y:0,w:0,h:0})
                        return Qt.rect(c.x,c.y,c.w,c.h)
                    }
                    source: visible ? v.rawEditor.baseline || popout.src : ""
                    asynchronous: true; fillMode: Image.PreserveAspectFit; autoTransform: true
                    smooth: true; mipmap: pan.effectiveScale < 1
                }
                Repeater {
                    model: rawPanel.visible && rawPanel.before ? ["Before", "After"] : []
                    delegate: Rectangle {
                        required property string modelData
                        required property int index
                        x: index * (canvas.width / 2 + 7) + 12; y: 12
                        width: compareLabel.implicitWidth + 18; height: 26; radius: 6; color: v.cCard
                        Text { id: compareLabel; anchors.centerIn: parent; text: parent.modelData; color: v.cFg; font.pixelSize: 12 }
                    }
                }
                Repeater {   // Super Resolution: the upscaled tiles in and around the view, over the picture (raw_super_res.py)
                    model: v.rawEditing && v.zoomed && !(rawPanel.visible && rawPanel.before) ? v.rawEditor.superResEditor.patches : []
                    delegate: Image {
                        required property var modelData
                        objectName: "viewerSuperResTile"
                        x: photoImg.x + modelData.l * photoImg.width; y: photoImg.y + modelData.t * photoImg.height
                        width: (modelData.r - modelData.l) * photoImg.width; height: (modelData.b - modelData.t) * photoImg.height
                        source: modelData.url
                        asynchronous: true; cache: false; smooth: true; mipmap: true
                    }
                }
                Image {   // focus assist: the Widgets viewer's own edge map, shown in place of the photo
                    x: photoImg.x; y: photoImg.y; width: photoImg.width; height: photoImg.height
                    source: popout.assistSrc
                    asynchronous: true; cache: false
                    fillMode: Image.PreserveAspectFit
                    visible: !v.rawEditing && popout.assistOn && status === Image.Ready
                    smooth: true
                }

            }
        }
        MouseArea {
            parent: pan
            anchors.fill: parent
            enabled: !rawPanel.whiteBalancePicking && !(rawPanel.visible && (rawPanel.tool === "Crop" || rawPanel.tool === "Remove" && !v.rawEditor.retouchEditor.zoomable || rawPanel.tool === "Red Eye" || rawPanel.tool === "Mask" && v.rawEditor.maskEditor.tool))
            acceptedButtons: Qt.NoButton
            // Intercept wheels before Flickable can also scroll the image.
            // Button events pass through so dragging still pans normally.
            scrollGestureEnabled: true
            onWheel: (event) => { event.accepted = true }
            WheelHandler {
                acceptedDevices: Wheel.devices
                target: null
                onWheel: (event) => {
                    event.accepted = true
                    var point = photoImg.mapFromItem(stage, event.x, event.y)
                    var left = (photoImg.width - photoImg.paintedWidth) / 2
                    var top = (photoImg.height - photoImg.paintedHeight) / 2
                    if (v.loading || photoImg.paintedWidth <= 0 || photoImg.paintedHeight <= 0
                            || point.x < left || point.x > left + photoImg.paintedWidth
                            || point.y < top || point.y > top + photoImg.paintedHeight) {
                        return
                    }
                    var steps = Wheel.steps(event)
                    if (steps !== 0) v.setZoom(pan.effectiveScale * Math.pow(1.2, steps), event.x, event.y)
                    event.accepted = true
                }
            }
        }
        Rectangle {
            visible: rawPanel.visible && (rawPanel.whiteBalancePicking || rawPanel.pointColorPicking || rawPanel.lightDepthPicking)
            anchors.horizontalCenter: parent.horizontalCenter; y: 12
            width: pickerHint.implicitWidth + 24; height: 30; radius: 8; color: v.cCard
            Text {
                id: pickerHint; anchors.centerIn: parent
                text: rawPanel.pointColorPicking ? "Click a color to adjust · Esc cancels" : rawPanel.lightDepthPicking ? "Click the photo to pick the depth · Esc cancels" : "Click a neutral area · Esc cancels"
                color: v.cFg; font.pixelSize: 12
            }
        }
        // an editor AI tool at work: over the part of the photo that is in view
        AiWorkingOverlay {
            id: aiWorking
            objectName: "aiWorkingOverlay"
            readonly property real pl: pan.x - pan.contentX + photoImg.x + (photoImg.width - photoImg.paintedWidth) / 2
            readonly property real pt: pan.y - pan.contentY + photoImg.y + (photoImg.height - photoImg.paintedHeight) / 2
            x: Math.max(0, pl); y: Math.max(0, pt)
            width: Math.max(0, Math.min(stage.width, pl + photoImg.paintedWidth) - x)
            height: Math.max(0, Math.min(stage.height, pt + photoImg.paintedHeight) - y)
            active: v.aiJob !== null && !v.comparing
            property var job: null
            onActiveChanged: if (active) job = v.aiJob          // kept while fading out, so the words do not vanish first
            Connections { target: v; function onAiJobChanged() { if (v.aiJob !== null) aiWorking.job = v.aiJob } }
            title: job ? job.title : ""
            step: job && job.tool.message ? job.tool.message : ""
            canCancel: job !== null && typeof job.tool.cancel === "function"
            onCancelRequested: if (job) job.tool.cancel()
        }
        // loading spinner and note
        Item {
            visible: v.loading && !v.comparing; anchors.centerIn: parent; width: 34; height: 34
            Rectangle { anchors.fill: parent; radius: 17; color: "transparent"; border.width: 2.5; border.color: Qt.alpha(v.cFg, 0.25) }
            Shape {
                anchors.fill: parent; preferredRendererType: Shape.CurveRenderer
                ShapePath { strokeColor: v.cFg; strokeWidth: 2.5; fillColor: "transparent"; capStyle: ShapePath.FlatCap
                    PathAngleArc { centerX: 17; centerY: 17; radiusX: 15.75; radiusY: 15.75; startAngle: -90; sweepAngle: 90 } }
                RotationAnimator on rotation { running: v.loading; from: 0; to: 360; duration: 800; loops: Animation.Infinite }
            }
            Text { anchors.horizontalCenter: parent.horizontalCenter; y: 34 + 12; text: "Loading full resolution\u2026"; color: v.cFg; font.pixelSize: 12; style: Text.Outline; styleColor: Qt.rgba(0, 0, 0, 0.6) }
        }
        Text {   // a photo that could not be read
            visible: popout.error !== "" && !v.loading && !rawPanel.displaySource && !v.comparing; anchors.centerIn: parent; width: Math.min(parent.width - 48, 520); horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap; text: popout.error; color: v.cFg2; font.pixelSize: 13
        }
    }
    CompareView { id: compareView; parent: stage; anchors.fill: parent; visible: v.comparing; model: popout.compare }
    // Crop handles may overflow the photo viewport; the photo itself stays clipped.
    RawCropOverlay {
        objectName: "rawCropOverlay"
        model: v.rawEditor
        visible: rawPanel.visible && rawPanel.tool === "Crop" && !rawPanel.before && v.rawOverlay
        enabled: visible && rawPanel.editable
        x: stage.x + pan.x - pan.contentX + photoImg.x + (photoImg.width-photoImg.paintedWidth)/2
        y: stage.y + pan.y - pan.contentY + photoImg.y + (photoImg.height-photoImg.paintedHeight)/2
        width: photoImg.paintedWidth; height: photoImg.paintedHeight
        z: 3
    }
    RawRedEyeOverlay {
        parent: stage
        objectName: "rawRedEyeOverlay"
        model: v.rawEditor.redEyeEditor; raw: v.rawEditor; viewport: stage
        visible: rawPanel.visible && rawPanel.tool === "Red Eye" && !rawPanel.before
        enabled: visible && rawPanel.editable; showOverlay: v.rawOverlay
        x: pan.x - pan.contentX + photoImg.x + (photoImg.width-photoImg.paintedWidth)/2
        y: pan.y - pan.contentY + photoImg.y + (photoImg.height-photoImg.paintedHeight)/2
        width: photoImg.paintedWidth; height: photoImg.paintedHeight
        clip: true; z: 3
    }
    RawRetouchOverlay {
        parent: stage
        viewport: stage
        objectName: "rawRetouchOverlay"
        model: v.rawEditor.retouchEditor; raw: v.rawEditor
        onZoomWheel: (x, y, steps) => { var p = mapToItem(pan, x, y); v.setZoom(pan.effectiveScale * Math.pow(1.2, steps), p.x, p.y) }
        visible: rawPanel.visible && rawPanel.tool === "Remove" && !rawPanel.before
        enabled: visible && rawPanel.editable
        x: pan.x - pan.contentX + photoImg.x + (photoImg.width-photoImg.paintedWidth)/2
        y: pan.y - pan.contentY + photoImg.y + (photoImg.height-photoImg.paintedHeight)/2
        width: photoImg.paintedWidth; height: photoImg.paintedHeight
        clip: true; z: 3
    }
    RawMaskOverlay {
        objectName: "rawMaskOverlay"
        model: v.rawEditor.maskEditor; raw: v.rawEditor
        visible: rawPanel.visible && rawPanel.tool === "Mask" && !rawPanel.before
        showCoverage: v.rawOverlay
        enabled: visible && rawPanel.editable
        x: stage.x + pan.x - pan.contentX + photoImg.x + (photoImg.width-photoImg.paintedWidth)/2
        y: stage.y + pan.y - pan.contentY + photoImg.y + (photoImg.height-photoImg.paintedHeight)/2
        width: photoImg.paintedWidth; height: photoImg.paintedHeight
        clip: true; z: 3
    }
    Connections {
        target: v.rawEditor.maskEditor
        function onChanged() { if (rawPanel.visible && rawPanel.tool === "Mask" && v.rawEditor.maskEditor.tool) v.zoomed = false }
    }
    RawMaskList {
        objectName: "floatingMaskList"
        model: v.rawEditor.maskEditor; raw: v.rawEditor
        visible: rawPanel.visible && rawPanel.tool === "Mask" && model.rows.length>0
        width: Math.min(232,stage.width*.48)
        x: rawPanel.x-width-12; y: 64; z: 6
        maxBodyHeight: Math.max(70,Math.min(310,stage.height-120))
        overlayVisible: v.rawOverlay
        onOverlayToggled: (value) => v.rawOverlay=value
    }
    // ---- zoom navigator: where the visible part is ----
    Item {
        id: mini
        objectName: "viewerZoomNavigator"
        visible: v.zoomed && !v.comparing; z: 5
        x: parent.width - v.sideW - 20 - width
        y: parent.height - (v.fh + 36 + v.bh) - height + v.controlsSlide
        width: 150; height: 100
        Rectangle { anchors.fill: parent; radius: 9; color: "black"; border.color: v.cLine; layer.enabled: true
            layer.effect: MultiEffect { shadowEnabled: true; shadowColor: Qt.rgba(0, 0, 0, 0.5); shadowBlur: 0.6; shadowVerticalOffset: 10 } }
        RoundClip { anchors.fill: parent; anchors.margins: 1; radius: 8
            Item {
                anchors.centerIn: parent
                width: Math.min(parent.width, parent.height * pan.nw / pan.nh)
                height: Math.min(parent.height, parent.width * pan.nh / pan.nw)
                ThumbImage { anchors.fill: parent; path: v.curPath; bucket: 240; fillMode: Image.PreserveAspectFit; imageOpacity: 0.7 }
                Rectangle { objectName: "viewerZoomViewport"
                    x: pan.viewLeft * parent.width; y: pan.viewTop * parent.height
                    width: (pan.viewRight - pan.viewLeft) * parent.width; height: (pan.viewBottom - pan.viewTop) * parent.height
                    color: "transparent"; border.color: v.cFg; border.width: 1.5; radius: 3; opacity: 0.35 }
            }
        }
    }

    // ---- the top bar ----
    Item {
        width: parent.width; height: 52; z: 5
        HoverHandler { id: topReveal; enabled: v.shown && v.zen }
    }
    Item {
        id: topBar
        objectName: "viewerTopBar"
        width: parent.width; height: 52; z: 4
        readonly property bool revealed: !v.zen || topReveal.hovered
        opacity: revealed ? 1 : 0; enabled: revealed
        Behavior on opacity { NumberAnimation { duration: 300 } }
        transform: Translate { y: topBar.revealed ? 0 : -12; Behavior on y { NumberAnimation { duration: 300; easing.type: Easing.OutCubic } } }
        Rectangle { anchors.fill: parent; color: v.cCard }
        // back to the grid
        Item {
            id: back
            x: 18; y: 9; height: 34; width: backRow.implicitWidth + 21
            Rectangle { anchors.fill: parent; radius: 10; color: backHover.hovered ? v.cHover : v.cGlass; border.color: v.cLineSoft }
            Row { id: backRow; x: 9; anchors.verticalCenter: parent.verticalCenter; spacing: 7
                Icon { anchors.verticalCenter: parent.verticalCenter; path: "M15 5l-7 7 7 7"; size: 15; color: v.cFg }
                Text { anchors.verticalCenter: parent.verticalCenter; text: "Library"; color: v.cFg; font.pixelSize: 13; font.weight: Font.Medium }
                Kbd { anchors.verticalCenter: parent.verticalCenter; text: "Esc" } }
            HoverHandler { id: backHover; cursorShape: Qt.PointingHandCursor }
            TapHandler { onTapped: v.close() }
            Accessible.role: Accessible.Button; Accessible.name: "Back to the grid"
        }
        Column {
            x: back.x + back.width + 12; y: 9; height: 34; spacing: 0; width: Math.max(60, rightRow.x - x - 12)
            Item { width: 1; height: 17
                Text { anchors.verticalCenter: parent.verticalCenter; width: parent.parent.width; elide: Text.ElideRight; text: v.fileName; color: v.cFg; font.pixelSize: 14; font.weight: Font.DemiBold; font.letterSpacing: 0.1 } }
            Item { width: 1; height: 17
                Text { anchors.verticalCenter: parent.verticalCenter; width: parent.parent.width; elide: Text.ElideRight; textFormat: Text.StyledText
                    text: popout.crumb + " <font color='" + v.cFg2 + "'>·</font> " + (v.info.kind || "") + (v.info.dims ? " · " + v.info.dims : ""); color: v.cFg3; font.pointSize: UiState.pt(11.5) } }
        }
        Row {
            id: rightRow
            y: 9; spacing: 12; layoutDirection: Qt.LeftToRight
            x: parent.width - 18 - width
            Item {   // flagged by Cull
                visible: (v.flag.label || "") !== ""; y: 0; width: flagRow.implicitWidth + 20; height: 28
                Rectangle { anchors.fill: parent; radius: 8; color: v.cGlass; border.color: v.cLineSoft }
                Row { id: flagRow; x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                    Rectangle { width: 7; height: 7; radius: 3.5; color: theme.rev; anchors.verticalCenter: parent.verticalCenter }
                    Text { anchors.verticalCenter: parent.verticalCenter; text: "Flagged by Cull"; color: v.cFg2; font.pointSize: UiState.pt(11.5) } }
            }
            Item {   // Burst 3 · 2 of 7
                objectName: "viewerBurstChip"
                visible: (v.burst.label || "") !== ""; y: 0; width: burstRow.implicitWidth + 20; height: 28
                Rectangle { anchors.fill: parent; radius: 8; color: v.cGlass; border.color: v.cLineSoft }
                Row { id: burstRow; x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                    Icon { anchors.verticalCenter: parent.verticalCenter; path: "M4 8l8-4 8 4-8 4zM4 12l8 4 8-4M4 16l8 4 8-4"; size: 14; color: v.cFg2 }
                    Text { objectName: "viewerBurstLabel"; anchors.verticalCenter: parent.verticalCenter; text: v.burst.label || ""; color: v.cFg; font.pointSize: UiState.pt(11.5); font.weight: Font.Medium } }
                HoverHandler { id: burstHover }
                HoverTip { tip: { void settings.shortcutRevision; var a = settings.seq("cycle_burst_previous"), b = settings.seq("cycle_burst_next")
                                  return "Taken as one burst." + (a && b ? " " + a + " and " + b + " jump between bursts." : "") }
                           hovered: burstHover.hovered; below: true }
                Accessible.role: Accessible.StaticText; Accessible.name: v.burst.label || ""
            }
            Item {   // this photo is the best of its burst
                id: bestBtn
                objectName: "viewerKeepBestButton"
                readonly property string key: { void settings.shortcutRevision; return settings.seq("burst_keep_best") }
                visible: (v.burst.label || "") !== ""; y: 0; width: bestRow.implicitWidth + 20; height: 28
                Rectangle { anchors.fill: parent; radius: 8; color: bestHover.hovered ? v.cHover : v.cS2; border.color: v.cLine }
                Row { id: bestRow; x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                    Icon { anchors.verticalCenter: parent.verticalCenter; path: "M12 20s-7-4.4-7-10a4 4 0 017-2.6A4 4 0 0119 10c0 5.6-7 10-7 10z"; size: 13; color: theme.win }
                    Text { anchors.verticalCenter: parent.verticalCenter; text: "Keep best"; color: v.cFg; font.pointSize: UiState.pt(11.5); font.weight: Font.Medium }
                    Kbd { anchors.verticalCenter: parent.verticalCenter; visible: bestBtn.key !== "" && v.width >= 1100; text: bestBtn.key } }
                HoverHandler { id: bestHover; cursorShape: Qt.PointingHandCursor }
                TapHandler { gesturePolicy: TapHandler.WithinBounds; onTapped: v.keepBest() }
                HoverTip { tip: "Mark this photo the winner and reject the rest of its burst. Other winners stay."; hovered: bestHover.hovered; below: true }
                Accessible.role: Accessible.Button; Accessible.name: "Keep best, reject rest"
                Accessible.onPressAction: v.keepBest()
            }
            Item {   // format and size on disk
                y: 0; width: kindRow.implicitWidth + 20; height: 28
                Rectangle { anchors.fill: parent; radius: 8; color: v.cGlass; border.color: v.cLineSoft }
                Row { id: kindRow; x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                    Text { text: v.info.ext || ""; color: v.cFg; font.pointSize: UiState.pt(11.5); font.weight: Font.Medium }
                    Text { text: v.info.size || ""; color: v.cFg2; font.pointSize: UiState.pt(11.5) } }
            }
            Item {   // 2 / 12
                width: stepRow.implicitWidth; height: 34
                Rectangle { anchors.fill: parent; radius: 10; color: v.cGlass; border.color: v.cLineSoft }
                Row { id: stepRow; height: parent.height
                    Item { width: 30; height: 34
                        Rectangle { anchors.fill: parent; anchors.margins: 1; radius: 9; color: pv.hovered ? Qt.alpha("white", 0.08) : "transparent" }
                        Icon { anchors.centerIn: parent; path: "M15 5l-7 7 7 7"; size: 15; color: pv.hovered ? v.cFg : v.cFg2 }
                        HoverHandler { id: pv; cursorShape: Qt.PointingHandCursor } TapHandler { onTapped: v.step(-1) }
                        Accessible.role: Accessible.Button; Accessible.name: "Previous photo" }
                    Item { width: Math.max(56, countText.implicitWidth + 12); height: 34
                        Text { id: countText; anchors.centerIn: parent; textFormat: Text.StyledText; color: v.cFg; font.pixelSize: 12
                            text: (v.row + 1) + " <font color='" + v.cFg3 + "'>/ " + photos.shown + "</font>" } }
                    Item { width: 30; height: 34
                        Rectangle { anchors.fill: parent; anchors.margins: 1; radius: 9; color: nx.hovered ? Qt.alpha("white", 0.08) : "transparent" }
                        Icon { anchors.centerIn: parent; path: "M9 5l7 7-7 7"; size: 15; color: nx.hovered ? v.cFg : v.cFg2 }
                        HoverHandler { id: nx; cursorShape: Qt.PointingHandCursor } TapHandler { onTapped: v.step(1) }
                        Accessible.role: Accessible.Button; Accessible.name: "Next photo" }
                }
            }
            Item {   // its own window (movable, resizable, beside the library, as Camera Raw beside Photoshop), or back over the library
                objectName: "viewerDetachButton"
                width: 34; height: 34
                Rectangle { anchors.fill: parent; radius: 10; color: dh.hovered ? v.cHover : v.cGlass; border.color: v.cLineSoft }
                Icon { anchors.centerIn: parent; size: 18; color: dh.hovered ? v.cFg : v.cFg2
                       path: UiState.viewerDetached ? "M4 5h16v14H4zM4 9h16M9 13l3 3 3-3M12 16v-6"      // back into the main window
                                                    : "M4 8V5h16v14h-6M4 12h7v7H4zM14 5l6 0M13 11l7-6" }   // out into a window of its own
                HoverHandler { id: dh; cursorShape: Qt.PointingHandCursor }
                TapHandler { gesturePolicy: TapHandler.WithinBounds; onTapped: UiState.viewerDetached = !UiState.viewerDetached }
                Accessible.role: Accessible.Button; Accessible.name: UiState.viewerDetached ? "Back into the main window" : "Open in its own window"
            }
            Item {   // hide the controls
                objectName: "viewerToggleControlsButton"
                width: 34; height: 34
                Rectangle { anchors.fill: parent; radius: 10; color: zh.hovered ? v.cHover : v.cGlass; border.color: v.cLineSoft }
                Icon { anchors.centerIn: parent; path: "M4 9V5h4M20 9V5h-4M4 15v4h4M20 15v4h-4"; size: 18; color: zh.hovered ? v.cFg : v.cFg2 }
                HoverHandler { id: zh; cursorShape: Qt.PointingHandCursor } TapHandler { gesturePolicy: TapHandler.WithinBounds; onTapped: v.zen = !v.zen }
                Accessible.role: Accessible.Button; Accessible.name: v.zen ? "Show the controls" : "Hide the controls"
            }
            Item {   // close
                objectName: "viewerCloseButton"
                width: 34; height: 34
                Rectangle { anchors.fill: parent; radius: 10; color: xh.hovered ? v.cHover : v.cGlass; border.color: v.cLineSoft }
                Icon { anchors.centerIn: parent; path: "M6 6l12 12M18 6L6 18"; size: 18; color: xh.hovered ? v.cFg : v.cFg2 }
                HoverHandler { id: xh; cursorShape: Qt.PointingHandCursor } TapHandler { gesturePolicy: TapHandler.WithinBounds; onTapped: v.close() }
                Accessible.role: Accessible.Button; Accessible.name: "Close"
            }
        }
    }
    // a click on the picture while the controls are hidden brings them back
    TapHandler { enabled: v.zen; onTapped: v.zen = false }

    // ---- Cull flagged this photo ----
    Item {
        id: banner
        visible: (v.flag.label || "") !== "" && !v.zen
        z: 7; y: 74; width: bannerRow.implicitWidth + 22; height: 44; x: (parent.width - width) / 2
        Rectangle { anchors.fill: parent; radius: 12; color: Qt.tint(theme.base, Qt.alpha(theme.rev, 0.12)); border.color: Qt.alpha(theme.rev, 0.55) }
        Row { id: bannerRow; x: 14; anchors.verticalCenter: parent.verticalCenter; spacing: 12
            Icon { anchors.verticalCenter: parent.verticalCenter; path: "M12 4l9 16H3zM12 10v4M12 17h.01"; size: 15; color: theme.rev }
            Text { anchors.verticalCenter: parent.verticalCenter; text: "Cull flagged this as " + String(v.flag.label || "").toLowerCase(); color: v.cFg; font.pointSize: UiState.pt(12.5); font.weight: Font.DemiBold }
            Text { anchors.verticalCenter: parent.verticalCenter; text: "It’s in the Cull bin, not rejected yet."; color: v.cFg2; font.pointSize: UiState.pt(12.5) }
            Repeater {
                model: [{ t: "Keep it", a: "keep" }, { t: "Reject", a: "rej" }]
                delegate: Item {
                    id: bb
                    required property var modelData
                    anchors.verticalCenter: parent.verticalCenter; width: bbt.implicitWidth + 22; height: 28
                    Rectangle { anchors.fill: parent; radius: 8; color: bh.hovered ? v.cHover : v.cS2; border.color: v.cLine }
                    Text { id: bbt; anchors.centerIn: parent; text: bb.modelData.t; color: v.cFg; font.pixelSize: 13; font.weight: Font.Medium }
                    HoverHandler { id: bh; cursorShape: Qt.PointingHandCursor }
                    TapHandler { onTapped: { if (bb.modelData.a === "keep") popout.keepFlagged(v.row); else v.decide("rej") } }
                    Accessible.role: Accessible.Button; Accessible.name: bb.modelData.t
                }
            }
        }
    }

    // ---- the bottom: the action bar over the filmstrip ----
    Item {
        id: bottom
        width: parent.width - v.sideW
        height: v.fh + 12 + 52 + v.tvh; anchors.bottom: parent.bottom; z: 4
        opacity: v.zen ? 0 : 1; enabled: !v.zen
        Behavior on opacity { NumberAnimation { duration: 300 } }
        transform: Translate { y: v.controlsSlide }
        Rectangle { anchors.fill: parent; gradient: Gradient { GradientStop { position: 0; color: Qt.alpha(v.cStage, 0) } GradientStop { position: 0.55; color: Qt.alpha(v.cStage, 0.7) } GradientStop { position: 1; color: Qt.alpha(v.cStage, 0.7) } } }

        // the action bar
        Item {
            id: bar
            objectName: "viewerActionBar"
            opacity: v.barOff ? 0 : 1; enabled: !v.barOff
            Behavior on opacity { NumberAnimation { duration: 220 } }
            transform: Translate { y: v.barOff ? 14 : 0; Behavior on y { NumberAnimation { duration: 260; easing.type: Easing.OutCubic } } }
            readonly property real availableWidth: parent.width
            // The bar stays centered in its row at every width: it never climbs over the photo or moves aside. What is beside it
            // makes room instead, in this order: the key hints go (they are only reminders), the zoom pill turns compact (no
            // percentage, Before / After as an icon), and a window too narrow even for that lifts the zoom pill above the bar's
            // row. The bar itself only shrinks when the viewer is narrower than it.
            y: (height - height * scale) / 2
            height: 52; width: barRow.implicitWidth + 12
            scale: Math.min(1, Math.max(1, availableWidth - 16) / width)
            x: (availableWidth - width * scale) / 2
            transformOrigin: Item.TopLeft
            readonly property real hintsEdge: availableWidth - 20 - keyboardHints.implicitWidth - 12
            readonly property bool hintsFit: v.barOff || x + width * scale <= hintsEdge
            readonly property bool pillCompact: !v.barOff && 20 + zoomPill.fullWidth + 12 > x
            readonly property bool pillLifted: !v.barOff && 20 + zoomPill.compactWidth + 12 > x
            Glass { anchors.fill: parent; frosted: false; radius: 16; tint: v.cCard; shadowOffsetA: 14; shadowBlurA: 40; shadowAlphaA: 0.5; shadowInset: 6; shadowAlphaB: 0 }
            Rectangle { anchors.fill: parent; radius: 16; color: "transparent"; border.color: v.cLine }
            Row {
                id: barRow
                x: 6; y: 6; spacing: 6; height: 40
                Repeater {
                    model: { void settings.shortcutRevision; return [{ d: "win", t: "Winner", k: settings.seq("accept_selection"), p: "M12 20s-7-4.4-7-10a4 4 0 017-2.6A4 4 0 0119 10c0 5.6-7 10-7 10z" },
                            { d: "keep", t: "Keep", k: settings.seq("keep_at_cursor"), p: "M5 12.5l4.5 4.5L19 7.5" },
                            { d: "rej", t: "Reject", k: settings.seq("reject_selection"), p: "M6 6l12 12M18 6L6 18" }] }
                    delegate: Item {
                        id: db
                        required property var modelData
                        readonly property bool on: v.curDec === modelData.d
                        readonly property color tone: v.decColor(modelData.d)
                        width: dRow.implicitWidth + 24; height: 38; y: 1
                        scale: dp.pressed ? 0.97 : 1
                        Behavior on scale { NumberAnimation { duration: 120 } }
                        Rectangle { anchors.fill: parent; radius: 11
                            color: db.on ? Qt.tint(theme.base, Qt.alpha(db.tone, 0.24)) : dh.hovered ? v.cHover : v.cS2
                            border.color: db.on ? Qt.alpha(db.tone, 0.7) : v.cLineSoft }
                        Row { id: dRow; x: 11; anchors.verticalCenter: parent.verticalCenter; spacing: 7
                            Icon { anchors.verticalCenter: parent.verticalCenter; path: db.modelData.p; size: 15; color: db.tone }
                            Text { anchors.verticalCenter: parent.verticalCenter; text: db.modelData.t; color: v.cFg; font.pixelSize: 13; font.weight: Font.Medium }
                            Item { anchors.verticalCenter: parent.verticalCenter; width: dk.width + 2; height: dk.height
                                Kbd { id: dk; x: 2; text: db.modelData.k } } }
                        HoverHandler { id: dh; cursorShape: Qt.PointingHandCursor }
                        TapHandler { id: dp; onTapped: v.decide(db.modelData.d) }
                        Accessible.role: Accessible.CheckBox; Accessible.checked: db.on; Accessible.name: db.modelData.t
                    }
                }
                Item { width: 11; height: 40; Rectangle { anchors.centerIn: parent; width: 1; height: 26; color: v.cLine } }
                Row {   // the rating
                    height: 40; leftPadding: 4; rightPadding: 4; spacing: 1
                    Repeater {
                        model: 5
                        delegate: Item {
                            id: st
                            required property int index
                            width: 26; height: 34; y: 3
                            readonly property bool on: v.curRating >= index + 1
                            Icon { anchors.centerIn: parent; path: "M12 3.5l2.6 5.4 5.9.8-4.3 4.1 1 5.8L12 16.8 6.8 19.6l1-5.8-4.3-4.1 5.9-.8z"; size: 17
                                color: st.on || sh.hovered ? theme.star : v.cFg3; filled: st.on }
                            HoverHandler { id: sh; cursorShape: Qt.PointingHandCursor }
                            TapHandler { onTapped: popout.rate(v.row, st.index + 1) }
                            Accessible.role: Accessible.Button; Accessible.name: (st.index + 1) + (st.index === 0 ? " star" : " stars")
                        }
                    }
                }
                Item { width: 11; height: 40; Rectangle { anchors.centerIn: parent; width: 1; height: 26; color: v.cLine } }
                Repeater {
                    // Delete's key is the one Settings > Shortcuts has; the others are the viewer's own and cannot be changed
                    // a clip leaves out what is for photos (side by side, export as a new file, focus assist)
                    model: { void settings.shortcutRevision; var del = settings.seq("delete_selection")
                             var photoOnly = [{ id: "compare", k: "C", tip: "Compare side by side (C)", path: "M4 5h7v14H4zM13 5h7v14h-7z" },
                            { id: "export", k: "X", tip: "Export this photo as a new file (X)", path: "M12 4v11M7.5 10.5L12 15l4.5-4.5M5 19h14" },
                            { id: "focus", k: "F", tip: "Focus assist (F, Shift+F colour)", icon: "focusAssist" }]
                             return (v.isClip ? [] : photoOnly).concat([
                            { id: "move", k: "M", tip: (v.isClip ? "Move this clip to… (M)" : "Move to… (M)"), icon: "movePhoto" },
                            { id: "coll", k: "B", tip: "Add to a collection (B)", icon: "addCollection" },
                            { id: "del", k: del, tip: (v.isClip ? "Delete this clip" : "Delete this photo") + (del ? " (" + del + ")" : ""), icon: "trash" }]) }
                    delegate: Item {
                        id: tb
                        required property var modelData
                        readonly property bool on: modelData.id === "focus" ? popout.assistOn : modelData.id === "coll" ? v.collOpen : modelData.id === "compare" ? v.comparing : false
                        objectName: "viewerTool_" + modelData.id
                        width: 38; height: 38; y: 1
                        Rectangle { anchors.fill: parent; radius: 11; color: tb.on ? Qt.alpha(theme.accent, 0.2) : th.hovered ? v.cHover : "transparent" }
                        Icon { anchors.horizontalCenter: parent.horizontalCenter; y: 5; name: tb.modelData.icon || ""; path: tb.modelData.path || ""; size: 20; strokeWidth: 1.7; color: tb.on ? theme.accentFg : th.hovered ? v.cFg : v.cFg2 }
                        Text { x: parent.width - width - 2; y: parent.height - height - 1; text: tb.modelData.k; color: v.cFg3; opacity: 0.9; font.pointSize: UiState.pt(8.5); font.weight: Font.Medium }
                        HoverHandler { id: th; cursorShape: Qt.PointingHandCursor }
                        TapHandler {
                            onTapped: {
                                var id = tb.modelData.id
                                if (id === "compare") v.toggleCompare()
                                else if (id === "export") v.exportThis()
                                else if (id === "focus") popout.toggleAssist()
                                else if (id === "move") v.moveRequested(v.row)
                                else if (id === "coll") v.collOpen = !v.collOpen
                                else if (id === "del") popout.delete(v.row)
                            }
                        }
                        HoverTip { tip: tb.modelData.tip; hovered: th.hovered }
                        Component.onCompleted: { if (modelData.id === "coll") v.collButton = tb }
                        Accessible.role: Accessible.Button; Accessible.name: modelData.tip
                    }
                }
                Item { width: 11; height: 40; Rectangle { anchors.centerIn: parent; width: 1; height: 26; color: v.cLine } }
                SButton {
                    objectName: "viewerEditRawButton"
                    // Edit RAW for a raw (developed from its sensor data), Edit for a JPEG, TIFF, PNG or WebP (the same tools on its pixels)
                    readonly property bool picture: ["JPG", "JPEG", "JPE", "PNG", "TIF", "TIFF", "WEBP"].indexOf(String(v.cur.ext || "").toUpperCase()) >= 0
                    // a clip: Edit, on the frame on show, for the whole clip (the bar above the picture switches to this frame alone)
                    visible: v.rawEditor !== null && (v.cur.raw === true || picture || v.isClip)
                    text: v.cur.raw === true ? "Edit RAW" : "Edit"; variant: v.rawEditing ? "primary" : "ghost"; h: 38; hpad: 12
                    enabled: !v.opening && (!v.rawEditing || !v.rawEditor.saving) && !(v.isClip && (clips.looking || v.clipEditOpening))
                    onClicked: {
                        if (v.rawEditing) v.rawEditor.done()        // closing the panel keeps the edit (saved in the background)
                        else if (v.isClip) v.editClip("clip")
                        else { popout.compare.close(); v.rawEditor.open(v.curPath) }
                    }
                }
                Item { visible: v.clipEditing; width: 1; height: 40 }
                Rectangle {   // a clip being edited: what the edit is for, the whole clip (its look) or this frame alone
                    id: scopeSwitch
                    objectName: "viewerClipScope"
                    visible: v.clipEditing
                    y: 1; width: scopeRow.implicitWidth + 6; height: 38; radius: 11
                    color: v.cS2; border.color: v.cLineSoft
                    Row {
                        id: scopeRow; x: 3; anchors.verticalCenter: parent.verticalCenter; spacing: 2
                        Repeater {
                            model: [{ id: "clip", t: "Whole clip", tip: "Every frame, on the video as it plays (P). Clarity, texture, sharpening, noise and vignette show once saved." },
                                    { id: "frame", t: "This frame", tip: "Only the frame on show, masks and retouching too" }]
                            delegate: Rectangle {
                                id: sc
                                required property var modelData
                                readonly property bool on: v.clipEditScope === modelData.id
                                objectName: "viewerClipEditScope_" + modelData.id
                                width: scopeText.implicitWidth + 24; height: 32; radius: 9
                                color: on ? theme.accent : sh3.hovered ? v.cHover : "transparent"
                                Text { id: scopeText; anchors.centerIn: parent; text: sc.modelData.t; color: sc.on ? theme.onAccent : v.cFg2; font.pixelSize: 13
                                       font.weight: sc.on ? Font.DemiBold : Font.Normal }
                                HoverHandler { id: sh3; cursorShape: Qt.PointingHandCursor }
                                TapHandler { enabled: !sc.on && !v.clipEditOpening; onTapped: v.editClip(sc.modelData.id) }
                                HoverTip { tip: sc.modelData.id === "frame" && sc.on ? "Frame " + Math.round((v.clipEditMs - 1) / clipStage.frameMs) + " only, masks and retouching too" : sc.modelData.tip
                                           hovered: sh3.hovered }
                                Accessible.role: Accessible.RadioButton; Accessible.checked: on; Accessible.name: modelData.t
                            }
                        }
                    }
                }
                Item {   // Edit in PhotoCraft: the separate full editor
                    id: edit
                    visible: !v.isClip                   // the editor edits pictures; a clip has its own tools
                    readonly property bool can: popout.canEdit && editor.available && UiState.vwScene !== "noedit"
                    width: eRow.implicitWidth + 26; height: 38; y: 1
                    scale: ep.pressed && can ? 0.98 : 1
                    Rectangle { anchors.fill: parent; radius: 11
                        color: edit.can ? (eh2.hovered ? Qt.lighter(theme.accent, 1.08) : theme.accent) : v.cBtn
                        border.color: edit.can ? Qt.tint(theme.accent, Qt.rgba(1, 1, 1, 0.25)) : v.cLineSoft }
                    Row { id: eRow; x: 12; anchors.verticalCenter: parent.verticalCenter; spacing: 8
                        Icon { anchors.verticalCenter: parent.verticalCenter; path: "M4 20l1-4.2L16.6 4.2a2 2 0 012.8 0l.4.4a2 2 0 010 2.8L8.2 19zM14.5 6.4l3.1 3.1"; size: 18; color: edit.can ? theme.onAccent : v.cFg3 }
                        Text { anchors.verticalCenter: parent.verticalCenter; text: edit.can ? "Edit in PhotoCraft" : "Edit"; color: edit.can ? theme.onAccent : v.cFg3; font.pixelSize: 13; font.weight: Font.DemiBold }
                        Item { id: ek; anchors.verticalCenter: parent.verticalCenter; width: ekt.implicitWidth + 12; height: 18
                            Rectangle { anchors.fill: parent; radius: 5; color: edit.can ? Qt.rgba(1, 1, 1, 0.28) : "transparent"; border.color: edit.can ? Qt.alpha(theme.onAccent, 0.35) : v.cLine }
                            Text { id: ekt; anchors.centerIn: parent; text: "E"; color: edit.can ? theme.onAccent : v.cFg3; font.pixelSize: 10; font.weight: Font.Medium } } }
                    HoverHandler { id: eh2; cursorShape: edit.can ? Qt.PointingHandCursor : Qt.ArrowCursor }
                    TapHandler { id: ep; onTapped: v.openEditor() }
                    HoverTip { tip: edit.can ? "Open this photo in PhotoCraft (E)" : "PhotoCraft is not installed. Install it from Settings › Editor."; hovered: eh2.hovered }
                    Accessible.role: Accessible.Button; Accessible.name: edit.can ? "Edit in PhotoCraft" : "Edit in PhotoCraft (not connected)"
                }
                Item { width: 11; height: 40; Rectangle { anchors.centerIn: parent; width: 1; height: 26; color: v.cLine } }
                Item {   // put the bar away
                    id: hideBtn
                    width: 30; height: 38; y: 1
                    Rectangle { anchors.fill: parent; radius: 11; color: hb.hovered ? v.cHover : "transparent" }
                    Icon { anchors.centerIn: parent; path: "M6 9l6 6 6-6"; size: 16; strokeWidth: 1.8; color: hb.hovered ? v.cFg : v.cFg2 }
                    HoverHandler { id: hb; cursorShape: Qt.PointingHandCursor }
                    TapHandler { onTapped: popout.setBarHidden(true) }
                    HoverTip { tip: "Hide this bar (Tab)"; hovered: hb.hovered }
                    Accessible.role: Accessible.Button; Accessible.name: "Hide the action bar"
                }
            }
        }

        // Restore beside Fit/100%, with the same reserved space below the photo.
        Item {
            id: showTab
            objectName: "barTab"
            parent: v
            z: 10
            visible: opacity > 0.01
            opacity: v.barOff && !v.zen && v.barAllowed ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 220 } }
            // a clip has no zoom pill: the tab sits at the left above its transport row, which would otherwise be under it
            width: restoreLabel.implicitWidth + 42; height: 30
            x: v.isClip ? 24 : zoomPill.x + zoomPill.width + 8
            y: v.isClip ? v.height - v.fh - v.tvh - 2 - height - 6 : zoomPill.y
            Rectangle { anchors.fill: parent; radius: 7; color: sb.hovered ? v.cHover : v.cBtn; border.color: v.cLine }
            Icon { x: 8; anchors.verticalCenter: parent.verticalCenter; name: "chevUp"; size: 14; color: v.cFg2 }
            Text { id: restoreLabel; x: 28; anchors.verticalCenter: parent.verticalCenter; text: "Show toolbar"; color: v.cFg2; font.pixelSize: 12 }
            HoverHandler { id: sb; cursorShape: Qt.PointingHandCursor }
            TapHandler { enabled: v.barOff; onTapped: popout.setBarHidden(false) }
            HoverTip { tip: "Show the action bar (Tab)"; hovered: sb.hovered }
            Accessible.role: Accessible.Button; Accessible.name: "Show the action bar"
        }

        // a clip's transport, just above the filmstrip: play, where it is, the whole clip to scrub, its length and the sound
        Item {
            id: transport
            objectName: "viewerClipTransport"
            visible: v.isClip
            x: 24; y: 52 + 10; width: parent.width - 48; height: v.tvh - 4
            Rectangle {
                id: playBtn
                objectName: "viewerClipPlay"
                width: 30; height: 30; radius: 15; anchors.verticalCenter: parent.verticalCenter
                color: clipStage.playing ? theme.accent : (ph.hovered ? v.cHover : v.cBtn)
                Shape {   // a play triangle, or two pause bars
                    anchors.centerIn: parent; width: 12; height: 12; preferredRendererType: Shape.CurveRenderer
                    ShapePath { strokeWidth: 0; fillColor: clipStage.playing ? theme.onAccent : v.cFg
                        PathSvg { path: clipStage.playing ? "M1 0h3.5v12H1zM7.5 0H11v12H7.5z" : "M2 0l10 6-10 6z" } }
                }
                HoverHandler { id: ph; cursorShape: Qt.PointingHandCursor }
                TapHandler { onTapped: clipStage.toggle() }
                HoverTip { tip: clipStage.playing ? "Pause (P)" : "Play (P)"; hovered: ph.hovered }
                Accessible.role: Accessible.Button; Accessible.name: clipStage.playing ? "Pause" : "Play"
            }
            Text {
                id: timeText
                objectName: "viewerClipTime"
                x: playBtn.width + 12; anchors.verticalCenter: parent.verticalCenter; width: 84
                text: v.timecode(clipStage.position); color: v.cFg; font.pixelSize: 13; font.family: "Consolas"
            }
            Item {
                id: scrub
                objectName: "viewerClipScrub"
                visible: !v.framing                  // Frames mode: the strip below is the whole clip, to scrub on
                x: timeText.x + timeText.width + 8; width: parent.width - x - endText.width - muteBtn.width - framesBtn.width - 36; height: parent.height
                readonly property real frac: clipStage.duration > 0 ? clipStage.position / clipStage.duration : 0
                Rectangle { id: track; anchors.verticalCenter: parent.verticalCenter; width: parent.width; height: 4; radius: 2; color: v.cLine }
                Rectangle { anchors.verticalCenter: parent.verticalCenter; width: parent.width * scrub.frac; height: 4; radius: 2; color: theme.accent }
                Rectangle {
                    anchors.verticalCenter: parent.verticalCenter; x: parent.width * scrub.frac - width / 2
                    width: sh.hovered || scrubDrag.pressed ? 14 : 12; height: width; radius: width / 2; color: v.cFg
                }
                HoverHandler { id: sh; cursorShape: Qt.PointingHandCursor }
                MouseArea {
                    id: scrubDrag
                    anchors.fill: parent
                    function seekTo(x) { clipStage.seek(Math.max(0, Math.min(1, x / width)) * clipStage.duration) }
                    onPressed: (m) => { clipStage.beginScrub(); seekTo(m.x) }
                    onPositionChanged: (m) => { if (pressed) seekTo(m.x) }
                    onReleased: clipStage.endScrub()
                }
                Accessible.role: Accessible.Slider; Accessible.name: "Position in the clip"
            }
            Text {
                id: endText
                x: v.framing ? timeText.x + timeText.width + 4 : scrub.x + scrub.width + 12; anchors.verticalCenter: parent.verticalCenter
                text: (v.framing ? "/  " : "") + v.timecode(clipStage.duration); color: v.cFg3; font.pixelSize: 13; font.family: "Consolas"
            }
            Text {
                visible: v.framing && x > endText.x + endText.width + 16
                anchors.right: framesBtn.left; anchors.rightMargin: 14; anchors.verticalCenter: parent.verticalCenter
                text: clipStrip.holding !== "" ? "The stage shows the frame under the handle" : "Drag a handle to trim \u00b7 hold it for single frames"
                color: v.cFg3; font.pixelSize: 12
            }
            SButton {   // Frames mode on (T); in it, back to the files (Save frame is in the Clip panel, and in the editor's Save\u2026)
                id: framesBtn
                objectName: v.framing ? "viewerFilesButton" : "viewerFramesButton"
                anchors.right: muteBtn.left; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                h: 30; hpad: 12
                // a clip with edits not yet saved into it says so: Frames mode has Save options
                text: v.framing ? "Files  Esc" : v.clipEdits.any ? "Edited \u00b7 Save in Frames  T" : "Frames  T"
                variant: "ghost"
                onClicked: { if (v.framing) { v.framing = false; v.refocus() } else { v.framing = true; clipStage.pause() } }
            }
            Item {   // the sound: the icon mutes and unmutes, the slider beside it sets how loud (a wheel over either, too)
                id: muteBtn
                objectName: "viewerClipSound"
                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                width: 30 + 6 + volTrack.width + 8; height: 30
                readonly property real level: clipStage.muted ? 0 : clipStage.volume
                function setLevel(x) { clipStage.volume = Math.max(0, Math.min(1, x)); clipStage.muted = clipStage.volume <= 0.001 }
                WheelHandler {
                    target: null; acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                    onWheel: (e) => { var d = e.angleDelta.y !== 0 ? e.angleDelta.y : e.pixelDelta.y * 3
                                      muteBtn.setLevel((clipStage.muted ? 0 : clipStage.volume) + d / 120 * 0.05); e.accepted = true }
                }
                Rectangle {
                    id: muteIcon
                    width: 30; height: 30; radius: 8; color: mh2.hovered ? v.cHover : "transparent"
                    Icon { anchors.centerIn: parent; size: 16; color: clipStage.muted ? v.cFg3 : v.cFg2
                           path: clipStage.muted || clipStage.volume <= 0.001 ? "M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6"
                               : clipStage.volume < 0.5 ? "M4 9h4l5-4v14l-5-4H4zM16.5 8.5a5 5 0 010 7"
                               : "M4 9h4l5-4v14l-5-4H4zM16.5 8.5a5 5 0 010 7M19 6a8.5 8.5 0 010 12" }
                    HoverHandler { id: mh2; cursorShape: Qt.PointingHandCursor }
                    TapHandler { onTapped: { if (clipStage.muted && clipStage.volume <= 0.001) clipStage.volume = 0.5; clipStage.muted = !clipStage.muted } }
                    HoverTip { tip: clipStage.muted ? "Unmute" : "Mute"; hovered: mh2.hovered }
                    Accessible.role: Accessible.Button; Accessible.name: clipStage.muted ? "Unmute" : "Mute"
                }
                Item {
                    id: volTrack
                    objectName: "viewerClipVolume"
                    x: 36; width: 76; height: 30
                    Rectangle { anchors.verticalCenter: parent.verticalCenter; width: parent.width; height: 4; radius: 2; color: v.cLine }
                    Rectangle { anchors.verticalCenter: parent.verticalCenter; width: parent.width * muteBtn.level; height: 4; radius: 2
                                color: clipStage.muted ? v.cFg3 : v.cFg2 }
                    Rectangle {
                        anchors.verticalCenter: parent.verticalCenter; x: parent.width * muteBtn.level - width / 2
                        width: vh.hovered || volDrag.pressed ? 12 : 10; height: width; radius: width / 2; color: v.cFg
                    }
                    HoverHandler { id: vh; cursorShape: Qt.PointingHandCursor }
                    MouseArea {
                        id: volDrag
                        anchors.fill: parent; anchors.leftMargin: -6; anchors.rightMargin: -6
                        preventStealing: true
                        onPressed: (m) => muteBtn.setLevel((m.x - 6) / volTrack.width)
                        onPositionChanged: (m) => { if (pressed) muteBtn.setLevel((m.x - 6) / volTrack.width) }
                    }
                    HoverTip { tip: "Volume " + Math.round(muteBtn.level * 100) + "%"; hovered: vh.hovered || volDrag.pressed }
                    Accessible.role: Accessible.Slider; Accessible.name: "Volume"
                }
            }
        }

        // the filmstrip: full width, the photo you are on in the middle, the two beside it lifted a little
        Item {
            id: strip
            objectName: "viewerFilmstrip"
            property real wheelRemainder: 0
            function scrollWheel(event) {
                if (v.framing) { event.accepted = true; return }      // Frames mode: the strip is the clip, not the folder
                var pixels = event.pixelDelta.x !== 0 ? event.pixelDelta.x : event.pixelDelta.y
                var delta = pixels !== 0 ? pixels : event.angleDelta.x !== 0 ? event.angleDelta.x : event.angleDelta.y
                var threshold = pixels !== 0 ? 40 : 120
                wheelRemainder += delta
                var steps = Math.trunc(wheelRemainder / threshold)
                if (steps !== 0) {
                    wheelRemainder -= steps * threshold
                    v.step(-steps)
                }
                wheelReset.restart()
                event.accepted = true
            }
            Timer { id: wheelReset; interval: 180; onTriggered: strip.wheelRemainder = 0 }
            WheelHandler {
                target: null
                acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                onWheel: (event) => strip.scrollWheel(event)
            }
            y: 52 + 12 + v.tvh; width: parent.width; height: v.fh
            Rectangle { anchors.fill: parent; color: v.cCard }
            Rectangle { width: parent.width; height: 1; color: v.cLineSoft }
            readonly property int th: Math.round((v.fh - 16) / 1.25)
            readonly property int tw: Math.round(th * 1.5)
            readonly property int lift: Math.round(th * 0.1)
            ClipStrip {
                id: clipStrip
                anchors.fill: parent; anchors.topMargin: 6
                visible: v.framing
                view: v
                path: v.framing ? v.curPath : ""
                duration: v.clipLength
                fps: 1000 / clipStage.frameMs
                aspect: { void clips.revision; var i = clips.info(v.curPath); return i.width > 0 && i.height > 0 ? i.width / i.height : 16 / 9 }
                position: clipStage.position
                keyframes: v.framing ? clips.keyframes(v.curPath) : []
                trimIn: v.trimIn
                trimOut: v.trimEnd
                table: clipStage.table                          // the look as it is being edited, too
                editedFrames: v.clipEdits.frames
                onSeekRequested: (ms) => clipStage.seek(ms)
                onScrubStarted: clipStage.beginScrub()
                onScrubEnded: clipStage.endScrub()
                onTrimMoved: (a, b) => v.setTrim(a, b)
                onFilesRequested: v.framing = false
            }
            ListView {
                id: film
                visible: !v.framing
                anchors.fill: parent; anchors.topMargin: 8
                orientation: ListView.Horizontal
                model: photos
                spacing: 7; clip: true
                interactive: false
                cacheBuffer: 2000
                leftMargin: width / 2 - strip.tw / 2; rightMargin: width / 2 - strip.tw / 2
                currentIndex: Math.max(0, v.row)
                highlightRangeMode: ListView.StrictlyEnforceRange
                preferredHighlightBegin: width / 2 - strip.tw / 2; preferredHighlightEnd: width / 2 + strip.tw / 2
                highlightMoveDuration: grip.dragging || !v.shown ? 0 : 550
                highlight: Item {}
                highlightFollowsCurrentItem: true
                delegate: Item {
                    id: fs
                    required property int index
                    required property string path
                    required property string decision
                    required property string name
                    readonly property int dist: Math.abs(index - v.row)
                    readonly property real target: dist === 0 ? 1 : dist === 1 ? 0.4 : 0
                    property real l: target
                    Behavior on l { enabled: !grip.dragging && v.shown; SequentialAnimation { PauseAnimation { duration: fs.dist * 18 } NumberAnimation { duration: 550; easing.type: Easing.OutQuint } } }
                    readonly property bool cur: dist === 0
                    readonly property bool flagged: { void cull.view; return (popout.flagFor(index).label || "") !== "" }
                    width: strip.tw; height: film.height
                    opacity: 0.5 + l * 0.5
                    // ListView owns the delegate's position. Lift a child instead:
                    // its initial layout otherwise overwrites the root y binding.
                    Item {
                        objectName: "filmstripThumb_" + fs.index
                        width: parent.width; height: strip.th
                        y: (film.height - height) / 2 - 4 - fs.l * strip.lift
                    Rectangle { anchors.fill: parent; radius: 7; color: v.cDeep; border.width: 2; border.color: fs.cur ? v.cFg : "transparent"
                        layer.enabled: fs.cur; layer.effect: MultiEffect { shadowEnabled: true; shadowColor: Qt.rgba(0, 0, 0, 0.55); shadowBlur: 0.5; shadowVerticalOffset: 10 } }
                    RoundClip { anchors.fill: parent; anchors.margins: 2; radius: 5
                        ThumbImage { anchors.fill: parent; path: v.visible || v.shown ? fs.path : ""; bucket: strip.th > 100 ? 360 : 240; desaturate: fs.decision === "rej" && v.dimRejected ? 0.9 : 0 }
                        Rectangle { anchors.fill: parent; color: "black"; opacity: fs.decision === "rej" && v.dimRejected ? 0.4 : 0 }
                        Rectangle { visible: fs.flagged; anchors.bottom: parent.bottom; width: parent.width; height: 3; color: v.decColor("rev") }
                    }
                    Rectangle { x: parent.width - 4 - 9 - 2; y: 4 + 2; width: 9; height: 9; radius: 4.5; color: v.decColor(fs.decision); border.width: 1.5; border.color: Qt.rgba(0, 0, 0, 0.55) }
                    Text { x: 6; y: parent.height - height - 5; text: fs.index + 1; visible: fs.cur || fh.hovered; color: "white"; font.pixelSize: 9; font.weight: Font.DemiBold; style: Text.Outline; styleColor: Qt.rgba(0, 0, 0, 0.6) }
                    }
                    HoverHandler { id: fh; cursorShape: Qt.PointingHandCursor }
                    TapHandler { onTapped: v.go(fs.index) }
                    Accessible.role: Accessible.Button; Accessible.name: fs.name
                }
            }
            // the grip on the strip's top edge: drag it up for a taller strip and bigger thumbnails, down for a shorter one with more of them
            Item {
                id: grip
                property bool dragging: false
                x: 0; y: -5; width: parent.width; height: 14; z: 30
                Rectangle { anchors.horizontalCenter: parent.horizontalCenter; y: 5; width: gh.hovered || grip.dragging ? 60 : 44; height: 4; radius: 2; color: gh.hovered || grip.dragging ? v.cFg3 : v.cLine
                    Behavior on width { NumberAnimation { duration: 150 } } }
                HoverHandler { id: gh; cursorShape: Qt.SizeVerCursor }
                MouseArea {
                    id: gm
                    anchors.fill: parent; cursorShape: Qt.SizeVerCursor
                    property real y0: 0; property int h0: 0
                    onPressed: (m) => { y0 = gm.mapToItem(v, m.x, m.y).y; h0 = v.fh; grip.dragging = true; grip.forceActiveFocus() }
                    onPositionChanged: (m) => { if (pressed) popout.setStripHeight(h0 + (y0 - gm.mapToItem(v, m.x, m.y).y)) }
                    onReleased: { grip.dragging = false; popout.saveStripHeight() }
                }
                activeFocusOnTab: true
                Keys.onUpPressed: { popout.setStripHeight(v.fh + 16); popout.saveStripHeight() }
                Keys.onDownPressed: { popout.setStripHeight(v.fh - 16); popout.saveStripHeight() }
                Keys.onPressed: (e) => { if (e.key !== Qt.Key_Up && e.key !== Qt.Key_Down) { v.forceActiveFocus(); e.accepted = false } }
                Accessible.role: Accessible.Slider; Accessible.name: "Resize the filmstrip. Drag, or use the up and down arrow keys."
            }
        }
    }

    // ---- zoom pill and key hints, above the strip ----
    // Frames mode's Clip panel: the trim as numbers, and Save frame
    Rectangle {
        id: clipPanel
        objectName: "viewerClipPanel"
        visible: v.shown && v.framing && v.isClip && !v.zen && !v.comparing && !v.clipEditing     // the editor takes the side while a clip is edited
        width: Math.min(v.width * 0.4, v.width <= 850 ? 282 : 340)
        anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom; anchors.topMargin: 52
        z: 6
        color: v.cCard
        Rectangle { width: 1; height: parent.height; color: v.cLine }
        MouseArea { anchors.fill: parent; onWheel: (w) => { w.accepted = true } }
        Text { x: 22; y: 18; text: "Clip"; color: v.cFg; font.pixelSize: 17; font.weight: Font.DemiBold }
        Rectangle { y: 58; width: parent.width; height: 1; color: v.cLineSoft }
        Flickable {
            id: clipPanelScroll
            objectName: "viewerClipPanelScroll"
            x: 0; y: 59; width: parent.width; height: parent.height - 59 - 65
            contentHeight: clipPanelBody.height + 34; clip: true
            boundsBehavior: Flickable.StopAtBounds
        Column {
            id: clipPanelBody
            x: 22; y: 17; width: parent.width - 44; spacing: 10
            Text { text: "TRIM"; color: v.cFg3; font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 0.8 }
            Row {
                width: parent.width; spacing: 8
                Repeater {
                    model: [{ t: "In", ms: v.trimIn, amber: true, id: "In" }, { t: "Out", ms: v.trimEnd, amber: true, id: "Out" }, { t: "Length", ms: v.trimEnd - v.trimIn, amber: false, id: "Length" }]
                    delegate: Rectangle {
                        required property var modelData
                        objectName: "viewerClip" + modelData.id
                        property string value: v.timecode(modelData.ms)
                        width: (parent.width - 16) / 3; height: 50; radius: 8; color: v.cS2; border.color: v.cLineSoft
                        Text { x: 10; y: 7; text: parent.modelData.t; color: v.cFg3; font.pixelSize: 11 }
                        Text { x: 8; y: 24; text: parent.value; color: parent.modelData.amber ? clipStrip.amber : v.cFg; font.pixelSize: 13; font.family: "Consolas"
                               width: parent.width - 12; height: 18; fontSizeMode: Text.HorizontalFit; minimumPixelSize: 9 }
                    }
                }
            }
            Text {
                width: parent.width; wrapMode: Text.WordWrap; color: v.cFg2; font.pixelSize: 12; lineHeight: 1.2
                text: "Drag the handles on the strip. Hold one to pick a single frame. I and O set them at the playhead."
            }
            SButton {
                objectName: "viewerClipResetTrim"
                visible: v.trimIn > 0 || v.trimOut > 0
                text: "Keep the whole clip"; variant: "ghost"; h: 28; hpad: 10
                onClicked: v.setTrim(0, v.clipLength)
            }
            // ---- saving: the trim and the edits, into the clip (Save) or beside it (Save as copy) ----
            Item { width: 1; height: 8 }
            Text { text: "SAVE"; color: v.cFg3; font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 0.8 }
            Text {
                visible: v.clipEdits.any || !v.canCut
                width: parent.width; wrapMode: Text.WordWrap; color: v.cFg2; font.pixelSize: 12; lineHeight: 1.2
                text: v.clipEdits.any
                      ? "With edits, every frame" + (v.trimmed ? " of the part kept" : "") + " is written again, as an H.264 MP4 at very high quality, with the clip's sound."
                      : "MP4 and MOV clips can be saved trimmed, without re-encoding them. Quick Export copies this one whole."
            }
            Repeater {
                model: v.canCut && !v.clipEdits.any ? ["fast", "exact"] : []
                delegate: Rectangle {
                    id: cutCard
                    required property string modelData
                    readonly property bool on: clips.cutMode === modelData
                    objectName: "viewerCut_" + modelData
                    width: parent.width; height: cutText.y + cutText.height + 12; radius: 9
                    color: on ? Qt.alpha(theme.accent, 0.12) : cch.hovered ? v.cHover : v.cS2
                    border.color: on ? Qt.alpha(theme.accent, 0.75) : v.cLineSoft
                    Rectangle { x: 12; y: 13; width: 14; height: 14; radius: 7; color: "transparent"; border.width: cutCard.on ? 4 : 1.5
                                border.color: cutCard.on ? theme.accent : v.cFg3 }
                    Text { x: 36; y: 10; text: cutCard.modelData === "fast" ? "Fast cut" : "Exact cut"; color: v.cFg; font.pixelSize: 13; font.weight: Font.DemiBold }
                    Text {
                        id: cutText
                        x: 36; y: 30; width: parent.width - 48; wrapMode: Text.WordWrap; color: v.cFg2; font.pixelSize: 12; lineHeight: 1.15
                        text: cutCard.modelData === "fast"
                              ? (v.keyBefore >= v.trimIn - 1 ? "Instant, no quality loss. Your In is a keyframe: it starts right there."
                                 : "Instant, no quality loss. Starts on the keyframe before your In: " + v.timecode(v.keyBefore) + ", frame " + Math.round(v.keyBefore / clipStage.frameMs) + ".")
                              : "Instant, no quality loss, and it starts on your In frame. A few older players show the frames before it."
                    }
                    HoverHandler { id: cch; cursorShape: Qt.PointingHandCursor }
                    TapHandler { onTapped: clips.setCutMode(cutCard.modelData) }
                    Accessible.role: Accessible.RadioButton; Accessible.checked: on; Accessible.name: modelData === "fast" ? "Fast cut" : "Exact cut"
                }
            }
            // Save options: Save as copy writes the clip beside it ("_trim", or "_edit" with edits); Save writes it as the clip itself
            // (the original to the Recycle Bin). Without edits a trim is a lossless cut (MP4 and MOV); with edits every frame is written.
            Item {
                id: saveOpts
                objectName: "viewerSaveOptions"
                visible: v.canCut || v.clipEdits.any
                readonly property bool busy: clips.cutting || clips.looking
                readonly property bool can: !busy && v.trimEnd - v.trimIn >= 1 && (v.clipEdits.any || v.trimmed || v.canCut)
                width: soRow.implicitWidth + 28; height: 34
                opacity: can || busy ? 1 : 0.5
                scale: sot.pressed && can ? 0.97 : 1
                Rectangle { anchors.fill: parent; radius: 10; color: soh.hovered && saveOpts.can ? Qt.tint(theme.accent, Qt.alpha(theme.lift, 0.10)) : theme.accent }
                Row {
                    id: soRow; anchors.centerIn: parent; spacing: 8
                    Text { anchors.verticalCenter: parent.verticalCenter; color: theme.onAccent; font.pixelSize: 13; font.weight: Font.Medium
                           text: clips.cutting ? "Saving… " + Math.round(clips.cutProgress * 100) + "%"
                                 : clips.looking ? "Saving… " + Math.round(clips.lookProgress * 100) + "%" : "Save options" }
                    Icon { visible: !saveOpts.busy; anchors.verticalCenter: parent.verticalCenter; path: "M6 9l6 6 6-6"; size: 14; strokeWidth: 1.8; color: theme.onAccent }
                }
                HoverHandler { id: soh; cursorShape: saveOpts.can ? Qt.PointingHandCursor : Qt.ArrowCursor }
                TapHandler { id: sot; enabled: saveOpts.can; onTapped: saveMenu.open() }
                Accessible.role: Accessible.ButtonMenu; Accessible.name: "Save options"
                Popover {
                    id: saveMenu
                    objectName: "viewerSaveMenu"
                    placement: 2
                    x: 0                                  // under the button, left edges aligned
                    minWidth: Math.max(150, saveOpts.width - 14)
                    // after the popup has handed the focus back; not when Save has just put its question up (Return answers that)
                    onClosed: Qt.callLater(function() { if (!saveTrimCard.visible) v.refocus() })
                    PopItem {
                        objectName: "viewerSaveAsCopy"
                        label: "Save as copy"
                        enabled: v.clipEdits.any || v.canCut
                        onClicked: { saveMenu.close(); v.saveClip(false) }
                    }
                    PopItem {
                        objectName: "viewerSaveInPlace"
                        label: "Save"
                        enabled: v.clipEdits.any || (v.trimmed && v.canCut)          // nothing trimmed or edited: nothing to save
                        onClicked: { saveMenu.close(); saveTrimCard.open() }
                    }
                }
            }
            Rectangle {   // the clip being saved with its edits: how far (Stop is on the bar above the picture)
                objectName: "viewerLookProgress"
                visible: clips.looking && clips.lookClip === v.curPath
                width: parent.width; height: 6; radius: 3; color: v.cS2
                Rectangle { width: parent.width * clips.lookProgress; height: parent.height; radius: 3; color: theme.accent }
            }

            // ---- the clip's edits: its look on every frame, frames edited on their own; they stay with the clip until it is saved ----
            Item { width: 1; height: 8; visible: v.rawEditor !== null }
            Text { visible: v.rawEditor !== null; text: "EDIT"; color: v.cFg3; font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 0.8 }
            Text {
                visible: v.rawEditor !== null
                width: parent.width; wrapMode: Text.WordWrap; color: v.cFg2; font.pixelSize: 12; lineHeight: 1.2
                text: !v.clipEdits.any
                      ? "Edit on the frame on show: Whole clip gives every frame the look; This frame edits it alone, masks and retouching too. Save options writes the edits into the clip."
                      : (v.clipEdits.look ? "A look on every frame" : "No look on the whole clip")
                        + (v.clipEdits.frames.length ? " · " + v.clipEdits.frames.length + (v.clipEdits.frames.length === 1 ? " frame" : " frames") + " edited on their own" : "")
                        + ". Not in the clip until it is saved."
            }
            Row {
                visible: v.rawEditor !== null
                spacing: 8
                SButton {
                    objectName: "viewerEditWholeClip"
                    text: "Edit whole clip"; variant: "normal"; h: 32; hpad: 12
                    enabled: !clips.looking && !v.clipEditOpening
                    onClicked: v.editClip("clip")
                }
                SButton {
                    objectName: "viewerEditThisFrame"
                    text: "Edit this frame"; variant: "normal"; h: 32; hpad: 12
                    enabled: !clips.looking && !v.clipEditOpening
                    onClicked: v.editClip("frame")
                }
            }
            Flow {   // the frames edited on their own: go to one, or take its edit off
                visible: v.clipEdits.frames.length > 0
                width: parent.width; spacing: 6
                Repeater {
                    model: v.clipEdits.frames
                    delegate: Rectangle {
                        required property var modelData
                        objectName: "viewerEditedFrame_" + modelData
                        width: efRow.implicitWidth + 16; height: 26; radius: 13; color: v.cS2; border.color: v.cLineSoft
                        Row {
                            id: efRow; anchors.centerIn: parent; spacing: 6
                            Text {
                                text: "Frame " + Math.round((parent.parent.modelData - 1) / clipStage.frameMs); color: v.cFg; font.pixelSize: 12
                                TapHandler { onTapped: { clipStage.pause(); clipStage.seek(parent.parent.parent.modelData) } }
                            }
                            Text {
                                text: "×"; color: v.cFg3; font.pixelSize: 13
                                TapHandler { onTapped: clips.clearFrameEdit(v.curPath, parent.parent.parent.modelData) }
                                Accessible.role: Accessible.Button; Accessible.name: "Take this frame's edit off"
                            }
                        }
                    }
                }
            }
            SButton {
                objectName: "viewerClearEdits"
                visible: v.clipEdits.any
                text: "Clear the edits"; variant: "ghost"; h: 28; hpad: 10
                enabled: !clips.looking
                onClicked: clips.clearEdits(v.curPath)
            }

            // ---- a frame as a photo ----
            Item { width: 1; height: 8 }
            Text { text: "SAVE FRAME AS PHOTO"; color: v.cFg3; font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 0.8 }
            Text {
                width: parent.width; wrapMode: Text.WordWrap; color: v.cFg; font.pixelSize: 13
                text: { void clips.revision; var i = clips.info(v.curPath); return "Frame " + v.frameNo + (i.width ? " · " + i.width + " × " + i.height : "") }
            }
            Row {
                spacing: 6
                Repeater {
                    model: ["JPEG", "TIFF"]
                    delegate: Rectangle {
                        required property string modelData
                        readonly property bool on: v.frameFormat === modelData
                        objectName: "viewerFrameFormat_" + modelData
                        width: 64; height: 28; radius: 7
                        color: on ? Qt.alpha(theme.accent, 0.2) : ffh.hovered ? v.cHover : v.cS2
                        border.color: on ? Qt.alpha(theme.accent, 0.7) : v.cLineSoft
                        Text { anchors.centerIn: parent; text: parent.modelData; color: v.cFg; font.pixelSize: 12 }
                        HoverHandler { id: ffh; cursorShape: Qt.PointingHandCursor }
                        TapHandler { onTapped: v.frameFormat = parent.modelData }
                        Accessible.role: Accessible.RadioButton; Accessible.checked: on; Accessible.name: modelData
                    }
                }
            }
            SButton {
                objectName: "viewerClipPanelSaveFrame"
                text: clips.saving ? "Saving…" : "Save frame"; variant: "primary"; h: 32; hpad: 14
                enabled: !clips.saving
                onClicked: v.saveFrame()
            }
            Text {
                width: parent.width; wrapMode: Text.WordWrap; color: v.cFg3; font.pixelSize: 12; lineHeight: 1.2
                text: "Full size, saved beside the clip as a photo of its own, shown right after it in the grid."
            }
        }
        }
        Rectangle { anchors.bottom: parent.bottom; anchors.bottomMargin: 64; width: parent.width; height: 1; color: v.cLineSoft }
        Text {
            x: 22; anchors.bottom: parent.bottom; anchors.bottomMargin: 24
            text: "\u2190  \u2192  one frame  \u00b7  Esc  files"; color: v.cFg3; font.pixelSize: 12
        }
        SButton {
            objectName: "viewerClipDone"
            anchors.right: parent.right; anchors.rightMargin: 22; anchors.bottom: parent.bottom; anchors.bottomMargin: 16
            text: "Done"; variant: "primary"; h: 34; hpad: 18
            onClicked: { v.framing = false; v.refocus() }
        }
    }

    // Above the picture while the clip is being saved with its edits: how far it is, with Stop (what an edit is for, the whole
    // clip or this frame, is on the action bar: viewerClipScope)
    Rectangle {
        id: clipEditBar
        objectName: "viewerClipEditBar"
        visible: v.shown && !v.zen && clips.looking && clips.lookClip === v.curPath
        z: 8
        x: Math.max(12, (v.width - v.sideW - width) / 2); y: 62
        width: ceRow.implicitWidth + 16; height: 40; radius: 20
        color: Qt.alpha(v.cCard, 0.95); border.color: v.cLine
        Row {
            id: ceRow; anchors.centerIn: parent; spacing: 10
            Text {
                anchors.verticalCenter: parent.verticalCenter; leftPadding: 10; color: v.cFg; font.pixelSize: 13
                text: "Saving " + clips.lookClip.replace(/^.*[\\/]/, "") + " with its edits  ·  " + Math.round(clips.lookProgress * 100) + "%"
            }
            SButton {
                objectName: "viewerLookStop"
                anchors.verticalCenter: parent.verticalCenter
                text: "Stop"; variant: "ghost"; h: 28; hpad: 10
                onClicked: { clips.cancelLook(); popout.notice("Stopped: nothing was saved.") }
            }
        }
    }

    RawEditorPanel {
        id: rawPanel
        objectName: "viewerRawEditorPanel"
        visible: v.shown && v.rawEditing && !v.zen
        model: v.rawEditor
        onPhotoFocusRequested: v.refocus()
        photoPath: v.rawEditing ? v.rawEditor.photoPath : v.curPath      // a clip edited: its frame, kept out of the grid
        capture: v.cur.capture || null
        // a clip's Save…: the frame on show as a photo (with its edit), or the clip with its edits (Save asks first)
        videoClip: v.clipEditing
        clipCanSave: !clips.looking && !clips.cutting && v.trimEnd - v.trimIn >= 1
        clipCanSaveFrame: !clips.saving
        onClipSaveRequested: (what) => {
            if (what === "frame") v.saveFrame()
            else if (what === "copy") { clipStage.pause(); v.saveClip(false) }
            else saveTrimCard.open()
        }
        width: Math.min(v.width * 0.5, v.width <= 850 ? 282 : 350)
        anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom
        anchors.topMargin: 52
        anchors.bottomMargin: 0
    }

    Item {
        id: zoomPill
        objectName: "viewerZoomControls"
        x: 20; y: parent.height - (v.fh + 16) - height - (bar.pillLifted ? 44 : 0)
        width: zr.implicitWidth; height: 30; z: 5
        // its two widths, whichever it shows (the action bar picks one from them: bar.pillCompact)
        readonly property real fullWidth: zoomButtons.implicitWidth + 56 + (rawPanel.visible ? beforeAfter.implicitWidth : 0) + (overlayButton.visible ? overlayButton.implicitWidth : 0)
        readonly property real compactWidth: zoomButtons.implicitWidth + (rawPanel.visible ? 34 : 0) + (overlayButton.visible ? overlayButton.implicitWidth : 0)
        opacity: v.zen ? 0 : 1; Behavior on opacity { NumberAnimation { duration: 300 } }
        visible: !v.isClip                           // a clip is not zoomed: its transport row has the space
        Rectangle { anchors.fill: parent; radius: 9; color: v.cGlass; border.color: v.cLineSoft }
        Row { id: zr; height: parent.height
            Row { id: zoomButtons; height: parent.height
            Repeater {
                model: [{ t: "Fit", k: "0", z: false }, { t: "100%", k: "Z", z: true }]
                delegate: Item {
                    id: zb
                    required property var modelData
                    readonly property bool on: v.comparing ? (modelData.z ? compareView.zoomed && compareView.atActual : !compareView.zoomed)
                                                           : modelData.z ? v.zoomed && Math.abs(v.zoomScale - 1) < 0.001 : !v.zoomed
                    width: zbr.implicitWidth + 22; height: 30
                    Rectangle { anchors.fill: parent; anchors.margins: 1; radius: 8; color: zb.on ? Qt.alpha(theme.accent, 0.22) : "transparent" }
                    Row { id: zbr; x: 11; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                        Text { anchors.verticalCenter: parent.verticalCenter; text: zb.modelData.t; color: zb.on ? theme.accentFg : zz.hovered ? v.cFg : v.cFg2; font.pixelSize: 12 }
                        Kbd { anchors.verticalCenter: parent.verticalCenter; text: zb.modelData.k } }
                    HoverHandler { id: zz; cursorShape: Qt.PointingHandCursor }
                    TapHandler { onTapped: {
                        if (v.comparing) { if (zb.modelData.z) compareView.actual(); else compareView.fit() }
                        else if (zb.modelData.z) v.setZoom(1, pan.width/2, pan.height/2); else v.zoomed = false } }
                    Accessible.role: Accessible.RadioButton; Accessible.checked: zb.on; Accessible.name: zb.modelData.t === "Fit" ? "Fit the photo" : "Show at 100%"
                }
            }
            }
            Item {
                visible: !bar.pillCompact
                width: 56; height: 30
                Text {
                    objectName: "viewerZoomPercent"
                    anchors.centerIn: parent; text: Math.round((v.comparing ? compareView.activeScale : pan.effectiveScale) * 100) + "%"
                    color: v.cFg2; font.pixelSize: 12
                }
            }
            SButton {
                id: beforeAfter
                visible: rawPanel.visible && !bar.pillCompact; text: "Before / After"
                h: 30; hpad: 10; variant: rawPanel.before ? "primary" : "ghost"
                onClicked: rawPanel.before = !rawPanel.before
            }
            Item {   // Before / After in a narrow window: the same toggle as an icon
                objectName: "viewerBeforeAfterIcon"
                visible: rawPanel.visible && bar.pillCompact
                width: 34; height: 30
                Rectangle { anchors.fill: parent; anchors.margins: 2; radius: 8
                            color: rawPanel.before ? theme.accent : baHover.hovered ? Qt.alpha(theme.lift, 0.08) : "transparent" }
                Icon { anchors.centerIn: parent; size: 16; path: "M4 5h16v14H4zM12 5v14"; color: rawPanel.before ? theme.onAccent : baHover.hovered ? v.cFg : v.cFg2 }
                HoverHandler { id: baHover; cursorShape: Qt.PointingHandCursor }
                TapHandler { onTapped: rawPanel.before = !rawPanel.before }
                HoverTip { tip: "Before / After"; hovered: baHover.hovered }
                Accessible.role: Accessible.Button; Accessible.checked: rawPanel.before; Accessible.name: "Before / After"
            }
            SButton {
                id: overlayButton
                visible: rawPanel.visible && (rawPanel.tool === "Crop" || rawPanel.tool === "Remove" || rawPanel.tool === "Red Eye" || rawPanel.tool === "Mask"); text: "Overlay"
                h: 30; hpad: 10; variant: v.rawOverlay ? "primary" : "ghost"
                onClicked: v.rawOverlay = !v.rawOverlay
            }
        }
    }
    Row {
        id: keyboardHints
        objectName: "viewerKeyboardHints"
        anchors.right: parent.right
        anchors.rightMargin: 20 + (rawPanel.visible ? rawPanel.width : 0)
        anchors.verticalCenter: zoomPill.verticalCenter
        z: 5; spacing: 10
        visible: bar.hintsFit && !v.isClip                                       // a narrow window: the action bar has the room; a clip: its transport
        opacity: v.zen || v.comparing ? 0 : 1; Behavior on opacity { NumberAnimation { duration: 300 } }      // comparing, the panes' bar has the keys
        Row { spacing: 4; Kbd { text: "←" } Kbd { text: "→" } Text { text: "step"; color: v.cFg3; font.pointSize: UiState.pt(11.5); anchors.verticalCenter: parent.verticalCenter; leftPadding: 2 } }
        Row {
            objectName: "viewerBurstHint"
            readonly property string prev: { void settings.shortcutRevision; return settings.seq("cycle_burst_previous") }
            readonly property string next: { void settings.shortcutRevision; return settings.seq("cycle_burst_next") }
            visible: { void popout.bursts.revision; return v.shown && popout.bursts.count > 0 && prev !== "" && next !== "" }
            spacing: 4; Kbd { text: parent.prev } Kbd { text: parent.next }
            Text { text: "burst"; color: v.cFg3; font.pointSize: UiState.pt(11.5); anchors.verticalCenter: parent.verticalCenter; leftPadding: 2 }
        }
        Row { spacing: 4; Kbd { text: "Space" } Text { text: "close"; color: v.cFg3; font.pointSize: UiState.pt(11.5); anchors.verticalCenter: parent.verticalCenter; leftPadding: 2 } }
    }

    // ---- what just happened ----
    Item {
        id: toast
        readonly property var t: popout.toast
        visible: !!t.text; z: 8
        width: trow.implicitWidth + 21; height: 38
        x: (parent.width - width) / 2; y: parent.height - (v.fh + 20 + v.bh) - height
        readonly property color tone: t.kind === "win" ? theme.win : t.kind === "keep" ? theme.keep : t.kind === "rej" ? theme.rej : "#9aa0aa"
        onTChanged: { if (t.text) { opacity = 0; scale = 0.97; enter.restart() } }
        ParallelAnimation { id: enter
            NumberAnimation { target: toast; property: "opacity"; to: 1; duration: 220 }
            NumberAnimation { target: toast; property: "scale"; to: 1; duration: 300; easing.type: Easing.OutCubic } }
        Rectangle { anchors.fill: parent; radius: 12; color: v.cS2; border.color: v.cLine
            layer.enabled: true; layer.effect: MultiEffect { shadowEnabled: true; shadowColor: Qt.rgba(0, 0, 0, 0.55); shadowBlur: 0.7; shadowVerticalOffset: 12 } }
        Row { id: trow; x: 13; anchors.verticalCenter: parent.verticalCenter; spacing: 10
            Icon { anchors.verticalCenter: parent.verticalCenter; size: 16; color: toast.tone
                path: toast.t.kind === "win" ? "M12 20s-7-4.4-7-10a4 4 0 017-2.6A4 4 0 0119 10c0 5.6-7 10-7 10z" : toast.t.kind === "keep" ? "M5 12.5l4.5 4.5L19 7.5" : toast.t.kind === "rej" ? "M6 6l12 12M18 6L6 18" : "M12 8h.01M11 12h1v4h1" }
            Text { anchors.verticalCenter: parent.verticalCenter; text: toast.t.text || ""; color: v.cFg; font.pointSize: UiState.pt(12.5) }
            Item { visible: !!toast.t.undo; anchors.verticalCenter: parent.verticalCenter; width: ut.implicitWidth + 18; height: 26
                Rectangle { anchors.fill: parent; radius: 7; color: uh.hovered ? v.cHover : "transparent" }
                Text { id: ut; anchors.centerIn: parent; text: "Undo"; color: theme.accentFg; font.pixelSize: 13; font.weight: Font.Medium }
                HoverHandler { id: uh; cursorShape: Qt.PointingHandCursor } TapHandler { onTapped: { popout.undo() } }
                Accessible.role: Accessible.Button; Accessible.name: "Undo" } }
    }

    // ---- add to a collection ----
    property Item collButton: null
    Item {
        id: collScrim
        visible: v.collOpen; anchors.fill: parent; z: 8
        TapHandler { onTapped: v.collOpen = false }
    }
    Item {
        id: collPop
        visible: v.collOpen; z: 9; width: 248; height: collCol.implicitHeight + 12
        readonly property var rows: { if (!collections || !photos) return []; void collections.revision; void photos.revision; return v.collOpen ? popout.collectionRows(v.row) : [] }
        x: { void bar.x; void bar.width; void v.width; var b = v.collButton ? v.collButton.mapToItem(v, v.collButton.width / 2, 0).x : v.width / 2 + 130; return Math.max(12, Math.min(v.width - width - 12, b - width / 2)) }
        y: parent.height - (v.fh + 52) - height
        Rectangle { anchors.fill: parent; radius: 14; color: v.cDeep; border.color: v.cLine
            layer.enabled: true; layer.effect: MultiEffect { shadowEnabled: true; shadowColor: Qt.rgba(0, 0, 0, 0.6); shadowBlur: 0.9; shadowVerticalOffset: 18 } }
        Column { id: collCol; x: 6; y: 6; width: parent.width - 12
            Text { x: 10; topPadding: 6; bottomPadding: 6; text: ("ADD " + (v.cur.name || "") + " TO…").toUpperCase(); color: v.cFg3; font.pointSize: UiState.pt(10.5); font.weight: Font.DemiBold; font.letterSpacing: 0.9 }
            Repeater {
                model: collPop.rows
                delegate: Item {
                    id: cr
                    required property var modelData
                    width: collCol.width; height: 34
                    Rectangle { anchors.fill: parent; radius: 9; color: crh.hovered ? v.cHover : "transparent" }
                    Rectangle { x: 10; anchors.verticalCenter: parent.verticalCenter; width: 12; height: 12; radius: 4; color: cr.modelData.color }
                    Text { x: 32; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 32 - 34; elide: Text.ElideRight; text: cr.modelData.name; color: v.cFg; font.pixelSize: 13 }
                    Icon { visible: cr.modelData.on; x: parent.width - 10 - width; anchors.verticalCenter: parent.verticalCenter; path: "M5 12.5l4.5 4.5L19 7.5"; size: 15; color: theme.accentFg }
                    HoverHandler { id: crh; cursorShape: Qt.PointingHandCursor }
                    TapHandler { onTapped: popout.toggleCollection(v.row, cr.modelData.id) }
                    Accessible.role: Accessible.CheckBox; Accessible.checked: cr.modelData.on; Accessible.name: cr.modelData.name
                }
            }
            Rectangle { x: 4; width: parent.width - 8; height: 1; color: v.cLineSoft }
            Item { width: collCol.width; height: 34
                Rectangle { anchors.fill: parent; radius: 9; color: nch.hovered ? v.cHover : "transparent" }
                Icon { x: 10; anchors.verticalCenter: parent.verticalCenter; path: "M12 5v14M5 12h14"; size: 15; color: theme.accentFg }
                Text { x: 35; anchors.verticalCenter: parent.verticalCenter; text: "New collection…"; color: theme.accentFg; font.pixelSize: 13 }
                HoverHandler { id: nch; cursorShape: Qt.PointingHandCursor }
                TapHandler { onTapped: { v.collOpen = false; UiState.collName = ""; UiState.collDlgId = ""; UiState.collDlg = "new" } }
                Accessible.role: Accessible.Button; Accessible.name: "New collection" }
        }
    }

    // ---- opening the editor ----
    Rectangle {
        id: openScreen
        visible: v.opening; anchors.fill: parent; z: 20; color: Qt.alpha(v.cStage, 0.9)
        MouseArea { anchors.fill: parent }
        Column { anchors.centerIn: parent; spacing: 18; width: 420
            Rectangle { anchors.horizontalCenter: parent.horizontalCenter; width: 62; height: 62; radius: 17
                gradient: Gradient { GradientStop { position: 0; color: Qt.lighter(theme.accent, 1.12) } GradientStop { position: 1; color: Qt.darker(theme.accent, 1.9) } }
                Icon { anchors.centerIn: parent; size: 32; strokeWidth: 1.7; color: "white"; path: "M12 3.5a8.5 8.5 0 100 17 8.5 8.5 0 000-17zM12 3.5l3 8.5M20.5 12l-8.5 3M12 20.5L9 12M3.5 12l8.5-3" } }
            Text { width: parent.width; horizontalAlignment: Text.AlignHCenter; text: "Opening " + v.fileName + " in PhotoCraft…"; color: v.cFg; font.pixelSize: 17; font.weight: Font.DemiBold }
            Text { width: parent.width; y: -10; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap; text: "Your decisions here are saved. Closing the editor brings you back to this photo."; color: v.cFg3; font.pointSize: UiState.pt(12.5) }
            Item { anchors.horizontalCenter: parent.horizontalCenter; width: 220; height: 4; clip: true
                Rectangle { anchors.fill: parent; radius: 2; color: v.cHover }
                Rectangle { id: bar2; width: 88; height: 4; radius: 2; color: theme.accent; x: -88
                    SequentialAnimation on x { running: v.opening; loops: Animation.Infinite; NumberAnimation { from: -88; to: 220; duration: 1200; easing.type: Easing.InOutQuad } } } }
        }
    }

    component HoverTip: Item {
        id: ht
        property string tip
        property bool hovered: false
        property bool ready: false
        property bool below: false           // under the control, for one in the top bar (above it is off the window)
        anchors.fill: parent
        onHoveredChanged: { if (!hovered) ready = false }
        Timer { interval: 500; running: ht.hovered; onTriggered: ht.ready = true }
        Tip { text: ht.tip; above: !ht.below; below: ht.below; show: ht.ready && ht.hovered }
    }
}
