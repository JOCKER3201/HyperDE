import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Hyprland
import Quickshell.Wayland
import Quickshell.Widgets
import qs.Common
import qs.DCommon.Widgets
import qs.Services
import qs.Widgets
import "overviewLayout.js" as Layout

// The window overview on one screen, the way GNOME shows a workspace: over the area windows get, the windows of one
// workspace side by side as live previews (overviewLayout.js), the workspaces one page each, a swipe across going to
// the next or previous one and switching to it; past the last one, a page for a new workspace. A window tapped is
// focused; one dragged up out of the overview is closed; one held still for a moment is picked up and goes, dropped, to
// the workspace shown then (held at the left or right edge, the page turns), a new one on the last page. A tap beside
// the windows, a swipe down or Escape leaves the overview on the workspace shown, a new one on the last page. Opening,
// the windows glide from where they are into the layout, and back on leaving.
//
// While the overview holds the keyboard, Hyprland switches workspaces but focuses no window, and once the overview lets
// go it would focus again the window it last focused, back on that window's workspace. So leaving, the overview lets go
// of the keyboard first, and then focuses the window tapped, or else one on the workspace shown.
PanelWindow {
    id: win

    required property var modelData
    // The plugin's root: overviewOpen, overviewScreen, overviewFocusesShown, closeOverview().
    required property var controller

    readonly property bool shown: controller.overviewOpen && controller.overviewScreen === modelData.name
    // 0 with the windows where they are, 1 with them laid out.
    property real progress: 0
    readonly property HyprlandMonitor monitor: Hyprland.monitorFor(modelData)
    readonly property var monitorIpc: monitor?.lastIpcObject ?? null
    readonly property var reserved: monitorIpc?.reserved ?? [0, 0, 0, 0]
    // Where the area windows get starts, in layout coordinates: this window's top left corner.
    readonly property real originX: (monitorIpc?.x ?? modelData.x) + (reserved[0] ?? 0)
    readonly property real originY: (monitorIpc?.y ?? modelData.y) + (reserved[1] ?? 0)
    readonly property int activeWorkspaceId: monitor?.activeWorkspace?.id ?? -1
    // DMS's wallpaper for this screen (a video's frame for a video), the backdrop of the previews as in GNOME.
    readonly property string wallpaper: VideoWallpaperService.imageFor(SessionData.getMonitorWallpaper(modelData.name) || "")
    readonly property bool wallpaperIsColor: wallpaper.startsWith("#")
    readonly property var workspaceIds: {
        const ids = (Hyprland.workspaces?.values ?? []).filter(ws => ws && ws.id > 0 && ws.monitor?.name === win.modelData.name).map(ws => ws.id);
        return ids.sort((a, b) => a - b);
    }

    screen: modelData
    visible: shown || progress > 0
    color: "transparent"
    exclusionMode: ExclusionMode.Normal
    exclusiveZone: 0
    WlrLayershell.namespace: "dms:plugins:gestureNavigation:overview"
    WlrLayershell.layer: WlrLayer.Overlay
    // Leaving, on demand rather than none: Hyprland then leaves the focus alone (with none, it would focus the window it
    // last focused, switching to that window's workspace) until the overview focuses what it leaves on.
    WlrLayershell.keyboardFocus: shown ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.OnDemand

    anchors {
        top: true
        bottom: true
        left: true
        right: true
    }

    onShownChanged: {
        if (shown) {
            // Opened again before leaving was done: nothing is left.
            leaveTimer.stop();
            win.leaveWindow = "";
            Hyprland.refreshToplevels();
            Hyprland.refreshWorkspaces();
            Hyprland.refreshMonitors();
            win.claimedWorkspace = -1;
            win.requestedWorkspace = win.activeWorkspaceId;
            win.droppedWindow = "";
            win.syncPages();
            const index = Math.max(0, win.pageIndexOf(win.activeWorkspaceId));
            pager.currentIndex = index;
            Qt.callLater(() => pager.positionViewAtIndex(index, ListView.Beginning));
            pager.forceActiveFocus();
        } else {
            settleTimer.stop();
            win.endCarry();
            // Closing, not going to another screen, and nothing else (a swipe to another window) to focus.
            if (!win.controller.overviewOpen && win.controller.overviewFocusesShown) {
                win.leaveWorkspace = win.shownWorkspace() ?? 0;
                leaveTimer.restart();
            } else {
                win.leaveWindow = "";
            }
        }
        progressAnimation.to = shown ? 1 : 0;
        progressAnimation.restart();
    }
    onWorkspaceIdsChanged: {
        if (win.shown)
            win.syncPages();
    }

    // A workspace being opened from the last page, whose page that one becomes.
    property int claimedWorkspace: -1
    // The workspace the overview last switched to: Hyprland reports the switch a little later.
    property int requestedWorkspace: -1

    // The pages: this screen's workspaces in order, and one after them for a new workspace (-1).
    function syncPages() {
        const desired = win.workspaceIds.concat([-1]);
        // The workspace opened from the last page takes that page's place: what is on show stays where it is.
        if (win.claimedWorkspace > 0 && desired.includes(win.claimedWorkspace)) {
            const last = win.pageIndexOf(-1);
            if (last >= 0 && win.pageIndexOf(win.claimedWorkspace) < 0)
                pages.setProperty(last, "wsId", win.claimedWorkspace);
            win.claimedWorkspace = -1;
        }
        for (let i = pages.count - 1; i >= 0; i--) {
            if (!desired.includes(pages.get(i).wsId))
                pages.remove(i);
        }
        for (let i = 0; i < desired.length; i++) {
            if (i < pages.count && pages.get(i).wsId === desired[i])
                continue;
            pages.insert(i, { "wsId": desired[i] });
        }
        while (pages.count > desired.length)
            pages.remove(pages.count - 1);
    }

    function pageIndexOf(wsId) {
        for (let i = 0; i < pages.count; i++) {
            if (pages.get(i).wsId === wsId)
                return i;
        }
        return -1;
    }

    // The workspace of the page shown, -1 for the last page, null without one.
    function shownWorkspace() {
        if (pager.currentIndex < 0 || pager.currentIndex >= pages.count)
            return null;
        return pages.get(pager.currentIndex).wsId;
    }

    // A window picked up to move it to another workspace: its page entry, its preview's size, the finger's position and
    // where on the preview the finger holds it.
    property var carriedWindow: null
    readonly property string carriedId: carriedWindow?.id ?? ""
    property size carriedSize
    property point carriedPosition
    property point carriedGrip
    property int carriedFromWorkspace: -1

    function pickUp(entry, previewItem, scenePosition) {
        const corner = previewItem.mapToItem(null, 0, 0);
        win.carriedGrip = Qt.point(scenePosition.x - corner.x, scenePosition.y - corner.y);
        win.carriedSize = Qt.size(previewItem.width, previewItem.height);
        win.carriedFromWorkspace = entry.toplevel?.workspace?.id ?? -1;
        win.carriedWindow = entry;
        win.carry(scenePosition);
    }

    // Held near the left or right edge, the window turns the page there every so often.
    function carry(scenePosition) {
        if (!win.carriedWindow)
            return;
        win.carriedPosition = scenePosition;
        const edge = 64;
        edgeTurn.direction = scenePosition.x < edge ? -1 : scenePosition.x > win.width - edge ? 1 : 0;
        if (edgeTurn.direction === 0)
            edgeTurn.stop();
        else if (!edgeTurn.running)
            edgeTurn.start();
    }

    function endCarry() {
        edgeTurn.stop();
        win.carriedWindow = null;
    }

    // The carry of the window given ended without a drop (its preview went away or stopped): the window stays where it
    // is.
    function cancelCarry(windowId) {
        if (win.carriedId !== "" && win.carriedId === windowId)
            win.endCarry();
    }

    // Moved, the window takes the workspace shown along (the window is focused there once the overview is left).
    function drop() {
        const entry = win.carriedWindow;
        win.endCarry();
        const wsId = win.shownWorkspace();
        if (!entry || wsId === null || wsId === win.carriedFromWorkspace)
            return;
        const target = wsId === -1 ? win.newWorkspaceId() : wsId;
        if (wsId === -1) {
            win.claimedWorkspace = target;
            win.focusThisScreen();
        }
        settleTimer.stop();
        HyprlandService.moveToWorkspace(target, entry.id, true);
        win.requestedWorkspace = target;
        win.droppedWindow = entry.id;
        Hyprland.refreshToplevels();
        Hyprland.refreshWorkspaces();
    }

    // The workspace of the page swiped to becomes the active one, as in GNOME's overview; the last page's opens only
    // once used.
    function settle() {
        const wsId = win.shownWorkspace();
        if (wsId === null || wsId === -1 || wsId === win.requestedWorkspace)
            return;
        HyprlandService.focusWorkspace(wsId);
        win.requestedWorkspace = wsId;
    }

    // What leaving focuses: the window tapped, else one on the workspace shown (the window last dropped there, or the
    // one Hyprland focused last there), else the workspace; a new one for the last page.
    property string leaveWindow: ""
    property int leaveWorkspace: 0
    property string droppedWindow: ""

    function leave() {
        const shown = win.leaveWorkspace;
        const dropped = (Hyprland.toplevels?.values ?? []).find(t => t?.address === win.droppedWindow && t.workspace?.id === shown);
        const windowId = win.leaveWindow || dropped?.address || win.recentWindowOn(shown);
        win.leaveWindow = "";
        win.droppedWindow = "";
        if (windowId)
            HyprlandService.focusWindow(windowId);
        else if (shown === -1)
            win.openNewWorkspace();
        else if (shown > 0 && shown !== win.requestedWorkspace)
            HyprlandService.focusWorkspace(shown);
    }

    // The window on the workspace given that Hyprland focused last, "" for none.
    function recentWindowOn(wsId) {
        let best = null;
        for (const toplevel of Hyprland.toplevels?.values ?? []) {
            const ipc = toplevel?.lastIpcObject;
            if (wsId <= 0 || toplevel?.workspace?.id !== wsId || !ipc || ipc.hidden)
                continue;
            if (!best || (ipc.focusHistoryID ?? 1e9) < (best.lastIpcObject.focusHistoryID ?? 1e9))
                best = toplevel;
        }
        return best?.address ?? "";
    }

    // After every workspace there is, so its page comes last as the page it opens from.
    function newWorkspaceId() {
        let highest = 0;
        for (const ws of Hyprland.workspaces?.values ?? []) {
            if (ws && ws.id > highest)
                highest = ws.id;
        }
        return highest + 1;
    }

    // Hyprland opens a new workspace on the focused screen.
    function focusThisScreen() {
        if (Hyprland.focusedMonitor?.name !== win.modelData.name)
            Hyprland.dispatch(`hl.dsp.focus({ monitor = ${HyprlandService.luaString(win.modelData.name)} })`);
    }

    function openNewWorkspace() {
        win.focusThisScreen();
        HyprlandService.focusWorkspace(win.newWorkspaceId());
    }

    function turn(step) {
        const next = Math.max(0, Math.min(pages.count - 1, pager.currentIndex + step));
        if (next === pager.currentIndex)
            return;
        pager.currentIndex = next;
        settleTimer.restart();
    }

    ListModel {
        id: pages
    }

    Connections {
        target: win.controller

        function onOverviewTurnRequested(step) {
            if (win.shown)
                win.turn(step);
        }
    }

    NumberAnimation {
        id: progressAnimation

        target: win
        property: "progress"
        duration: Theme.reduceMotion ? 0 : 280
        easing.type: Easing.OutCubic
    }

    Timer {
        id: edgeTurn

        property int direction: 0

        interval: 600
        repeat: true
        onTriggered: win.turn(direction)
    }

    // After a page turned by key, wheel or a carried window has slid into place.
    Timer {
        id: settleTimer

        interval: pager.highlightMoveDuration + 20
        onTriggered: win.settle()
    }

    // Leaving waits for the overview to let go of the keyboard (the next frame commits it), or Hyprland would refuse the
    // focus.
    Timer {
        id: leaveTimer

        interval: 120
        onTriggered: win.leave()
    }

    // The wallpaper where it lies on the screen, blurred and darkened; inside DMS's frame with the frame's rounded corners.
    ClippingRectangle {
        anchors.fill: parent
        radius: SettingsData.frameEnabled ? Theme.frameRadius : 0
        color: win.wallpaperIsColor ? win.wallpaper : Theme.surface
        opacity: win.progress

        Image {
            x: -(win.reserved[0] ?? 0)
            y: -(win.reserved[1] ?? 0)
            width: win.modelData.width
            height: win.modelData.height
            visible: !win.wallpaperIsColor && win.wallpaper !== ""
            source: visible ? (win.wallpaper.startsWith("/") ? "file://" + win.wallpaper.split("/").map(part => encodeURIComponent(part)).join("/") : win.wallpaper) : ""
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
            cache: true
            layer.enabled: visible
            layer.effect: MultiEffect {
                blurEnabled: true
                blur: 0.8
                blurMax: 48
            }
        }

        Rectangle {
            anchors.fill: parent
            color: Theme.withAlpha("black", 0.4)
        }
    }

    // The window being carried, under the finger and above the pages as they turn.
    ClippingRectangle {
        visible: win.carriedWindow !== null
        x: win.carriedPosition.x - win.carriedGrip.x
        y: win.carriedPosition.y - win.carriedGrip.y
        width: win.carriedSize.width
        height: win.carriedSize.height
        z: 10
        scale: 1.05
        radius: Theme.cornerRadius
        color: Theme.surfaceContainer
        border.width: 2
        border.color: Theme.primary

        ScreencopyView {
            anchors.fill: parent
            captureSource: win.carriedWindow?.toplevel?.wayland ?? null
            live: win.carriedWindow !== null
        }
    }

    // A finger resting in the overview picks a window up or does nothing; Hyprland is not to make a right-click of it
    // (which would also end the touch halfway through a carry).
    DTouchHold {}

    ListView {
        id: pager

        anchors.fill: parent
        orientation: ListView.Horizontal
        snapMode: ListView.SnapOneItem
        highlightRangeMode: ListView.StrictlyEnforceRange
        highlightMoveDuration: Theme.reduceMotion ? 0 : 250
        boundsBehavior: Flickable.StopAtBounds
        interactive: win.carriedWindow === null
        // The carried window's page holds its drag, so no page may go while one is carried.
        cacheBuffer: win.carriedWindow ? pager.width * pages.count : pager.width
        clip: true
        model: pages
        focus: true
        onMovementEnded: win.settle()

        Keys.onEscapePressed: win.controller.closeOverview()
        Keys.onLeftPressed: win.turn(-1)
        Keys.onRightPressed: win.turn(1)

        WheelHandler {
            property real pending: 0

            acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
            onWheel: event => {
                pending += event.angleDelta.x !== 0 ? -event.angleDelta.x : -event.angleDelta.y;
                if (Math.abs(pending) < 120)
                    return;
                win.turn(pending > 0 ? 1 : -1);
                pending = 0;
            }
        }

        delegate: Item {
            id: page

            required property int index
            required property int wsId
            readonly property var workspace: (Hyprland.workspaces?.values ?? []).find(ws => ws?.id === page.wsId) ?? null
            readonly property bool current: ListView.isCurrentItem
            readonly property bool onScreen: x + width > pager.contentX && x < pager.contentX + pager.width
            // Only the page on show glides from and to the real windows; the others are laid out from the start.
            readonly property real glide: current ? win.progress : 1
            readonly property real titleHeight: Theme.fontSizeSmall * 2 + 24
            readonly property var area: ({
                    "x": Theme.spacingXL,
                    "y": Theme.spacingXL,
                    "width": Math.max(1, width - Theme.spacingXL * 2),
                    "height": Math.max(1, height - Theme.spacingXL * 2 - titleHeight)
                })
            readonly property var windows: {
                const list = [];
                for (const toplevel of page.workspace?.toplevels?.values ?? []) {
                    const ipc = toplevel?.lastIpcObject;
                    if (!ipc || ipc.hidden || !ipc.at || !ipc.size)
                        continue;
                    list.push({
                        "id": toplevel.address,
                        "x": ipc.at[0] - win.originX,
                        "y": ipc.at[1] - win.originY,
                        "width": Math.max(1, ipc.size[0]),
                        "height": Math.max(1, ipc.size[1]),
                        "toplevel": toplevel,
                        "stack": ipc.focusHistoryID ?? 0
                    });
                }
                return list.sort((a, b) => String(a.id).localeCompare(String(b.id)));
            }
            readonly property var slots: Layout.slots(page.windows, page.area, win.modelData.height, Layout.SPACING + page.titleHeight, Layout.SPACING)

            width: pager.width
            height: pager.height

            // Whether a window's preview (with its icon and title) is at position in the page.
            function previewAt(position) {
                for (let i = 0; i < previews.count; i++) {
                    if (previews.itemAt(i)?.covers(page, position))
                        return true;
                }
                return false;
            }

            // A tap beside the windows leaves the overview here; so does a swipe down.
            PageGestures {
                anchors.fill: parent
                onTapped: position => {
                    if (!page.previewAt(position))
                        win.controller.closeOverview();
                }
                onLeaveRequested: win.controller.closeOverview()
            }

            Column {
                anchors.centerIn: parent
                spacing: Theme.spacingS
                visible: page.windows.length === 0 && win.progress > 0.5

                DIcon {
                    anchors.horizontalCenter: parent.horizontalCenter
                    name: page.wsId === -1 ? "add" : "desktop_windows"
                    size: Theme.iconSizeLarge * 1.5
                    color: Theme.withAlpha(Theme.surfaceText, 0.5)
                }

                StyledText {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: page.wsId === -1 ? I18n.trFor("gestureNavigation", "New workspace") : I18n.trFor("gestureNavigation", "No windows")
                    color: Theme.withAlpha(Theme.surfaceText, 0.6)
                    font.pixelSize: Theme.fontSizeMedium
                }
            }

            Repeater {
                id: previews

                // One preview per window for as long as it is here, whatever else changes: a window dragged or carried
                // keeps its preview, and the others move into their new places.
                model: ScriptModel {
                    values: page.windows
                    objectProp: "id"
                }

                delegate: Item {
                    id: preview

                    required property var modelData
                    readonly property string windowId: modelData.id
                    readonly property var slot: page.slots.find(s => s.id === modelData.id) ?? modelData
                    readonly property var ipc: modelData.toplevel?.lastIpcObject ?? null
                    readonly property string appClass: ipc?.class ?? ""
                    readonly property real t: page.glide
                    // Dragged up, the preview follows the finger; thrown out, it keeps going (flyOff 0 to 1) while the
                    // window closes. lastLift is where the drag left it.
                    readonly property real dragLift: gestures.dragging && !gestures.holding ? Math.min(0, gestures.translation.y) : 0
                    property real lastLift: 0
                    property real heldLift: 0
                    property real flyOff: 0
                    readonly property real lift: gestures.dragging ? dragLift : heldLift
                    readonly property bool settled: t === 1 && !gestures.dragging && heldLift === 0 && flyOff === 0

                    function throwOut() {
                        preview.heldLift = preview.lastLift;
                        flyAway.restart();
                        HyprlandService.closeWindow(preview.modelData.id);
                        // A window that asks first (unsaved work) stays: its preview comes back.
                        stillOpen.restart();
                    }

                    function putBack() {
                        preview.heldLift = preview.lastLift;
                        settleBack.restart();
                    }

                    function covers(item, position) {
                        return gestures.contains(gestures.mapFromItem(item, position.x, position.y));
                    }

                    // A window that goes while carried (closed, or moved by something else) ends the carry.
                    Component.onDestruction: win.cancelCarry(preview.windowId)

                    x: modelData.x + (slot.x - modelData.x) * t
                    y: modelData.y + (slot.y - modelData.y) * t + lift - flyOff * (slot.y + slot.height + 80)
                    width: modelData.width + (slot.width - modelData.width) * t
                    height: modelData.height + (slot.height - modelData.height) * t
                    z: gestures.dragging ? 2000 : 1000 - modelData.stack
                    opacity: win.carriedId === modelData.id ? 0.25 : (1 - Math.min(1, -lift / Math.max(1, slot.y + slot.height)) * 0.6) * (1 - flyOff)
                    onDragLiftChanged: {
                        if (gestures.dragging)
                            preview.lastLift = dragLift;
                    }

                    // The layout changes as windows go and come: the others move into their new places.
                    Behavior on x {
                        enabled: preview.settled
                        NumberAnimation {
                            duration: Theme.reduceMotion ? 0 : 200
                            easing.type: Easing.OutQuad
                        }
                    }

                    Behavior on y {
                        enabled: preview.settled
                        NumberAnimation {
                            duration: Theme.reduceMotion ? 0 : 200
                            easing.type: Easing.OutQuad
                        }
                    }

                    Behavior on width {
                        enabled: preview.settled
                        NumberAnimation {
                            duration: Theme.reduceMotion ? 0 : 200
                            easing.type: Easing.OutQuad
                        }
                    }

                    Behavior on height {
                        enabled: preview.settled
                        NumberAnimation {
                            duration: Theme.reduceMotion ? 0 : 200
                            easing.type: Easing.OutQuad
                        }
                    }

                    NumberAnimation {
                        id: flyAway

                        target: preview
                        property: "flyOff"
                        from: 0
                        to: 1
                        duration: Theme.reduceMotion ? 0 : 180
                        easing.type: Easing.InCubic
                    }

                    NumberAnimation {
                        id: settleBack

                        target: preview
                        property: "heldLift"
                        to: 0
                        duration: Theme.reduceMotion ? 0 : 200
                        easing.type: Easing.OutBack
                    }

                    // From where it flew to, back into its place.
                    ParallelAnimation {
                        id: comeBack

                        NumberAnimation {
                            target: preview
                            property: "flyOff"
                            to: 0
                            duration: Theme.reduceMotion ? 0 : 240
                            easing.type: Easing.OutCubic
                        }

                        NumberAnimation {
                            target: preview
                            property: "heldLift"
                            to: 0
                            duration: Theme.reduceMotion ? 0 : 240
                            easing.type: Easing.OutCubic
                        }
                    }

                    Timer {
                        id: stillOpen

                        interval: 1500
                        onTriggered: {
                            preview.lastLift = 0;
                            comeBack.restart();
                        }
                    }

                    ClippingRectangle {
                        anchors.fill: parent
                        radius: Theme.cornerRadius
                        color: Theme.surfaceContainer
                        border.width: hover.hovered ? 2 : 0
                        border.color: Theme.primary

                        ScreencopyView {
                            anchors.fill: parent
                            captureSource: win.visible && page.onScreen ? preview.modelData.toplevel?.wayland ?? null : null
                            live: win.visible && page.onScreen
                        }
                    }

                    Image {
                        id: icon

                        readonly property var entry: preview.appClass ? DesktopEntries.heuristicLookup(Paths.moddedAppId(preview.appClass)) : null
                        readonly property real size: Math.min(48, Math.max(24, Math.min(preview.width, preview.height) * 0.25))

                        anchors.horizontalCenter: parent.horizontalCenter
                        anchors.verticalCenter: parent.bottom
                        width: size
                        height: size
                        sourceSize: Qt.size(size * 2, size * 2)
                        opacity: page.glide
                        source: AppSearchService.windowIcon(preview.appClass, preview.ipc) || Paths.getAppIcon(preview.appClass, entry) || Quickshell.iconPath("application-x-executable", "image-missing")
                    }

                    StyledText {
                        id: title

                        anchors.top: parent.bottom
                        anchors.topMargin: icon.size / 2 + Theme.spacingXS
                        anchors.horizontalCenter: parent.horizontalCenter
                        width: Math.min(implicitWidth, Math.max(preview.width, 160))
                        horizontalAlignment: Text.AlignHCenter
                        elide: Text.ElideRight
                        text: preview.modelData.toplevel?.title ?? ""
                        color: Theme.surfaceText
                        font.pixelSize: Theme.fontSizeSmall
                        opacity: Math.max(0, page.glide * 2 - 1)
                    }

                    HoverHandler {
                        id: hover
                    }

                    PreviewGestures {
                        id: gestures

                        // The preview with the icon and the title below it.
                        readonly property real titleOverhang: Math.max(0, (title.width - preview.width) / 2)

                        anchors.fill: parent
                        anchors.leftMargin: -titleOverhang
                        anchors.rightMargin: -titleOverhang
                        anchors.bottomMargin: -(icon.height / 2 + Theme.spacingXS + title.height)
                        enabled: win.progress === 1 && preview.flyOff === 0
                        // Out of the overview: the preview's middle past its top edge.
                        dismissDistance: Math.max(48, preview.slot.y + preview.slot.height / 2)
                        onActivated: {
                            win.leaveWindow = preview.windowId;
                            win.controller.closeOverview();
                        }
                        onDismissed: preview.throwOut()
                        onReleased: preview.putBack()
                        onLeaveRequested: {
                            preview.putBack();
                            win.controller.closeOverview();
                        }
                        onPickedUp: position => win.pickUp(preview.modelData, preview, position)
                        onCarried: position => win.carry(position)
                        onDropped: win.drop()
                        onCancelled: {
                            preview.putBack();
                            win.cancelCarry(preview.windowId);
                        }
                    }
                }
            }
        }
    }
}
