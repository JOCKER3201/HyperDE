import QtQuick
import QtTest
import "../../dms-plugins/gestureNavigation/overviewLayout.js" as Layout

// The overview's window layout, GNOME Shell's: previews fit the area, never overlap, never exceed 95% of their window,
// and keep the windows' order across a row.
TestCase {
    name: "OverviewLayout"

    readonly property var area: ({ "x": 0, "y": 0, "width": 1900, "height": 1000 })
    readonly property real monitorHeight: 1080

    function win(id, x, y, width, height) {
        return { "id": id, "x": x, "y": y, "width": width, "height": height };
    }

    function byId(slots, id) {
        return slots.find(slot => slot.id === id);
    }

    function checkInvariants(windows, slots) {
        compare(slots.length, windows.length, "a slot per window");
        for (const slot of slots) {
            const window = windows.find(w => w.id === slot.id);
            verify(slot.x >= area.x - 1 && slot.y >= area.y - 1, `${slot.id} starts inside the area`);
            verify(slot.x + slot.width <= area.x + area.width + 1, `${slot.id} ends inside the area across`);
            verify(slot.y + slot.height <= area.y + area.height + 1, `${slot.id} ends inside the area down`);
            verify(slot.width <= window.width * Layout.MAXIMUM_SCALE + 0.01, `${slot.id} at most 95% wide`);
            verify(Math.abs(slot.width / slot.height - window.width / window.height) < 0.01, `${slot.id} keeps its shape`);
        }
        for (let i = 0; i < slots.length; i++) {
            for (let j = i + 1; j < slots.length; j++) {
                const a = slots[i];
                const b = slots[j];
                const apart = a.x + a.width <= b.x + 1 || b.x + b.width <= a.x + 1 || a.y + a.height <= b.y + 1 || b.y + b.height <= a.y + 1;
                verify(apart, `${a.id} and ${b.id} do not overlap`);
            }
        }
    }

    function test_noWindows() {
        compare(Layout.slots([], area, monitorHeight).length, 0);
    }

    function test_oneWindowAt95Percent() {
        const windows = [win("a", 10, 40, 1000, 600)];
        const slots = Layout.slots(windows, area, monitorHeight);
        checkInvariants(windows, slots);
        fuzzyCompare(slots[0].width, 950, 0.01);
        fuzzyCompare(slots[0].x + slots[0].width / 2, area.width / 2, 1);
        fuzzyCompare(slots[0].y + slots[0].height / 2, area.height / 2, 1);
    }

    function test_sideBySideKeepTheirOrder() {
        const windows = [win("right", 960, 40, 940, 1000), win("left", 10, 40, 940, 1000)];
        const slots = Layout.slots(windows, area, monitorHeight);
        checkInvariants(windows, slots);
        verify(byId(slots, "left").x < byId(slots, "right").x);
        fuzzyCompare(byId(slots, "left").y, byId(slots, "right").y, 1);
    }

    function test_stackedWindowsGoIntoRowsTopFirst() {
        const windows = [win("bottom", 10, 560, 1900, 480), win("top", 10, 40, 1900, 480)];
        const slots = Layout.slots(windows, area, monitorHeight);
        checkInvariants(windows, slots);
        verify(byId(slots, "top").y < byId(slots, "bottom").y, "the upper window stays above");
    }

    function test_smallWindowIsScaledDownLessThanALargeOne() {
        // With room to spare both stop at 95%; the small window's bonus shows where previews have to shrink.
        const tight = { "x": 0, "y": 0, "width": 700, "height": 400 };
        const windows = [win("big", 10, 40, 900, 700), win("calc", 950, 300, 300, 400)];
        const slots = Layout.slots(windows, tight, monitorHeight);
        const big = byId(slots, "big");
        const calc = byId(slots, "calc");
        verify(big.width / 900 < Layout.MAXIMUM_SCALE, "the previews have to shrink");
        verify(calc.width / 300 > big.width / 900, "the small window is scaled down less");
    }

    function test_manyWindowsFitWithoutOverlap() {
        const windows = [];
        for (let i = 0; i < 9; i++)
            windows.push(win("w" + i, (i % 3) * 630 + 10, Math.floor(i / 3) * 330 + 40, 600 + (i % 2) * 20, 300 + (i % 3) * 20));
        const slots = Layout.slots(windows, area, monitorHeight);
        checkInvariants(windows, slots);
        const rows = new Set(slots.map(slot => Math.round(slot.y / 10)));
        verify(rows.size > 1, "nine windows take more than one row");
    }

    function test_rowSpacingIsKept() {
        const windows = [win("a", 10, 40, 1900, 480), win("b", 10, 560, 1900, 480)];
        const slots = Layout.slots(windows, area, monitorHeight, 60, 20);
        const top = byId(slots, "a");
        const bottom = byId(slots, "b");
        verify(bottom.y - (top.y + top.height) >= 60 - 1, "at least the row spacing between rows");
    }
}
