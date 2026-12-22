import QtQuick

// The gestures on an overview page around its window previews, kept apart so they can be tested with the previews' own
// (PreviewGestures.qml): a tap, and a swipe down that asks to leave the overview. Laid under the previews, it takes no
// drag from them, so a preview dragged up or down or a window carried stays theirs; sideways swipes are left to the
// pages' pager.
Item {
    id: root

    property real leaveDistance: 80

    // Where the tap was, in this item: on a preview too, whose own gestures see it as well.
    signal tapped(point position)
    signal leaveRequested

    TapHandler {
        // A press held as long as it takes to pick a window up is no tap.
        longPressThreshold: 0.4
        onTapped: eventPoint => root.tapped(eventPoint.position)
    }

    DragHandler {
        id: drag

        // How far down the drag last went: the handler has let go of it by the time it reports the end.
        property real lastDown: 0

        target: null
        xAxis.enabled: false
        // From the pager, but never from another handler such as a preview's drag. With the default permissions this
        // handler would take a preview's vertical drag over in the very event that starts both.
        grabPermissions: PointerHandler.CanTakeOverFromItems
        onActiveTranslationChanged: {
            if (active)
                lastDown = activeTranslation.y;
        }
        onActiveChanged: {
            if (active) {
                lastDown = 0;
                return;
            }
            if (lastDown >= root.leaveDistance)
                root.leaveRequested();
        }
    }
}
