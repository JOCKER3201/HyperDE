.pragma library

// Ported from GNOME Shell (js/ui/workspace.js; copyright the GNOME Shell authors, GNU GPL 2.0 or later) and, like the
// rest of this plugin, under the GNU GPL 3.0 or later.
//
// How GNOME Shell lays windows out in its overview (js/ui/workspace.js: UnalignedLayoutStrategy, and
// WorkspaceLayout._createBestLayout choosing the number of rows), for windows given by their geometry on the screen as
// { id, x, y, width, height }. Windows go into rows by their vertical position and keep their horizontal order within
// a row; small windows are enlarged a little; the number of rows with the largest previews wins, a fuller area counting
// for a little. A slot is the window's preview rectangle in the area.

// WINDOW_PREVIEW_MAXIMUM_SCALE: a preview is never larger than this share of its window.
var MAXIMUM_SCALE = 0.95;
// LAYOUT_SCALE_WEIGHT and LAYOUT_SPACE_WEIGHT: how larger previews weigh against a fuller area.
var SCALE_WEIGHT = 1;
var SPACE_WEIGHT = 0.1;
// WorkspaceLayout's spacing between previews, in px.
var SPACING = 20;

// A window's own factor on top of the layout's scale: from 1.5 for a sliver of the monitor's height to 1 for all of
// it, so small windows such as a calculator do not end up tiny.
function windowScale(window, monitorHeight) {
    const ratio = Math.max(0, Math.min(1, window.height / monitorHeight));
    return 1.5 + (1 - 1.5) * ratio;
}

function centerX(window) {
    return window.x + window.width / 2;
}

function centerY(window) {
    return window.y + window.height / 2;
}

function keepSameRow(row, width, idealRowWidth) {
    if (row.fullWidth + width <= idealRowWidth)
        return true;
    const oldRatio = row.fullWidth / idealRowWidth;
    const newRatio = (row.fullWidth + width) / idealRowWidth;
    return Math.abs(1 - newRatio) < Math.abs(1 - oldRatio);
}

function computeLayout(windows, numRows, monitorHeight) {
    let totalWidth = 0;
    for (const window of windows)
        totalWidth += window.width * windowScale(window, monitorHeight);
    const idealRowWidth = totalWidth / numRows;

    const sorted = windows.slice().sort((a, b) => centerY(a) - centerY(b));
    const rows = [];
    let index = 0;
    for (let i = 0; i < numRows; i++) {
        const row = { "x": 0, "y": 0, "width": 0, "height": 0, "fullWidth": 0, "fullHeight": 0, "additionalScale": 1, "windows": [] };
        rows.push(row);
        for (; index < sorted.length; index++) {
            const window = sorted[index];
            const s = windowScale(window, monitorHeight);
            const width = window.width * s;
            row.fullHeight = Math.max(row.fullHeight, window.height * s);
            if (!keepSameRow(row, width, idealRowWidth) && i !== numRows - 1)
                break;
            row.windows.push(window);
            row.fullWidth += width;
        }
    }

    let gridHeight = 0;
    let maxRow = null;
    for (const row of rows) {
        row.windows.sort((a, b) => centerX(a) - centerX(b));
        if (!maxRow || row.fullWidth > maxRow.fullWidth)
            maxRow = row;
        gridHeight += row.fullHeight;
    }
    return {
        "numRows": numRows,
        "rows": rows,
        "maxColumns": maxRow.windows.length,
        "gridWidth": maxRow.fullWidth,
        "gridHeight": gridHeight,
        "scale": 1
    };
}

function computeScaleAndSpace(layout, area, rowSpacing, columnSpacing) {
    const hspacing = (layout.maxColumns - 1) * columnSpacing;
    const vspacing = (layout.numRows - 1) * rowSpacing;
    const horizontalScale = (area.width - hspacing) / layout.gridWidth;
    const verticalScale = (area.height - vspacing) / layout.gridHeight;
    const scale = Math.min(horizontalScale, verticalScale, MAXIMUM_SCALE);
    const space = ((layout.gridWidth * scale + hspacing) * (layout.gridHeight * scale + vspacing)) / (area.width * area.height);
    layout.scale = scale;
    return { "scale": scale, "space": space };
}

function isBetter(oldScale, oldSpace, scale, space) {
    const spacePower = (space - oldSpace) * SPACE_WEIGHT;
    const scalePower = (scale - oldScale) * SCALE_WEIGHT;
    if (scale > oldScale && space > oldSpace)
        return true;
    if (scale > oldScale && space <= oldSpace)
        return scalePower > spacePower;
    if (scale <= oldScale && space > oldSpace)
        return spacePower > scalePower;
    return false;
}

function bestLayout(windows, area, monitorHeight, rowSpacing, columnSpacing) {
    let best = null;
    let bestColumns = -1;
    let bestScale = 0;
    let bestSpace = 0;
    for (let numRows = 1; ; numRows++) {
        const numColumns = Math.ceil(windows.length / numRows);
        // Another row that leaves the column count as it was changes nothing.
        if (numColumns === bestColumns)
            break;
        const layout = computeLayout(windows, numRows, monitorHeight);
        const result = computeScaleAndSpace(layout, area, rowSpacing, columnSpacing);
        if (best && !isBetter(bestScale, bestSpace, result.scale, result.space))
            break;
        best = layout;
        bestColumns = numColumns;
        bestScale = result.scale;
        bestSpace = result.space;
    }
    return best;
}

function computeSlots(layout, area, monitorHeight, rowSpacing, columnSpacing) {
    const rows = layout.rows;
    const scale = layout.scale;
    for (const row of rows) {
        row.width = row.fullWidth * scale + (row.windows.length - 1) * columnSpacing;
        row.height = row.fullHeight * scale;
    }

    let heightWithoutSpacing = 0;
    for (const row of rows)
        heightWithoutSpacing += row.height;
    const verticalSpacing = (rows.length - 1) * rowSpacing;
    const additionalVerticalScale = Math.min(1, (area.height - verticalSpacing) / heightWithoutSpacing);

    // A row scaled down further to fit across makes the grid shorter, which the centering makes up for.
    let compensation = 0;
    let y = 0;
    for (const row of rows) {
        const horizontalSpacing = (row.windows.length - 1) * columnSpacing;
        const widthWithoutSpacing = row.width - horizontalSpacing;
        const additionalHorizontalScale = Math.min(1, (area.width - horizontalSpacing) / widthWithoutSpacing);
        if (additionalHorizontalScale < additionalVerticalScale) {
            row.additionalScale = additionalHorizontalScale;
            compensation += (additionalVerticalScale - additionalHorizontalScale) * row.height;
        } else {
            row.additionalScale = additionalVerticalScale;
        }
        row.x = area.x + Math.max(area.width - (widthWithoutSpacing * row.additionalScale + horizontalSpacing), 0) / 2;
        row.y = area.y + Math.max(area.height - (heightWithoutSpacing + verticalSpacing), 0) / 2 + y;
        y += row.height * row.additionalScale + rowSpacing;
    }
    compensation /= 2;

    const slots = [];
    for (const row of rows) {
        const rowY = row.y + compensation;
        const rowHeight = row.height * row.additionalScale;
        let x = row.x;
        for (const window of row.windows) {
            let s = scale * windowScale(window, monitorHeight) * row.additionalScale;
            const cellWidth = window.width * s;
            const cellHeight = window.height * s;
            s = Math.min(s, MAXIMUM_SCALE);
            const width = window.width * s;
            const height = window.height * s;
            // One row: centered in it. More rows: on the row's bottom edge.
            const slotY = rows.length === 1 ? rowY + (rowHeight - height) / 2 : rowY + rowHeight - cellHeight;
            slots.push({
                "id": window.id,
                "x": Math.floor(x + (cellWidth - width) / 2),
                "y": Math.floor(slotY),
                "width": width,
                "height": height
            });
            x += cellWidth + columnSpacing;
        }
    }
    return slots;
}

// The previews' rectangles in area ({ x, y, width, height }) for windows on a monitor monitorHeight tall.
function slots(windows, area, monitorHeight, rowSpacing, columnSpacing) {
    if (!windows.length || area.width <= 0 || area.height <= 0)
        return [];
    const rs = rowSpacing === undefined ? SPACING : rowSpacing;
    const cs = columnSpacing === undefined ? SPACING : columnSpacing;
    const layout = bestLayout(windows, area, monitorHeight, rs, cs);
    return computeSlots(layout, area, monitorHeight, rs, cs);
}
