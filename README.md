# HyperDE

HyperDE is a login session that ties Hyprland, DankMaterialShell (DMS) and
mpvbackground (a video screensaver and video wallpaper) into one desktop, the
way Proton ties Wine and its components into one tool. The display manager
shows it as **HyperDE**.

Like Proton, HyperDE pins its components as git submodules of their upstream
repositories and builds them together under its own directory,
`/usr/lib/hyperde`. HyperDE's changes to a component are patch files in this
repository, so no component needs a fork. The system's own Hyprland and DMS
packages are not touched, so the plain "Hyprland" session can keep using them
for experiments, and updating them cannot break HyperDE.

## Components

| Submodule | What it is |
|---|---|
| `hyprland` | the compositor, with `hyprctl` and `start-hyprland` |
| `hyprutils`, `hyprlang`, `hyprcursor`, `hyprgraphics`, `aquamarine`, `hyprwire` | the libraries Hyprland links against |
| `dms` | DankMaterialShell (upstream `dux-shell`), with its Qt runtime (`dux-qt-runtime`) and QML library (`dux-qml-common`) as nested submodules |
| `dms-plugins/*` | the DMS plugins: inlineKeyboard (an on-screen keyboard), keyboardShortcuts, orbitBluetooth, and dankKDEConnect and quickCapture from two repositories that hold several plugins; gestureNavigation (swipes from the bottom edge) is HyperDE's own and no submodule |
| `mpvbackground` | the video screensaver and wallpaper daemon and its settings app |

`make components` writes the exact versions; the release tarball carries that
list, and `hyperde --version` shows it.

## Patches

`patches/<component>/*.patch` are applied in name order to a copy of the
component's submodule before it is built (`patches/dux-qt-runtime` to the
`dux-qt-runtime` directory of the patched DMS copy, `patches/dms-plugins/<directory>`
to that plugin's copy), so the submodules stay
clean copies of the upstream repositories. A patch file is a plain unified
diff relative to the component's top directory, usually with a description
above it.

`patches/dux-qt-runtime` holds two patches: `musl-thread-stack-size.patch` gives
Qt's threads a large enough stack on musl, and `on-screen-keyboard-input.patch`
adds the types hyper-shell's on-screen keyboard uses: `InputMethod` and
`VirtualKeyboard` in `Quickshell.Wayland` (the input-method-unstable-v2 and
virtual-keyboard-unstable-v1 protocols) and `AccessibleFocus` in the new
`Quickshell.Services.AtSpi` (the focused text field of X11 applications, from
the AT-SPI accessibility bus). DMS does not use them.

mpvbackground takes no patches: it is HyperDE's own component, so changes
to it go into its repository and the submodule moves to the commit that
has them. Its build copies the submodule without applying anything.

When a submodule moves to a newer upstream commit, `patches/refresh.sh` carries
a series over: it applies the series in a separate worktree of the
submodule's repository with git's three-way merge, stops at a conflict for
you to resolve there, and writes the updated patches back. It records
intermediate states as git tree objects, not commits.

```sh
patches/refresh.sh start dms      # apply patches/dms on the submodule's commit
patches/refresh.sh continue dms   # after resolving a conflict and `git add`
patches/refresh.sh export dms     # write the refreshed series back
patches/refresh.sh abort dms      # remove the worktree
```

The worktree lives next to this repository (`../hyperde-<component>-patches`)
unless a directory is given as the third argument.

## The installed tree

Every component has its own prefix under `/usr/lib/hyperde`, laid out like
`/usr`:

```
/usr/lib/hyperde/
  hyprland/        bin/Hyprland, hyprctl, start-hyprland; share/hypr, ...
  hyprutils/ hyprlang/ hyprcursor/ hyprgraphics/ aquamarine/ hyprwire/   lib/
  dms/             bin/dms; share/applications, share/icons
  dms-plugins/     share/dms-plugins/<plugin id>
  mpvbackground/  bin/mpvbackground, mpvbackground-daemon
  hyperde/         bin/hyperde; share/hyperde/{components, config, config.example.toml}
```

Each prefix carries `share/licenses/` with the license texts of what it
contains. Hyprland and its libraries find each other through their rpath,
which lists the libraries' `lib` directories, so programs started from the
session still use the system's libraries. Outside `/usr/lib/hyperde` there
are only `/usr/bin/hyperde` (a link into HyperDE's prefix), the session
entry `/usr/share/wayland-sessions/hyperde.desktop` and the udev rule
`/usr/lib/udev/rules.d/70-hyperde-uinput.rules`, which lets the user of the
active local session create virtual input devices (for `ydotoold`, see below).

## The session

`hyperde` starts Hyprland through `start-hyprland` (Hyprland's crash watchdog)
with the session's config file and waits until the compositor answers on its
IPC socket and reports its environment. Then it starts the services, by
default `dms run`, `mpvbackground-daemon` and `ydotoold` (through which DMS's
on-screen keyboard types), and looks after them:

- a service that crashes (non-zero exit) is started again after a short pause,
  and given up on if it keeps crashing;
- a service that exits cleanly (status 0) stays stopped;
- when Hyprland restarts after a crash, the services follow the new instance;
- when the session ends, the services stop first, then the compositor.

The session puts the `bin` and `share` directories of the components'
prefixes first in `PATH` and `XDG_DATA_DIRS` (HyperDE's own, Hyprland, DMS
and mpvbackground first), and sets:

| Variable | Value |
|---|---|
| `HYPRLAND_CONFIG` | the session's Hyprland config (also passed with `--config`) |
| `DMS_CONFIG_DIR` | `~/.config/hyperde/dms` (DMS's settings; `patches/dms/0010`) |
| `MPVBACKGROUND_CONFIG_DIR` | `~/.config/hyperde/mpvbackground` (read by mpvbackground itself) |
| `HYPER_SHELL_CONFIG_DIR` | `~/.config/hyperde/hyper-shell` (read by hyper-shell itself) |
| `DMS_SYSTEM_PLUGIN_DIR` | `/usr/lib/hyperde/dms-plugins/share/dms-plugins` (`patches/dms/0009`) |
| `HYPERDE_ROOT` | `/usr/lib/hyperde` |
| `HYPERDE_SOCKET` | the session's control socket |
| `HYPERDE_TABLET_MODE_FILE` | the session's tablet mode, `1` or `0` (see "Tablet mode") |

The bundled plugins are on from the start (`patches/dms/0011`): DMS loads
every plugin from `DMS_SYSTEM_PLUGIN_DIR` until it is switched off in DMS's
settings, which stores `"enabled": false` in `plugin_settings.json`. Plugins
the user installs stay off until switched on, as in DMS itself.

A plugin with the same id in the user's own plugin directory
(`~/.config/hyperde/dms/plugins`) wins over the bundled one. A Hyprland plugin
has to be built against HyperDE's own Hyprland (the same build), not the
system's.

### Accessibility for hyper-shell's keyboard

A hyper-shell session also turns on accessibility, so that applications tell
the AT-SPI accessibility bus which text field has the focus; hyper-shell's
on-screen keyboard shows itself for X11 applications on Xwayland from that
(Wayland applications reach it through the text input protocol). The session
starts the accessibility bus and sets its `IsEnabled` flag, which GTK, Qt,
Chromium/Electron and Firefox read, with one D-Bus call (the
`accessibility-bus` service: `dbus-send` to `org.a11y.Bus`, which the session
bus activates; it exits at once and stays stopped), and puts these variables
into Hyprland's environment and so into every application's, unless the login
session already sets them:

| Variable | Value | Read by |
|---|---|---|
| `QT_LINUX_ACCESSIBILITY_ALWAYS_ON` | `1` | Qt applications (they report nothing otherwise) |
| `GNOME_ACCESSIBILITY` | `1` | Firefox, Thunderbird |
| `ACCESSIBILITY_ENABLED` | `1` | Chromium and Electron, besides the `IsEnabled` flag |

GTK 3 and GTK 4 applications report to the bus by themselves. Electron
applications may still need `--force-renderer-accessibility`. A DMS session
gets neither the service nor the variables.

An application with accessibility on keeps a tree of its content for the bus,
which costs some CPU time and memory, most in web browsers on large pages.
Chromium and Electron started on Wayland with `--enable-wayland-ime` reach the
keyboard through Wayland's text input instead.

A client enables its text input again when it asks for the on-screen keyboard
anew: GTK does so on a tap into the focused field. text-input-v3 makes that a
reset, and HyperDE's Hyprland passes it on to the input method as one
(`patches/hyprland/0005`), so the keyboard, hidden with its hide key, comes
back on a tap into the field.

### The environment report

DMS starts the applications of its launcher and the XDG autostart entries
itself, so they inherit its environment. That has to be Hyprland's: Hyprland
sets `DISPLAY` and the config's `hl.env` values for the programs it starts.
As soon as Hyprland answers on its IPC socket, HyperDE therefore has it run
`hyperde report-env`, which hands HyperDE the environment Hyprland gives its
children. The request goes through `hyprctl eval` (a Lua config) or, when
Hyprland runs a hyprlang config, the `exec` dispatcher, so it works whatever
the config file holds:

```sh
hyprctl --instance <signature> eval 'hl.exec_cmd("/usr/lib/hyperde/hyperde/bin/hyperde report-env")'
```

Hyprland sets `DISPLAY` while it sets up XWayland, before it handles its first
IPC request, so the report always carries it. The services wait for the
report up to `env_timeout` seconds; without it they start with the session's
own environment (no `DISPLAY`, no `hl.env` values) and `hyperde.log` says so.
A report that comes later restarts them.

## The components' settings

The components keep their settings in `~/.config/hyperde/<component>/`:
`hyprland/` (Hyprland's config, the `dms/*.lua` files DMS writes for it and
the workspaces per monitor in `hyperde/workspaces.lua`), `dms/` (DMS's
settings, plugins, themes, profiles), `mpvbackground/` and `hyper-shell/`
(hyper-shell's `settings.json`; settings it kept in `~/.config/hyper-shell`
before move there once).

A session that finds no `~/.config/hyperde` creates it from HyperDE's
defaults (`config/<component>/skel/` in this repository). It puts the copy
together next to it and moves it into place in one step, so a copy cut short
never passes for the user's settings. Once `~/.config/hyperde` exists, HyperDE
copies nothing into it but Hyprland's config file (`hyprland/hyprland.lua`)
when that is missing, since Hyprland cannot start without it; to start over
from all the defaults, move the directory away. A config file kept elsewhere
(`hyprland_config` below) is left alone: when it is missing, the session ends
at once with an error in `hyperde.log`. The settings other sessions keep
(`~/.config/hypr`, `~/.config/dms`, ...) are never used.

Every start only adds what the session needs and the directory lacks, without
replacing anything: the components' directories, empty `dms/*.lua` files for
Hyprland until DMS writes them, and the `hyperde-base` link (below). A new
user's DMS starts from DMS's own defaults.

### Hyprland's config

HyperDE's base config comes with the package (`config/hyprland/base/` in this
repository, installed to HyperDE's prefix), and the session links it into the
settings directory as `hyperde-base/`, so the user's `hyprland.lua` loads it
with `require` and DMS, which follows `require` when it reads the config,
sees the same files. A new user's `hyprland.lua` (from
`config/hyprland/skel/`) is:

```lua
require("hyperde-base.defaults")   -- HyperDE's look and keys

-- your own settings: monitors and workspaces, programs to start, ...

require("dms.colors")              -- DMS's files: their values win
require("dms.cursor")
require("dms.input")
require("dms.layout")
require("dms.outputs")
require("dms.binds")
require("dms.binds-user")
require("dms.windowrules")
require("hyperde-base.finish")     -- HyperDE's settings that follow DMS's files
require("dms.animations")
```

Updating HyperDE updates `defaults` and `finish`; the user's own settings and
DMS's files stay as they are.

### Workspaces per monitor

Every monitor holds its own ten workspaces, by the monitors' positions: the
leftmost one 1-10, the next one to its right 11-20, and so on (one above
another: the upper one first). Super+1 to Super+0 reach the ten of the focused
monitor, as Hyprland's `r~N` skips the numbers its rules give another monitor.
The session keeps the order and the workspace rules for it in
`hyperde/workspaces.lua` next to Hyprland's config
(`~/.config/hyperde/hyprland/hyperde/workspaces.lua`), which `defaults` loads
as the module `hyperde.workspaces`. It
looks at the order once Hyprland is up and whenever a monitor comes or goes or
the config is loaded again (the monitors' places are set in the config, e.g.
DMS's display settings, or by hand in `dms/outputs-user.lua`). When the order
changes, the workspaces of every monitor that moved get the numbers of its new
ten, each keeping its place among the ten (Hyprland's
`hl.dsp.workspace.change_id`, so windows stay where they are), the file is
written anew and Hyprland loads its config again. A monitor that is unplugged
keeps its place and its numbers: Hyprland keeps its workspaces on another
monitor meanwhile, and they go back when it comes back. A new monitor takes its
place by position, and those to its right move on.

The file sets `hyperde` for rules of your own that follow a monitor whatever
its numbers: `hyperde.workspace(output, desk)` is the workspace of desk 1-10 of
an output (nil for an output it does not know), e.g.

```lua
hl.window_rule({ match = { class = "^firefox$" }, workspace = tostring(hyperde.workspace("DP-2", 3) or 3) })
```

Rules with fixed numbers of your own come after `defaults` and win.

HyperDE's Hyprland can turn a finger resting on a touchscreen into a right
click (`patches/hyprland/0001`, options `input.touchdevice.long_press_right_click`
and `long_press_time`, off and 500 ms in Hyprland itself); `defaults` turns it
on. Programs built on Chromium (Chrome, Brave, Electron, CEF) or Gecko
(Firefox, Thunderbird) keep the finger, as they answer a long press themselves
the way Android's apps do: they select the word under it, with handles and a
menu to copy it, or open their own menu (`patches/hyprland/0007`, option
`input.touchdevice.long_press_native_selection`, on in Hyprland itself; such a
program is known by a file of its engine it maps). A program whose element
holds a touch of its own keeps it from becoming a
right-click with the dispatcher `hl.dsp.cancel_long_press()`
(`patches/hyprland/0003`). DMS does so for its holds: the power buttons that
confirm with a hold, control center tiles, edited grids, dock folders,
clipboard entries, the seekbar and the keys of the on-screen keyboard
(`patches/dms/0014`, `patches/dms-plugins/inlineKeyboard/0004`); its other
elements still open their right-click menu on a long press.

A held mouse button keeps the pointer on the surface it went down on until it
comes up, also while no window has the keyboard focus
(`patches/hyprland/0006`). Hyprland itself let the pointer go on to the
surface under it then, so a drag away from a bar came to the bar as a click.

The desktop shell can also be hyper-shell, Android's system interface as a
shell of its own (a separate package): `hyperde shell hyper-shell` chooses it
for the next session, `hyperde shell dms` goes back. The session then runs
`hyper-shell` instead of DMS, ydotoold stays off, accessibility is on (see
"Accessibility for hyper-shell's keyboard"), Hyprland lets a restarted shell
take the session lock back, layer rules keep the desktop and the frame
hyper-shell raises over the windows (home, all apps, the shade) under its other
overlays, and Android's keys call hyper-shell: Super alone or Super+Space for
all apps, Super+Tab for recent apps, Super+N for the notifications, Super+L to
lock, Super+B and Super+Shift+B to toggle and restart it
(`config/hyprland/base/finish.lua`, from `$HYPERDE_SHELL`).

For now hyper-shell's port to Rust is a third choice, from the
hyper-shell-rust package, which installs next to hyper-shell:
`hyperde shell hyper-shell-rust`. Its session is hyper-shell's (the same keys,
layer rules and accessibility, calling `hyper-shell-rust` instead), except
that mpvbackground does not start: the Rust shell plays the video wallpaper
and the screensaver itself.

A finger swiping from the bottom edge navigates like Android's gesture
navigation: up opens the window overview (released from 10 px above the edge
to where the feedback card stops rising; further up, the app launcher), along
the edge to the right the previous window and to the left the next one.
Hyprland watches fingers that go down near the bottom edge
(`gestures.bottom_swipe_touch`, on in `defaults`, and
`bottom_swipe_touch_zone`, 32 px; `patches/hyprland/0004`) and takes one from
the window under it only once it moves up or along the edge, so a tap there
still reaches the window; a finger resting there never right-clicks it, so a
pause before the swipe does no harm. A touchscreen may see a finger swiped in off its
bezel only a centimetre or two into the screen, so a finger that comes in
already moving up quickly (past the touch slop within 30 ms,
`bottom_swipe_touch_fast_time`) counts from as far as 144 px from the edge
(`bottom_swipe_touch_fast_zone`, set in `defaults`); one put down there and
then moved, to scroll, stays with the window. It reports the swipe as the `bottomswipe` event, and
the gestureNavigation plugin (`dms-plugins/gestureNavigation`) shows it and
decides as Android's launcher does. In tablet mode a handle marks the edge.
Its window overview shows one workspace at a time over the area windows get,
the windows laid out side by side as GNOME Shell lays them out; a swipe
across goes to the next or previous workspace (past the last one, a new one),
a window dragged up out of it closes, and one held still can be carried to
another workspace or a new one.

## HyperDE's own settings

`~/.config/hyperde/config.toml` (optional, see `config.example.toml`):

- `hyprland_config`: Hyprland's config file for this session, default
  `~/.config/hyperde/hyprland/hyprland.lua`. It is passed with `--config` and
  in `$HYPRLAND_CONFIG`.
- `env_timeout`, `stop_timeout`: how long to wait for the environment report
  and for a service to end.
- `auto_rotate`: `tablet` (default) turns the built-in panel with the
  accelerometer in tablet mode only, `always` also out of it, `off` never (see
  "Automatic rotation"); `rotate_output` names the output to turn (default:
  the first built-in panel, `eDP-*`, `LVDS-*` or `DSI-*`), `sensor` the program
  that reports the accelerometer (default `monitor-sensor --accel`).
- `[dev]`: the developer options (see "Developer options"), among them
  `tablet_mode`, which an older file may still have at the top (it is read
  there and named in the log).
- `[[service]]` tables: `name`, `command`, the restart limits and `optional`
  (a service whose program is not installed is left out instead of failing).

Logs are in `~/.local/state/hyperde/`: `hyperde.log`, `hyprland.log` (what
`start-hyprland` prints) and one log per service. The previous session's logs
are kept as `*.log.1`.

## Controlling the services

Inside the session:

```sh
hyperde ctl                  # every service and its state
hyperde ctl dms restart      # start, stop, restart, toggle or status
```

HyperDE's base config binds SUPER+B to `hyperde ctl dms toggle` and
SUPER+SHIFT+B to `hyperde ctl dms restart`.

## Tablet mode

The session keeps a tablet mode for the whole desktop and publishes it as `1`
or `0` in the file `$HYPERDE_TABLET_MODE_FILE` names (replaced in one rename,
so it can be watched). By default it follows a convertible's tablet mode
switch: HyperDE's base config binds `switch:on:tablet-mode` and
`switch:off:tablet-mode`, which HyperDE's Hyprland fires for any switch
libinput reports as a tablet mode switch (`patches/hyprland/0002`), to
`hyperde tablet switch-on` and `switch-off`.

```sh
hyperde tablet               # tablet mode, the setting and the switch
hyperde tablet on            # hold tablet mode on (off: hold it off)
hyperde tablet auto          # follow the switch again
```

To hold it from the start of every session, `[dev]` with `enabled = true` and
`tablet_mode = "on"` (or `"off"`) in the settings file (see "Developer
options").

DMS's on-screen keyboard (inlineKeyboard, `patches/dms-plugins/inlineKeyboard/0001`)
shows its bar button only in tablet mode and closes when tablet mode ends.
Docked on DMS's frame, the keyboard becomes part of it: the frame's band runs
up to the top of the keyboard, with the frame's own rounded inner corners and
shadow (`patches/dms/0013`), and the keys and buttons look like the widgets on
the bar, in the colour, transparency, outline and widget style set for the
bar (`patches/dms-plugins/inlineKeyboard/0003`).

Some convertibles report their tablet mode switch only while the sensor hub's
accelerometer is on, and Linux leaves it off unless a program asks for it.
The session follows the accelerometer for the whole session (`monitor-sensor
--accel`, from iio-sensor-proxy, see "Automatic rotation"), which keeps it on;
without iio-sensor-proxy there is nothing to follow.

Whether a convertible reports its switch also depends on the kernel. Intel's
`intel-vbtn` creates "Intel Virtual Switches" at the first tablet mode
event; `intel-hid` reports the switch only on machines whose firmware calls
them convertible (DMI chassis type 31 or 32), unless the module option
`intel_hid.enable_sw_tablet_mode=1` asks for it. Without a switch, `hyperde
tablet on` and `off` set the mode by hand.

## Developer options

The settings file's `[dev]` table holds what helps to try and debug the
desktop and hyper-shell; none of it applies unless `enabled = true`.
`hyperde dev` prints what a session gets: the `[dev]` table, the tablet mode
held and the environment hyper-shell starts with (in a running Hyprland it
also finds the built-in panel that plays a phone). The shell's options apply
with a restart of hyper-shell (SUPER+SHIFT+B): HyperDE reads `[dev]` again
whenever a service starts and gives them to it in its environment.
`tablet_mode` and `verbose` take effect at the next login.

- `tablet_mode`: `auto` (default) follows a convertible's tablet mode switch,
  `on` and `off` hold tablet mode (see "Tablet mode").
- `phone`, `phone_diagonal`, `phone_output`: a phone played on a screen, a
  tablet's above all, so that the phone's layout is tried with real fingers:
  hyper-shell lays the output out as a screen of `phone_diagonal` inches
  (default 6.5, at most 7: one window at a time with no gaps, no frame but the
  navigation handle's band, LatinIME's keyboard in the frame), through
  `HYPER_SHELL_DISPLAYS`. `phone_output` names the output; empty, the first
  built-in panel. Upright, a 10-inch tablet shows the phone about one and a
  half times as large as a real one. The tablet mode is left as it is: a device
  without a tablet mode switch also wants `tablet_mode = "on"` for the
  on-screen keyboard.
- `shell_dev`: hyper-shell's developer IPC (`HYPER_SHELL_DEV=1`): played swipes
  and fingers (`navigation swipe` and `replay`, `appdrawer drag`), fake text
  fields and the keyboard's taps (`keyboard fake`, `tap`, `typed`).
- `shell_debug`: hyper-shell's overlay of what it knows about each screen
  (`HYPER_SHELL_DEBUG=1`): its size in dp and size classes, the frame, the
  panel and the dock.
- `touch_first`: hyper-shell laid out for touch whatever the input devices are
  (`HYPER_SHELL_INPUT`), to look at the touch layout without a touchscreen;
  swipes still need a finger.
- `verbose`: HyperDE's own log at the debug level.

## Automatic rotation

The session follows the accelerometer through iio-sensor-proxy
(`monitor-sensor --accel`) and turns the built-in panel the way the device is
held, as Android does: by default only in tablet mode (`auto_rotate`), and back
upright when tablet mode ends. The touchscreen and the pen turn with it:
Hyprland maps their coordinates onto the output unturned, so the session gives
them the output's transform too (`input:touchdevice:transform`,
`input:tablet:transform`). It turns the panel through `hyprctl eval` with a
monitor rule that keeps the panel's mode, place and scale, and keeps that rule
in `$HYPERDE_ROTATION_CONFIG` while the panel is turned, so `finish.lua` applies
it again when Hyprland reloads its config. Lying flat, the panel stays as it
is.

Android's auto-rotate switch is `hyperde rotation`: turned off, the picture
stays the way it is until it is turned on again, also in the next session.
The desktop shells read the state from the JSON file `$HYPERDE_ROTATION_FILE`
names (replaced in one rename, so it can be watched): `available` (there is an
accelerometer and rotation is not off in the settings), `on` (the switch),
`active` (the panel turns now), `orientation` and `transform`. hyper-shell's
quick settings show the switch as the Auto-rotate tile.

```sh
hyperde rotation             # the switch, the orientation and the transform
hyperde rotation off         # keep the picture as it is (on: turn it again)
hyperde rotation toggle
```

## The plain Hyprland session

The plain "Hyprland" session starts `start-hyprland` without arguments, so
Hyprland looks at `$HYPRLAND_CONFIG` before `~/.config/hypr/hyprland.lua`, and
the system's DMS keeps its settings in `~/.config/dms`. HyperDE uses neither
of them, so the plain session can be changed freely.

## Building

```sh
git submodule update --init --recursive
make                     # every component into build/stage
make check               # the launcher's tests
make install DESTDIR=…   # the prefixes, the launcher link and the session entry
make dist                # build/hyperde-<version>.tar.gz with all submodules
```

The build needs CMake, Ninja, pkg-config, Go, Cargo with Rust, GNU make,
`patch`, Python 3.11 or newer and the development files the components ask
for: Qt 6 (with its private headers and Shader Tools), Wayland and
wayland-protocols, hyprwayland-scanner and hyprland-protocols, glaze, udis86,
Mesa GBM, libdrm, libinput, libseat, libdisplay-info, hwdata, Pango and Cairo,
image libraries (JPEG, PNG, WebP, JPEG XL, GIF, HEIF, librsvg, libzip),
PipeWire, PAM, polkit, libmpv, GTK 4 and libadwaita. DMS needs `matugen` at
run time; some plugins need their own programs (for example quickCapture uses
gpu-screen-recorder, wf-recorder, ImageMagick and tesseract, and inlineKeyboard
types through ydotool). A hyper-shell session wants at-spi2-core (the
accessibility bus) and `dbus-send` at run time for its on-screen keyboard, and
wlsunset for the Night Light tile of its quick settings.

DMS's own Go tests read `DMS_CONFIG_DIR` and `HYPRLAND_CONFIG` once
`patches/dms/0010` is applied; the patch makes them unset both, but run them
with a temporary `HOME` anyway, never inside a session with the variables set
and the real directories at hand.

## Tests

```sh
python3 -m unittest discover -s tests
```

The tests use stand-in programs for Hyprland, `hyprctl` and the services, and
temporary directories in place of the settings directories.

## License

HyperDE is under the MIT license (`LICENSE`). A patch in
`patches/<component>/` changes that component and is under the component's
license, a copy of which lies next to it: the DMS patches under the MIT
license (`patches/dms/LICENSE`), the dux-qt-runtime patches under the GNU LGPL
3.0 (`patches/dux-qt-runtime/LICENSE`, with the GNU GPL 3.0 it extends in
`LICENSE-GPL`; the Wayland protocol files inside
`on-screen-keyboard-input.patch`, input-method-unstable-v2 and
virtual-keyboard-unstable-v1 from wlroots and Purism, keep their own MIT-style
notices), the inlineKeyboard patches under the GNU GPL 3.0
(`patches/dms-plugins/inlineKeyboard/LICENSE`) and the Hyprland patches under
Hyprland's BSD 3-Clause license (`patches/hyprland/LICENSE`). The components
are submodules under their own licenses. The gestureNavigation plugin,
HyperDE's own, is under the GNU GPL 3.0 or later
(`dms-plugins/gestureNavigation/LICENSE`), as it ports GNOME Shell's window
layout; its gesture thresholds and pause detection come from AOSP's Launcher3
under the Apache License 2.0 (`dms-plugins/gestureNavigation/LICENSE-APACHE`).

Version 0.0.1.
