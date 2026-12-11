"""Reads the logs of a UI crawl and turns them into a report.

run.py calls this. It needs neither the game nor Docker.
"""

import dataclasses
import html
import json
import os
import re

MARKER = "@@CRAWL "
# Our own plugins, as they are named in the mods folder.
HARNESS = ("aaa_ui_crawl.py", "zzz_ui_crawl_canary.py")
CANARY_MESSAGE = "ui-crawl canary"

TRACEBACK = "Traceback (most recent call last):"
CHAINED = (
    "During handling of the above exception, another exception occurred:",
    "The above exception was the direct cause of the following exception:",
)
# A syntax error's frame has no ", in <function>".
FRAME = re.compile(r'\s+File "([^"]+)", line (\d+)(?:, in (\S+))?')
# How the game starts its own log lines: "4.458 WARNING root: ...".
LOG_LINE = re.compile(r"\d+\.\d+ [A-Z]+ ")


@dataclasses.dataclass
class Error:
    kind: str  # "traceback", "not_loaded", "crash" or "hang"
    plugin: str | None  # the blamed file, such as "updown.py"
    exc: str
    location: str
    message: str
    count: int
    point: str  # what the crawler did last, the same in every run
    where: str  # the same for people
    others: list[str]  # other plugins in the same traceback
    log: str


@dataclasses.dataclass
class Run:
    name: str
    plugins: set[str]
    specs: int = 0
    active: int = 0
    clicks: int = 0
    windows: int = 0
    seconds: float = 0.0
    finished: bool = False
    points: set[str] = dataclasses.field(default_factory=set)
    not_reached: list[str] = dataclasses.field(default_factory=list)
    crawler_errors: int = 0
    menu_missing: bool = False
    canary_seen: bool = False
    errors: list[Error] = dataclasses.field(default_factory=list)


def _parse_marker(line):
    if MARKER not in line:
        return None
    try:
        marker = json.loads(line.split(MARKER, 1)[1])
    except ValueError:  # cut off by a crash
        return None
    return marker if isinstance(marker, dict) and "k" in marker else None


def _in_traceback(line):
    """Whether a line belongs to a traceback's frames or only got in between them.

    Other threads log at the same time, so their lines can land anywhere.
    """
    return (not line or line.startswith(" ") or line.startswith(MARKER)
            or LOG_LINE.match(line) is not None)


def _parse_traceback(lines, start):
    """Parse the traceback whose header is at `start`.

    Returns (frames, exception line, index after it). Chained exceptions count as
    one traceback, so frames holds those of every part, and the exception is the
    last one.
    """
    frames, i = [], start
    while True:
        i += 1
        while i < len(lines) and _in_traceback(lines[i]):
            match = FRAME.match(lines[i])
            if match:
                frames.append(match.groups())
            i += 1
        exception = lines[i] if i < len(lines) else "unknown"
        # A message can have several lines, so look a little further for a chain.
        chained = None
        for j in range(i + 1, min(i + 30, len(lines))):
            if lines[j] == TRACEBACK:
                break
            if lines[j] in CHAINED:
                chained = next((k for k in range(j + 1, min(j + 4, len(lines)))
                                if lines[k] == TRACEBACK), None)
                break
        if chained is None:
            return frames, exception, i + 1
        i = chained


def _plugin_of(path, plugins):
    name = os.path.basename(path)
    return name if "/mods/" in path and name in plugins else None


class _Reader:
    def __init__(self, run):
        self.run = run
        self.errors = {}
        self.windows = set()
        self.last = None  # the last marker that did something

    def point(self):
        if self.last is None:
            return "startup"
        if self.last["k"] in ("click", "replay"):
            return f"click:{self.last.get('id')}"
        return f"{self.last['k']}:{self.last.get('s')}"

    def where(self):
        if self.last is None:
            return "startup"
        if self.last["k"] in ("click", "replay"):
            return (f"{self.last.get('s')} > click {self.last.get('lab', '')!r}"
                    f" ({self.last.get('o')})")
        return f"{self.last.get('s')} ({self.last['k']})"

    def add(self, kind, plugin, exc, location, message, others, log):
        key = (exc, location)
        if key in self.errors:
            self.errors[key].count += 1
            return
        self.errors[key] = Error(
            kind, plugin, exc, location, message[:200], 1, self.point(), self.where(),
            others, log)

    def add_marker(self, marker, log):
        run, kind = self.run, marker["k"]
        if kind == "start":
            run.specs, run.active = marker.get("specs", 0), marker.get("active", 0)
        elif kind == "not_loaded":
            plugin = str(marker.get("p", "")).split(".")[0] + ".py"
            if not any(error.plugin == plugin for error in self.errors.values()):
                self.add("not_loaded", plugin, "not_loaded", str(marker.get("p")),
                         "The plugin did not load", [], log)
        elif kind in ("click", "replay", "open", "reset"):
            self.last = marker
            run.points.add(self.point())
            run.clicks += kind == "click"
        elif kind == "window":
            self.windows.add(marker.get("sig"))
        elif kind == "scene_cap":
            run.not_reached.append(str(marker.get("s")))
        elif kind == "no_menu":
            run.menu_missing = True
        elif kind == "crawler_error":
            run.crawler_errors += 1
        elif kind == "done":
            run.not_reached += [str(scene) for scene in marker.get("left", [])]

    def add_traceback(self, frames, exception, log):
        if CANARY_MESSAGE in exception:
            self.run.canary_seen = True
            return
        blamed = [(frame, plugin) for frame in frames
                  if (plugin := _plugin_of(frame[0], self.run.plugins))]
        if blamed:
            frame, plugin = blamed[-1]
        else:
            frame, plugin = (frames[-1] if frames else ("unknown", "0", None)), None
        location = f"{os.path.basename(frame[0])}:{frame[1]}"
        if frame[2]:
            location += f" {frame[2]}"
        exc = re.split(r"[:\s]", exception, maxsplit=1)[0].split(".")[-1]
        others = sorted({name for _frame, name in blamed} - {plugin})
        self.add("traceback", plugin, exc, location, exception, others, log)

    def read(self, path):
        self.last = None
        self.run.points.add("startup")
        # Not splitlines(): it also splits on characters that messages can contain.
        lines = path.read_text(errors="replace").split("\n")
        i = 0
        while i < len(lines):
            log = f"{path.name}:{i + 1}"
            if lines[i] == TRACEBACK:
                start = i
                frames, exception, i = _parse_traceback(lines, i)
                self.add_traceback(frames, exception, log)
                for line in lines[start:i]:
                    marker = _parse_marker(line)
                    if marker:
                        self.add_marker(marker, log)
                continue
            marker = _parse_marker(lines[i])
            if marker:
                self.add_marker(marker, log)
            i += 1
        return len(lines)

    def add_death(self, kind, launch, line_count):
        origin = str((self.last or {}).get("o", "")).split(":")[0]
        plugin = origin if origin in self.run.plugins else None
        message = ("The game crashed" if kind == "crash" else "The game stopped responding")
        self.add(kind, plugin, kind, self.point(), message, [], f"{launch['log']}:{line_count}")


def load_run(run_dir):
    """Read a run folder that run.supervise() has written."""
    plugins = {path.name for path in (run_dir / "box/cfg/mods").glob("*.py")} - set(HARNESS)
    run = Run(run_dir.name, plugins)
    reader = _Reader(run)
    launches = json.loads((run_dir / "launches.json").read_text())
    for launch in launches:
        line_count = reader.read(run_dir / launch["log"])
        run.seconds += launch["seconds"]
        if launch["outcome"] in ("crashed", "hung"):
            reader.add_death({"crashed": "crash", "hung": "hang"}[launch["outcome"]],
                             launch, line_count)
    run.finished = bool(launches) and launches[-1]["outcome"] == "finished"
    run.windows = len(reader.windows)
    run.errors = list(reader.errors.values())
    return run


SECTIONS = {
    "together": "Only with other plugins",
    "not_reproduced": "Not reproduced alone",
    "own": "Broken on its own",
    "unattributed": "Unattributed",
    "setup": "Caused by the test setup",
}
SECTION_NOTES = {
    "together": "Alone, the plugin reached the same point without the error. The plugin"
                " named here is the one that failed, not always the one that caused it.",
    "not_reproduced": "The plugin has no such error alone, but it never reached the same"
                      " point, so the cause is unclear.",
    "own": "The same error happens with no other plugin installed.",
    "unattributed": "No plugin appears in the traceback.",
    "setup": "Expected here, because of how the test runs. See SETUP in report.py.",
}
# Errors that come from the container, not from the plugin:
# file -> (exception names, reason).
SETUP = {
    "plugin_manager.py": (("URLError",), "needs a network connection"),
    "natpmp_upnp.py": (("URLError", "OSError", "gaierror"), "needs a network connection"),
    "quick_chat.py": (("OSError", "PermissionError"),
                      "writes to the game folder, which is read-only here"),
    "discord_richpresence.py": (("ModuleNotFoundError", "ImportError", "URLError"),
                                "downloads a package when it starts"),
}
MAX_ROWS = 100  # per section of the Markdown report


def _is_setup(error):
    return error.plugin in SETUP and error.exc in SETUP[error.plugin][0]


def _key(error):
    return (error.exc, error.location)


def _new_errors(full, baseline):
    known = {_key(error) for error in baseline.errors}
    return [error for error in full.errors if _key(error) not in known]


def blamed_plugins(full, baseline):
    """Return the plugins that need a run alone."""
    return sorted({error.plugin for error in _new_errors(full, baseline)
                   if error.plugin and not _is_setup(error)})


def _section(error, alone):
    if error.plugin is None:
        return "unattributed"
    if _is_setup(error):
        return "setup"
    run = alone.get(error.plugin)
    if run is None:
        return "not_reproduced"
    if _key(error) in {_key(other) for other in run.errors}:
        return "own"
    if run.finished and error.point in run.points:
        return "together"
    return "not_reproduced"


def classify(full, baseline, alone):
    """Sort the full run's errors into SECTIONS, by plugin."""
    sections = {key: [] for key in SECTIONS}
    for error in sorted(_new_errors(full, baseline), key=lambda e: (e.plugin or "", -e.count)):
        sections[_section(error, alone)].append(error)
    return sections


def problems(baseline, full):
    """Return the reasons why the result can't be trusted."""
    found = []
    if baseline is None or not baseline.finished:
        found.append("The run without plugins did not finish.")
    if full is None or not full.finished:
        found.append("The run with all plugins did not finish.")
    elif not full.canary_seen:
        found.append("The canary's error was not found, so other errors can be missing too.")
    return found


def _escape(text):
    """Make text from a plugin safe to show in Markdown."""
    text = "".join(c if c.isprintable() else " " for c in str(text))
    text = html.escape(text, quote=False)
    text = re.sub(r"([\\`*_{}\[\]()#+!|~])", r"\\\1", text)
    # No mentions, and no automatic links.
    return text.replace("@", "&#64;").replace("://", "&#58;//")


def _run_row(title, runs):
    return (f"| {title} | {sum(len(r.plugins) for r in runs)} | {sum(r.active for r in runs)}"
            f" | {sum(r.clicks for r in runs)} | {sum(r.windows for r in runs)}"
            f" | {sum(e.count for r in runs for e in r.errors)}"
            f" ({sum(len(r.errors) for r in runs)}) | {sum(r.seconds for r in runs):.0f}s |")


def _section_lines(key, errors):
    lines = ["", f"## {SECTIONS[key]} ({len(errors)})", ""]
    if not errors:
        return lines + ["None."]
    lines += [SECTION_NOTES[key], "",
              "| Plugin | Count | Error | Where | Before it | Also in the traceback |",
              "|---|---|---|---|---|---|"]
    for error in errors[:MAX_ROWS]:
        cells = (error.plugin or "unknown", error.count, error.message, error.location,
                 error.where, ", ".join(error.others))
        lines.append("| " + " | ".join(_escape(cell) for cell in cells) + " |")
    if len(errors) > MAX_ROWS:
        lines += ["", f"{len(errors) - MAX_ROWS} more in report.json."]
    return lines


def write_report(out, baseline, full, alone, build):
    """Write report.md and report.json. A run that didn't happen is None."""
    found = problems(baseline, full)
    sections = classify(full, baseline, alone) if full and baseline else {
        key: [] for key in SECTIONS}

    lines = [f"# UI crawl on BombSquad {build}", ""]
    if found:
        lines += ["**This result can't be trusted:**", ""]
        lines += [f"- {problem}" for problem in found] + [""]
    lines += ["| Run | Plugins | Active | Clicks | Windows | Errors (distinct) | Time |",
              "|---|---|---|---|---|---|---|"]
    if baseline:
        lines.append(_run_row("Stock game", [baseline]))
    if full:
        lines.append(_run_row("All plugins", [full]))
    if alone:
        lines.append(_run_row("One at a time", alone.values()))
    if full and full.menu_missing:
        lines += ["", "**With all plugins installed, the main menu did not open by itself.**"
                  " The crawler opened it. Look for an error at startup below."]
    for key, errors in sections.items():
        lines += _section_lines(key, errors)
    if full and (full.not_reached or full.crawler_errors):
        lines += ["", "## Not fully covered", ""]
        lines += [f"- {_escape(scene)}" for scene in full.not_reached[:MAX_ROWS]]
        if full.crawler_errors:
            lines.append(f"- The crawler itself failed {full.crawler_errors} times.")
    unfinished = [name for name, run in alone.items() if not run.finished]
    if unfinished:
        lines += ["", "Did not finish alone: " + _escape(", ".join(unfinished)) + "."]

    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text("\n".join(lines) + "\n")
    runs = [run for run in (baseline, full, *alone.values()) if run]
    (out / "report.json").write_text(json.dumps({
        "build": build,
        "problems": found,
        "sections": {key: [dataclasses.asdict(error) for error in errors]
                     for key, errors in sections.items()},
        "runs": [{**dataclasses.asdict(run), "plugins": sorted(run.plugins),
                  "points": len(run.points)} for run in runs],
    }, indent=1))
