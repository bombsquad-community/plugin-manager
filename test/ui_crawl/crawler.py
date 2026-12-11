# ba_meta require api 9
"""Opens every window it can reach and activates everything clickable in it.

This runs inside the game. test/ui_crawl/run.py installs it as the first plugin to
load, and report.py reads the marker lines it writes to the log.

Errors raised by a widget's callback never get here, because the engine logs them
itself. So nothing here looks for errors; it only records what was clicked when.
"""

import functools
import json
import os
import re
import sys
import time
import traceback
import urllib.error
import urllib.request

import _babase
import _bauiv1
import babase
import bauiv1

# Reading widgets with these works in every build. Clicking with the same module
# doesn't, it needs a developer build.
from bauiv1 import _automation

with open(os.environ["UI_CRAWL_CONFIG"], encoding="utf-8") as _file:
    CONFIG = json.load(_file)
CANARY = "zzz_ui_crawl_canary.Canary"

# Limits that keep long lists from using up the whole run.
MAX_PER_ORIGIN = 15  # widgets without a label, per window and source line
MAX_LABELLED = 60  # widgets with a label, per window
MAX_PER_SCENE = 300

MENU_WAIT = 30  # seconds

BACK = bauiv1.charstr(bauiv1.SpecialChar.BACK)
CLOSING_LABELS = ("back", "close", "cancel", "done", "ok", BACK)
CLOSING_IDS = ("|back", "cancel", "close")


def mark(kind, **fields):
    line = json.dumps({"k": kind, "t": round(time.monotonic(), 2), **fields})
    sys.stderr.write(f"@@CRAWL {line}\n")
    sys.stderr.flush()


def save(**entry):
    with open(CONFIG["state"], "a", encoding="utf-8") as file:
        file.write(json.dumps(entry) + "\n")


# --- Preparing the game. This runs before any other plugin is loaded. ---


def _block(name):
    def blocked(*_args, **_kwargs):
        mark("blocked", what=name)
    return blocked


def block_calls():
    """Make the calls that would end the run or leave the game do nothing."""
    for module in (babase, _babase, bauiv1, _bauiv1):
        for name in ("quit", "open_url", "open_file_externally",
                     "overlay_web_browser_open_url"):
            if hasattr(module, name):
                setattr(module, name, _block(name))


class _FileResponse:
    """Just enough of an HTTP response for urlopen()'s callers."""

    def __init__(self, path):
        self._file = open(path, "rb")
        self.status = 200
        self.headers = {"Content-Length": str(os.path.getsize(path))}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def __iter__(self):
        return iter(self._file)

    def getcode(self):
        return self.status

    def read(self, *args):
        return self._file.read(*args)

    def close(self):
        self._file.close()


def _repo_file(url):
    """Return the local copy of a file of this repo, or None."""
    match = re.match(
        r"https://(?:raw\.githubusercontent|github)\.com/bombsquad-community/plugin-manager/"
        r"(?:raw/|blob/)?[^/]+/([^?#]+)", url)
    if match is None:
        return None
    root = os.path.realpath(CONFIG["src"])
    path = os.path.realpath(os.path.join(root, match[1]))
    return path if path.startswith(root + os.sep) and os.path.isfile(path) else None


def serve_repo_from_disk():
    """Answer requests for this repo's files, so the manager has its list offline."""
    def urlopen(request, *_args, **_kwargs):
        path = _repo_file(request if isinstance(request, str) else request.full_url)
        if path is None:
            raise urllib.error.URLError("the UI crawl has no network")
        return _FileResponse(path)
    urllib.request.urlopen = urlopen


# Windows created without a parent: popups that the main window doesn't know about.
_loose_roots = []
# id(widget) -> "file.py:line" for containers. Wrapping containerwidget() makes our
# own line the origin that the engine records.
_container_origins = {}


def track_containers():
    original = bauiv1.containerwidget

    @functools.wraps(original)
    def containerwidget(*args, **kwargs):
        widget = original(*args, **kwargs)
        if kwargs.get("edit") is None:
            frame = sys._getframe(1)
            file = os.path.basename(frame.f_code.co_filename)
            _container_origins[id(widget)] = f"{file}:{frame.f_lineno}"
            if kwargs.get("parent") is None:
                _loose_roots.append(widget)
        return widget
    bauiv1.containerwidget = containerwidget


def turn_off_auto_update():
    """Stop the plugin manager from downloading the plugins over our copies."""
    manager = babase.app.config.setdefault("Community Plugin Manager", {})
    settings = manager.setdefault("Settings", {})
    settings["Auto Update Plugins"] = False
    settings["Auto Update Plugin Manager"] = False


block_calls()
serve_repo_from_disk()
track_containers()
turn_off_auto_update()


# --- Reading the UI ---


def is_live(widget):
    return widget.exists() and not widget.transitioning_out


def origin_of(widget):
    origin = _automation._origin(widget)
    if origin.startswith(__name__):
        return _container_origins.get(id(widget), origin)
    return origin


def overlays():
    stack = bauiv1.get_special_widget("overlay_stack")
    return [widget for widget in stack.get_children() if is_live(widget)]


def top_window():
    """Return (root widget, signature) of the window that is in front."""
    _loose_roots[:] = [widget for widget in _loose_roots if is_live(widget)]
    window = bauiv1.app.ui_v1.get_main_window()
    main_root = window.get_root_widget() if window is not None else None
    popups = [widget for widget in _loose_roots if widget is not main_root]
    popups = popups or [widget for widget in overlays() if widget is not main_root]
    if popups:
        return popups[-1], f"popup@{origin_of(popups[-1])}"
    if main_root is not None and is_live(main_root):
        return main_root, f"{type(window).__name__}@{origin_of(main_root)}"
    return None, "none"


class Choice:
    """A clickable widget."""

    def __init__(self, widget, signature, number, kind, label):
        self.widget = widget
        self.origin = origin_of(widget)
        self.label = label
        self.base = f"{signature}>{kind}|{self.origin}|{label}"
        self.id = f"{self.base}|{number}"
        # Widgets that share a limit. Plugins that wrap buttonwidget() give every
        # button the same origin, so labelled ones are limited per window instead.
        self.group = (signature, "" if label else self.origin)
        self.limit = MAX_LABELLED if label else MAX_PER_ORIGIN
        widget_id = _automation._widget_id(widget).lower()
        self.closes = (label.strip().lower() in CLOSING_LABELS
                       or any(part in widget_id for part in CLOSING_IDS))


def choices_in(root, signature):
    """Return the window's clickable widgets in order of creation."""
    found, numbers, todo = [], {}, [root]
    while todo:
        widget = todo.pop()
        if widget is not root and not is_live(widget):
            continue
        kind = widget.get_widget_type()
        if kind in ("button", "checkbox") or (kind == "text" and widget.selectable):
            label = _automation._label_text(widget)[:40]
            base = (kind, origin_of(widget), label)
            numbers[base] = numbers.get(base, 0) + 1
            found.append(Choice(widget, signature, numbers[base], kind, label))
        todo.extend(reversed(widget.get_children()))
    return found


# --- Starting points ---


def open_toolbar(name):
    bauiv1.get_special_widget(name).activate()


def open_plugin_manager():
    module = sys.modules["plugin_manager"]
    bauiv1.app.ui_v1.get_main_window().main_window_replace(module.PluginManagerWindow)


def open_settings(plugin):
    plugin.show_settings_ui(bauiv1.get_special_widget("settings_button"))


def open_party_window():
    bauiv1.app.classic.party_icon_activate((0, 0))


def open_ingame_menu():
    import bascenev1
    config = babase.app.config
    config["Free-for-All Playlists"] = {"ui_crawl": [{
        "type": "bascenev1lib.game.deathmatch.DeathMatchGame",
        "settings": {"Kills to Win Per Player": 10, "Time Limit": 0, "Respawn Times": 1.0,
                     "Epic Mode": False, "map": "Doom Shroom"},
    }]}
    config["Free-for-All Playlist Selection"] = "ui_crawl"
    bauiv1.app.ui_v1.clear_main_window()
    bascenev1.new_host_session(bascenev1.FreeForAllSession)
    babase.apptimer(3.0, bauiv1.app.classic.request_main_ui)


# Seconds to wait after opening, where the default is too short.
OPEN_DELAYS = {"plugin_manager": 1.5, "ingame_menu": 4.5}


def starting_points():
    """Return {name: function that opens it}, in the order to visit them."""
    points = {"main_menu": lambda: None}
    for name in _automation._SPECIAL_WIDGET_NAMES:
        if name not in ("overlay_stack", "back_button"):
            points[f"toolbar:{name}"] = functools.partial(open_toolbar, name)
    if "plugin_manager" in sys.modules:
        points["plugin_manager"] = open_plugin_manager
    for path, spec in sorted(babase.app.plugins.plugin_specs.items()):
        if spec.plugin is None or path.startswith(__name__):
            continue
        try:
            has_settings = spec.plugin.has_settings_ui()
        except Exception:
            traceback.print_exc()
            continue
        if has_settings:
            points[f"settings:{path}"] = functools.partial(open_settings, spec.plugin)
    points["party_window"] = open_party_window
    points["ingame_menu"] = open_ingame_menu
    # First, so that it isn't skipped when time runs out.
    canary = f"settings:{CANARY}"
    if canary in points:
        points = {canary: points[canary], **points}
    return points


def reset_ui():
    """Go back to a fresh main menu. Returns the seconds to wait for it."""
    import bascenev1
    from bascenev1lib.mainmenu import MainMenuSession
    from bauiv1lib.mainmenu import MainMenuWindow
    ui = bauiv1.app.ui_v1
    for widget in _loose_roots + overlays():
        if widget.exists():
            widget.delete()
    _loose_roots.clear()
    delay = 0.5
    if not isinstance(bascenev1.get_foreground_host_session(), MainMenuSession):
        ui.clear_main_window()
        bascenev1.new_host_session(MainMenuSession)
        delay = 3.0
    window = ui.get_main_window()
    if window is not None and window.get_root_widget().exists():
        window.get_root_widget().delete()
    ui.set_main_window(MainMenuWindow(transition=None), from_window=False, is_top_level=True,
                       back_state=None, suppress_warning=True)
    return delay


# --- Crawling ---


class Crawl:
    def __init__(self):
        self.clicked = set()
        self.skipped_scenes = set()
        self.group_counts = {}
        self.total = 0
        self.scenes = {}
        self.scene = None
        self.scene_clicks = 0
        self.last_signature = None
        # Click ids that lead from the start of the scene to the current window.
        self.route = []
        # Routes to windows that still have unused widgets.
        self.pending = []
        self.replay = []
        self.load_state()

    def load_state(self):
        """Read what earlier launches did, if the game crashed."""
        if not os.path.exists(CONFIG["state"]):
            return
        entry = {}
        with open(CONFIG["state"], encoding="utf-8") as file:
            for line in file:
                entry = json.loads(line)
                if "click" in entry:
                    self.clicked.add(entry["click"])
                elif "done" in entry:
                    self.skipped_scenes.add(entry["done"])
        if "open" in entry:  # it crashed while opening this one
            self.skipped_scenes.add(entry["open"])

    def start(self):
        plugins = babase.app.plugins
        for path, spec in sorted(plugins.plugin_specs.items()):
            if spec.plugin is None:
                mark("not_loaded", p=path)
        self.scenes = {name: function for name, function in starting_points().items()
                       if name not in self.skipped_scenes}
        ours = sum(path.startswith(__name__) or path == CANARY for path in plugins.plugin_specs)
        mark("start", specs=len(plugins.plugin_specs) - ours,
             active=len(plugins.active_plugins) - ours, scenes=len(self.scenes))
        self.next_scene()

    def later(self, delay, function):
        def run():
            try:
                function()
            except Exception:
                mark("crawler_error", e=traceback.format_exc()[-1500:])
                babase.apptimer(1.0, self.next_scene)
        babase.apptimer(delay, run)

    def next_scene(self):
        if self.scene is not None:
            save(done=self.scene)
            mark("scene_done", s=self.scene, clicks=self.scene_clicks)
        self.scene = None
        self.scene_clicks = 0
        self.route, self.pending = [], []
        if not self.scenes or time.time() > CONFIG["deadline"]:
            mark("done", clicks=self.total, left=list(self.scenes))
            babase.apptimer(1.0, lambda: os._exit(0))
            return
        self.scene = next(iter(self.scenes))
        self.open_function = self.scenes.pop(self.scene)
        save(open=self.scene)
        self.open_scene(self.step)

    def open_scene(self, then):
        def open_it():
            mark("open", s=self.scene)
            try:
                self.open_function()
            except Exception:
                traceback.print_exc()  # the plugin's error, not ours
                sys.stderr.flush()
            self.later(OPEN_DELAYS.get(self.scene, 0.6), then)
        mark("reset", s=self.scene)
        self.later(reset_ui(), open_it)

    def unused(self, root, signature):
        """Return what is left to click here, with the buttons that close it last."""
        left = [choice for choice in choices_in(root, signature)
                if choice.id not in self.clicked
                and self.group_counts.get(choice.group, 0) < choice.limit]
        return sorted(left, key=lambda choice: choice.closes)

    def click(self, choice, replay=False):
        self.total += 1
        self.scene_clicks += 1
        if not replay:
            self.clicked.add(choice.id)
            self.group_counts[choice.group] = self.group_counts.get(choice.group, 0) + 1
            save(click=choice.id)
        mark("replay" if replay else "click", s=self.scene, id=choice.id, o=choice.origin,
             lab=choice.label)
        choice.widget.activate()

    def step(self):
        root, signature = top_window()
        if signature != self.last_signature:
            mark("window", sig=signature)
            self.last_signature = signature
        if self.scene_clicks >= MAX_PER_SCENE or time.time() > CONFIG["deadline"]:
            mark("scene_cap", s=self.scene)
            self.next_scene()
            return
        choices = self.unused(root, signature) if root is not None else []
        if not choices:
            if self.pending:
                self.replay = self.pending.pop()
                self.route = []
                self.open_scene(self.replay_step)
            else:
                self.next_scene()
            return
        # The click may leave this window. Remember the way back if more is left.
        if len(choices) > 1:
            if self.route not in self.pending:
                self.pending.append(list(self.route))
        elif self.route in self.pending:
            self.pending.remove(self.route)
        choice = choices[0]
        self.click(choice)

        def after():
            if top_window()[1] != signature:
                self.route = self.route + [choice.id]
            self.step()
        self.later(CONFIG["delay"], after)

    def replay_step(self):
        """Repeat the clicks that led to a window, then carry on there."""
        if self.replay:
            wanted = self.replay.pop(0)
            root, signature = top_window()
            for choice in choices_in(root, signature) if root is not None else []:
                if choice.id == wanted:
                    self.route.append(wanted)
                    self.click(choice, replay=True)
                    self.later(CONFIG["delay"], self.replay_step)
                    return
        self.step()


# ba_meta export babase.Plugin
class UICrawler(babase.Plugin):
    def on_app_running(self):
        mark("loaded")
        self.crawl = Crawl()
        self.waited = 0
        self.wait_for_menu()

    def wait_for_menu(self):
        if bauiv1.app.ui_v1.get_main_window() is None and self.waited < MENU_WAIT:
            self.waited += 1
            babase.apptimer(1.0, self.wait_for_menu)
            return
        if bauiv1.app.ui_v1.get_main_window() is None:
            # A plugin broke the main menu. reset_ui() opens it without its activity.
            mark("no_menu")
        # Plugins often finish their own setup a little after the menu shows.
        self.crawl.later(4.0, self.crawl.start)
