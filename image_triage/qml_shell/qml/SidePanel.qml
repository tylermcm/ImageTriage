import QtQuick
import QtQuick.Shapes
import QtQuick.Controls
import QtQuick.Dialogs
import "Wheel.js" as Wheel

// The panel beside the rail: Library, Faces, Collections, PocketDrop. Opening animates the column's width (in Main); the contents
// slide and fade with it, and each page's blocks rise in one after another when it becomes the current page.
Item {
    id: panel
    objectName: "librarySidePanel"
    property real fullW: 300
    property bool drivesPinned: false
    property bool drivesCollapsed: false
    property bool libraryRestored: false
    Component.onCompleted: {
        drivesPinned = uiMemory.get("drivesPinned", false) === true
        drivesCollapsed = uiMemory.get("drivesCollapsed", false) === true
        libraryRestored = true
    }
    onDrivesPinnedChanged: {
        if (libraryRestored) uiMemory.set("drivesPinned", drivesPinned)
        lib.cancelFlick()
        libWheel.stop()
        Qt.callLater(lib.clampPosition)
    }
    onDrivesCollapsedChanged: {
        if (libraryRestored) uiMemory.set("drivesCollapsed", drivesCollapsed)
        Qt.callLater(lib.clampPosition)
    }
    readonly property real p: Math.max(0, Math.min(1, width / fullW))
    clip: true
    property var hiddenPeople: []

    Connections { target: people; function onSaid(kind, title, body) { toasts.show(kind, title, body) } }
    function openPersonWindow(pid) {
        UiState.peopleQuery = ""
        UiState.peopleFilter = "all"
        UiState.peopleSel = pid
        UiState.peopleOpen = true
    }
    Connections {
        target: photos
        function onFolderChanged() { panel.hiddenPeople = []; personMenu.close() }
    }

    Popover {
        id: personMenu
        objectName: "sidebarPersonMenu"
        name: "sidebarPerson"; placement: 1; minWidth: 234
        property string pid: ""
        property string draft: ""
        property bool editing: false
        property real rowY: 0
        readonly property var person: { void people.revision; return people.card(pid) }
        x: panel.width + 6
        y: Math.max(8, Math.min(rowY, panel.height - height - 8))
        function show(item, ident) {
            pid = ident
            draft = people.card(ident).name || ""
            editing = false
            rowY = item.mapToItem(panel, 0, 0).y
            UiState.menu = name
        }
        function rename() {
            editing = true
            personName.input.forceActiveFocus()
            personName.input.selectAll()
        }
        function saveName() {
            if (!draft.trim()) return
            var ident = pid, text = draft
            close()
            people.name(ident, text)
        }
        PopHeader { caption: personMenu.person.name || "Unnamed person" }
        Column {
            visible: personMenu.editing
            width: parent.width; spacing: 8
            FInput {
                id: personName; objectName: "sidebarPersonName"
                x: 6; width: parent.width - 12; placeholder: "Person's name"
                text: personMenu.draft
                onEdited: (value) => personMenu.draft = value
                input.onAccepted: personMenu.saveName()
            }
            Row {
                x: 6; spacing: 6
                SButton { objectName: "sidebarPersonSave"; text: "Save name"; enabled: personMenu.draft.trim() !== ""; variant: "primary"; h: 30; onClicked: personMenu.saveName() }
                SButton { text: "Cancel"; h: 30; onClicked: personMenu.close() }
            }
            Item { width: 1; height: 4 }
        }
        PopItem { objectName: "sidebarPersonRename"; visible: !personMenu.editing; label: personMenu.person.name ? "Rename…" : "Name person…"; icon: "editor"; onClicked: personMenu.rename() }
        PopItem { objectName: "sidebarPersonPhotos"; label: "Show photos"; icon: "view"; onClicked: { var pid = personMenu.pid; personMenu.close(); people.openPerson(pid) } }
        PopItem { objectName: "sidebarPersonEverywhere"; visible: !!personMenu.person.name; label: "Show photos in every folder"; icon: "library"; onClicked: { var pid = personMenu.pid; personMenu.close(); people.showEverywhere(pid) } }
        PopItem { label: "Open Tag People…"; icon: "people"; onClicked: { personMenu.close(); panel.openPersonWindow(personMenu.pid) } }
        PopItem { objectName: "sidebarPersonClear"; visible: !!personMenu.person.name; label: "Clear name"; icon: "minus"; onClicked: { var pid = personMenu.pid; personMenu.close(); people.clearNames([pid]) } }
        PopDivider {}
        PopItem {
            objectName: "sidebarPersonHide"; label: "Hide person"; icon: "eye"
            onClicked: {
                var pid = personMenu.pid
                personMenu.close()
                if (photos.scopeKind === "person" && photos.scopeId === pid) collections.closeScope()
                panel.hiddenPeople = people.ignore([pid])
            }
        }
    }

    component LibraryButton: Item {
        id: button
        property string icon
        property string tip
        property bool checked: false
        signal clicked()
        width: 26; height: 26
        activeFocusOnTab: true
        Rectangle { anchors.fill: parent; radius: 7; color: Qt.alpha(theme.lift, bh.hovered ? 0.08 : 0); border.width: button.activeFocus ? 1 : 0; border.color: theme.accent }
        Icon { objectName: "libraryButtonIcon"; anchors.centerIn: parent; name: button.icon; size: 14; color: button.checked ? theme.rej : theme.fg3; filled: button.checked }
        HoverHandler { id: bh; cursorShape: Qt.PointingHandCursor }
        TapHandler { onTapped: button.clicked() }
        Keys.onSpacePressed: clicked()
        Keys.onReturnPressed: clicked()
        Tip { text: button.tip; show: bh.hovered; leftSide: true }
        Accessible.role: Accessible.Button; Accessible.name: tip
        Accessible.onPressAction: clicked()
    }

    // Photos dropped on a collection: one add for all of them, and a word about how many were new.
    function addDragged(id, name, rows) {
        if (!rows.length) return
        var added = collections.addRows(id, rows)
        var many = rows.length !== 1
        if (added > 0) toasts.show("success", "Added " + (many ? rows.length + " photos" : "the photo") + " to " + name, "")
        else toasts.show("info", (many ? "Those photos are" : "That photo is") + " already in " + name, "")
    }
    // Hands a Library entry (a collection key such as "col:album") to PocketDrop and shows its page.
    function shareToPhone(key) {
        pocketDrop.refreshLibrary(UiState.selRow)
        pocketDrop.addLibrary(key)
        UiState.tab = "drop"
    }
    function thumbPaths(idx) {
        var out = []
        for (var i = 0; i < 3; ++i) { var it = photos.get(idx[i] % Math.max(1, photos.shown)); out.push(it && it.path ? it.path : "") }
        return out
    }

    Rectangle { anchors.fill: parent; color: theme.s2 }
    Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: theme.lineSoft }

    Item {
        id: inner
        width: panel.fullW; height: parent.height
        x: (panel.p - 1) * 18
        opacity: panel.p

        Item {
            id: head
            width: parent.width; height: 44
            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: theme.lineSoft }
            Text {
                x: 16; anchors.verticalCenter: parent.verticalCenter
                text: (UiState.tabTitles[UiState.tab] || "Library").toUpperCase(); color: theme.fg2
                font.pixelSize: 11; font.weight: Font.DemiBold; font.letterSpacing: 1
            }
            Item {
                anchors.right: parent.right; anchors.rightMargin: 6; anchors.verticalCenter: parent.verticalCenter; width: 32; height: 32
                Rectangle { anchors.fill: parent; radius: 9; color: Qt.alpha(theme.lift, ch.hovered ? 0.08 : 0) }
                Icon { anchors.centerIn: parent; name: "chevL"; size: 18; color: theme.fg }
                HoverHandler { id: ch; cursorShape: Qt.PointingHandCursor }
                TapHandler { onTapped: UiState.tab = "" }
                Accessible.role: Accessible.Button; Accessible.name: "Hide side panel"
            }
        }

        // ---- Library -------------------------------------------------------------------------------------------------
        Item {
            id: pinnedSearch
            y: head.height; width: parent.width
            height: panel.drivesPinned ? 44 : 0
            visible: UiState.tab === "lib"
        }
        Item {
            id: pinnedDrives
            y: head.height + pinnedSearch.height; width: parent.width
            height: panel.drivesPinned && libraryNav.drivesModel.count > 0 ? driveSection.height : 0
            visible: UiState.tab === "lib"
        }
        Flickable {
            id: lib
            objectName: "libraryScroll"
            readonly property bool on: UiState.tab === "lib"
            y: head.height + pinnedSearch.height + pinnedDrives.height; width: parent.width; height: Math.max(0, parent.height - y)
            contentHeight: libCol.implicitHeight + 24; clip: true; boundsBehavior: Flickable.StopAtBounds
            layer.enabled: panel.drivesPinned  // keep scrolled tree icons inside the viewport below the pinned header
            ScrollBar.vertical: ScrollBar {
                width: 6; policy: ScrollBar.AsNeeded
                contentItem: Rectangle { implicitWidth: 6; radius: 3; color: Qt.alpha(theme.fg, 0.28) }
                background: null
            }
            function clampPosition() {
                libWheel.stop(); cancelFlick()
                contentY = Math.max(originY, Math.min(Math.max(originY, contentHeight - height), contentY))
            }
            function scrollToTop() {
                cancelFlick(); libWheel.stop()
                libWheel.from = contentY; libWheel.to = originY; libWheel.start()
            }
            onContentHeightChanged: Qt.callLater(clampPosition)
            onHeightChanged: Qt.callLater(clampPosition)
            onDraggingChanged: if (dragging) libWheel.stop()
            NumberAnimation { id: libWheel; target: lib; property: "contentY"; duration: 160; easing.type: Easing.OutCubic }
            property double lastWheelTime: 0
            property int wheelDirection: 0
            property int wheelRun: 0
            function wheelScroll(angle, pixels, now) {
                var direction = Math.sign(pixels || angle)
                if (!direction) return false
                var high = Math.max(originY, contentHeight - height)
                var from = libWheel.running ? libWheel.to : contentY
                if ((direction > 0 && from <= originY) || (direction < 0 && from >= high)) return false
                wheelRun = direction === wheelDirection && now - lastWheelTime < 180 ? Math.min(8, wheelRun + 1) : 0
                lastWheelTime = now; wheelDirection = direction
                var distance = pixels !== 0 ? pixels : angle / 120 * 96 * (1 + wheelRun * 0.3)
                cancelFlick(); libWheel.stop()
                libWheel.from = contentY; libWheel.to = Math.max(originY, Math.min(high, from - distance)); libWheel.start()
                return true
            }
            WheelHandler { target: null; acceptedDevices: Wheel.devices; onWheel: (e) => { e.accepted = lib.wheelScroll(e.angleDelta.y, Wheel.pixels(e), Date.now()) } }
            opacity: on ? 1 : 0; visible: opacity > 0.01
            Behavior on opacity { NumberAnimation { duration: 250 } }
            // Scrolls the folder that was just opened into view, once per opened folder (its row may appear only when its parent has been listed).
            property string revealed: ""
            function reveal(item) {
                if (libraryNav.openPath === "" || revealed === libraryNav.openPath) return
                revealed = libraryNav.openPath
                Qt.callLater(function () {
                    if (item === null) return
                    var y = item.mapToItem(lib.contentItem, 0, 0).y
                    if (y < lib.contentY || y + item.height > lib.contentY + lib.height) {
                        libWheel.stop(); lib.cancelFlick()
                        lib.contentY = Math.max(0, Math.min(Math.max(0, lib.contentHeight - lib.height), y - lib.height / 3))
                    }
                })
            }
            Column {
                id: libCol; width: parent.width; topPadding: panel.drivesPinned ? 0 : 12
                Item {
                    id: searchSlot
                    width: parent.width; height: panel.drivesPinned ? 0 : 32
                    Rectangle {
                        objectName: "libraryFolderSearchField"
                        parent: panel.drivesPinned ? pinnedSearch : searchSlot
                        x: 12; y: panel.drivesPinned ? 12 : 0
                        width: panel.fullW - 24; height: 32; radius: 9; color: theme.base; border.color: fieldIn.activeFocus ? theme.accent : theme.lineSoft
                        Row { anchors.verticalCenter: parent.verticalCenter; x: 10; spacing: 8
                            Icon { name: "search"; size: 18; color: theme.fg3; anchors.verticalCenter: parent.verticalCenter }
                            TextInput { id: fieldIn; objectName: "libraryFolderSearch"; width: 200; color: theme.fg; font.pixelSize: 13; clip: true; anchors.verticalCenter: parent.verticalCenter; selectByMouse: true
                                text: libraryNav.query
                                onTextEdited: libraryNav.setQuery(text)
                                onAccepted: libraryNav.openQuery()
                                Text { visible: !parent.text && !parent.activeFocus; text: "Find a folder"; color: theme.fg3; font: parent.font }
                                Accessible.name: "Find a folder" }
                        }
                    }
                }
                Stag { active: lib.on; n: 1; visible: libraryNav.favoritesModel.count > 0; Column { width: parent.width
                    SectionLabel { caption: "Favorites" }
                    Repeater {
                        model: libraryNav.favoritesModel
                        delegate: PanelRow {
                            id: fav
                            required property string folder
                            required property string title
                            required property string photos
                            required property bool here
                            icon: "star"; text: title; count: photos; current: here
                            TapHandler { onTapped: libraryNav.openFolder(fav.folder) }
                            TapHandler { acceptedButtons: Qt.RightButton; onTapped: libMenu.show(fav, fav.folder) }
                            Accessible.role: Accessible.Button; Accessible.name: title
                        }
                    } } }
                Item {
                    id: driveSlot
                    width: parent.width; height: panel.drivesPinned || libraryNav.drivesModel.count === 0 ? 0 : driveSection.height
                    Column {
                        id: driveSection
                        objectName: "driveSection"
                        parent: panel.drivesPinned ? pinnedDrives : driveSlot
                        width: panel.fullW
                        visible: libraryNav.drivesModel.count > 0
                        SectionLabel {
                            caption: "Drives"
                            Row {
                                anchors.right: parent.right; anchors.rightMargin: 10; y: 7; spacing: 2
                                LibraryButton {
                                    objectName: "pinDrivesButton"; icon: "pin"; checked: panel.drivesPinned
                                    tip: panel.drivesPinned ? "Unpin drives" : "Pin drives"
                                    Accessible.checkable: true; Accessible.checked: checked
                                    onClicked: panel.drivesPinned = !panel.drivesPinned
                                }
                                LibraryButton {
                                    objectName: "collapseDrivesButton"; icon: panel.drivesCollapsed ? "chevR" : "chevDown"
                                    tip: panel.drivesCollapsed ? "Expand drives" : "Collapse drives"
                                    onClicked: panel.drivesCollapsed = !panel.drivesCollapsed
                                }
                            }
                        }
                        Flickable {
                            id: driveScroll
                            objectName: "driveScroll"
                            width: parent.width
                            height: panel.drivesCollapsed ? 0 : Math.min(contentHeight, 5 * 43.2, Math.max(0, (inner.height - head.height) * 0.30 - 33))
                            visible: !panel.drivesCollapsed
                            contentHeight: driveRows.height; clip: true; boundsBehavior: Flickable.StopAtBounds
                            onContentHeightChanged: contentY = Math.max(0, Math.min(Math.max(0, contentHeight - height), contentY))
                            onHeightChanged: contentY = Math.max(0, Math.min(Math.max(0, contentHeight - height), contentY))
                            ScrollBar.vertical: ScrollBar {
                                width: 6; policy: ScrollBar.AsNeeded
                                contentItem: Rectangle { implicitWidth: 6; radius: 3; color: Qt.alpha(theme.fg, 0.28) }
                                background: null
                            }
                            WheelHandler {
                                acceptedDevices: Wheel.devices
                                target: null
                                onWheel: (e) => {
                                    var delta = Wheel.pixels(e) || e.angleDelta.y / 120 * 43.2
                                    var to = Math.max(0, Math.min(Math.max(0, driveScroll.contentHeight - driveScroll.height), driveScroll.contentY - delta))
                                    if (to !== driveScroll.contentY) { driveScroll.cancelFlick(); driveScroll.contentY = to; e.accepted = true }
                                    else e.accepted = !panel.drivesPinned && lib.wheelScroll(e.angleDelta.y, Wheel.pixels(e), Date.now())
                                }
                            }
                            Column {
                                id: driveRows; width: parent.width
                                Repeater {
                                    model: libraryNav.drivesModel
                                    delegate: Item {
                                        id: dr
                                        required property string folder
                                        required property string title
                                        required property string detail
                                        required property real ratio
                                        width: driveRows.width; height: 43.2
                                        Rectangle { anchors.fill: parent; color: Qt.alpha(theme.lift, drHover.hovered ? 0.05 : 0) }
                                        Text { x: 16; y: 6; height: 18.2; verticalAlignment: Text.AlignVCenter; text: dr.title; color: theme.fg; font.pixelSize: 13; font.weight: Font.Medium }
                                        Text { anchors.right: parent.right; anchors.rightMargin: 16; y: 6; text: dr.detail; color: theme.fg3; font.pointSize: UiState.pt(11) }
                                        Meter { x: 16; y: 31.2; width: parent.width - 32; value: dr.ratio; stops: ["#4cbd88", "#e6ac3d", "#ef6856"] }
                                        HoverHandler { id: drHover; cursorShape: Qt.PointingHandCursor }
                                        TapHandler { onTapped: libraryNav.openFolder(dr.folder) }
                                        Accessible.role: Accessible.Button; Accessible.name: title
                                    }
                                }
                            }
                        }
                    }
                }
                Stag { active: lib.on; n: 3; Column { width: parent.width
                    SectionLabel { caption: "Folders" }
                    PanelRow { visible: libraryNav.treeStatus !== ""; text: libraryNav.treeStatus; muted: true; interactive: false }
                    // A folder beside thousands of others (Temp, a camera dump) lists them all here, and a full row for each is a hundred
                    // thousand items the window draws on every frame, the viewer's too. So only the rows near what the panel shows (a
                    // screen either side) are made; the rest hold their place, empty and hidden, and are made as they scroll near.
                    Item {
                        id: treeRows
                        objectName: "libraryFolderTree"
                        width: parent.width
                        height: treeRepeater.count * 32         // each row at its own place (a Column would close up the hidden ones)
                        property real nearTop: 0
                        property real nearBottom: 4000
                        function measure() {
                            var top = treeRows.mapToItem(lib.contentItem, 0, 0).y
                            nearTop = lib.contentY - top - lib.height
                            nearBottom = lib.contentY - top + 2 * lib.height
                        }
                        Component.onCompleted: measure()
                        onYChanged: measure()
                        Connections {
                            target: lib
                            function onContentYChanged() { treeRows.measure() }
                            function onHeightChanged() { treeRows.measure() }
                            function onContentHeightChanged() { treeRows.measure() }
                        }
                        Repeater {
                            id: treeRepeater
                            model: libraryNav.treeModel
                            delegate: Loader {
                                id: slot
                                required property int index
                                required property string folder
                                required property string title
                                required property string photos
                                required property int depth
                                required property string glyph
                                required property string arrow
                                required property bool here
                                required property bool canOpen
                                y: index * 32; width: treeRows.width; height: 32
                                active: here || (y + height > treeRows.nearTop && y < treeRows.nearBottom)      // the open folder's row always: it scrolls itself into view
                                visible: active
                                sourceComponent: PanelRow {
                                    id: fr
                                    objectName: "libraryFolderRow"
                                    readonly property string folder: slot.folder
                                    readonly property bool canOpen: slot.canOpen
                                    width: slot.width
                                    icon: slot.glyph; arrowColumn: true; chevron: slot.arrow; text: slot.title; count: slot.photos; indent: slot.depth * 18; current: slot.here
                                    // the chevron opens or closes the folder in the tree, the rest of the row shows its photos
                                    TapHandler {
                                        onTapped: (point) => { if (tapCount > 1) return; if (fr.canOpen && point.position.x < 8 + fr.indent + 18) libraryNav.toggle(fr.folder); else libraryNav.openFolder(fr.folder) }
                                        onDoubleTapped: (point) => { if (fr.canOpen && point.position.x >= 8 + fr.indent + 18) libraryNav.expand(fr.folder) }
                                    }
                                    TapHandler { acceptedButtons: Qt.RightButton; onTapped: libMenu.show(fr, fr.folder) }
                                    Component.onCompleted: if (current) lib.reveal(fr)
                                    onCurrentChanged: if (current) lib.reveal(fr)
                                    Accessible.role: Accessible.Button; Accessible.name: slot.title
                                }
                            }
                        }
                    } } }
            }
            Popover {   // right click on a favorite or a folder
                id: libMenu; name: "libmenu"; placement: 2
                property string path: ""
                property bool fav: false
                function show(item, folder) { path = folder; fav = libraryNav.isFavorite(folder); parent = item; UiState.menu = "libmenu" }
                PopItem { label: "Open"; icon: "openFolder"; onClicked: { libraryNav.openFolder(libMenu.path); libMenu.close() } }
                PopItem { label: libMenu.fav ? "Remove from Favorites" : "Add to Favorites"; icon: "star"
                          onClicked: { if (libMenu.fav) libraryNav.removeFavorite(libMenu.path); else libraryNav.addFavorite(libMenu.path); libMenu.close() } }
                PopItem { label: "Show in " + (Qt.platform.os === "windows" ? "File Explorer" : Qt.platform.os === "osx" ? "Finder" : "File Manager"); icon: "library"; onClicked: { libraryNav.reveal(libMenu.path); libMenu.close() } }
                PopItem { objectName: "libMenuCopyFolder"; label: "Copy folder to\u2026"; icon: "movePhoto"
                          onClicked: { folderCopy.source = libMenu.path; folderCopy.contents = false; libMenu.close(); folderCopy.open() } }
                PopItem { objectName: "libMenuCopyContents"; label: "Copy contents to\u2026"; icon: "newfolder"
                          onClicked: { folderCopy.source = libMenu.path; folderCopy.contents = true; libMenu.close(); folderCopy.open() } }
                PopItem { objectName: "libMenuCombine"; label: "Combine folders\u2026"; icon: "collections"
                          onClicked: { var folder = libMenu.path; libMenu.close(); combineCard.openFor(folder) } }
                Rectangle { width: parent ? parent.width : 0; height: 1; color: theme.lineSoft }
                PopItem { objectName: "libMenuNewFolder"; label: "New folder\u2026"; icon: "newfolder"
                          onClicked: { folderName.start("new", libMenu.path); libMenu.close() } }
                PopItem { objectName: "libMenuRename"; label: "Rename\u2026"; icon: "tag"
                          onClicked: { folderName.start("rename", libMenu.path); libMenu.close() } }
                PopItem { objectName: "libMenuMove"; label: "Move to\u2026"; icon: "movePhoto"
                          onClicked: { folderMove.source = libMenu.path; libMenu.close(); folderMove.open() } }
                PopItem { objectName: "libMenuCopyPath"; label: "Copy path"; icon: "convert"
                          onClicked: { fileActions.copyFolderPath(libMenu.path); libMenu.close() } }
                PopItem { objectName: "libMenuDelete"; label: "Delete"; icon: "trash"
                          onClicked: { var t = fileActions.folderDeleteText(libMenu.path); folderDelete.path = libMenu.path; folderDelete.title = t.title
                                       folderDelete.body = t.body; folderDelete.confirmText = t.confirm; libMenu.close(); folderDelete.open() } }
                // Windows' own Properties window: other systems have no window to hand a folder to.
                PopItem { objectName: "libMenuProperties"; label: "Properties"; icon: "more"; visible: Qt.platform.os === "windows"
                          onClicked: { fileActions.folderProperties(libMenu.path); libMenu.close() } }
            }
            NamePromptCard {   // New folder (inside the one right-clicked) and Rename
                id: folderName
                property string mode: ""
                property string path: ""
                function lastPart(p) { var parts = String(p).split(/[\\/]/); while (parts.length > 1 && parts[parts.length - 1] === "") parts.pop(); return parts[parts.length - 1] }
                function parentOf(p) { var s = String(p).replace(/[\\/]+$/, ""); var i = Math.max(s.lastIndexOf("\\"), s.lastIndexOf("/")); return i > 0 ? s.slice(0, i) : s }
                function start(kind, folder) {
                    mode = kind; path = folder
                    if (kind === "new") ask("New folder in " + lastPart(folder), "New folder", "Create")
                    else ask("Rename " + lastPart(folder), lastPart(folder), "Rename")
                }
                check: function(name) { return mode === "new" ? fileActions.folderNameProblem(path, name, "") : fileActions.folderNameProblem(parentOf(path), name, path) }
                onAccepted: (name) => {
                    var problem = mode === "new" ? fileActions.newFolder(path, name) : fileActions.renameFolder(path, name)
                    if (problem === "") close(); else folderName.problem = problem
                }
            }
            ConfirmCard {
                id: folderDelete
                objectName: "folderDeleteCard"
                property string path: ""
                warn: true; cancelText: "Cancel"
                onAccepted: fileActions.trashFolder(path)
            }
            FolderDialog {   // where a folder is moved to
                id: folderMove
                property string source: ""
                title: "Move the folder to"
                onAccepted: fileActions.moveFolder(source, decodeURIComponent(String(selectedFolder).replace(/^file:\/\/\/?/, Qt.platform.os === "windows" ? "" : "/")))
            }
            CombineFoldersCard { id: combineCard }
            Connections {   // combined (or undone): the tree shows the folders as they are now, and the combined folder opens
                target: fileActions
                function onCombined(folder) { libraryNav.refresh(); if (folder !== "") libraryNav.openFolder(folder) }
                // made, renamed, moved or deleted: the tree shows it; the open folder (or one inside the one that changed) follows it
                function onFoldersChanged(was, now) {
                    libraryNav.refresh()
                    var open = String(photos.folderPath || "")
                    var norm = function(p) { return String(p).replace(/\//g, "\\").replace(/[\\]+$/, "").toLowerCase() }
                    if (was === "" || open === "") return
                    var o = norm(open), w = norm(was)
                    if (o === w || o.indexOf(w + "\\") === 0) {
                        if (now !== "") libraryNav.openFolder(now + String(open).replace(/\//g, "\\").slice(w.length))
                        else libraryNav.openFolder(folderName.parentOf(was))
                    }
                }
            }
            FolderDialog {   // where a folder (or what is in it) is copied to
                id: folderCopy
                property string source: ""
                property bool contents: false
                title: contents ? "Copy the contents to" : "Copy the folder to"
                onAccepted: fileActions.copyFolder(source, decodeURIComponent(String(selectedFolder).replace(/^file:\/\/\/?/, Qt.platform.os === "windows" ? "" : "/")), contents)
            }
        }

        Item {
            objectName: "libraryBackToTop"
            anchors.horizontalCenter: parent.horizontalCenter; anchors.bottom: parent.bottom; anchors.bottomMargin: 18
            width: topLabel.implicitWidth + 48; height: 32
            visible: opacity > 0.01
            opacity: lib.on && lib.contentY - lib.originY > Math.min(180, lib.height * 0.4) ? 1 : 0
            enabled: visible; z: 4; activeFocusOnTab: visible
            Behavior on opacity { NumberAnimation { duration: 140 } }
            Rectangle { anchors.fill: parent; radius: 9; color: topHover.hovered ? theme.s3 : theme.s2; border.color: parent.activeFocus ? theme.accent : theme.line }
            Icon { x: 11; anchors.verticalCenter: parent.verticalCenter; name: "arrowUp"; size: 14; color: theme.fg2 }
            Text { id: topLabel; x: 32; anchors.verticalCenter: parent.verticalCenter; text: "Back to top"; color: theme.fg2; font.pixelSize: 12; font.weight: Font.Medium }
            HoverHandler { id: topHover; cursorShape: Qt.PointingHandCursor }
            TapHandler { onTapped: lib.scrollToTop() }
            Keys.onSpacePressed: lib.scrollToTop()
            Keys.onReturnPressed: lib.scrollToTop()
            Accessible.role: Accessible.Button; Accessible.name: "Scroll library to top"
            Accessible.onPressAction: lib.scrollToTop()
        }

        // ---- Faces ---------------------------------------------------------------------------------------------------
        Flickable {
            id: faces
            readonly property bool on: UiState.tab === "faces"
            readonly property int rev: people.revision
            readonly property var rows: { void rev; return people.sidebar() }
            y: head.height; width: parent.width; height: parent.height - head.height
            contentHeight: facesCol.implicitHeight + 24; clip: true; boundsBehavior: Flickable.StopAtBounds
            opacity: on ? 1 : 0; visible: opacity > 0.01
            Behavior on opacity { NumberAnimation { duration: 250 } }
            Column {
                id: facesCol; width: parent.width; topPadding: 12
                Stag { active: faces.on; n: 0
                    Rectangle {
                        x: 12; width: parent.width - 24; height: 32; radius: 9; color: theme.base; border.color: faceIn.activeFocus ? theme.accent : theme.lineSoft
                        Row { anchors.verticalCenter: parent.verticalCenter; x: 10; spacing: 8
                            Icon { name: "search"; size: 16; strokeWidth: 1.7; color: theme.fg3; anchors.verticalCenter: parent.verticalCenter }
                            TextInput { id: faceIn; width: 230; color: theme.fg; font.pixelSize: 13; clip: true; anchors.verticalCenter: parent.verticalCenter; selectByMouse: true
                                text: UiState.faceQuery; onTextEdited: { UiState.faceQuery = text; people.setQuery(text) }
                                Text { visible: !parent.text && !parent.activeFocus; text: "Find a person"; color: theme.fg3; font: parent.font }
                                Accessible.name: "Find a person" }
                        }
                    }
                }
                Stag { active: faces.on; n: 1; Column { width: parent.width
                    SectionLabel { caption: "People" }
                    Repeater {
                        model: faces.rows
                        delegate: Item {
                            id: fr
                            required property var modelData
                            objectName: "sidebarPerson_" + modelData.id
                            readonly property bool cur: { void photos.scopeKind; return photos.scopeKind === "person" && photos.scopeId === modelData.id }
                            width: faces.width; height: 50
                            Rectangle { anchors.fill: parent; color: fr.cur ? Qt.alpha(theme.accent, 0.13) : Qt.alpha(theme.lift, fh.hovered ? 0.05 : 0) }
                            Rectangle { visible: fr.cur; x: 0; y: 8; width: 2; height: parent.height - 16; radius: 1; color: theme.accent }
                            FaceDisc { x: 16; anchors.verticalCenter: parent.verticalCenter; width: 36; height: 36; hue: fr.modelData.hue; initial: fr.modelData.init; fontSize: 13 }
                            Text { x: 64; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 64 - 52; elide: Text.ElideRight; text: fr.modelData.name || "Unnamed"; color: fr.modelData.name ? theme.fg : theme.fg3; font.pixelSize: 13 }
                            Text { anchors.right: parent.right; anchors.rightMargin: 16; anchors.verticalCenter: parent.verticalCenter; text: fr.modelData.count; color: theme.fg3; font.pixelSize: 11 }
                            HoverHandler { id: fh; cursorShape: Qt.PointingHandCursor }
                            MouseArea {
                                anchors.fill: parent; acceptedButtons: Qt.LeftButton | Qt.RightButton
                                onClicked: (mouse) => {
                                    if (mouse.button === Qt.RightButton) personMenu.show(fr, fr.modelData.id)
                                    else if (fr.cur) collections.closeScope()
                                    else people.openPerson(fr.modelData.id)
                                }
                                onDoubleClicked: (mouse) => {
                                    if (mouse.button === Qt.LeftButton && mouse.x >= 16 && mouse.x <= 52 && mouse.y >= 7 && mouse.y <= 43)
                                        panel.openPersonWindow(fr.modelData.id)
                                }
                            }
                            Accessible.role: Accessible.Button; Accessible.name: (fr.modelData.name || "Unnamed face") + ", " + fr.modelData.count + " photos"
                        }
                    }
                    Text { visible: faces.rows.length === 0; x: 16; width: parent.width - 32; topPadding: 6; bottomPadding: 6; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                           color: theme.fg3; font.pointSize: UiState.pt(12.5); lineHeight: 18; lineHeightMode: Text.FixedHeight
                           text: { void faces.rev; return people.emptyText() } }
                    PopItem {
                        objectName: "sidebarPersonUndo"
                        visible: panel.hiddenPeople.length > 0
                        label: "Undo hide person"; icon: "undo"
                        onClicked: { people.restore(panel.hiddenPeople); panel.hiddenPeople = [] }
                    }
                    Item {
                        visible: faces.rows.length > 0; width: parent.width; height: 40
                        Rectangle { anchors.fill: parent; color: Qt.alpha(theme.lift, ah.hovered ? 0.05 : 0) }
                        Icon { x: 16; anchors.verticalCenter: parent.verticalCenter; name: "people"; size: 18; strokeWidth: 1.7; color: theme.fg3 }
                        Text { x: 46; anchors.verticalCenter: parent.verticalCenter; text: "All people…"; color: theme.fg2; font.pixelSize: 13 }
                        Icon { anchors.right: parent.right; anchors.rightMargin: 14; anchors.verticalCenter: parent.verticalCenter; name: "chevR"; size: 16; color: theme.fg3 }
                        HoverHandler { id: ah; cursorShape: Qt.PointingHandCursor }
                        TapHandler { onTapped: UiState.peopleOpen = true }
                        Accessible.role: Accessible.Button; Accessible.name: "All people"
                    } } }
                Stag { active: faces.on; n: 2; visible: people.hasIndex; Column { width: parent.width
                    SectionLabel { caption: "Face index" }
                    Item { width: 1; height: 1 }
                    // The model reports a fraction only where it has one (it gives no percentage otherwise): a bar that is always full says nothing.
                    readonly property var info: { void people.revision; return people.indexInfo() }
                    Meter { visible: parent.info.pct !== ""; x: 16; width: parent.width - 32; value: parent.info.value }
                    PanelRow { text: parent.info.text; count: parent.info.pct; interactive: false; muted: true } } }
            }
        }

        // ---- Collections ---------------------------------------------------------------------------------------------
        Flickable {
            id: coll
            readonly property bool on: UiState.tab === "coll"
            readonly property int rev: collections.revision
            readonly property var rows: { void rev; return collections.rows }
            y: head.height; width: parent.width; height: parent.height - head.height
            contentHeight: collCol.implicitHeight + 24; clip: true; boundsBehavior: Flickable.StopAtBounds
            opacity: on ? 1 : 0; visible: opacity > 0.01
            Behavior on opacity { NumberAnimation { duration: 250 } }
            Column {
                id: collCol; width: parent.width; topPadding: 12
                Stag { active: coll.on; n: 0; Column { width: parent.width
                    SectionLabel { caption: "Winners" }
                    Item {
                        id: wrow
                        readonly property bool cur: { void photos.scopeKind; return photos.scopeKind === "winners" }
                        width: parent.width; height: 34
                        Rectangle { anchors.fill: parent; color: wrow.cur ? Qt.alpha(theme.accent, 0.13) : Qt.alpha(theme.lift, wh.hovered ? 0.05 : 0) }
                        Rectangle { visible: wrow.cur; x: 0; y: 6; width: 2; height: parent.height - 12; radius: 1; color: theme.accent }
                        Icon { x: 16; anchors.verticalCenter: parent.verticalCenter; name: "heart"; size: 16; strokeWidth: 1.8; color: wrow.cur ? theme.fg : theme.fg2 }
                        Text { x: 42; anchors.verticalCenter: parent.verticalCenter; text: "Winners"; color: wrow.cur || wh.hovered ? theme.fg : theme.fg2; font.pixelSize: 13 }
                        Text { anchors.right: parent.right; anchors.rightMargin: 18; anchors.verticalCenter: parent.verticalCenter; color: theme.fg3; font.pixelSize: 11; text: { void coll.rev; return collections.winnersCount } }
                        HoverHandler { id: wh; cursorShape: Qt.PointingHandCursor }
                        TapHandler { onTapped: { if (wrow.cur) collections.closeScope(); else collections.openWinners() } }
                        Accessible.role: Accessible.Button; Accessible.name: "Winners from every shoot"
                    } } }
                Stag { active: coll.on; n: 1; Column { width: parent.width
                    Item {
                        width: parent.width; height: 14 + 24 + 6
                        Text { x: 16; y: 14; height: 24; verticalAlignment: Text.AlignVCenter; text: "COLLECTIONS"; color: theme.fg3; font.pointSize: UiState.pt(10.5); font.weight: Font.DemiBold; font.letterSpacing: 0.84 }
                        Item {
                            anchors.right: parent.right; anchors.rightMargin: 10; y: 14; width: 24; height: 24
                            Rectangle { anchors.fill: parent; radius: 8; color: Qt.alpha(theme.lift, nh.hovered ? 0.08 : 0) }
                            Icon { anchors.centerIn: parent; name: "plus"; size: 16; strokeWidth: 1.8; color: nh.hovered ? theme.fg : theme.fg3 }
                            HoverHandler { id: nh; cursorShape: Qt.PointingHandCursor }
                            TapHandler { onTapped: { UiState.collDlgId = ""; UiState.collDlg = "new" } }
                            Accessible.role: Accessible.Button; Accessible.name: "New collection"
                        }
                    }
                    Text { visible: coll.rows.length === 0; x: 16; width: parent.width - 32; wrapMode: Text.WordWrap; topPadding: 6; text: "No collections yet. Make one to gather photos from any folder without moving them."; color: theme.fg3; font.pixelSize: 12; lineHeight: 17.4; lineHeightMode: Text.FixedHeight }
                    Item { visible: coll.rows.length === 0; x: 16; width: 1; height: 44
                        SButton { y: 10; text: "New collection"; variant: "primary"; h: 28; hpad: 11; radius: 9; onClicked: { UiState.collDlgId = ""; UiState.collDlg = "new" } } }
                    Grid {
                        id: collectionGrid; objectName: "collectionCardGrid"
                        x: 16; width: parent.width - 32
                        columns: 2; columnSpacing: 10; rowSpacing: 10
                        Repeater {
                            id: collectionCards
                            model: coll.rows
                            delegate: Item {
                                id: crow
                                required property var modelData
                                required property int index
                                readonly property bool cur: { void photos.scopeKind; return photos.scopeKind === "collection" && photos.scopeId === modelData.id }
                                readonly property bool drop: UiState.cldrop === modelData.id
                                width: (collectionGrid.width - collectionGrid.columnSpacing) / 2
                                height: collectionCard.implicitHeight
                                CollectionCard {
                                    id: collectionCard
                                    objectName: "collectionCard_" + crow.modelData.id
                                    anchors.fill: parent
                                    collection: crow.modelData; selected: crow.cur; dropActive: crow.drop
                                    onActivated: { if (crow.cur) collections.closeScope(); else collections.open(crow.modelData.id) }
                                    onMenuRequested: UiState.collMenu = UiState.collMenu === crow.modelData.id ? "" : crow.modelData.id
                                }
                                DropArea {   // photos dragged from the grid (PhotoGrid's drag): all of them are added in one step
                                    objectName: "collectionDrop_" + crow.modelData.id
                                    anchors.fill: parent
                                    keys: ["image-triage/photos"]
                                    onEntered: UiState.cldrop = crow.modelData.id
                                    onExited: { if (UiState.cldrop === crow.modelData.id) UiState.cldrop = "" }
                                    onDropped: (drop) => {
                                        var rows = drop.source && drop.source.dragRows !== undefined ? drop.source.dragRows : [UiState.selRow]
                                        UiState.cldrop = ""
                                        drop.accept()
                                        // after this handler: the add rebuilds the cards, this one among them
                                        Qt.callLater(panel.addDragged, crow.modelData.id, crow.modelData.name, rows)
                                    }
                                }
                                DragHandler {   // drag onto the PocketDrop button (it opens after a moment) and drop on its page
                                    id: dragH; target: null; cursorShape: Qt.ClosedHandCursor
                                    onActiveChanged: {
                                        if (active) {
                                            UiState.pdDragInfo = { key: "col:" + crow.modelData.id, title: crow.modelData.name, sub: crow.modelData.here + " photos", thumbs: crow.modelData.thumbs }
                                            UiState.pdGhostX = centroid.scenePosition.x; UiState.pdGhostY = centroid.scenePosition.y
                                            UiState.pdDragging = true
                                        } else {
                                            var p = panel.mapFromItem(null, centroid.scenePosition.x, centroid.scenePosition.y)
                                            var onPage = UiState.tab === "drop" && p.x >= 0 && p.x <= panel.width && p.y >= 0 && p.y <= panel.height
                                            UiState.pdDragging = false
                                            if (onPage) panel.shareToPhone("col:" + crow.modelData.id)
                                        }
                                    }
                                    onCentroidChanged: { if (active) { UiState.pdGhostX = centroid.scenePosition.x; UiState.pdGhostY = centroid.scenePosition.y } }
                                }
                                Accessible.role: Accessible.Button; Accessible.name: crow.modelData.name + ", " + crow.modelData.count + " photos"
                            }
                        }
                    } } }
            }
        }

        // ---- PocketDrop ----------------------------------------------------------------------------------------------
        PocketDropPanel { id: drop; y: head.height; width: parent.width; height: parent.height - head.height }

        // ---- a collection's menu -------------------------------------------------------------------------------------
        ConfirmCard {
            id: delCard
            property string cid: ""
            title: "Delete this collection?"
            body: "The photos stay where they are; only the collection is removed."
            confirmText: "Delete"; cancelText: "Cancel"
            onAccepted: { collections.remove(cid) }
        }
        Popup {
            id: cmenu
            readonly property string cid: UiState.collMenu
            readonly property var c: { void collections.revision; return cid !== "" ? collections.get(cid) : ({}) }
            readonly property bool inside: { void photos.scopeKind; return photos.scopeKind === "collection" && photos.scopeId === cid }
            readonly property int idx: { var r = collections.rows; for (var i = 0; i < r.length; ++i) if (r[i].id === cid) return i; return 0 }
            parent: inner
            x: Math.max(8, panel.fullW - 12 - width)
            y: {
                void coll.contentY
                var card = collectionCards.itemAt(idx)
                var point = card ? card.mapToItem(inner, 0, 24) : Qt.point(0, head.height)
                return Math.max(head.height + 8, Math.min(inner.height - height - 12, point.y))
            }
            padding: 7; modal: true; dim: false; focus: true
            closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
            onCidChanged: { if (cid !== "") open(); else if (opened) close() }
            onClosed: UiState.collMenu = ""
            enter: Transition { ParallelAnimation {
                NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 170 }
                NumberAnimation { property: "scale"; from: 0.95; to: 1; duration: 320; easing.type: Easing.OutBack; easing.overshoot: 1.6 } } }
            exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: 110 } }
            background: Glass { radius: 14; frosted: false; tint: theme.s2; shadowAlphaA: 0.7; shadowAlphaB: 0; shadowOffsetA: 24; shadowInset: 16 }
            component MItem: Item {
                id: mi
                property string label; property bool off: false; property bool danger: false; property bool tick: false
                signal clicked()
                width: parent ? parent.width : 221; height: 32; opacity: off ? 0.4 : 1
                Rectangle { anchors.fill: parent; radius: 9; color: Qt.alpha(theme.lift, mh2.hovered && !mi.off ? 0.08 : 0) }
                Text { x: 10; anchors.verticalCenter: parent.verticalCenter; text: mi.label; font.pixelSize: 13; color: mi.danger ? theme.rej : (mh2.hovered && !mi.off ? theme.fg : theme.fg2) }
                Icon { visible: mi.tick; anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter; name: "check"; size: 14; strokeWidth: 1.9; color: theme.accentFg }
                HoverHandler { id: mh2; enabled: !mi.off; cursorShape: Qt.PointingHandCursor }
                TapHandler { enabled: !mi.off; onTapped: { cmenu.close(); mi.clicked() } }
                Accessible.role: Accessible.MenuItem; Accessible.name: mi.label
            }
            contentItem: Column {
                width: 221
                TapHandler { acceptedButtons: Qt.AllButtons; gesturePolicy: TapHandler.WithinBounds }
                MItem { label: "New collection\u2026"; onClicked: { UiState.collDlgId = ""; UiState.collDlg = "new" } }
                Item { width: parent.width; height: 13; Rectangle { x: 4; y: 6; width: parent.width - 8; height: 1; color: theme.lineSoft } }
                MItem { label: "Open collection"; off: cmenu.inside; onClicked: collections.open(cmenu.cid) }
                MItem { label: "Show every photo in the grid"; off: !(cmenu.c.count > 0); onClicked: collections.showAll(cmenu.cid) }
                MItem { label: "Edit\u2026"; onClicked: { UiState.collDlgId = cmenu.cid; UiState.collDlg = "edit" } }
                MItem { label: "Add selection here"; off: cmenu.inside; onClicked: { collections.addRows(cmenu.cid, photos.selectionRows(UiState.selRow)) } }
                MItem { label: "Add all " + photos.shown + " visible here"; off: cmenu.inside; onClicked: collections.addVisible(cmenu.cid) }
                MItem { label: "New winners go here"; tick: cmenu.c.id !== undefined && cmenu.cid === collections.activeId; onClicked: collections.toggleActive(cmenu.cid) }
                MItem { label: "Share to phone"; onClicked: panel.shareToPhone("col:" + cmenu.cid) }
                MItem { label: "Export\u2026"; onClicked: collections.exportCollection(cmenu.cid) }
                Item { width: parent.width; height: 13; Rectangle { x: 4; y: 6; width: parent.width - 8; height: 1; color: theme.lineSoft } }
                MItem { label: "Remove selection from collection"; off: !cmenu.inside; onClicked: collections.removeSelection(cmenu.cid, UiState.selRow) }
                MItem { label: "Delete collection\u2026"; danger: true; onClicked: { delCard.cid = cmenu.cid; delCard.open() } }
            }
        }
    }
}
