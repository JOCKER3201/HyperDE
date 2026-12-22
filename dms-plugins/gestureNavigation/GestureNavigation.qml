import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Wayland
import qs.Common
import qs.DCommon.Widgets
import qs.Modules.Plugins
import qs.Services
import qs.Widgets
import "gesture.js" as Gesture

// Android's gesture navigation from the bottom edge of a touchscreen. The compositor watches fingers that go down near
// the bottom edge and, once one moves up or along the edge, takes it from the window below and reports the swipe as the
// bottomswipe event (HyperDE's Hyprland, gestures:bottom_swipe_touch). Here the swipe is shown and decided
// (gesture.js): up opens the app launcher, up and hold the window overview, along the edge the previous or next window.
PluginComponent {
    id: root

    // A HyperDE session publishes its tablet mode as 1 or 0 in the file HYPERDE_TABLET_MODE_FILE names; the handle at
    // the bottom edge shows only in tablet mode. The swipe works in either mode.
    readonly property string tabletModeFile: Quickshell.env("HYPERDE_TABLET_MODE_FILE") || ""
    property bool tabletMode: false

    // The swipe under way, null between swipes.
    property var gesture: null
    property bool active: false
    property string screenName: ""
    property real originX: 0
    // Where the finger went down on its screen, and that screen's height: a release is judged by how far above the
    // bottom edge the finger is.
    property real originY: 0
    property real screenHeight: 0
    // Travel up to which a release opens the overview; beyond it the app launcher opens. The card stops rising there.
    readonly property real launcherDistance: Math.min(450, Math.max(1, root.screenHeight) * 0.6)
    property real dx: 0
    property real dy: 0
    // What lifting the finger would do now; after the swipe, what it did.
    property string target: "none"
    // 0 to 1 while the card leaves after a swipe.
    property real exit: 0
    // The window overview (Overview.qml), on the screen named.
    property bool overviewOpen: false
    property string overviewScreen: ""
    // Opened by the swipe under way, which closes it again unless it ends in the overview.
    property bool overviewFromSwipe: false
    // Whether leaving the overview focuses what it shows, or a swipe that closed it focuses another window itself.
    property bool overviewFocusesShown: true
    // What a swipe that closed the overview does once the overview has let go of the keyboard.
    property var afterOverviewAction: null

    // Turns the overview's page by step workspaces (IPC).
    signal overviewTurnRequested(int step)

    function openOverview(screenName) {
        root.overviewScreen = screenName || Hyprland.focusedMonitor?.name || "";
        root.overviewOpen = true;
    }

    function closeOverview(focusShown = true) {
        root.overviewFocusesShown = focusShown;
        root.overviewOpen = false;
        root.overviewFromSwipe = false;
    }

    // Runs action now, or, with the overview closing, once it has let go of the keyboard: until then Hyprland focuses no
    // window, and a launcher opening would lose the keyboard to the overview at once.
    function afterOverview(closing, action) {
        if (!closing) {
            action();
            return;
        }
        root.afterOverviewAction = action;
        afterOverviewTimer.restart();
    }

    function handle(data) {
        const fields = data.split(",");
        staleTimer.restart();
        switch (fields[0]) {
        case "begin":
            exitAnimation.stop();
            root.exit = 0;
            root.gesture = Gesture.create();
            root.screenName = fields[1] || "";
            root.originX = Number(fields[3]) || 0;
            root.originY = Number(fields[4]) || 0;
            root.screenHeight = Quickshell.screens.find(screen => screen.name === root.screenName)?.height ?? 0;
            root.dx = 0;
            root.dy = 0;
            root.target = "none";
            root.active = true;
            return;
        case "move":
            if (!root.gesture)
                return;
            Gesture.move(root.gesture, Number(fields[1]), Number(fields[2]), Number(fields[3]));
            stallTimer.restart();
            root.follow();
            return;
        case "end":
            if (!root.gesture)
                return;
            stallTimer.stop();
            const dy = Number(fields[3]);
            root.finish(Gesture.release(root.gesture, Number(fields[1]), Number(fields[2]), dy, root.heightAboveEdge(dy), root.launcherDistance));
            return;
        case "cancel":
            stallTimer.stop();
            root.finish("none");
            return;
        }
    }

    function heightAboveEdge(dy) {
        return root.screenHeight - (root.originY + dy);
    }

    function follow() {
        root.dx = root.gesture.dx;
        root.dy = root.gesture.dy;
        root.target = Gesture.predicted(root.gesture, root.heightAboveEdge(root.gesture.dy), root.launcherDistance);
        // As on Android, the overview comes up as soon as the finger pauses, before it lifts.
        if (root.gesture.paused && root.target === "recents" && !root.overviewOpen) {
            root.overviewFromSwipe = true;
            root.openOverview(root.screenName);
        }
    }

    function finish(outcome) {
        staleTimer.stop();
        if (root.gesture) {
            root.dx = root.gesture.dx;
            root.dy = root.gesture.dy;
        }
        root.gesture = null;
        root.target = outcome;
        root.active = false;
        exitAnimation.restart();
        // A swipe that goes somewhere leaves the overview; one that comes to nothing leaves it only if it opened it. One to
        // another window focuses that one instead of what the overview shows.
        const switching = outcome === "previous" || outcome === "next";
        const leavingOverview = root.overviewOpen && outcome !== "recents" && (outcome !== "none" || root.overviewFromSwipe);
        if (leavingOverview)
            root.closeOverview(!switching);
        root.overviewFromSwipe = false;

        switch (outcome) {
        case "home":
            root.afterOverview(leavingOverview, () => PopoutService.openDankLauncherV2WithMode("apps"));
            break;
        case "recents":
            // On the screen swiped on, also when the overview is open on another one.
            root.openOverview(root.screenName);
            break;
        case "previous":
            root.afterOverview(leavingOverview, () => Hyprland.dispatch("hl.dsp.focus({ last = true })"));
            break;
        case "next":
            root.afterOverview(leavingOverview, () => Hyprland.dispatch("hl.dsp.window.cycle_next({ next = true })"));
            break;
        }
    }

    function iconFor(outcome) {
        switch (outcome) {
        case "home":
            return "apps";
        case "recents":
            return "grid_view";
        case "previous":
            return "arrow_back";
        case "next":
            return "arrow_forward";
        }
        return "expand_less";
    }

    function labelFor(outcome) {
        switch (outcome) {
        case "home":
            return I18n.trFor("gestureNavigation", "Apps");
        case "recents":
            return I18n.trFor("gestureNavigation", "Overview");
        case "previous":
            return I18n.trFor("gestureNavigation", "Previous window");
        case "next":
            return I18n.trFor("gestureNavigation", "Next window");
        }
        return "";
    }

    Connections {
        target: Hyprland

        function onRawEvent(event) {
            if (event.name === "bottomswipe")
                root.handle(event.data);
        }
    }

    Timer {
        id: afterOverviewTimer

        interval: 320
        onTriggered: {
            const action = root.afterOverviewAction;
            root.afterOverviewAction = null;
            if (action)
                action();
        }
    }

    // A finger that stops sending motion has paused (MotionPauseDetector's force pause).
    Timer {
        id: stallTimer

        interval: Gesture.PAUSE_TIMEOUT
        onTriggered: {
            if (!root.gesture)
                return;
            Gesture.stalled(root.gesture);
            root.follow();
        }
    }

    // A swipe whose end never came (the touchscreen went away mid-swipe) does nothing. A resting finger sends no
    // motion, so this waits far longer than anyone holds a swipe.
    Timer {
        id: staleTimer

        interval: 30000
        onTriggered: {
            if (root.gesture)
                root.finish("none");
        }
    }

    NumberAnimation {
        id: exitAnimation

        target: root
        property: "exit"
        from: 0
        to: 1
        duration: Theme.reduceMotion ? 0 : 220
        easing.type: Easing.OutCubic
    }

    FileView {
        path: root.tabletModeFile
        watchChanges: root.tabletModeFile !== ""
        onFileChanged: reload()
        onLoaded: root.tabletMode = text().trim() === "1"
        onLoadFailed: root.tabletMode = false
    }

    IpcHandler {
        target: "gestureNavigation"

        // Opens or closes the window overview on the focused screen.
        function overview(): string {
            if (root.overviewOpen) {
                root.closeOverview();
                return "closed";
            }
            root.openOverview("");
            return "open";
        }

        // Shows the next (1) or previous (-1) workspace in the open overview.
        function overviewTurn(step: int): string {
            if (!root.overviewOpen)
                return "the overview is closed";
            root.overviewTurnRequested(step);
            return "ok";
        }

        // Plays a swipe without a touchscreen, with GESTURE_NAVIGATION_DEV=1 in DMS's environment:
        // dms ipc call gestureNavigation swipe "move,16,0,-40".
        function swipe(data: string): string {
            if (Quickshell.env("GESTURE_NAVIGATION_DEV") !== "1")
                return "GESTURE_NAVIGATION_DEV is not set";
            root.handle(data);
            return root.target;
        }
    }

    Variants {
        model: Quickshell.screens

        Overview {
            controller: root
        }
    }

    Variants {
        model: Quickshell.screens

        PanelWindow {
            id: win

            required property var modelData
            readonly property bool here: root.screenName === modelData.name
            readonly property bool showsCard: here && (root.active || exitAnimation.running) && !root.overviewOpen
            // The band along the bottom edge the handle sits in: DMS's frame when it has one there.
            readonly property real band: Math.max(12, ShellLayout.frameReservation(modelData, "bottom") || 0)
            readonly property real up: Math.max(0, -root.dy)

            screen: modelData
            visible: root.tabletMode || showsCard
            color: "transparent"
            implicitHeight: showsCard ? Math.min(modelData.height, root.launcherDistance * 0.6 + 140) : band
            mask: Region {}
            WlrLayershell.namespace: "dms:plugins:gestureNavigation"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.exclusionMode: ExclusionMode.Ignore
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

            anchors {
                left: true
                right: true
                bottom: true
            }

            Rectangle {
                id: handle

                readonly property real lift: win.here && root.active ? Math.min(win.up * 0.08, 10) : 0

                visible: root.tabletMode
                width: win.here && root.active ? 116 : 96
                height: 4
                radius: 2
                anchors.horizontalCenter: parent.horizontalCenter
                y: win.height - win.band / 2 - height / 2 - lift
                color: Theme.withAlpha(Theme.surfaceText, 0.7)

                Behavior on width {
                    NumberAnimation {
                        duration: Theme.reduceMotion ? 0 : 150
                    }
                }
            }

            // What lifting the finger will do: rises with the finger, follows it along the edge, and leaves the way the
            // swipe went.
            Item {
                id: cardHolder

                readonly property real reach: Math.min(1, Math.max(Math.abs(root.dx), win.up) / 48)
                readonly property real exitX: root.target === "previous" ? 1 : root.target === "next" ? -1 : 0
                readonly property real exitY: root.target === "home" ? -1 : root.target === "none" ? 1 : 0

                visible: win.showsCard
                width: card.width
                height: card.height
                x: Math.max(Theme.spacingM, Math.min(win.width - width - Theme.spacingM, root.originX + root.dx - width / 2))
                // Rises with the finger and stops where the launcher starts.
                y: win.height - win.band - height - Theme.spacingL - Math.min(win.up, root.launcherDistance) * 0.6
                opacity: reach * (1 - root.exit)
                scale: root.target === "recents" ? (1.08 + root.exit * 0.15) : 1

                transform: Translate {
                    x: cardHolder.exitX * root.exit * 96
                    y: cardHolder.exitY * root.exit * 64
                }

                Behavior on scale {
                    enabled: root.active
                    NumberAnimation {
                        duration: Theme.reduceMotion ? 0 : 160
                        easing.type: Easing.OutBack
                    }
                }

                Rectangle {
                    id: card

                    width: Math.max(Theme.iconSize * 3, row.implicitWidth + Theme.spacingL * 2)
                    height: Theme.iconSize + Theme.spacingM * 2
                    radius: height / 2
                    color: Theme.withAlpha(Theme.surfaceContainerHigh, 0.96)
                    border.width: 1
                    border.color: Theme.withAlpha(Theme.primary, 0.2)

                    Row {
                        id: row

                        anchors.centerIn: parent
                        spacing: Theme.spacingS

                        DIcon {
                            anchors.verticalCenter: parent.verticalCenter
                            name: root.iconFor(root.target)
                            size: Theme.iconSize
                            color: root.target === "none" ? Theme.withAlpha(Theme.surfaceText, 0.6) : Theme.primary
                        }

                        StyledText {
                            anchors.verticalCenter: parent.verticalCenter
                            visible: text !== ""
                            text: root.labelFor(root.target)
                            color: Theme.surfaceText
                            font.pixelSize: Theme.fontSizeMedium
                            font.weight: Font.Medium
                        }
                    }
                }
            }
        }
    }
}
