# Gesture Navigation

A DMS plugin for Android's gesture navigation from the bottom edge of a
touchscreen:

| Swipe from the bottom edge | Does |
|---|---|
| up, released from 10 px above the edge to where the card stops rising | opens the window overview |
| up and held still | opens the window overview while the finger still rests |
| up past where the card stops rising | opens the app launcher |
| along the edge to the right | focuses the previous window |
| along the edge to the left | focuses the next window |

A tap near the bottom edge still reaches the window under it: the swipe takes
the finger only once it moves, as Android's launcher does. While a swipe goes
on, a card above the finger shows what lifting it will do. In a HyperDE
session in tablet mode, a handle marks the bottom edge.

The finger is followed as on Android (AOSP Launcher3's gesture navigation, with
its thresholds, in `gesture.js`): a finger that slows down to a stop after 36
pixels has paused, a swipe flatter than 15 degrees runs along the edge. Where
the finger is when it lifts decides the rest: closer to the edge than 10 pixels
nothing happens, up to the launcher distance (450 pixels, at most 60% of the
screen's height, where the card stops) the overview opens, beyond it the
launcher.

## The window overview

The overview shows one workspace at a time over the area windows get, its
windows side by side as live previews with the app's icon and the window's
title, laid out the way GNOME Shell lays out its overview (`overviewLayout.js`,
after GNOME's `UnalignedLayoutStrategy`): windows go into rows by where they
are on the screen, small ones a little larger, the number of rows giving the
largest previews. Opening, the windows glide from where they are into the
layout, and back when it closes.

- A swipe across goes to the next or previous workspace, which becomes the
  active one. Past the last one, a page for a new workspace: leaving the
  overview there, or dropping a window there, opens it. With a mouse, the
  wheel or the arrow keys turn the pages too.
- A tapped window (its preview, icon or title) gets the focus and the overview
  closes.
- A window dragged up out of the overview (its preview's middle past the top
  edge, or flung up) is closed. One that asks first, about unsaved work for
  example, stays, and its preview comes back.
- A window held still for a moment is picked up and follows the finger; held
  at the left or right edge, the overview turns to the next workspace there,
  and lifting the finger moves the window to the workspace shown. A finger
  resting in the overview never becomes a right-click (HyperDE's
  `hl.dsp.cancel_long_press()`).
- A tap beside the windows, a swipe down or Escape closes the overview on the
  workspace shown, focusing the window used last there (or the one just moved
  there).

`dms ipc call gestureNavigation overview` opens or closes it on the focused
screen, `dms ipc call gestureNavigation overviewTurn 1` (or `-1`) turns its
page, for key bindings for example.

## What it needs

The compositor has to watch the bottom edge and report the swipe. HyperDE's
Hyprland does so with `gestures.bottom_swipe_touch` (and
`gestures.bottom_swipe_touch_zone`, how close to the edge a swipe starts, 32
pixels by default, and `gestures.bottom_swipe_touch_fast_zone`, how far from
it a finger already moving up quickly may start, for touchscreens that see a
finger swiped in off the bezel late), which HyperDE turns on. The events, on Hyprland's event
socket:

    bottomswipe>>begin,MONITOR,TIME,X,Y
    bottomswipe>>move,TIME,DX,DY
    bottomswipe>>end,TIME,DX,DY
    bottomswipe>>cancel

## Trying it without a touchscreen

With `GESTURE_NAVIGATION_DEV=1` in DMS's environment, `dms ipc call
gestureNavigation swipe "<event data>"` plays one of these events, for
example `"begin,eDP-1,0,960,1072"`, then `"move,16,0,-60"` and
`"end,200,0,-160"`.

## License

GNU GPL 3.0 or later, see `LICENSE`. `overviewLayout.js` ports GNOME Shell's
window layout (`js/ui/workspace.js`, copyright the GNOME Shell authors, GNU GPL
2.0 or later); `gesture.js` follows the gesture navigation of AOSP's Launcher3,
its thresholds and pause detection rewritten from Launcher3's code (copyright
The Android Open Source Project, Apache License 2.0, see `LICENSE-APACHE`).
