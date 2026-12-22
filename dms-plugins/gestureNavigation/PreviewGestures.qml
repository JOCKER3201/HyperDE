import QtQuick

// The gestures on a window's preview in the overview, kept apart from what the preview shows so they can be tested on
// their own. A tap activates the window. Dragged up, the preview is thrown out (dismissed) once it has gone
// dismissDistance or is flung; dragged down leaveDistance, it asks to leave the overview. Held still for a moment, the
// window is picked up, follows the finger anywhere and is dropped where the finger lifts. Sideways drags are left to
// whatever holds the preview, such as the overview's pages, until the window is picked up. Turned off halfway (the
// preview going away), a gesture is cancelled and comes to nothing.
Item {
    id: root

    property real dismissDistance: 120
    // An upward speed, in px/ms, that throws the preview out short of dismissDistance.
    property real flingSpeed: 1
    property real leaveDistance: 80
    readonly property bool holding: d.holding
    readonly property bool dragging: drag.active && !d.cancelled
    // The drag's offset from where it started (only up and down until the window is picked up).
    readonly property vector2d translation: drag.activeTranslation

    signal activated
    signal dismissed
    signal leaveRequested
    // A drag that came to nothing.
    signal released
    signal pickedUp(point scenePosition)
    signal carried(point scenePosition)
    signal dropped(point scenePosition)
    signal cancelled

    function cancel() {
        if (!d.holding && !drag.active)
            return;
        d.holding = false;
        // The drag may still be on: its end is to do nothing.
        d.cancelled = drag.active;
        root.cancelled();
    }

    onEnabledChanged: {
        if (!enabled)
            root.cancel();
    }

    QtObject {
        id: d

        property bool holding: false
        property bool cancelled: false
        property point lastPosition
        // The drag as it last moved: the handler has let go of both by the time it reports the end.
        property vector2d lastTranslation
        property vector2d lastVelocity
    }

    TapHandler {
        id: tap

        longPressThreshold: 0.4
        onTapped: {
            if (!d.holding)
                root.activated();
        }
        onLongPressed: {
            d.holding = true;
            d.lastPosition = tap.point.scenePosition;
            root.pickedUp(d.lastPosition);
        }
    }

    // Sees the finger lift after a long press that never turned into a drag.
    PointHandler {
        onActiveChanged: {
            if (active || !d.holding || drag.active)
                return;
            d.holding = false;
            root.dropped(d.lastPosition);
        }
    }

    DragHandler {
        id: drag

        target: null
        xAxis.enabled: d.holding
        // Recorded here and not on the centroid's change, which comes before the translation follows it.
        onActiveTranslationChanged: {
            if (!active)
                return;
            d.lastTranslation = activeTranslation;
            d.lastVelocity = centroid.velocity;
        }
        onCentroidChanged: {
            if (!active || !d.holding)
                return;
            d.lastPosition = centroid.scenePosition;
            root.carried(d.lastPosition);
        }
        onActiveChanged: {
            if (active) {
                d.cancelled = false;
                d.lastTranslation = Qt.vector2d(0, 0);
                d.lastVelocity = Qt.vector2d(0, 0);
                return;
            }
            if (d.cancelled) {
                d.cancelled = false;
                return;
            }
            if (d.holding) {
                d.holding = false;
                root.dropped(d.lastPosition);
                return;
            }
            const up = -d.lastTranslation.y;
            const upSpeed = -d.lastVelocity.y / 1000;
            if (up >= root.dismissDistance || (up > 24 && upSpeed > root.flingSpeed))
                root.dismissed();
            else if (-up >= root.leaveDistance)
                root.leaveRequested();
            else
                root.released();
        }
    }
}
