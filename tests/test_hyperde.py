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
                ("accelerometer", ["monitor-sensor", "--accel"]),
            ],
        )
        self.assertEqual([s.name for s in config.services if s.optional], ["accelerometer"])
        self.assertEqual((config.stop_timeout, config.env_timeout, config.tablet_mode), (5.0, 10.0, "auto"))

    def test_file_overrides(self):
        config = hyperde.load_config(self.write("""
            hyprland_config = "~/elsewhere/hyprland.lua"
            stop_timeout = 3
            env_timeout = 0.5
            tablet_mode = "on"
            [[service]]
            name = "shell"
            command = ["shell", "--flag"]
            restart_delay = 0.5
            max_restarts = 1
            optional = true
        """))
        self.assertEqual(config.hyprland_config, self.dir / "elsewhere" / "hyprland.lua")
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
                ("accelerometer", ["monitor-sensor", "--accel"]),
            ],
        )
        self.assertTrue(next(s for s in config.services if s.name == "accessibility-bus").optional)
        self.assertNotIn("accessibility-bus", [s.name for s in hyperde.load_config(self.write("")).services])
        self.assertEqual(hyperde.load_config(self.dir / "missing.toml").shell, "dms")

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
            env = env_for("dms")
            self.assertEqual([env.get(name) for name in names], [None, None, None])
            # The login session's own values win.
            env = env_for("hyper-shell", {"QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "0"})
            self.assertEqual(env["QT_LINUX_ACCESSIBILITY_ALWAYS_ON"], "0")
            self.assertEqual(env["GNOME_ACCESSIBILITY"], "1")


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
