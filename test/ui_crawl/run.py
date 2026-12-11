"""Runs the game with the catalog's plugins and crawls its UI for errors.

    python test/ui_crawl/run.py pull     # download the game's Docker image
    python test/ui_crawl/run.py fill     # download the game's assets, once
    python test/ui_crawl/run.py crawl    # do every run and write the report

The image is set in .github/workflows/ui-crawl.yml. To run this locally, pass it with
--image or the UI_CRAWL_IMAGE environment variable.

Plugins are third-party code, so the game runs in a container with no network and
no access to anything but its own run folder. Don't loosen docker_command(), and
don't use the engine's docker-compose.yml: it runs the container as privileged.

Text from plugins or game logs must never be printed here. GitHub reads workflow
commands such as `::error::` from a step's output.
"""

import argparse
import concurrent.futures
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

import report

# Time limits in seconds, and how many plugins to run alone at once.
FULL_RUN = 25 * 60
SHORT_RUN = 7 * 60
PARALLEL = 4
REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
MARKER = report.MARKER.encode()
DONE_MARKER = MARKER + b'{"k": "done"'

GAME_ENV = {
    "HOME": "/crawl/home",
    "UI_CRAWL_CONFIG": "/crawl/crawl.json",
    # No display, no sound, no GPU.
    "SDL_VIDEODRIVER": "offscreen",
    "SDL_AUDIODRIVER": "dummy",
    "ALSOFT_DRIVERS": "null",
    "LIBGL_ALWAYS_SOFTWARE": "1",
    # Frames are drawn by the CPU and nobody looks at them.
    "BA_WINDOW_SIZE": "480x270",
    "PYTHONUNBUFFERED": "1",
}

# Passed to the game with -e. It replaces the default launch intent, so it has to
# ask for the main menu itself.
MENU_SCRIPT = """
import babase, bauiv1
def wait():
    if bauiv1.app.ui_v1.get_main_window() is None:
        babase.apptimer(1.0, wait)
    else:
        print('@@CRAWL {"k": "done"}', flush=True)
        babase.apptimer(5.0, lambda: babase.quit(confirm=False))
babase.app.set_intent(babase.AppIntentDefault())
babase.apptimer(1.0, wait)
"""


def build_of(image):
    """Return the game version from an image's tag, such as "1.8.10"."""
    tag = image.split("@")[0].rsplit("/", 1)[-1].partition(":")[2]
    version = re.search(r"v(\d+(?:\.\d+)+)", tag)
    return version[1] if version else tag or image


def assets_dir(work, image):
    """Return the folder of an image's assets, given the name of our copy of it."""
    return work / "assets-cache" / image.rsplit(":", 1)[-1]


def local_tag(image):
    """Return the name of our copy of an image, see prepare_image()."""
    return "ui-crawl-game:" + hashlib.sha256(image.encode()).hexdigest()[:12]


def prepare_image(image):
    """Pull the image and build a copy of it that a normal user can run.

    The published image expects to run as root: /home/ubuntu is closed to other
    users, and some of the game's built-in assets are readable by root only. The
    game then stops with an AssetResolveError.
    """
    dockerfile = f"FROM {image}\nRUN chmod -R a+rX /home/ubuntu\n"
    subprocess.run(["docker", "build", "--quiet", "--tag", local_tag(image), "-"],
                   input=dockerfile.encode(), check=True)


def docker_command(image, name, run_dir, src, assets, network, game_args=()):
    """Return the command that starts the game in a locked-down container.

    Without `assets`, the game's cache is writable so that it can be filled.

    Only the run folder's "box" is shared. The logs stay out of it: a plugin could
    replace one with a link, and we would then write somewhere else.
    """
    command = [
        "docker", "run", "--rm", "--init", "--name", name,
        "--read-only", "--tmpfs", "/tmp",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--user", f"{os.getuid()}:{os.getgid()}",
        "--memory", "4g", "--pids-limit", "512",
        # --mount fails if the source is missing; -v would create it as root.
        "--mount", f"type=bind,source={run_dir / 'box'},target=/crawl",
        "--mount", f"type=bind,source={src},target=/src,readonly",
    ]
    if not network:
        command += ["--network", "none"]
    if assets is not None:
        command += ["--mount", f"type=bind,source={assets},target=/crawl/cache/assets,readonly"]
    for key, value in GAME_ENV.items():
        command += ["--env", f"{key}={value}"]
    return command + [image, "./ballisticakit", "-C", "/crawl/cfg", "-a", "/crawl/cache",
                      *game_args]


def _size(path):
    return path.stat().st_size if path.exists() else 0


def _launch(command, log, deadline, hang, stop):
    """Run the command once. Returns (outcome, return code).

    Only the crawler's own lines count as a sign of life: when a plugin freezes the
    UI, the engine goes on logging warnings from its other threads.
    """
    outcome = "crashed"
    with open(log, "wb") as output:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
    try:
        active = time.monotonic()
        with open(log, "rb") as reader:
            while process.poll() is None:
                time.sleep(0.2)
                now = time.monotonic()
                if MARKER in reader.read():
                    active = now
                if now > deadline:
                    outcome = "timeout"
                    break
                if now - active > hang:
                    outcome = "hung"
                    break
    finally:
        if process.poll() is None:
            # Killing `docker run` would leave its container running.
            if stop:
                subprocess.run(stop, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               check=False)
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    pass
            if process.poll() is None:
                process.kill()
            process.wait()
    if DONE_MARKER in log.read_bytes():
        outcome = "finished"
    return outcome, process.returncode


def supervise(command, run_dir, limit, hang=70, max_launches=8, stop=None):
    """Launch the game until it finishes, and return whether it did.

    The crawler saves each click before making it, so after a crash it skips the
    click that caused it. Two launches in a row that save nothing mean that
    launching again won't help.
    """
    deadline = time.monotonic() + limit
    state = run_dir / "box/state.jsonl"
    launches, stuck = [], 0
    while len(launches) < max_launches and stuck < 2:
        saved, started = _size(state), time.monotonic()
        log = run_dir / f"log{len(launches) + 1}.txt"
        outcome, code = _launch(command, log, deadline, hang, stop)
        launches.append({"log": log.name, "outcome": outcome, "returncode": code,
                         "seconds": round(time.monotonic() - started, 1)})
        (run_dir / "launches.json").write_text(json.dumps(launches, indent=1))
        if outcome in ("finished", "timeout"):
            break
        stuck = stuck + 1 if _size(state) == saved else 0
    return launches[-1]["outcome"] == "finished"


def new_run_dir(work, name):
    """Create an empty run folder, replacing an older one."""
    run_dir = work / "runs" / name
    shutil.rmtree(run_dir, ignore_errors=True)
    for sub in ("box/cfg/mods", "box/cache/assets", "box/home"):
        (run_dir / sub).mkdir(parents=True)
    return run_dir


def catalog(src):
    """Return the files of the catalog's API 9 plugins."""
    return [path for path in sorted((src / "plugins").glob("*/*.py"))
            if re.search(r"^# ba_meta require api 9\s*$", path.read_text(), re.MULTILINE)]


def crawl(name, plugins, image, work, src, maxsecs, canary=False):
    """Crawl the UI with the given plugin files installed and return a report.Run."""
    run_dir = new_run_dir(work, name)
    assets = assets_dir(work, image) / "assets"
    shutil.copy(assets.parent / "manifest.json", run_dir / "box/cache")
    here = pathlib.Path(__file__).resolve().parent
    mods = run_dir / "box/cfg/mods"
    for plugin in plugins:
        shutil.copy(plugin, mods)
    shutil.copy(here / "crawler.py", mods / report.HARNESS[0])
    if canary:
        shutil.copy(here / "canary.py", mods / report.HARNESS[1])
    # Paths as the container sees them. The deadline holds across launches.
    (run_dir / "box/crawl.json").write_text(json.dumps({
        "state": "/crawl/state.jsonl", "src": "/src", "delay": 0.2,
        "deadline": time.time() + maxsecs}))
    container = f"ui-crawl-{name}-{os.getpid()}"
    command = docker_command(image, container, run_dir, src, assets, network=False)
    supervise(command, run_dir, limit=maxsecs + 300, stop=["docker", "kill", container])
    return report.load_run(run_dir)


def start_stock(image, work, name, network, assets=None):
    """Start the game without plugins and return (reached the main menu, run folder)."""
    run_dir = new_run_dir(work, name)
    if assets is not None:
        shutil.copy(assets.parent / "manifest.json", run_dir / "box/cache")
    container = f"ui-crawl-{name}-{os.getpid()}"
    command = docker_command(image, container, run_dir, REPO_ROOT, assets, network,
                             ["-e", MENU_SCRIPT])
    # Downloading the assets can be silent for a long time.
    finished = supervise(command, run_dir, limit=600, hang=600, max_launches=1,
                         stop=["docker", "kill", container])
    return finished, run_dir


def fill_cache(image, work):
    """Let the game download its assets, unless an earlier call already did."""
    cache = assets_dir(work, image)
    if (cache / "manifest.json").exists():
        print("assets: already downloaded")
        return
    finished, run_dir = start_stock(image, work, "fill", network=True)
    if not finished:
        raise SystemExit(f"The game did not reach its main menu, see {run_dir}/log1.txt")
    shutil.rmtree(cache, ignore_errors=True)
    cache.mkdir(parents=True)
    shutil.move(run_dir / "box/cache/assets", cache / "assets")
    shutil.move(run_dir / "box/cache/manifest.json", cache / "manifest.json")
    print("assets: downloaded")


def _print_run(run):
    """Print a run's totals. Never print its errors, see the top of this file."""
    print(f"{run.name}: {'finished' if run.finished else 'did not finish'},"
          f" {run.clicks} clicks, {run.windows} windows,"
          f" {len(run.errors)} distinct errors, {run.seconds:.0f}s", flush=True)


def crawl_all(image, work, src, build):
    """Do every run and write the report to <work>/report. Returns the exit code.

    Errors from plugins don't make it fail, only a result that can't be trusted.
    """
    def crawl_and_print(name, plugins, maxsecs, canary=False):
        result = crawl(name, plugins, image, work, src, maxsecs, canary=canary)
        _print_run(result)
        return result

    full, alone = None, {}
    baseline = crawl_and_print("baseline", [], SHORT_RUN)
    if baseline.finished:
        plugins = catalog(src)
        # The catalog's names are unique and snake_case, so they are safe to print.
        files = {path.name: path for path in [*plugins, src / "plugin_manager.py"]}
        full = crawl_and_print("full", list(files.values()), FULL_RUN, canary=True)
        if not report.problems(baseline, full):
            with concurrent.futures.ThreadPoolExecutor(PARALLEL) as pool:
                futures = {name: pool.submit(crawl_and_print, f"alone-{name}", [files[name]],
                                             SHORT_RUN)
                           for name in report.blamed_plugins(full, baseline)}
            for name, future in futures.items():
                if future.exception() is None:
                    alone[name] = future.result()
                else:
                    print(f"alone-{name}: failed, {type(future.exception()).__name__}")
    report.write_report(work / "report", baseline, full, alone, build)
    found = report.problems(baseline, full)
    for problem in found:
        print(f"Can't trust this result: {problem}")
    return 1 if found else 0


def main():
    default_work = pathlib.Path(
        os.environ.get("XDG_CACHE_HOME") or pathlib.Path.home() / ".cache") / "bombsquad-ui-crawl"
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("pull", "fill", "crawl"))
    parser.add_argument("--work", type=pathlib.Path, default=default_work)
    parser.add_argument("--image", default=os.environ.get("UI_CRAWL_IMAGE"),
                        help="the game's Docker image, or set UI_CRAWL_IMAGE")
    args = parser.parse_args()
    if not args.image:
        parser.error("no image given, see UI_CRAWL_IMAGE in .github/workflows/ui-crawl.yml")
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    if args.command == "pull":
        prepare_image(args.image)
    elif args.command == "fill":
        fill_cache(local_tag(args.image), work)
    else:
        return crawl_all(local_tag(args.image), work, REPO_ROOT, build_of(args.image))
    return 0


if __name__ == "__main__":
    sys.exit(main())
