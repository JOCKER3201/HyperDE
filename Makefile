# HyperDE build: Hyprland with its libraries, DMS (with its Qt runtime built
# in) and its plugins, and mpvbackground, each from its submodule, the way
# Proton builds Wine and its components. Every component gets its own prefix
# under $(ROOT), laid out like /usr (bin, lib, share): Hyprland in
# $(ROOT)/hyprland, DMS in $(ROOT)/dms, HyperDE's own files in $(ROOT)/hyperde,
# and so on. The system's own Hyprland and DMS stay untouched.
#
# Changes to a component are patch files in patches/<component>/, applied in
# name order to a copy of the submodule, so the submodules stay clean copies
# of the upstream repositories; patches/refresh.sh carries a series over to a
# new upstream commit.
#
#   make             build every component into the stage ($(STAGE))
#   make install     copy the stage and the session entry into $(DESTDIR)
#   make check       run the launcher's tests
#   make components  write the component list from the submodules
#   make dist        source tarball with the files of all submodules
#   make clean       remove the build tree and generated files
#
# The build dependencies are listed in README.md.

VERSION := 0.0.1

ROOT ?= /usr/lib/hyperde
BINDIR ?= /usr/bin
DATADIR ?= /usr/share
UDEVRULESDIR ?= /usr/lib/udev/rules.d
BUILD ?= $(CURDIR)/build
STAGE ?= $(BUILD)/stage
DESTDIR ?=
JOBS ?= $(shell nproc 2>/dev/null || echo 4)
CMAKE ?= cmake
GO ?= go
CARGO ?= cargo
CARGO_FLAGS ?=
PYTHON ?= python3

empty :=
space := $(empty) $(empty)

# The prefix of component $(1), and the same prefix inside the stage.
prefix = $(ROOT)/$(1)
staged = $(STAGE)$(ROOT)/$(1)

LIBS := hyprutils hyprlang hyprcursor hyprgraphics aquamarine hyprwire

# Hyprland and the libraries find each other through the library prefixes:
# every one of them is in their rpath, and in the build's search paths.
LIB_DIRS := $(foreach lib,$(LIBS),$(call prefix,$(lib))/lib)
STAGED_LIB_DIRS := $(foreach lib,$(LIBS),$(call staged,$(lib))/lib)
STAGED_PREFIXES := $(foreach lib,$(LIBS),$(call staged,$(lib)))

# The pkg-config files of the staged libraries, rewritten to point into the
# stage.
PCDIR := $(BUILD)/pkgconfig
export PKG_CONFIG_PATH := $(PCDIR)$(if $(PKG_CONFIG_PATH),:$(PKG_CONFIG_PATH))
# Linking against a staged library needs its own staged dependencies.
export LDFLAGS := $(LDFLAGS) $(foreach dir,$(STAGED_LIB_DIRS),-Wl,-rpath-link,$(dir))
# Tools a component installs (hyprwire-scanner) run from the stage while the
# next components build; their rpath points at the final prefixes.
export PATH := $(subst $(space),:,$(foreach lib,$(LIBS),$(call staged,$(lib))/bin)):$(PATH)
export LD_LIBRARY_PATH := $(subst $(space),:,$(STAGED_LIB_DIRS))$(if $(LD_LIBRARY_PATH),:$(LD_LIBRARY_PATH))

# Built like the distribution packages: CMake's "None" build type, so the
# optimisation comes from CFLAGS/CXXFLAGS (cbuild passes -O2 and its
# hardening flags; -O2 when nothing is set).
CFLAGS ?= -O2
CXXFLAGS ?= -O2
export CFLAGS CXXFLAGS

CMAKE_FLAGS := -G Ninja -DCMAKE_BUILD_TYPE=None -DCMAKE_INSTALL_LIBDIR=lib \
	'-DCMAKE_PREFIX_PATH=$(subst $(space),;,$(STAGED_PREFIXES))' \
	'-DCMAKE_INSTALL_RPATH=$(subst $(space),;,$(LIB_DIRS))' \
	-DBUILD_TESTING=OFF

# "name version commit" per component, from `make components` or the tarball.
COMPONENTS := components
component_field = $(word $(2),$(shell grep -m1 '^$(1) ' $(COMPONENTS) 2>/dev/null))

done = $(BUILD)/.done-$(1)

# Apply patches/$(2)/*.patch in name order to the directory $(1).
define apply_patches
	for p in $(sort $(wildcard $(CURDIR)/patches/$(2)/*.patch)); do \
		patch -s -p1 -V none -d $(1) < "$$p" || { echo "$$p does not apply" >&2; exit 1; }; \
	done
endef

# Copy the source $(1) without its git metadata, and without the top-level
# entries named in $(3), to $(BUILD)/src/$(2), so the submodule stays clean.
# ($(3) is matched against top-level names only: tar's own --exclude patterns
# match a name at any depth.)
define clean_copy
	rm -rf $(BUILD)/src/$(2)
	mkdir -p $(BUILD)/src/$(2)
	(cd $(1) && tar -cf - --exclude=.git $$(ls -A | grep -v -x -e .git $(foreach name,$(3),-e $(name)))) | (cd $(BUILD)/src/$(2) && tar -xf -)
endef

# A clean copy with patches/$(2) applied.
define patched_copy
	$(call clean_copy,$(1),$(2),$(3))
	$(call apply_patches,$(BUILD)/src/$(2),$(2))
endef

# Configure, build and install the CMake component $(1) into its staged prefix,
# from the source directory $(3) (default: the submodule), with extra CMake
# arguments $(2) and environment assignments $(4); then refresh the rewritten
# pkg-config files (through a temporary file, as other components may read
# them at the same time under make -j).
define cmake_component
	$(4) $(CMAKE) -S $(or $(3),$(1)) -B $(BUILD)/$(1) $(CMAKE_FLAGS) -DCMAKE_INSTALL_PREFIX=$(call prefix,$(1)) $(2)
	$(CMAKE) --build $(BUILD)/$(1) -j $(JOBS)
	DESTDIR=$(STAGE) $(CMAKE) --install $(BUILD)/$(1)
	@mkdir -p $(PCDIR)
	@for f in $(call staged,$(1))/lib/pkgconfig/*.pc $(call staged,$(1))/share/pkgconfig/*.pc; do \
		if [ -f "$$f" ]; then \
			sed 's|$(ROOT)/|$(STAGE)$(ROOT)/|g' "$$f" > "$(PCDIR)/.$${f##*/}.$(1)" && mv -f "$(PCDIR)/.$${f##*/}.$(1)" "$(PCDIR)/$${f##*/}" || exit 1; \
		fi; \
	done
endef

.PHONY: all install check components dist clean

all: $(call done,hyprland) $(call done,dms) $(call done,dms-plugins) $(call done,mpvbackground)

$(call done,hyprutils):
	$(call cmake_component,hyprutils)
	@touch $@

$(call done,hyprlang): $(call done,hyprutils)
	$(call cmake_component,hyprlang)
	@touch $@

$(call done,hyprcursor): $(call done,hyprlang)
	$(call cmake_component,hyprcursor)
	@touch $@

$(call done,hyprgraphics): $(call done,hyprutils)
	$(call cmake_component,hyprgraphics)
	@touch $@

$(call done,aquamarine): $(call done,hyprutils)
	$(call cmake_component,aquamarine)
	@touch $@

$(call done,hyprwire): $(call done,hyprutils)
	$(call cmake_component,hyprwire)
	@touch $@

# Without a .git tree (the tarball) Hyprland takes its version from these.
HYPRLAND_GIT_ENV = GIT_COMMIT_HASH='$(call component_field,hyprland,3)' GIT_TAG='$(call component_field,hyprland,2)'

$(call done,hyprland): $(foreach lib,$(LIBS),$(call done,$(lib)))
	$(call patched_copy,hyprland,hyprland)
	$(call cmake_component,hyprland,-DNO_SYSTEMD=ON -Dglaze_DIR=/usr/share/glaze,$(BUILD)/src/hyprland,$(HYPRLAND_GIT_ENV))
	@touch $@

# DMS builds its Qt runtime (dux-qt-runtime, a submodule of DMS) and carries
# it inside the dms binary, so it needs no runtime library from the system.
# Both come from one patched copy: patches/dms, then patches/dux-qt-runtime
# in its dux-qt-runtime directory.
DMS_SRC := $(BUILD)/src/dms
DMS_VERSION = $(patsubst v%,%,$(or $(call component_field,dms,2),unknown))
DMS_COMMIT = $(or $(call component_field,dms,3),unknown)

$(call done,dms):
	$(call patched_copy,dms,dms)
	$(call apply_patches,$(DMS_SRC)/dux-qt-runtime,dux-qt-runtime)
	CXXFLAGS="$(CXXFLAGS) -pthread" $(MAKE) -C $(DMS_SRC)/core QTRUNTIME=1 \
		QTRUNTIME_SRC=$(DMS_SRC)/dux-qt-runtime QTRUNTIME_BUILD=$(BUILD)/dux-qt-runtime sync-shell qtruntime
	cd $(DMS_SRC)/core && $(GO) build -trimpath -buildmode=pie -buildvcs=false -tags 'distro_binary withshell withqtruntime' \
		-ldflags '-s -w -X main.Version=$(DMS_VERSION) -X main.commit=$(DMS_COMMIT)' \
		-o $(BUILD)/dms/dms ./cmd/dms
	mkdir -p $(call staged,dms)/bin $(call staged,dms)/share/applications $(call staged,dms)/share/icons/hicolor/scalable/apps
	install -m755 $(BUILD)/dms/dms $(call staged,dms)/bin/dms
	install -m644 $(DMS_SRC)/assets/dms-open.desktop $(DMS_SRC)/assets/dev.duxlabs.shell.desktop \
		$(DMS_SRC)/assets/dev.duxlabs.shell.notepad.desktop $(call staged,dms)/share/applications/
	install -m644 $(DMS_SRC)/assets/dev.duxlabs.shell.svg $(call staged,dms)/share/icons/hicolor/scalable/apps/
	@touch $@

# DMS plugins as "id:directory" (two come from repositories holding several
# plugins; gestureNavigation is HyperDE's own and lives here). They share one
# prefix, dms-plugins, and go to its share/dms-plugins, which the session hands
# DMS as DMS_SYSTEM_PLUGIN_DIR (patches/dms/0009).
DMS_PLUGINS := \
	dankKDEConnect:dms-plugins/avengemedia/DankKDEConnect \
	gestureNavigation:dms-plugins/gestureNavigation \
	inlineKeyboard:dms-plugins/inlineKeyboard \
	keyboardShortcuts:dms-plugins/keyboardShortcuts \
	orbitBluetooth:dms-plugins/orbitBluetooth \
	quickCapture:dms-plugins/hthienloc/quickCapture

$(call done,dms-plugins):
	for entry in $(DMS_PLUGINS); do \
		id=$${entry%%:*}; dir=$${entry#*:}; dest=$(call staged,dms-plugins)/share/dms-plugins/$$id; \
		if [ ! -f $$dir/plugin.json ]; then echo "$$dir has no plugin.json" >&2; exit 1; fi; \
		rm -rf $$dest && mkdir -p $$dest && (cd $$dir && tar -cf - --exclude=.git .) | (cd $$dest && tar -xf -) || exit 1; \
		for p in $(CURDIR)/patches/$$dir/*.patch; do \
			[ -e "$$p" ] || continue; \
			patch -s -p1 -V none -d $$dest < "$$p" || { echo "$$p does not apply" >&2; exit 1; }; \
		done; \
	done
	@touch $@

# Built from a clean copy too, but never patched: mpvbackground is HyperDE's
# own component, and changes to it go into its repository. Its vendored crates
# and Cargo settings (cbuild vendors them into the submodule) come along, a
# local target directory not.
MPV_SRC := $(BUILD)/src/mpvbackground
MPV_TARGET := $(MPV_SRC)/target/$(if $(CARGO_BUILD_TARGET),$(CARGO_BUILD_TARGET)/)release

$(call done,mpvbackground):
	$(call clean_copy,mpvbackground,mpvbackground,target)
	cd $(MPV_SRC) && $(CARGO) build --release --locked $(CARGO_FLAGS)
	mkdir -p $(call staged,mpvbackground)/bin $(call staged,mpvbackground)/share/applications
	install -m755 $(MPV_TARGET)/mpvbackground $(MPV_TARGET)/mpvbackground-daemon $(call staged,mpvbackground)/bin/
	install -m644 $(MPV_SRC)/data/io.github.jocker3201.MpvBackground.desktop $(call staged,mpvbackground)/share/applications/
	@touch $@

# The license texts per component prefix (the fonts DMS carries, the
# plugins), as <prefix>/share/licenses/<directory of the file>/<file>.
FONTS := dms/dux-qml-common/DCommon/assets/fonts
LICENSES_hyprutils := hyprutils/LICENSE
LICENSES_hyprlang := hyprlang/LICENSE
LICENSES_hyprcursor := hyprcursor/LICENSE
LICENSES_hyprgraphics := hyprgraphics/LICENSE
LICENSES_aquamarine := aquamarine/LICENSE
LICENSES_hyprwire := hyprwire/LICENSE
LICENSES_hyprland := hyprland/LICENSE
LICENSES_dms := dms/LICENSE dms/dux-qt-runtime/LICENSE dms/dux-qml-common/LICENSE \
	$(FONTS)/material-design-icons/LICENSE $(FONTS)/nerd-fonts/LICENSE $(FONTS)/dm-serif-display/OFL.txt \
	$(FONTS)/gochi-hand/OFL.txt $(FONTS)/google-sans-flex/OFL.txt $(FONTS)/notable/OFL.txt
LICENSES_dms-plugins := dms-plugins/orbitBluetooth/LICENSE dms-plugins/avengemedia/LICENSE dms-plugins/hthienloc/LICENSE \
	dms-plugins/keyboardShortcuts/LICENSE dms-plugins/inlineKeyboard/LICENSE dms-plugins/gestureNavigation/LICENSE \
	dms-plugins/gestureNavigation/LICENSE-APACHE
LICENSES_mpvbackground := mpvbackground/LICENSE
PREFIXES := $(LIBS) hyprland dms dms-plugins mpvbackground

# HyperDE's own prefix: the launcher, the component list, the example
# settings and the configuration it hands out (config/: defaults per
# component, see README.md).
HYPERDE_DIR := $(call prefix,hyperde)

install: all
	@outside=$$(cd $(STAGE) && find . -mindepth 1 ! -path '.$(ROOT)' ! -path '.$(ROOT)/*' | \
		while read -r p; do case ".$(ROOT)/" in "$$p/"*) ;; *) echo "$$p" ;; esac; done); \
	if [ -n "$$outside" ]; then echo "installed outside $(ROOT):" $$outside >&2; exit 1; fi
	mkdir -p $(DESTDIR)$(ROOT)
	cp -a $(STAGE)$(ROOT)/. $(DESTDIR)$(ROOT)/
	# Headers, pkg-config, CMake and static files only served the build;
	# Hyprland's own session entry would show up as a second session.
	for c in $(PREFIXES); do \
		d=$(DESTDIR)$(ROOT)/$$c; \
		rm -rf $$d/include $$d/lib/pkgconfig $$d/share/pkgconfig $$d/lib/cmake $$d/share/cmake $$d/share/wayland-sessions; \
		if [ -d $$d/lib ]; then find $$d/lib -name '*.a' -delete; fi; \
	done
	$(foreach c,$(PREFIXES),for f in $(LICENSES_$(c)); do \
		d=$(DESTDIR)$(call prefix,$(c))/share/licenses/$$(basename $$(dirname $$f)); \
		mkdir -p $$d && install -m644 $$f $$d/ || exit 1; \
	done;)
	mkdir -p $(DESTDIR)$(HYPERDE_DIR)/bin $(DESTDIR)$(HYPERDE_DIR)/share/hyperde \
		$(DESTDIR)$(HYPERDE_DIR)/share/licenses/hyperde $(DESTDIR)$(BINDIR) $(DESTDIR)$(DATADIR)/wayland-sessions \
		$(DESTDIR)$(UDEVRULESDIR)
	install -m644 LICENSE $(DESTDIR)$(HYPERDE_DIR)/share/licenses/hyperde/LICENSE
	if [ -f $(COMPONENTS) ]; then \
		awk '{ printf "%s %s (%s)\n", $$1, $$2, substr($$3, 1, 10) }' $(COMPONENTS) > $(DESTDIR)$(HYPERDE_DIR)/share/hyperde/components; \
	fi
	install -m755 hyperde $(DESTDIR)$(HYPERDE_DIR)/bin/hyperde
	ln -sf $$($(PYTHON) -c 'import os, sys; print(os.path.relpath(sys.argv[1], sys.argv[2]))' $(HYPERDE_DIR)/bin/hyperde $(BINDIR)) $(DESTDIR)$(BINDIR)/hyperde
	install -m644 config.example.toml $(DESTDIR)$(HYPERDE_DIR)/share/hyperde/config.example.toml
	rm -rf $(DESTDIR)$(HYPERDE_DIR)/share/hyperde/config
	cp -R config $(DESTDIR)$(HYPERDE_DIR)/share/hyperde/config
	install -m644 hyperde.desktop $(DESTDIR)$(DATADIR)/wayland-sessions/hyperde.desktop
	install -m644 udev/70-hyperde-uinput.rules $(DESTDIR)$(UDEVRULESDIR)/70-hyperde-uinput.rules

check:
	$(PYTHON) -m unittest discover -s tests

# Name, `git describe` and commit of every submodule, nested ones included;
# the old list stays if git cannot tell (an unpacked tarball).
components:
	git submodule --quiet foreach --recursive \
		'printf "%s %s %s\n" "$${sm_path##*/}" "$$(git describe --tags --always 2>/dev/null)" "$$(git rev-parse HEAD)"' \
		> $(COMPONENTS).new && mv -f $(COMPONENTS).new $(COMPONENTS) || { rm -f $(COMPONENTS).new; exit 1; }

# The tarball holds this tree and the tracked files of every submodule.
DIST := hyperde-$(VERSION)
dist: components
	rm -rf $(BUILD)/dist
	mkdir -p $(BUILD)/dist
	ln -s $(CURDIR) $(BUILD)/dist/$(DIST)
	{ git -c core.quotePath=false ls-files --recurse-submodules; \
	  printf '%s\n' Makefile hyperde hyperde.desktop config.example.toml README.md LICENSE .gitignore $(COMPONENTS); \
	  find config patches tests udev -type f ! -path '*/__pycache__/*'; } | sort -u | sed 's|^|$(DIST)/|' > $(BUILD)/dist/files
	cd $(BUILD)/dist && tar -czf ../$(DIST).tar.gz -T files
	rm -rf $(BUILD)/dist
	@echo "$(BUILD)/$(DIST).tar.gz"

clean:
	rm -rf $(BUILD) mpvbackground/target
