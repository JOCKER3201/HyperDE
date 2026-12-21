-- Your Hyprland config in the HyperDE session.
-- Wiki: https://wiki.hypr.land/Configuring/Start/
--
-- 1. HyperDE's defaults (they change with the HyperDE package; see
--    hyperde-base/ next to this file).
-- 2. Your own settings: monitors and workspaces, programs to start, keyboard
--    layout, window rules, anything that differs from the defaults.
-- 3. DMS's files (dms/*.lua, written by DMS: change those in DMS's settings).
--    They come after your settings, so their values win.
-- 4. HyperDE's settings that have to come after DMS's files.

require("hyperde-base.defaults")


-- Your settings, for example:
--
-- hl.workspace_rule({ workspace = "1", monitor = "DP-1", default = true })
--
-- hl.on("hyprland.start", function ()
--     hl.exec_cmd("some-program")
-- end)
--
-- hl.config({ input = { kb_layout = "us" } })


require("dms.colors")
require("dms.cursor")
require("dms.input")
require("dms.layout")
require("dms.outputs")
require("dms.binds")
require("dms.binds-user")
require("dms.windowrules")
require("hyperde-base.finish")
require("dms.animations")
