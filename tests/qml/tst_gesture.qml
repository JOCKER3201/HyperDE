import QtQuick
import QtTest
import "../../dms-plugins/gestureNavigation/gesture.js" as Gesture

// The gestureNavigation plugin's decisions on swipes from the bottom edge, fed as the compositor reports them: the
// finger's offset from where it went down, every 8 ms (a 120 Hz touchscreen). The finger goes down 20 px above the
// bottom edge; the launcher starts 450 px up.
TestCase {
    name: "Gesture"

    readonly property real startHeight: 20
    readonly property real launcherDistance: 450

    // Moves the finger in steps of 8 ms from where it is to (dx, dy) over the given time; returns the time reached.
    function glide(state, time, dx, dy, duration) {
        const steps = Math.max(1, Math.round(duration / 8));
        const fromX = state.dx;
        const fromY = state.dy;
        for (let i = 1; i <= steps; i++) {
            time += 8;
            Gesture.move(state, time, fromX + (dx - fromX) * i / steps, fromY + (dy - fromY) * i / steps);
        }
        return time;
    }

    // Keeps the finger where it is, still reporting it, for the given time.
    function rest(state, time, duration) {
        return glide(state, time, state.dx, state.dy, duration);
    }

    function fingerHeight(state) {
        return startHeight - state.dy;
    }

    function lift(state, time) {
        return Gesture.release(state, time + 8, state.dx, state.dy, fingerHeight(state), launcherDistance);
    }

    function test_shortSwipeUpOpensTheOverview() {
        const s = Gesture.create();
        const t = glide(s, 0, 0, -30, 150);
        compare(Gesture.predicted(s, fingerHeight(s), launcherDistance), "recents");
        compare(lift(s, t), "recents");
    }

    function test_flingBelowTheLimitOpensTheOverview() {
        const s = Gesture.create();
        const t = glide(s, 0, 0, -300, 100);
        compare(lift(s, t), "recents");
    }

    function test_beyondTheLimitOpensTheLauncher() {
        const s = Gesture.create();
        const t = glide(s, 0, 0, -480, 400);
        compare(Gesture.predicted(s, fingerHeight(s), launcherDistance), "home");
        compare(lift(s, t), "home");
    }

    function test_backToTheEdgeIsNothing() {
        const s = Gesture.create();
        let t = glide(s, 0, 0, -150, 150);
        t = glide(s, t, 0, 11, 150);
        compare(lift(s, t), "none");
    }

    function test_tenPixelsAboveTheEdgeIsTheBoundary() {
        const s = Gesture.create();
        const t = glide(s, 0, 0, -60, 150);
        compare(Gesture.release(s, t + 8, 0, 10.5, startHeight - 10.5, launcherDistance), "none");
        const r = Gesture.create();
        const u = glide(r, 0, 0, -60, 150);
        compare(Gesture.release(r, u + 8, 0, 10, startHeight - 10, launcherDistance), "recents");
    }

    function test_swipeUpAndHoldPauses() {
        const s = Gesture.create();
        let t = glide(s, 0, 0, -160, 250);
        t = rest(s, t, 200);
        verify(s.paused, "a resting finger pauses");
        compare(lift(s, t), "recents");
    }

    function test_stalledFingerPauses() {
        const s = Gesture.create();
        glide(s, 0, 0, -140, 250);
        verify(!s.paused);
        Gesture.stalled(s);
        verify(s.paused);
    }

    function test_noPauseBelowMinimumTravel() {
        const s = Gesture.create();
        let t = glide(s, 0, 0, -20, 100);
        t = rest(s, t, 400);
        Gesture.stalled(s);
        verify(!s.paused);
    }

    function test_alongTheEdgeToTheRightIsPrevious() {
        const s = Gesture.create();
        const t = glide(s, 0, 150, -10, 500);
        compare(Gesture.predicted(s, fingerHeight(s), launcherDistance), "previous");
        compare(lift(s, t), "previous");
    }

    function test_alongTheEdgeToTheLeftIsNext() {
        const s = Gesture.create();
        const t = glide(s, 0, -150, -12, 500);
        compare(lift(s, t), "next");
    }

    function test_shortSidewaysFlickSwitches() {
        const s = Gesture.create();
        const t = glide(s, 0, 40, -4, 40);
        compare(lift(s, t), "previous");
    }

    function test_shortSlowSidewaysDragIsNothing() {
        const s = Gesture.create();
        const t = glide(s, 0, 30, -3, 400);
        compare(lift(s, t), "none");
    }

    function test_pausingAlongTheEdgeDoesNotPause() {
        const s = Gesture.create();
        let t = glide(s, 0, 120, -20, 300);
        t = rest(s, t, 300);
        Gesture.stalled(s);
        verify(!s.paused);
        compare(lift(s, t), "previous");
    }

    function test_pausedThenFastMoveEndsThePause() {
        const s = Gesture.create();
        let t = glide(s, 0, 0, -120, 200);
        t = rest(s, t, 200);
        verify(s.paused);
        glide(s, t, 0, -400, 80);
        verify(!s.paused, "a fast move ends the pause");
    }
}
