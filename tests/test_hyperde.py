"""Tests for hyperde, with stand-ins for start-hyprland, Hyprland, hyprctl and the services."""

import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shlex
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import types
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "hyperde"

_loader = importlib.machinery.SourceFileLoader("hyperde", str(SCRIPT))
_spec = importlib.util.spec_from_loader("hyperde", _loader)
hyperde = importlib.util.module_from_spec(_spec)
_loader.exec_module(hyperde)

# Plays start-hyprland: runs the stand-in Hyprland, starts it again after a
# crash (non-zero exit) with the next instance number, ends when it ends cleanly.
FAKE_WATCHDOG = """
import subprocess, sys
generation = 1
while True:
    status = subprocess.call([sys.executable, sys.argv[1], str(generation)])
    if status == 0:
        sys.exit(0)
    generation += 1
"""

# Plays Hyprland: publishes itself for the stand-in hyprctl, creates its IPC
# socket path and leaves the environment it gives its children (a display,
# the config's values; a large one too) for the stand-in hyprctl, which runs
# commands with it. SIGTERM ends it cleanly, SIGUSR1 crashes it.
FAKE_HYPRLAND = """
import json, os, pathlib, signal, sys, time
runtime = pathlib.Path(os.environ["XDG_RUNTIME_DIR"])
generation = sys.argv[1]
signature = "instance-" + generation
directory = runtime / "hypr" / signature
directory.mkdir(parents=True, exist_ok=True)
children = dict(os.environ, HYPRLAND_INSTANCE_SIGNATURE=signature, WAYLAND_DISPLAY="wayland-" + generation, DISPLAY=":" + generation, BIG="x" * 20000)
(directory / "children.json").write_text(json.dumps(children))
(directory / ".socket.sock").touch()
(runtime / "instances.json").write_text(json.dumps([{"instance": signature, "time": 0, "pid": os.getpid(), "wl_socket": "wayland-" + generation}]))
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
signal.signal(signal.SIGUSR1, lambda *_: sys.exit(1))
while True:
    time.sleep(0.05)
"""

# Plays hyprctl: lists the instances and, as Hyprland would, runs the command
# of an eval'd hl.exec_cmd(...) (Lua config) or of `dispatch exec` (hyprlang
# config, FAKE_PROVIDER=hyprlang) through the shell, with the environment the
# instance gives its children. FAKE_REPORT=0 makes it refuse. Every call goes
# to hyprctl-requests.
FAKE_HYPRCTL = r"""
import json, os, pathlib, re, subprocess, sys
runtime = pathlib.Path(os.environ["XDG_RUNTIME_DIR"])
args = sys.argv[1:]
with open(runtime / "hyprctl-requests", "a") as requests:
    requests.write(json.dumps(args) + "\n")
instance = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "")
if args[:1] in (["-i"], ["--instance"]):
    instance, args = args[1], args[2:]
if args == ["instances", "-j"]:
    path = runtime / "instances.json"
    print(path.read_text() if path.exists() else "[]")
    sys.exit(0)
if args == ["-j", "monitors"]:
    print(json.dumps([
        {"name": "DP-1", "width": 2560, "height": 1440, "refreshRate": 144.0, "x": 1920, "y": 0, "scale": 1.0, "transform": 0},
        {"name": "eDP-1", "width": 1920, "height": 1080, "refreshRate": 60.0, "x": 0, "y": 0, "scale": 1.25, "transform": 0},
    ]))
    sys.exit(0)
if args[:1] == ["eval"] and " ".join(args[1:]).startswith("hl.monitor("):
    with open(runtime / "evals", "a") as evals:
        evals.write(json.dumps(" ".join(args[1:])) + "\n")
    print("ok")
    sys.exit(0)
# The workspaces per monitor: the monitors as above, the workspaces from
# workspaces.json; what it is asked to do goes to desk-requests.
if args == ["-j", "monitors", "all"]:
    print(json.dumps([
        {"name": "DP-1", "x": 1920, "y": 0, "disabled": False},
        {"name": "eDP-1", "x": 0, "y": 0, "disabled": False},
    ]))
    sys.exit(0)
if args == ["-j", "workspaces"]:
    path = runtime / "workspaces.json"
    print(path.read_text() if path.exists() else "[]")
    sys.exit(0)
if args == ["reload"] or (args[:1] == ["eval"] and " ".join(args[1:]).startswith("pcall(hl.dispatch")):
    with open(runtime / "desk-requests", "a") as desks:
        desks.write(json.dumps(args) + "\n")
    print("ok")
    sys.exit(0)


def run(command):
    if os.environ.get("FAKE_REPORT", "1") != "1":
        print("error: the stand-in runs nothing")
        sys.exit(1)
    env = json.loads((runtime / "hypr" / instance / "children.json").read_text())
    subprocess.Popen(["/bin/sh", "-c", command], env=env, start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("ok")


lua = os.environ.get("FAKE_PROVIDER", "lua") == "lua"
if args[:1] == ["eval"]:
    if not lua:
        print("eval is only supported with the lua config manager")
        sys.exit(1)
    match = re.fullmatch(r'hl\.exec_cmd\("((?:[^"\\]|\\.)*)"\)', " ".join(args[1:]), re.S)
    if not match:
        print("error: the stand-in knows only hl.exec_cmd")
        sys.exit(1)
    run(re.sub(r"\\(\d{3}|.)", lambda m: chr(int(m.group(1))) if m.group(1).isdigit() else m.group(1), match.group(1)))
elif args[:2] == ["dispatch", "exec"] and not lua:
    run(" ".join(args[2:]))
else:
    print("error: the stand-in does not know this request")
    sys.exit(1)
"""

# Plays iio-sensor-proxy's monitor-sensor: an accelerometer that shows up
# upright, then turns to each orientation written to $OUT/orientation.
FAKE_SENSOR = """
import os, pathlib, time
lines = pathlib.Path(os.environ["OUT"]) / "orientation"
print("    Waiting for iio-sensor-proxy to appear", flush=True)
print("+++ iio-sensor-proxy appeared", flush=True)
print("=== Has accelerometer (orientation: normal, tilt: vertical)", flush=True)
seen = 0
while True:
    text = lines.read_text().splitlines() if lines.exists() else []
    for orientation in text[seen:]:
        print("    Accelerometer orientation changed: " + orientation, flush=True)
    seen = len(text)
    time.sleep(0.05)
"""

# What a service writes on start: the variables HyperDE must hand over.
REPORT_LINE = 'echo "$WAYLAND_DISPLAY $HYPRLAND_INSTANCE_SIGNATURE ${DISPLAY:-none} ${#BIG}" >> "$OUT/steady"'


def wait_for(predicate, timeout=10.0, what="condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.env = unittest.mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.dir), "HOME": str(self.dir)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write(self, text):
        path = self.dir / "config.toml"
        path.write_text(textwrap.dedent(text))
        return path

    def test_defaults_without_a_file(self):
        config = hyperde.load_config(self.dir / "missing.toml")
        self.assertEqual(config.hyprland_config, self.dir / "hyperde" / "hyprland" / "hyprland.lua")
        self.assertEqual(config.compositor, ["start-hyprland", "--", "--config", str(self.dir / "hyperde" / "hyprland" / "hyprland.lua")])
        self.assertEqual(
            [(s.name, s.command) for s in config.services],
            [
                ("dms", ["dms", "run"]),
                ("mpvbackground", ["mpvbackground-daemon"]),
                ("ydotoold", ["ydotoold"]),
            ],
        )
        self.assertEqual([s.name for s in config.services if s.optional], [])
        self.assertEqual((config.stop_timeout, config.env_timeout, config.tablet_mode), (5.0, 10.0, "auto"))
        self.assertEqual((config.auto_rotate, config.rotate_output, config.sensor), ("tablet", "", ["monitor-sensor", "--accel"]))

    def test_file_overrides(self):
        config = hyperde.load_config(self.write("""
            hyprland_config = "~/elsewhere/hyprland.lua"
            stop_timeout = 3
            env_timeout = 0.5
            tablet_mode = "on"
            auto_rotate = "always"
            rotate_output = "DSI-1"
            sensor = ["sensor", "--accel"]
            [[service]]
            name = "shell"
            command = ["shell", "--flag"]
            restart_delay = 0.5
            max_restarts = 1
            optional = true
        """))
        self.assertEqual(config.hyprland_config, self.dir / "elsewhere" / "hyprland.lua")
        self.assertEqual((config.auto_rotate, config.rotate_output, config.sensor), ("always", "DSI-1", ["sensor", "--accel"]))
        self.assertIn(str(self.dir / "elsewhere" / "hyprland.lua"), config.compositor)
        self.assertEqual((config.stop_timeout, config.env_timeout, config.tablet_mode), (3.0, 0.5, "on"))
        (service,) = config.services
        self.assertEqual((service.name, service.command, service.restart_delay, service.max_restarts, service.optional), ("shell", ["shell", "--flag"], 0.5, 1, True))

    def test_hyper_shell_runs_in_place_of_dms(self):
        config = hyperde.load_config(self.write('shell = "hyper-shell"\n'))
        self.assertEqual(config.shell, "hyper-shell")
        self.assertEqual(
            [(s.name, s.command) for s in config.services],
            [
                ("hyper-shell", ["hyper-shell"]),
                ("mpvbackground", ["mpvbackground-daemon"]),
                ("accessibility-bus", ["dbus-send", "--session", "--print-reply", "--dest=org.a11y.Bus", "/org/a11y/bus",
                                       "org.freedesktop.DBus.Properties.Set", "string:org.a11y.Status", "string:IsEnabled",
                                       "variant:boolean:true"]),
            ],
        )
        self.assertTrue(next(s for s in config.services if s.name == "accessibility-bus").optional)
        self.assertNotIn("accessibility-bus", [s.name for s in hyperde.load_config(self.write("")).services])
        self.assertEqual(hyperde.load_config(self.dir / "missing.toml").shell, "dms")

    def test_hyper_shell_rust_runs_without_mpvbackground(self):
        config = hyperde.load_config(self.write('shell = "hyper-shell-rust"\n'))
        self.assertEqual(config.shell, "hyper-shell-rust")
        # It plays the video wallpaper and the screensaver itself.
        self.assertEqual([(s.name, s.command[0]) for s in config.services], [("hyper-shell-rust", "hyper-shell-rust"), ("accessibility-bus", "dbus-send")])
        path = self.dir / "rust" / "config.toml"
        hyperde.set_shell(path, "hyper-shell-rust")
        self.assertEqual(hyperde.load_config(path).shell, "hyper-shell-rust")

    def test_set_shell_writes_a_new_file(self):
        path = self.dir / "new" / "config.toml"
        hyperde.set_shell(path, "hyper-shell")
        self.assertEqual(path.read_text(), 'shell = "hyper-shell"\n')
        self.assertEqual(hyperde.load_config(path).shell, "hyper-shell")

    def test_set_shell_keeps_the_rest_and_puts_the_key_before_the_tables(self):
        path = self.write("""
            # my settings
            tablet_mode = "on"

            [[service]]
            name = "shell"
            command = ["x"]
        """)
        hyperde.set_shell(path, "hyper-shell")
        config = hyperde.load_config(path)
        self.assertEqual((config.shell, config.tablet_mode, [s.name for s in config.services]), ("hyper-shell", "on", ["shell"]))
        self.assertIn("# my settings", path.read_text())
        hyperde.set_shell(path, "dms")
        text = path.read_text()
        self.assertEqual(text.count("shell = "), 1)
        self.assertEqual(hyperde.load_config(path).shell, "dms")

    def test_set_shell_rejects_an_unknown_shell(self):
        with self.assertRaises(hyperde.ConfigError):
            hyperde.set_shell(self.dir / "config.toml", "kde")

    def test_bad_files_are_rejected(self):
        cases = [
            'shell = "kde"',
            'shell = 1',
            'hyprland_config = 5',
            'env_timeout = -1',
            'tablet_mode = "sideways"',
            'tablet_mode = true',
            'auto_rotate = "sometimes"',
            'auto_rotate = false',
            'rotate_output = 1',
            'sensor = "monitor-sensor"',
            '[[service]]\nname = "a"\ncommand = "not a list"',
            '[[service]]\nname = "a"\ncommand = ["x"]\n[[service]]\nname = "a"\ncommand = ["y"]',
            '[[service]]\nname = "../a"\ncommand = ["x"]',
            '[[service]]\nname = "a"\ncommand = ["x"]\nmax_restarts = -1',
            '[[service]]\nname = "a"\ncommand = ["x"]\noptional = "yes"',
            'this is not toml',
        ]
        for text in cases:
            with self.subTest(text=text):
                with self.assertRaises(hyperde.ConfigError):
                    hyperde.load_config(self.write(text))


class DevTests(unittest.TestCase):
    """The developer options: the settings file's [dev] table."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.env = unittest.mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.dir), "HOME": str(self.dir)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def load(self, text):
        path = self.dir / "config.toml"
        path.write_text(textwrap.dedent(text))
        return hyperde.load_config(path)

    def test_off_by_default(self):
        config = hyperde.load_config(self.dir / "missing.toml")
        self.assertEqual(config.dev, hyperde.DevConfig())
        self.assertFalse(config.dev.enabled)
        self.assertEqual(config.tablet_mode, "auto")
        self.assertEqual(config.moved, [])

    def test_options_apply_only_when_enabled(self):
        config = self.load("""
            [dev]
            tablet_mode = "on"
            phone = true
            shell_dev = true
        """)
        self.assertEqual(config.tablet_mode, "auto", "not enabled: tablet mode follows the switch")
        self.assertEqual(hyperde.dev_variables(config.dev, "eDP-1"), {})
        config = self.load("""
            [dev]
            enabled = true
            tablet_mode = "on"
            phone = true
            phone_diagonal = 6
            phone_output = "DSI-1"
            shell_dev = true
            shell_debug = true
            touch_first = true
            verbose = true
        """)
        self.assertEqual(config.tablet_mode, "on")
        self.assertEqual((config.dev.phone_diagonal, config.dev.phone_output), (6.0, "DSI-1"))
        env = hyperde.dev_variables(config.dev, "DSI-1")
        self.assertEqual(env["HYPER_SHELL_DEV"], "1")
        self.assertEqual(env["HYPER_SHELL_DEBUG"], "1")
        self.assertEqual(json.loads(env["HYPER_SHELL_INPUT"]), {"touch": True, "pointer": False, "keyboard": False})
        self.assertEqual(json.loads(env["HYPER_SHELL_DISPLAYS"]), {"DSI-1": {"diagonal": 6.0}})
        # No output to play the phone on: the shell gets no diagonal.
        self.assertNotIn("HYPER_SHELL_DISPLAYS", hyperde.dev_variables(config.dev, ""))

    def test_tablet_mode_at_the_top_is_still_read(self):
        config = self.load("""
            tablet_mode = "off"
        """)
        self.assertEqual(config.tablet_mode, "off")
        self.assertEqual(config.moved, ["tablet_mode"])
        config = self.load("""
            tablet_mode = "off"
            [dev]
            enabled = true
            tablet_mode = "on"
        """)
        self.assertEqual(config.tablet_mode, "on", "[dev] wins")

    def test_bad_values(self):
        for text, message in (
            ("dev = 1", "must be a table"),
            ("[dev]\nenabled = \"yes\"", "'enabled'"),
            ("[dev]\ntablet_mode = \"sometimes\"", "'tablet_mode' must be one of"),
            ("[dev]\nphone_diagonal = 10", "'phone_diagonal'"),
            ("[dev]\nphone_diagonal = 0", "'phone_diagonal'"),
            ("[dev]\nphone_diagonal = true", "'phone_diagonal'"),
            ("[dev]\nphones = true", "unknown option 'phones'"),
        ):
            with self.subTest(text=text):
                with self.assertRaises(hyperde.ConfigError) as caught:
                    self.load(text)
                self.assertIn(message, str(caught.exception))

    def test_phone_output_is_the_built_in_panel_unless_named(self):
        root = self.dir / "root"
        root.mkdir()
        config = self.load("""
            [dev]
            enabled = true
            phone = true
        """)
        session = hyperde.Session(config, root, root)
        session.instance = types.SimpleNamespace(signature="instance-1", wayland_socket="wayland-1")
        monitors = json.dumps([{"name": "DP-1"}, {"name": "eDP-1"}])
        result = subprocess.CompletedProcess(args=[], returncode=0, stdout=monitors, stderr="")
        with unittest.mock.patch.object(hyperde.subprocess, "run", return_value=result) as run:
            self.assertEqual(session.phone_output(), "eDP-1")
            self.assertEqual(run.call_args.args[0][-2:], ["-j", "monitors"])
        config.dev.phone_output = "HDMI-A-1"
        with unittest.mock.patch.object(hyperde.subprocess, "run") as run:
            self.assertEqual(session.phone_output(), "HDMI-A-1")
            run.assert_not_called()
        config.dev.phone = False
        self.assertEqual(session.phone_output(), "")

    def test_shell_options_are_read_anew_when_a_service_starts(self):
        root = self.dir / "root"
        root.mkdir()
        config = self.load("""
            [dev]
            enabled = true
            shell_debug = true
            tablet_mode = "on"
        """)
        session = hyperde.Session(config, root, root)
        session.instance = types.SimpleNamespace(signature="instance-1", wayland_socket="wayland-1")
        self.assertEqual(session.service_env()["HYPER_SHELL_DEBUG"], "1")
        config.path.write_text("[dev]\nenabled = true\nshell_dev = true\n")
        env = session.service_env()
        self.assertNotIn("HYPER_SHELL_DEBUG", env)
        self.assertEqual(env["HYPER_SHELL_DEV"], "1")
        self.assertEqual(session.tablet_mode, "on", "tablet mode stays as the session started")
        config.path.write_text("[dev]\nenabled = maybe\n")
        with self.assertLogs("hyperde", "WARNING"):
            self.assertEqual(session.service_env()["HYPER_SHELL_DEBUG"], "1", "a broken file keeps the session's table")

    def dev_command(self, text, **env):
        path = self.dir / "config.toml"
        path.write_text(text)
        environ = {key: value for key, value in os.environ.items() if key != "HYPRLAND_INSTANCE_SIGNATURE"}
        environ.update(env)
        result = subprocess.run([sys.executable, str(SCRIPT), "--config", str(path), "dev"], capture_output=True, text=True, timeout=30, env=environ)
        self.assertEqual(result.returncode, 0, result.stderr)
        report, _, notes = result.stdout.partition("\n}\n")
        return json.loads(report + "\n}"), notes

    def test_dev_command_prints_what_the_session_gets(self):
        report, notes = self.dev_command("[dev]\nenabled = true\nshell_debug = true\ntablet_mode = \"on\"\nphone = true\nphone_output = \"eDP-1\"\n")
        self.assertEqual(report["dev"]["shell_debug"], True)
        self.assertEqual(report["tablet_mode"], "on")
        self.assertEqual(report["shell_environment"]["HYPER_SHELL_DEBUG"], "1")
        self.assertEqual(json.loads(report["shell_environment"]["HYPER_SHELL_DISPLAYS"]), {"eDP-1": {"diagonal": 6.5}})
        self.assertEqual(notes, "")

    def test_dev_command_names_an_older_tablet_mode_and_a_disabled_table(self):
        report, notes = self.dev_command("tablet_mode = \"on\"\n[dev]\nphone = true\n")
        self.assertEqual(report["tablet_mode"], "on", "the top-level tablet_mode still holds")
        self.assertEqual(report["shell_environment"], {})
        self.assertIn("tablet_mode at the top of the settings file moved to [dev]", notes)
        self.assertIn("enabled is false", notes)

    def fake_hyprctl(self, monitors):
        script = self.dir / "fake-hyprctl"
        script.write_text("#!/bin/sh\ncat <<'END'\n" + json.dumps(monitors) + "\nEND\n")
        script.chmod(0o755)
        return f'hyprctl = ["{script}"]\n'

    def test_dev_command_in_hyprland_finds_the_built_in_panel(self):
        hyprctl = self.fake_hyprctl([{"name": "DP-1"}, {"name": "eDP-1"}])
        report, notes = self.dev_command(hyprctl + "[dev]\nenabled = true\nphone = true\n", HYPRLAND_INSTANCE_SIGNATURE="instance-1")
        self.assertEqual(json.loads(report["shell_environment"]["HYPER_SHELL_DISPLAYS"]), {"eDP-1": {"diagonal": 6.5}})
        self.assertEqual(notes, "")
        hyprctl = self.fake_hyprctl([{"name": "DP-1"}])
        report, notes = self.dev_command(hyprctl + "[dev]\nenabled = true\nphone = true\n", HYPRLAND_INSTANCE_SIGNATURE="instance-1")
        self.assertNotIn("HYPER_SHELL_DISPLAYS", report["shell_environment"])
        self.assertIn("no output plays a phone", notes)

    def test_settings_file_that_is_not_utf8_is_a_settings_error(self):
        path = self.dir / "config.toml"
        path.write_bytes(b"[dev]\nphone_output = \"\xff\"\n")
        with self.assertRaises(hyperde.ConfigError):
            hyperde.load_config(path)

    def test_dev_command_outside_hyprland_says_where_the_phone_goes(self):
        report, notes = self.dev_command("[dev]\nenabled = true\nphone = true\n")
        self.assertNotIn("HYPER_SHELL_DISPLAYS", report["shell_environment"])
        self.assertIn("first built-in panel", notes)


class PrefixTests(unittest.TestCase):
    def test_prepend_path_keeps_one_copy(self):
        self.assertEqual(hyperde.prepend_path("/p/bin", "/usr/bin:/p/bin::/bin"), "/p/bin:/usr/bin:/bin")

    def test_lua_string_escapes_what_lua_needs(self):
        self.assertEqual(hyperde.lua_string('a "b" \\c\nd'), '"a \\"b\\" \\\\c\\010d"')

    def test_version_lists_the_components(self):
        with tempfile.TemporaryDirectory() as tmp:
            listing = pathlib.Path(tmp) / "hyperde" / "share" / "hyperde"
            listing.mkdir(parents=True)
            (listing / "components").write_text("# name version\nhyprland v0.57.2 (abc1234)\ndms v2.2.1 (def5678)\n")
            result = subprocess.run([sys.executable, str(SCRIPT), "--version"], capture_output=True, text=True, env=dict(os.environ, HYPERDE_ROOT=tmp))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [f"HyperDE {hyperde.VERSION}", "  hyprland v0.57.2 (abc1234)", "  dms v2.2.1 (def5678)"])

    def test_session_environment_puts_the_component_prefixes_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            for directory in ("aquamarine/lib", "dms/bin", "dms/share", "dms-plugins/share/dms-plugins", "hyperde/bin",
                              "hyprland/bin", "hyprland/share", "hyprwire/bin", "mpvbackground/bin"):
                (root / directory).mkdir(parents=True)
            config = hyperde.Config(hyprland_config=root / "hyprland.lua", compositor=["x"], hyprctl=["y"], services=[])
            variables = {"HYPERDE_ROOT": tmp, "PATH": "/usr/bin:/bin", "XDG_DATA_DIRS": "", "XDG_CONFIG_HOME": f"{tmp}/config"}
            with unittest.mock.patch.dict(os.environ, variables):
                env = hyperde.Session(config, root, root).base_env()
        bins = [f"{tmp}/{name}/bin" for name in ("hyperde", "hyprland", "dms", "mpvbackground", "hyprwire")]
        self.assertEqual(env["PATH"], ":".join(bins + ["/usr/bin", "/bin"]))
        shares = [f"{tmp}/{name}/share" for name in ("hyprland", "dms", "dms-plugins")]
        self.assertEqual(env["XDG_DATA_DIRS"], ":".join(shares + ["/usr/local/share", "/usr/share"]))
        self.assertEqual(env["DMS_SYSTEM_PLUGIN_DIR"], f"{tmp}/dms-plugins/share/dms-plugins")
        self.assertEqual(env["DMS_CONFIG_DIR"], f"{tmp}/config/hyperde/dms")
        self.assertEqual(env["MPVBACKGROUND_CONFIG_DIR"], f"{tmp}/config/hyperde/mpvbackground")
        self.assertEqual(env["HYPERDE_ROOT"], tmp)
        self.assertEqual(env["HYPERDE_SHELL"], "dms")


    def test_hyper_shell_session_turns_accessibility_on(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            variables = {"HYPERDE_ROOT": tmp, "PATH": "/usr/bin:/bin", "XDG_CONFIG_HOME": f"{tmp}/config"}
            names = ("QT_LINUX_ACCESSIBILITY_ALWAYS_ON", "GNOME_ACCESSIBILITY", "ACCESSIBILITY_ENABLED")

            def env_for(shell, extra=None):
                config = hyperde.Config(hyprland_config=root / "hyprland.lua", compositor=["x"], hyprctl=["y"], services=[], shell=shell)
                with unittest.mock.patch.dict(os.environ, dict(variables, **(extra or {}))):
                    for name in names:
                        if name not in (extra or {}):
                            os.environ.pop(name, None)
                    return hyperde.Session(config, root, root).base_env()

            env = env_for("hyper-shell")
            self.assertEqual([env.get(name) for name in names], ["1", "1", "1"])
            env = env_for("hyper-shell-rust")
            self.assertEqual([env.get(name) for name in names], ["1", "1", "1"])
            self.assertEqual(env["HYPERDE_SHELL"], "hyper-shell-rust")
            env = env_for("dms")
            self.assertEqual([env.get(name) for name in names], [None, None, None])
            # The login session's own values win.
            env = env_for("hyper-shell", {"QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "0"})
            self.assertEqual(env["QT_LINUX_ACCESSIBILITY_ALWAYS_ON"], "0")
            self.assertEqual(env["GNOME_ACCESSIBILITY"], "1")


class RotationTests(unittest.TestCase):
    def test_monitor_sensor_lines(self):
        cases = [
            ("    Waiting for iio-sensor-proxy to appear", None),
            ("+++ iio-sensor-proxy appeared", None),
            ("=== Has accelerometer (orientation: normal, tilt: vertical)", ("available", "normal")),
            ("=== Has accelerometer (orientation: left-up)", ("available", "left-up")),
            ("    Accelerometer orientation changed: bottom-up", ("orientation", "bottom-up")),
            ("    Tilt changed: tilted-down", None),
            ("=== No accelerometer", ("unavailable", None)),
            ("--- iio-sensor-proxy vanished, waiting for it to appear", ("unavailable", None)),
        ]
        for line, expected in cases:
            with self.subTest(line=line):
                self.assertEqual(hyperde.parse_sensor_line(line), expected)

    def test_the_built_in_panel_is_the_one_turned(self):
        monitors = [{"name": "DP-1"}, {"name": "HDMI-A-1"}, {"name": "eDP-1"}, {"name": "eDP-2"}]
        self.assertEqual(hyperde.rotation_output(monitors)["name"], "eDP-1")
        self.assertEqual(hyperde.rotation_output(monitors, "HDMI-A-1")["name"], "HDMI-A-1")
        self.assertIsNone(hyperde.rotation_output(monitors, "DSI-1"))
        self.assertIsNone(hyperde.rotation_output([{"name": "DP-1"}]))
        self.assertEqual(hyperde.rotation_output([{"name": "DSI-1"}])["name"], "DSI-1")

    def test_the_rule_keeps_the_mode_place_and_scale(self):
        monitor = {"name": "eDP-1", "width": 2400, "height": 1600, "refreshRate": 59.99900, "x": 0, "y": 0, "scale": 1.5, "transform": 0}
        rule = hyperde.rotation_rule(monitor, 3)
        self.assertEqual(rule, {"output": "eDP-1", "mode": "2400x1600@59.999", "position": "0x0", "scale": 1.5, "transform": 3})
        self.assertEqual(
            hyperde.rotation_lua(rule).splitlines(),
            [
                'hl.monitor({ output = "eDP-1", mode = "2400x1600@59.999", position = "0x0", scale = 1.5, transform = 3 })',
                "hl.config({ input = { touchdevice = { transform = 3 }, tablet = { transform = 3 } } })",
            ],
        )

    def test_orientations_map_as_mutter_maps_them(self):
        self.assertEqual(hyperde.ORIENTATION_TRANSFORMS, {"normal": 0, "left-up": 1, "bottom-up": 2, "right-up": 3})


class DeskTests(unittest.TestCase):
    MONITORS = [
        {"name": "DP-2", "x": 1920, "y": 0},
        {"name": "HDMI-A-2", "x": 0, "y": 0},
    ]

    def test_order_by_position(self):
        self.assertEqual(hyperde.monitor_order([], self.MONITORS), ["HDMI-A-2", "DP-2"])
        # Moved to the other side, the saved order gives way to the positions.
        self.assertEqual(hyperde.monitor_order(["DP-2", "HDMI-A-2"], self.MONITORS), ["HDMI-A-2", "DP-2"])
        # One above the other: the upper one first.
        stacked = [{"name": "B", "x": 0, "y": 1080}, {"name": "A", "x": 0, "y": 0}]
        self.assertEqual(hyperde.monitor_order([], stacked), ["A", "B"])
        # A disabled monitor is not connected.
        self.assertEqual(hyperde.monitor_order([], self.MONITORS + [{"name": "X", "x": -1920, "y": 0, "disabled": True}]), ["HDMI-A-2", "DP-2"])

    def test_unplugged_monitor_keeps_its_place(self):
        only_right = [{"name": "DP-2", "x": 0, "y": 0}]
        self.assertEqual(hyperde.monitor_order(["HDMI-A-2", "DP-2"], only_right), ["HDMI-A-2", "DP-2"])
        # A new monitor takes a free place in its order; those to its right move on.
        three = self.MONITORS + [{"name": "NEW", "x": -1920, "y": 0}]
        self.assertEqual(hyperde.monitor_order(["HDMI-A-2", "DP-2"], three), ["NEW", "HDMI-A-2", "DP-2"])
        self.assertEqual(hyperde.monitor_order(["HDMI-A-2", "OLD", "DP-2"], three), ["NEW", "OLD", "HDMI-A-2", "DP-2"])

    def test_renumbering(self):
        workspaces = [
            {"id": 1, "monitor": "HDMI-A-2"}, {"id": 3, "monitor": "HDMI-A-2"},
            {"id": 11, "monitor": "DP-2"}, {"id": 12, "monitor": "DP-2"},
            {"id": -98, "name": "special:magic", "monitor": "DP-2"},
        ]
        # Swapped: each monitor's workspaces keep their places among its ten.
        moves = hyperde.desk_renumbering(["HDMI-A-2", "DP-2"], ["DP-2", "HDMI-A-2"], workspaces)
        self.assertEqual(sorted(moves), [(1, 11), (3, 13), (11, 1), (12, 2)])
        self.assertEqual(hyperde.desk_renumbering(["HDMI-A-2", "DP-2"], ["HDMI-A-2", "DP-2"], workspaces), [])
        # A workspace of another monitor's ten that waits on a monitor stays.
        visiting = workspaces + [{"id": 21, "monitor": "HDMI-A-2"}]
        self.assertNotIn(21, [source for source, _ in hyperde.desk_renumbering(["HDMI-A-2", "DP-2", "OLD"], ["HDMI-A-2", "DP-2", "OLD"], visiting)])
        # A workspace belongs to its number's monitor wherever it stands: DP-2's workspace 11, still waiting on
        # HDMI-A-2 when DP-2 comes back on the left, goes with DP-2's ten.
        waiting = [{"id": 1, "monitor": "HDMI-A-2"}, {"id": 11, "monitor": "HDMI-A-2"}]
        self.assertEqual(sorted(hyperde.desk_renumbering(["HDMI-A-2", "DP-2"], ["DP-2", "HDMI-A-2"], waiting)), [(1, 11), (11, 1)])
        # A new monitor in the middle: its workspace (21, the first free one Hyprland gave it) takes its first free
        # number, 11, which DP-2's moving workspaces leave.
        new = [{"id": 1, "monitor": "HDMI-A-2"}, {"id": 11, "monitor": "DP-2"}, {"id": 21, "monitor": "NEW"}]
        moves = hyperde.desk_renumbering(["HDMI-A-2", "DP-2"], ["HDMI-A-2", "NEW", "DP-2"], new)
        self.assertEqual(sorted(moves), [(11, 21), (21, 11)])

    def test_renumbering_lua_goes_through_temporary_numbers(self):
        lua = hyperde.desk_renumbering_lua([(1, 11), (11, 1)]).splitlines()
        base = hyperde.DESK_TEMPORARY_BASE
        self.assertEqual(lua, [
            f"pcall(hl.dispatch, hl.dsp.workspace.change_id({{ workspace = 1, id = {base + 11} }}))",
            f"pcall(hl.dispatch, hl.dsp.workspace.change_id({{ workspace = 11, id = {base + 1} }}))",
            f"pcall(hl.dispatch, hl.dsp.workspace.change_id({{ workspace = {base + 11}, id = 11 }}))",
            f"pcall(hl.dispatch, hl.dsp.workspace.change_id({{ workspace = {base + 1}, id = 1 }}))",
        ])

    def test_placements(self):
        order = ["HDMI-A-2", "DP-2"]
        workspaces = [{"id": 1, "monitor": "HDMI-A-2"}, {"id": 12, "monitor": "HDMI-A-2"}, {"id": 11, "monitor": "DP-2"}]
        self.assertEqual(hyperde.desk_placements(order, self.MONITORS, workspaces), [(12, "DP-2")])
        # While DP-2 is away its workspaces stay where Hyprland put them.
        self.assertEqual(hyperde.desk_placements(order, [{"name": "HDMI-A-2", "x": 0, "y": 0}], workspaces), [])
        self.assertEqual(hyperde.desk_placements_lua([(12, "DP-2")]),
                         'pcall(hl.dispatch, hl.dsp.workspace.move({ workspace = 12, monitor = "DP-2" }))')

    def test_order_file_next_to_hyprlands_config(self):
        self.assertEqual(hyperde.desk_order_path(pathlib.Path("/c/hyperde/hyprland/hyprland.lua")),
                         pathlib.Path("/c/hyperde/hyprland/hyperde/workspaces.lua"))

    def test_order_file(self):
        text = hyperde.desk_order_lua(["HDMI-A-2", "DP-2"])
        self.assertIn('local order = { "HDMI-A-2", "DP-2" }', text)
        self.assertIn('hl.workspace_rule({ workspace = "1", monitor = "HDMI-A-2", default = true })', text)
        self.assertIn('hl.workspace_rule({ workspace = "10", monitor = "HDMI-A-2" })', text)
        self.assertIn('hl.workspace_rule({ workspace = "11", monitor = "DP-2", default = true })', text)
        self.assertNotIn('workspace = "21"', text)
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "workspaces.lua"
            self.assertEqual(hyperde.read_desk_order(path), [])
            path.write_text(text)
            self.assertEqual(hyperde.read_desk_order(path), ["HDMI-A-2", "DP-2"])


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.config_home = self.dir / "config"
        self.root = self.dir / "root"
        self.env = unittest.mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.config_home), "HOME": str(self.dir)})
        self.env.start()
        config = self.root / "hyperde" / "share" / "hyperde" / "config" / "hyprland"
        self.base = config / "base"
        self.base.mkdir(parents=True)
        (self.base / "defaults.lua").write_text("-- base\n")
        (config / "skel").mkdir()
        (config / "skel" / "hyprland.lua").write_text("-- defaults\n")
        (config / "skel" / "extra.lua").write_text("-- extra\n")
        self.hyprland = self.config_home / "hyperde" / "hyprland"

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_first_start_takes_only_the_defaults(self):
        # The settings other sessions keep stay out of it.
        old = self.config_home / "hypr"
        (old / "dms").mkdir(parents=True)
        (old / "hyprland.lua").write_text("-- old\n")
        (old / "dms" / "colors.lua").write_text("-- colors\n")
        (self.config_home / "dms").mkdir()
        (self.config_home / "dms" / "settings.json").write_text("{}")
        hyperde.prepare_settings(self.root)
        self.assertEqual((self.hyprland / "hyprland.lua").read_text(), "-- defaults\n")
        self.assertEqual(sorted(path.name for path in (self.hyprland / "dms").iterdir()), sorted(f"{name}.lua" for name in hyperde.DMS_HYPRLAND_FILES))
        self.assertEqual((self.hyprland / "dms" / "colors.lua").read_text(), "")
        self.assertEqual(list((self.config_home / "hyperde" / "dms").iterdir()), [])
        self.assertTrue((self.config_home / "hyperde" / "mpvbackground").is_dir())
        self.assertEqual(pathlib.Path(os.readlink(self.hyprland / "hyperde-base")), self.base)
        self.assertFalse((self.config_home / ".hyperde.new").exists())
        self.assertEqual((old / "hyprland.lua").read_text(), "-- old\n")

    def test_an_existing_settings_directory_gets_nothing_copied(self):
        (self.config_home / "hyperde").mkdir(parents=True)
        hyperde.prepare_settings(self.root)
        self.assertFalse((self.hyprland / "hyprland.lua").exists())
        # What the session needs is there all the same.
        self.assertEqual((self.hyprland / "dms" / "binds.lua").read_text(), "")
        self.assertEqual(pathlib.Path(os.readlink(self.hyprland / "hyperde-base")), self.base)
        self.assertTrue((self.config_home / "hyperde" / "dms").is_dir())

    def test_the_defaults_come_once_and_files_stay(self):
        hyperde.prepare_settings(self.root)
        (self.hyprland / "hyprland.lua").write_text("-- mine\n")
        (self.hyprland / "dms" / "binds.lua").write_text("-- binds\n")
        hyperde.prepare_settings(self.root)
        self.assertEqual((self.hyprland / "hyprland.lua").read_text(), "-- mine\n")
        self.assertEqual((self.hyprland / "dms" / "binds.lua").read_text(), "-- binds\n")
        (self.hyprland / "hyprland.lua").unlink()
        hyperde.prepare_settings(self.root)
        self.assertFalse((self.hyprland / "hyprland.lua").exists())

    def test_a_missing_hyprland_config_gets_the_default_alone(self):
        (self.config_home / "hyperde" / "dms").mkdir(parents=True)
        (self.config_home / "hyperde" / "dms" / "settings.json").write_text("{}")
        hyperde.prepare_settings(self.root)
        path = hyperde.default_hyprland_config()
        self.assertEqual(path, self.hyprland / "hyprland.lua")
        self.assertFalse(path.exists())
        with self.assertLogs("hyperde", level="WARNING"):
            hyperde.restore_hyprland_config(self.root, path)
        self.assertEqual(path.read_text(), "-- defaults\n")
        self.assertFalse((self.hyprland / "extra.lua").exists())
        self.assertEqual((self.config_home / "hyperde" / "dms" / "settings.json").read_text(), "{}")
        # A config that is there stays.
        path.write_text("-- mine\n")
        hyperde.restore_hyprland_config(self.root, path)
        self.assertEqual(path.read_text(), "-- mine\n")

    def test_hyper_shells_old_settings_move_once(self):
        old = self.config_home / "hyper-shell" / "settings.json"
        old.parent.mkdir(parents=True)
        old.write_text('{"dark": true}\n')
        hyperde.prepare_settings(self.root)
        moved = self.config_home / "hyperde" / "hyper-shell" / "settings.json"
        self.assertEqual(moved.read_text(), '{"dark": true}\n')
        self.assertFalse(old.parent.exists())
        # Its own settings stay; an old file found later is left where it is.
        old.parent.mkdir()
        old.write_text("{}\n")
        hyperde.prepare_settings(self.root)
        self.assertEqual(moved.read_text(), '{"dark": true}\n')
        self.assertTrue(old.exists())

    def test_a_config_file_kept_elsewhere_is_left_alone(self):
        elsewhere = self.dir / "elsewhere" / "hyprland.lua"
        hyperde.restore_hyprland_config(self.root, elsewhere)
        self.assertFalse(elsewhere.exists())

    def test_a_real_directory_in_place_of_the_base_link_stays(self):
        (self.hyprland / "hyperde-base").mkdir(parents=True)
        with self.assertLogs("hyperde", level="WARNING"):
            hyperde.prepare_settings(self.root)
        self.assertFalse((self.hyprland / "hyperde-base").is_symlink())


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.runtime = self.dir / "run"
        self.runtime.mkdir(mode=0o700)
        self.state = self.dir / "state" / "hyperde"
        for name, text in (("watchdog.py", FAKE_WATCHDOG), ("hyprland.py", FAKE_HYPRLAND), ("hyprctl.py", FAKE_HYPRCTL)):
            (self.dir / name).write_text(textwrap.dedent(text))
        # The session wants Hyprland's config file to be there.
        (self.dir / "hyprland.lua").write_text("-- stand-in\n")
        self.proc = None

    def tearDown(self):
        # SIGTERM ends the session the normal way, compositor stand-ins included.
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.tmp.cleanup()

    def start(self, services, report=True, provider="lua", extra=()):
        out = self.dir / "out"
        out.mkdir(exist_ok=True)
        config = [
            f'compositor = ["{sys.executable}", "{self.dir / "watchdog.py"}", "{self.dir / "hyprland.py"}"]',
            f'hyprctl = ["{sys.executable}", "{self.dir / "hyprctl.py"}"]',
            f'hyprland_config = "{self.dir / "hyprland.lua"}"',
            "stop_timeout = 2",
            *extra,
        ]
        for name, command, settings in services:
            config += ["[[service]]", f'name = "{name}"', f"command = {json.dumps(command)}"] + settings
        path = self.dir / "config.toml"
        path.write_text("\n".join(config) + "\n")
        env = dict(
            os.environ,
            XDG_RUNTIME_DIR=str(self.runtime),
            XDG_STATE_HOME=str(self.dir / "state"),
            OUT=str(out),
            HYPERDE_SCRIPT=str(SCRIPT),
            HYPERDE_ROOT=str(self.dir / "no-root"),
            # The session sets up the components' settings directories: never
            # in the real home.
            XDG_CONFIG_HOME=str(self.dir / "config"),
            HOME=str(self.dir),
            FAKE_REPORT="1" if report else "0",
            FAKE_PROVIDER=provider,
        )
        for name in ("HYPERDE_SOCKET", "DISPLAY", "BIG"):
            env.pop(name, None)
        self.proc = subprocess.Popen([sys.executable, str(SCRIPT), "--config", str(path)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.socket = self.runtime / "hyperde" / f"{self.proc.pid}.sock"
        wait_for(self.socket.exists, what="the control socket")
        return out

    def ctl(self, *args):
        result = subprocess.run([sys.executable, str(SCRIPT), "ctl", "--socket", str(self.socket), *args], capture_output=True, text=True, timeout=30)
        return result.returncode, result.stdout + result.stderr

    def states(self):
        code, output = self.ctl()
        self.assertEqual(code, 0, output)
        states = {}
        for line in output.splitlines():
            name, state = line.split(" (pid")[0].split(": ")
            states[name] = state
        return states

    def count(self, path):
        return len(path.read_text().splitlines()) if path.exists() else 0

    def lines(self, path):
        return [line.split() for line in path.read_text().splitlines()] if path.exists() else []

    def fake_hyprland_pid(self):
        return json.loads((self.runtime / "instances.json").read_text())[0]["pid"]

    def requests(self):
        path = self.runtime / "hyprctl-requests"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_supervision_and_control(self):
        # The services cannot wait for the report's timeout here: they start
        # when Hyprland answers the session's request.
        out = self.start([
            ("steady", ["sh", "-c", REPORT_LINE + "; exec sleep 1000"], []),
            ("crashy", ["sh", "-c", 'echo x >> "$OUT/crashy"; exit 3'], ["restart_delay = 0.1", "max_restarts = 2"]),
            ("clean", ["sh", "-c", 'echo x >> "$OUT/clean"; exit 0'], []),
        ], extra=["env_timeout = 60"])
        wait_for(lambda: self.count(out / "steady") == 1, what="steady to start")
        # The service got Hyprland's reported environment, the large value included.
        self.assertEqual(self.lines(out / "steady")[0], ["wayland-1", "instance-1", ":1", "20000"])
        command = f"{shlex.quote(str(SCRIPT))} report-env"
        self.assertIn(["--instance", "instance-1", "eval", f"hl.exec_cmd({hyperde.lua_string(command)})"], self.requests())

        # A crashing service comes back until it hits its limit; a clean exit stays down.
        wait_for(lambda: self.states().get("crashy") == "failed", what="crashy to be given up on")
        self.assertEqual(self.count(out / "crashy"), 3)
        wait_for(lambda: self.states().get("clean") == "stopped", what="clean to stay stopped")
        time.sleep(0.5)
        self.assertEqual(self.count(out / "clean"), 1)

        # ctl: stop, toggle, restart and start.
        self.assertEqual(self.ctl("steady", "stop")[0], 0)
        self.assertEqual(self.states()["steady"], "stopped")
        self.assertEqual(self.ctl("steady", "toggle")[0], 0)
        wait_for(lambda: self.count(out / "steady") == 2, what="steady to start again")
        self.assertEqual(self.states()["steady"], "running")
        self.assertEqual(self.ctl("steady", "restart")[0], 0)
        wait_for(lambda: self.count(out / "steady") == 3, what="steady to restart")
        self.assertEqual(self.ctl("clean", "start")[0], 0)
        wait_for(lambda: self.count(out / "clean") == 2, what="clean to run again")
        code, output = self.ctl("nothing", "start")
        self.assertNotEqual(code, 0)
        self.assertIn("no service named", output)

        # Hyprland crashes; the watchdog starts a new instance and the service
        # follows it, with the new instance's environment.
        os.kill(self.fake_hyprland_pid(), signal.SIGUSR1)
        wait_for(lambda: self.lines(out / "steady")[-1] == ["wayland-2", "instance-2", ":2", "20000"], what="steady on the new instance")

        # Hyprland ends normally: the session ends with its status and the services stop.
        steady_pid = int(self.ctl("steady")[1].split("pid ")[1].rstrip(")\n"))
        os.kill(self.fake_hyprland_pid(), signal.SIGTERM)
        self.assertEqual(self.proc.wait(15), 0)
        self.assertFalse(hyperde.process_alive(steady_pid))
        self.assertFalse(self.socket.exists())

    def test_a_missing_optional_program_is_left_out(self):
        out = self.start([
            ("steady", ["sh", "-c", 'echo x >> "$OUT/steady"; exec sleep 1000'], []),
            ("sensor", ["hyperde-test-no-such-program"], ["optional = true"]),
            ("needed", ["hyperde-test-no-such-program"], []),
        ])
        wait_for(lambda: self.count(out / "steady") == 1, what="steady to start")
        wait_for(lambda: self.states().get("needed") == "failed", what="the missing required program to fail")
        self.assertEqual(self.states()["sensor"], "unavailable")
        # Asked for again, it is checked again rather than retried in a loop.
        self.assertEqual(self.ctl("sensor", "start")[0], 0)
        wait_for(lambda: self.states().get("sensor") == "unavailable", what="sensor to be left out again")

    def test_tablet_mode_follows_the_switch_unless_held(self):
        out = self.start([("steady", ["sh", "-c", 'echo "$HYPERDE_TABLET_MODE_FILE" >> "$OUT/steady"; exec sleep 1000'], [])])
        path = self.runtime / "hyperde" / f"{self.proc.pid}.tablet"
        # Published before Hyprland starts, so the desktop finds it from the first moment.
        wait_for(path.exists, what="the tablet mode file")
        self.assertEqual(path.read_text(), "0\n")
        wait_for(lambda: self.count(out / "steady") == 1, what="steady to start")
        self.assertEqual(self.lines(out / "steady")[0], [str(path)])

        def tablet(*args):
            result = subprocess.run([sys.executable, str(SCRIPT), "tablet", "--socket", str(self.socket), *args], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout.strip()

        steps = [
            ("switch-on", "1\n", "tablet mode: on (set to auto, switch on)"),
            ("off", "0\n", "tablet mode: off (set to off, switch on)"),
            ("auto", "1\n", "tablet mode: on (set to auto, switch on)"),
            ("switch-off", "0\n", "tablet mode: off (set to auto, switch off)"),
            ("on", "1\n", "tablet mode: on (set to on, switch off)"),
            ("status", "1\n", "tablet mode: on (set to on, switch off)"),
        ]
        for request, content, status in steps:
            with self.subTest(request=request):
                self.assertEqual(tablet(request), status)
                self.assertEqual(path.read_text(), content)

        reply = hyperde.send_request(str(self.socket), {"action": "tablet", "tablet": "sideways"})
        self.assertFalse(reply["ok"])
        self.assertEqual(path.read_text(), "1\n")

        os.kill(self.fake_hyprland_pid(), signal.SIGTERM)
        self.assertEqual(self.proc.wait(15), 0)
        self.assertFalse(path.exists())

    def rotation_session(self, *settings):
        (self.dir / "sensor.py").write_text(textwrap.dedent(FAKE_SENSOR))
        out = self.start([("steady", ["sh", "-c", 'echo "$HYPERDE_ROTATION_FILE" >> "$OUT/steady"; exec sleep 1000'], [])],
                         extra=[f'sensor = ["{sys.executable}", "{self.dir / "sensor.py"}"]', *settings])
        state_path = self.runtime / "hyperde" / f"{self.proc.pid}.rotation"
        wait_for(lambda: state_path.exists() and self.count(out / "steady") == 1, what="the rotation file and steady")
        self.assertEqual(self.lines(out / "steady")[0], [str(state_path)])
        return out, state_path

    def evals(self):
        path = self.runtime / "evals"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def transforms(self):
        return [int(chunk.split("transform = ")[1].split(" ")[0]) for chunk in self.evals()]

    def command(self, *args):
        result = subprocess.run([sys.executable, str(SCRIPT), *args, "--socket", str(self.socket)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def test_rotation_follows_the_accelerometer_in_tablet_mode(self):
        out, state_path = self.rotation_session()
        config_path = self.runtime / "hyperde" / f"{self.proc.pid}.rotation.lua"

        def state():
            return json.loads(state_path.read_text())

        def turn(orientation, transforms):
            with open(out / "orientation", "a") as lines:
                lines.write(orientation + "\n")
            wait_for(lambda: state()["orientation"] == orientation, what=f"the orientation {orientation}")
            if transforms == self.transforms():
                # Nothing to wait for: make sure nothing comes.
                time.sleep(0.5)
            wait_for(lambda: self.transforms() == transforms, what=f"the transforms {transforms}")

        wait_for(lambda: state()["available"], what="the accelerometer")
        self.assertEqual(state(), {"mode": "tablet", "available": True, "on": True, "active": False, "orientation": "normal", "transform": 0})
        # Out of tablet mode the panel stays as it is.
        turn("left-up", [])
        # In tablet mode it follows the accelerometer, and the touchscreen and the pen with it.
        self.command("tablet", "switch-on")
        wait_for(lambda: self.transforms() == [1], what="the panel turned")
        self.assertEqual(
            self.evals()[0].splitlines(),
            [
                'hl.monitor({ output = "eDP-1", mode = "1920x1080@60.000", position = "0x0", scale = 1.25, transform = 1 })',
                "hl.config({ input = { touchdevice = { transform = 1 }, tablet = { transform = 1 } } })",
            ],
        )
        wait_for(lambda: state()["transform"] == 1, what="the published transform")
        self.assertTrue(state()["active"])
        # What Hyprland's config applies again on a reload.
        self.assertIn('return { output = "eDP-1", mode = "1920x1080@60.000", position = "0x0", scale = 1.25, transform = 1 }', config_path.read_text())
        turn("bottom-up", [1, 2])
        # Turned off, the picture stays as it is, also for the next session; turned on, it follows again.
        self.assertEqual(self.command("rotation", "off"), "automatic rotation: off (in tablet mode; orientation bottom-up, transform 2)")
        self.assertEqual((self.state / "auto-rotate").read_text(), "off\n")
        turn("right-up", [1, 2])
        self.assertEqual(self.command("rotation", "toggle"), "automatic rotation: on (in tablet mode; orientation right-up, transform 3)")
        self.assertEqual(self.transforms(), [1, 2, 3])
        turn("normal", [1, 2, 3, 0])
        self.assertFalse(config_path.exists())
        turn("undefined", [1, 2, 3, 0])
        turn("left-up", [1, 2, 3, 0, 1])
        # Out of tablet mode it goes back upright.
        self.command("tablet", "switch-off")
        wait_for(lambda: self.transforms() == [1, 2, 3, 0, 1, 0], what="the panel upright")
        self.assertFalse(config_path.exists())
        turn("right-up", [1, 2, 3, 0, 1, 0])

        os.kill(self.fake_hyprland_pid(), signal.SIGTERM)
        self.assertEqual(self.proc.wait(15), 0)
        self.assertFalse(state_path.exists())

    def desk_requests(self):
        path = self.runtime / "desk-requests"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_workspaces_per_monitor(self):
        # The order was saved the other way round: eDP-1 now stands left of DP-1, so they trade their tens.
        # Next to the session's Hyprland config.
        layout = self.dir / "hyperde" / "workspaces.lua"
        layout.parent.mkdir(parents=True)
        layout.write_text(hyperde.desk_order_lua(["DP-1", "eDP-1"]))
        (self.runtime / "workspaces.json").write_text(json.dumps([
            {"id": 1, "name": "1", "monitor": "DP-1"}, {"id": 2, "name": "2", "monitor": "DP-1"},
            {"id": 11, "name": "11", "monitor": "eDP-1"},
        ]))
        self.start([])
        wait_for(lambda: hyperde.read_desk_order(layout) == ["eDP-1", "DP-1"], what="the new order")
        # The stand-in hyprctl records a request without the instance.
        wait_for(lambda: ["reload"] in self.desk_requests(), what="the config to be loaded again")
        renumbering = [request for request in self.desk_requests() if request[:1] == ["eval"]][0][1]
        base = hyperde.DESK_TEMPORARY_BASE
        self.assertEqual(renumbering.splitlines(), [
            f"pcall(hl.dispatch, hl.dsp.workspace.change_id({{ workspace = 1, id = {base + 11} }}))",
            f"pcall(hl.dispatch, hl.dsp.workspace.change_id({{ workspace = 2, id = {base + 12} }}))",
            f"pcall(hl.dispatch, hl.dsp.workspace.change_id({{ workspace = 11, id = {base + 1} }}))",
            f"pcall(hl.dispatch, hl.dsp.workspace.change_id({{ workspace = {base + 11}, id = 11 }}))",
            f"pcall(hl.dispatch, hl.dsp.workspace.change_id({{ workspace = {base + 12}, id = 12 }}))",
            f"pcall(hl.dispatch, hl.dsp.workspace.change_id({{ workspace = {base + 1}, id = 1 }}))",
        ])
        # Renumbered first, then the config.
        kinds = [request[0] for request in self.desk_requests()]
        self.assertLess(kinds.index("eval"), kinds.index("reload"))

    def test_rotation_settings(self):
        out, state_path = self.rotation_session('auto_rotate = "always"', 'rotate_output = "DP-1"')
        wait_for(lambda: json.loads(state_path.read_text())["available"], what="the accelerometer")
        # Always, also out of tablet mode, on the output named.
        with open(out / "orientation", "a") as lines:
            lines.write("right-up\n")
        wait_for(lambda: self.transforms() == [3], what="the panel turned")
        self.assertIn('output = "DP-1", mode = "2560x1440@144.000", position = "1920x0", scale = 1.0', self.evals()[0])
        os.kill(self.fake_hyprland_pid(), signal.SIGTERM)
        self.assertEqual(self.proc.wait(15), 0)

        self.tearDown()
        self.setUp()
        out, state_path = self.rotation_session('auto_rotate = "off"')
        self.command("tablet", "switch-on")
        with open(out / "orientation", "a") as lines:
            lines.write("left-up\n")
        time.sleep(1)
        self.assertEqual(self.evals(), [])
        self.assertFalse(json.loads(state_path.read_text())["available"])
        self.assertEqual(self.command("rotation"), 'automatic rotation: off (auto_rotate = "off" in the settings)')

    def test_services_start_without_a_report_and_restart_when_it_comes(self):
        out = self.start([("steady", ["sh", "-c", REPORT_LINE + "; exec sleep 1000"], [])], report=False, extra=["env_timeout = 0.5"])
        wait_for(lambda: self.count(out / "steady") == 1, what="steady to start after the wait")
        self.assertEqual(self.lines(out / "steady")[0], ["wayland-1", "instance-1", "none", "0"])
        log_text = (self.state / "hyperde.log").read_text()
        self.assertIn("did not take the request to report its environment: error: the stand-in runs nothing", log_text)
        self.assertIn("did not report its environment", log_text)

        # A late report restarts the service with Hyprland's environment, which
        # replaces the session's own one completely (OUT included).
        late = dict(os.environ, OUT=str(out), HYPERDE_SOCKET=str(self.socket), HYPRLAND_INSTANCE_SIGNATURE="instance-1", DISPLAY=":9")
        result = subprocess.run([sys.executable, str(SCRIPT), "report-env"], env=late, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        wait_for(lambda: self.count(out / "steady") == 2, what="steady to restart with the report")
        self.assertEqual(self.lines(out / "steady")[1][:3], ["wayland-1", "instance-1", ":9"])

    def test_a_hyprlang_config_gets_the_request_through_the_exec_dispatcher(self):
        out = self.start([("steady", ["sh", "-c", REPORT_LINE + "; exec sleep 1000"], [])], provider="hyprlang", extra=["env_timeout = 60"])
        wait_for(lambda: self.count(out / "steady") == 1, what="steady to start with the report")
        self.assertEqual(self.lines(out / "steady")[0], ["wayland-1", "instance-1", ":1", "20000"])
        asked = [request[2] for request in self.requests() if request[:2] == ["--instance", "instance-1"]]
        self.assertEqual(asked, ["eval", "dispatch"])

    def raw_request(self, payload):
        import socket as socket_module
        with socket_module.socket(socket_module.AF_UNIX, socket_module.SOCK_STREAM) as client:
            client.settimeout(30)
            client.connect(str(self.socket))
            client.sendall(payload + b"\n")
            data = b""
            while not data.endswith(b"\n"):
                chunk = client.recv(65536)
                if not chunk:
                    break
                data += chunk
        return json.loads(data)

    def test_bad_requests_leave_the_session_running(self):
        out = self.start([("steady", ["sh", "-c", 'echo up >> "$OUT/steady"; exec sleep 1000'], [])])
        wait_for(lambda: self.count(out / "steady") == 1, what="steady to start")
        bad = [
            b'{"service": ["steady"], "action": "start"}',
            b"[" * 100000 + b"]" * 100000,
            b'{"action": "environment", "instance": "instance-1", "env": {"X": "a\\u0000b"}}',
            b'{"action": "environment", "instance": "instance-1", "env": {"A=B": "c"}}',
            b"not json",
        ]
        for payload in bad:
            with self.subTest(payload=payload[:40]):
                self.assertFalse(self.raw_request(payload)["ok"])
        self.assertIsNone(self.proc.poll())
        self.assertEqual(self.states()["steady"], "running")
        # "start" on a running service leaves it alone.
        self.assertEqual(self.ctl("steady", "start")[0], 0)
        self.assertEqual(self.states()["steady"], "running")
        self.assertEqual(self.count(out / "steady"), 1)

    def test_a_missing_hyprland_config_ends_the_session_at_once(self):
        # A compositor that would hold the session for 30 s if it started.
        config = self.dir / "config.toml"
        config.write_text(f'hyprland_config = "{self.dir / "missing.lua"}"\ncompositor = ["{sys.executable}", "-c", "import time; time.sleep(30)"]\n')
        env = dict(os.environ, XDG_RUNTIME_DIR=str(self.runtime), XDG_STATE_HOME=str(self.dir / "state"), HYPERDE_ROOT=str(self.dir / "no-root"),
                   XDG_CONFIG_HOME=str(self.dir / "config"), HOME=str(self.dir))
        started = time.monotonic()
        result = subprocess.run([sys.executable, str(SCRIPT), "--config", str(config)], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertLess(time.monotonic() - started, 20)
        self.assertIn("missing.lua does not exist, and Hyprland cannot start without its config file", (self.state / "hyperde.log").read_text())
        self.assertFalse((self.dir / "missing.lua").exists())

    def test_report_env_needs_a_session(self):
        env = {key: value for key, value in os.environ.items() if key not in ("HYPERDE_SOCKET", "HYPRLAND_INSTANCE_SIGNATURE")}
        result = subprocess.run([sys.executable, str(SCRIPT), "report-env"], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 2)
        self.assertIn("report-env runs from Hyprland", result.stderr)

    def test_sigterm_ends_the_session(self):
        out = self.start([("steady", ["sh", "-c", 'echo up >> "$OUT/steady"; exec sleep 1000'], [])])
        wait_for(lambda: self.count(out / "steady") == 1, what="steady to start")
        steady_pid = int(self.ctl("steady")[1].split("pid ")[1].rstrip(")\n"))
        hyprland_pid = self.fake_hyprland_pid()
        self.proc.send_signal(signal.SIGTERM)
        self.proc.wait(15)
        self.assertFalse(hyperde.process_alive(steady_pid))
        wait_for(lambda: not hyperde.process_alive(hyprland_pid), what="the compositor to end")
        self.assertTrue((self.state / "hyperde.log").exists())


if __name__ == "__main__":
    unittest.main()
