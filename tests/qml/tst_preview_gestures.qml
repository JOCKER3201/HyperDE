import QtQuick
import QtTest
import "../../dms-plugins/gestureNavigation"

// The gestures in the overview, put together as there: pages side by side in a pager, each with its own gestures
// (PageGestures) under a window preview with the preview's (PreviewGestures). Taps, throwing a preview out upwards,
// leaving downwards on a preview and beside it, carrying a window after a long press, gestures cut short, and sideways
// swipes that turn the page.
Item {
    id: root

    width: 800
    height: 600

    property var log: []
    // As in the overview: while a window is carried, the pager stays where it is.
    property bool carrying: false
    property var firstGestures: null

    ListView {
        id: pager

        anchors.fill: parent
        orientation: ListView.Horizontal
        snapMode: ListView.SnapOneItem
        highlightRangeMode: ListView.StrictlyEnforceRange
        boundsBehavior: Flickable.StopAtBounds
        interactive: !root.carrying
        model: 2

        delegate: Item {
            id: page

            required property int index

            width: pager.width
            height: pager.height

            PageGestures {
                anchors.fill: parent
                onTapped: root.log.push("pageTap")
                onLeaveRequested: root.log.push("pageLeave")
            }

            Rectangle {
                x: 250
                y: 200
                z: 1000
                width: 300
                height: 200
                visible: page.index === 0
                color: "steelblue"

                PreviewGestures {
                    id: gestures

                    anchors.fill: parent
                    dismissDistance: 200
                    onActivated: root.log.push("activated")
                    onDismissed: root.log.push("dismissed")
                    onLeaveRequested: root.log.push("leave")
                    onReleased: root.log.push("released")
                    onPickedUp: {
                        root.carrying = true;
                        root.log.push("pickedUp");
                    }
                    onCarried: root.log.push("carried")
                    onDropped: position => {
                        root.carrying = false;
                        root.log.push("dropped@" + Math.round(position.x) + "," + Math.round(position.y));
                    }
                    onCancelled: {
                        root.carrying = false;
                        root.log.push("cancelled");
                    }
                    Component.onCompleted: {
                        if (page.index === 0)
                            root.firstGestures = gestures;
                    }
                }
            }
        }
    }

    TestCase {
        name: "PreviewGestures"
        when: windowShown

        function init() {
            root.log = [];
            root.carrying = false;
            if (root.firstGestures)
                root.firstGestures.enabled = true;
            pager.currentIndex = 0;
            pager.positionViewAtIndex(0, ListView.Beginning);
            wait(50);
        }

        // Drags one finger from (x, y) by (dx, dy) in steps, a few ms apart.
        function swipe(x, y, dx, dy, steps, stepMs) {
            const t = touchEvent(root);
            t.press(0, root, x, y).commit();
            for (let i = 1; i <= steps; i++) {
                wait(stepMs);
                t.move(0, root, x + dx * i / steps, y + dy * i / steps).commit();
            }
            t.release(0, root, x + dx, y + dy).commit();
            wait(50);
        }

        function others(entries) {
            return root.log.filter(entry => entry !== "carried" && !entries.includes(entry));
        }

        function test_tapActivates() {
            const t = touchEvent(root);
            t.press(0, root, 400, 300).commit();
            wait(30);
            t.release(0, root, 400, 300).commit();
            wait(30);
            verify(root.log.includes("activated"), "activated: " + root.log);
            compare(others(["activated", "pageTap"]), []);
        }

        function test_tapBesideThePreviews() {
            const t = touchEvent(root);
            t.press(0, root, 100, 100).commit();
            wait(30);
            t.release(0, root, 100, 100).commit();
            wait(30);
            compare(root.log, ["pageTap"]);
        }

        function test_dragUpPastTheDistanceDismisses() {
            swipe(400, 300, 0, -250, 25, 16);
            compare(root.log, ["dismissed"]);
        }

        // The last move decides, not the one before it.
        function test_lastMoveCrossesTheDistance() {
            swipe(400, 300, 0, -200, 20, 30);
            compare(root.log, ["dismissed"]);
        }

        function test_shortSlowDragUpComesToNothing() {
            swipe(400, 300, 0, -40, 20, 30);
            compare(root.log, ["released"]);
        }

        function test_flingUpDismisses() {
            swipe(400, 300, 0, -90, 5, 8);
            compare(root.log, ["dismissed"]);
        }

        function test_dragDownOnAPreviewAsksToLeave() {
            swipe(400, 300, 0, 120, 12, 16);
            compare(root.log, ["leave"]);
        }

        function test_swipeDownBesideThePreviewsLeaves() {
            swipe(100, 100, 0, 150, 15, 16);
            compare(root.log, ["pageLeave"]);
        }

        function test_sidewaysSwipeOnAPreviewTurnsThePage() {
            swipe(600, 300, -500, 0, 20, 10);
            wait(600);
            compare(pager.currentIndex, 1, "the pager turned");
            compare(others([]), []);
        }

        function test_sidewaysSwipeBesideThePreviewsTurnsThePage() {
            swipe(700, 100, -500, 0, 20, 10);
            wait(600);
            compare(pager.currentIndex, 1, "the pager turned");
            compare(others([]), []);
        }

        function test_longPressCarriesTheWindow() {
            const t = touchEvent(root);
            t.press(0, root, 400, 300).commit();
            wait(600);
            verify(root.firstGestures.holding, "picked up after a long press");
            for (let i = 1; i <= 10; i++) {
                wait(16);
                t.move(0, root, 400 + i * 30, 300).commit();
            }
            t.release(0, root, 700, 300).commit();
            wait(50);
            compare(root.log[0], "pickedUp");
            verify(root.log.includes("carried"), "carried: " + root.log);
            compare(others(["pickedUp"]), ["dropped@700,300"]);
            compare(pager.currentIndex, 0, "carrying did not turn the pager");
            verify(!root.firstGestures.holding);
        }

        // Carried straight down or up, the window stays the carry's: nothing leaves the overview or throws it out.
        function test_carryDownKeepsTheWindow() {
            const t = touchEvent(root);
            t.press(0, root, 400, 300).commit();
            wait(600);
            for (let i = 1; i <= 10; i++) {
                wait(16);
                t.move(0, root, 400, 300 + i * 20).commit();
            }
            t.release(0, root, 400, 500).commit();
            wait(50);
            compare(others(["pickedUp"]), ["dropped@400,500"]);
        }

        function test_carryUpKeepsTheWindow() {
            const t = touchEvent(root);
            t.press(0, root, 400, 300).commit();
            wait(600);
            for (let i = 1; i <= 10; i++) {
                wait(16);
                t.move(0, root, 400, 300 - i * 25).commit();
            }
            t.release(0, root, 400, 50).commit();
            wait(50);
            compare(others(["pickedUp"]), ["dropped@400,50"]);
        }

        function test_longPressWithoutMovingPutsItBack() {
            const t = touchEvent(root);
            t.press(0, root, 400, 300).commit();
            wait(600);
            t.release(0, root, 400, 300).commit();
            wait(50);
            compare(root.log, ["pickedUp", "dropped@400,300"]);
            verify(!root.firstGestures.holding);
        }

        function test_dragCutShortComesToNothing() {
            const t = touchEvent(root);
            t.press(0, root, 400, 300).commit();
            for (let i = 1; i <= 10; i++) {
                wait(16);
                t.move(0, root, 400, 300 - i * 10).commit();
            }
            verify(root.firstGestures.dragging);
            root.firstGestures.enabled = false;
            verify(!root.firstGestures.dragging, "a cancelled drag is over");
            for (let i = 1; i <= 15; i++) {
                wait(16);
                t.move(0, root, 400, 200 - i * 10).commit();
            }
            t.release(0, root, 400, 50).commit();
            wait(50);
            compare(root.log, ["cancelled"]);
        }

        function test_carryCutShortEndsIt() {
            const t = touchEvent(root);
            t.press(0, root, 400, 300).commit();
            wait(600);
            verify(root.carrying);
            root.firstGestures.enabled = false;
            verify(!root.carrying, "the carry is over");
            verify(!root.firstGestures.holding);
            t.release(0, root, 400, 300).commit();
            wait(50);
            compare(root.log, ["pickedUp", "cancelled"]);
        }

        function test_mouseClickActivates() {
            mouseClick(root, 400, 300);
            verify(root.log.includes("activated"), "activated: " + root.log);
            compare(others(["activated", "pageTap"]), []);
        }
    }
}
