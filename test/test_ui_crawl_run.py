"""Unit tests for test/ui_crawl/run.py, which runs the game for the UI crawl.

Neither the game nor Docker is needed: launches use a small Python script that
prints what the in-game crawler would print.
"""

import contextlib
import io
import json
import os
import pathlib
import re
import sys
import tempfile
import unittest
from unittest import mock

# run.py is a script that imports its sibling report.py by bare name, so its own
# directory must be importable.
CRAWL_DIR = pathlib.Path(__file__).resolve().parent / "ui_crawl"
if str(CRAWL_DIR) not in sys.path:
    sys.path.insert(0, str(CRAWL_DIR))

import run  # noqa: E402

WORKFLOW = pathlib.Path(__file__).resolve().parents[1] / ".github/workflows/ui-crawl.yml"
IMAGE = "ghcr.io/a/b:debug_v1.8.10_x86_64@sha256:" + "0" * 64
DONE = "print('@@CRAWL {\"k\": \"done\"}', flush=True)\n"
SAVE_CLICK = "open('box/state.jsonl', 'a').write('{\"click\": \"x\"}\\n')\n"


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)


class TestSupervise(TempDirTestCase):
    def setUp(self):
        super().setUp()
        (self.dir / "box").mkdir()

    def command(self, script):
        prelude = f"import os, sys, time\nos.chdir({str(self.dir)!r})\n"
        return [sys.executable, "-c", prelude + script]

    def outcomes(self):
        return [x["outcome"] for x in json.loads((self.dir / "launches.json").read_text())]

    def test_finished_run(self):
        self.assertTrue(run.supervise(self.command(DONE), self.dir, limit=10))
        self.assertEqual(self.outcomes(), ["finished"])

    def test_crash_with_progress_is_restarted(self):
        cmd = self.command(
            SAVE_CLICK + "if len(open('box/state.jsonl').readlines()) < 3: os.abort()\n" + DONE)
        self.assertTrue(run.supervise(cmd, self.dir, limit=20))
        self.assertEqual(self.outcomes(), ["crashed", "crashed", "finished"])

    def test_crash_without_progress_stops_after_two(self):
        self.assertFalse(run.supervise(self.command("os.abort()"), self.dir, limit=20))
        self.assertEqual(self.outcomes(), ["crashed", "crashed"])

    def test_silent_game_is_hung(self):
        cmd = self.command("time.sleep(60)")
        self.assertFalse(run.supervise(cmd, self.dir, limit=20, hang=1, max_launches=1))
        self.assertEqual(self.outcomes(), ["hung"])

    def test_log_lines_from_others_do_not_hide_a_hang(self):
        cmd = self.command("while True:\n    print('x', flush=True)\n    time.sleep(0.1)")
        self.assertFalse(run.supervise(cmd, self.dir, limit=20, hang=1, max_launches=1))
        self.assertEqual(self.outcomes(), ["hung"])

    def test_busy_game_still_hits_the_limit(self):
        cmd = self.command(
            "while True:\n    print('@@CRAWL {}', flush=True)\n    time.sleep(0.1)")
        self.assertFalse(run.supervise(cmd, self.dir, limit=3, hang=2))
        self.assertEqual(self.outcomes(), ["timeout"])

    def test_never_more_than_max_launches(self):
        cmd = self.command(SAVE_CLICK + "os.abort()")
        self.assertFalse(run.supervise(cmd, self.dir, limit=60, max_launches=8))
        self.assertEqual(self.outcomes(), ["crashed"] * 8)

    def test_stop_command_ends_a_hung_launch(self):
        stop_file = self.dir / "stop"
        cmd = self.command("while not os.path.exists('stop'): time.sleep(0.1)")
        stop = [sys.executable, "-c", f"open({str(stop_file)!r}, 'w')"]
        run.supervise(cmd, self.dir, limit=20, hang=1, max_launches=1, stop=stop)
        self.assertTrue(stop_file.exists())
        self.assertEqual(self.outcomes(), ["hung"])


class TestDockerCommand(TempDirTestCase):
    def build(self, assets, network):
        return run.docker_command(
            IMAGE, "n", self.dir / "run", self.dir / "src", assets, network=network)

    def option(self, cmd, name):
        return cmd[cmd.index(name) + 1]

    def mounts(self, cmd, read_only):
        specs = [cmd[i + 1].split(",") for i, x in enumerate(cmd) if x == "--mount"]
        return sorted(next(f[len("target="):] for f in s if f.startswith("target="))
                      for s in specs if ("readonly" in s) == read_only)

    def test_offline_command(self):
        cmd = self.build(self.dir / "assets", network=False)
        self.assertEqual(self.option(cmd, "--network"), "none")
        self.assertEqual(self.option(cmd, "--cap-drop"), "ALL")
        self.assertEqual(self.option(cmd, "--security-opt"), "no-new-privileges")
        self.assertEqual(self.option(cmd, "--user"), f"{os.getuid()}:{os.getgid()}")
        self.assertIn("--read-only", cmd)
        self.assertNotIn("--privileged", cmd)
        self.assertEqual(self.mounts(cmd, read_only=False), ["/crawl"])
        self.assertEqual(self.mounts(cmd, read_only=True), ["/crawl/cache/assets", "/src"])

    def test_container_cannot_write_to_the_logs(self):
        # It could replace a log with a link, and we would then write elsewhere.
        run_dir = self.dir / "run"
        spec = next(x for x in self.build(None, network=False) if "target=/crawl" in x)
        self.assertIn(f"source={run_dir / 'box'},", spec)

    def test_fill_command_has_network_and_writable_assets(self):
        cmd = self.build(None, network=True)
        self.assertNotIn("none", cmd)
        self.assertEqual(self.mounts(cmd, read_only=False), ["/crawl"])
        self.assertEqual(self.mounts(cmd, read_only=True), ["/src"])

    def test_image_is_pinned_by_digest(self):
        images = re.findall(r"^\s*UI_CRAWL_IMAGE: (.*)$", WORKFLOW.read_text(), re.MULTILINE)
        self.assertEqual(len(images), 1)
        self.assertRegex(images[0], r"^\S+:\S+@sha256:[0-9a-f]{64}$")

    def test_build_is_read_from_the_tag(self):
        self.assertEqual(run.build_of(IMAGE), "1.8.10")
        self.assertEqual(run.build_of("a/b:debug_nightly_x86_64"), "debug_nightly_x86_64")
        self.assertEqual(run.build_of("localhost:5000/b"), "localhost:5000/b")

    def test_each_image_gets_its_own_assets(self):
        one, two = run.local_tag(IMAGE), run.local_tag("other:latest")
        self.assertNotEqual(run.assets_dir(self.dir, one), run.assets_dir(self.dir, two))
        self.assertEqual(run.assets_dir(self.dir, one).parent, self.dir / "assets-cache")

    def test_each_image_gets_its_own_local_tag(self):
        self.assertRegex(run.local_tag(IMAGE), r"^ui-crawl-game:[0-9a-f]{12}$")
        self.assertEqual(run.local_tag(IMAGE), run.local_tag(IMAGE))
        self.assertNotEqual(run.local_tag(IMAGE), run.local_tag("other:latest"))


class TestCatalog(TempDirTestCase):
    def test_catalog_takes_only_api_9(self):
        for path, api in (("utilities/a.py", 9), ("maps/b.py", 9), ("utilities/old.py", 8)):
            file = self.dir / "plugins" / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(f"# ba_meta require api {api}\n")
        (self.dir / "plugins/utilities.json").write_text("{}")
        self.assertEqual([p.name for p in run.catalog(self.dir)], ["b.py", "a.py"])


class TestCrawl(TempDirTestCase):
    def crawl(self, **kwargs):
        (self.dir / "assets-cache/img/assets").mkdir(parents=True)
        (self.dir / "assets-cache/img/manifest.json").write_text("{}")
        plugin = self.dir / "a.py"
        plugin.write_text("# ba_meta require api 9\n")
        self.calls = []

        def supervise(command, run_dir, limit, stop):
            self.calls.append((command, limit, stop))
            (run_dir / "log1.txt").write_text('@@CRAWL {"k": "done"}\n')
            (run_dir / "launches.json").write_text(json.dumps([
                {"log": "log1.txt", "outcome": "finished", "returncode": 0, "seconds": 1.0}]))
            return True

        with mock.patch.object(run, "supervise", supervise):
            return run.crawl("full", [plugin], "img", self.dir, self.dir, maxsecs=100, **kwargs)

    def test_crawl_sets_up_an_offline_run(self):
        result = self.crawl(canary=True)
        mods = self.dir / "runs/full/box/cfg/mods"
        self.assertEqual(sorted(p.name for p in mods.iterdir()),
                         sorted(["a.py", *run.report.HARNESS]))
        self.assertTrue((self.dir / "runs/full/box/cache/manifest.json").exists())
        self.assertEqual((result.plugins, result.finished), ({"a.py"}, True))
        command, limit, stop = self.calls[0]
        self.assertEqual(command[command.index("--network") + 1], "none")
        self.assertEqual(limit, 400)
        self.assertEqual(stop, ["docker", "kill", command[command.index("--name") + 1]])

    def test_canary_is_only_installed_when_asked_for(self):
        self.crawl()
        self.assertFalse((self.dir / "runs/full/box/cfg/mods" / run.report.HARNESS[1]).exists())


class TestCrawlAll(TempDirTestCase):
    """run.crawl() is replaced, so these only check what happens around it."""

    def setUp(self):
        super().setUp()
        self.calls = {}
        self.broken = ()  # runs that raise
        self.unfinished = ()
        self.canary_seen = True
        for name in ("a.py", "b.py", "c.py"):
            file = self.dir / "src/plugins/utilities" / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("# ba_meta require api 9\n")

    def fake_crawl(self, name, plugins, image, work, src, maxsecs, canary=False):
        self.calls[name] = ([p.name for p in plugins], maxsecs, canary)
        if name in self.broken:
            raise OSError("docker is gone")
        result = run.report.Run(name, {p.name for p in plugins},
                                finished=name not in self.unfinished)
        if name == "full":
            result.canary_seen = self.canary_seen
            result.errors = [
                run.report.Error("traceback", plugin, "ValueError", f"{plugin}:1 f",
                                 "::error::boom", 1, "click:x", "::error::where", [], "log1.txt:1")
                for plugin in ("a.py", "b.py")]
        return result

    def crawl_all(self):
        output = io.StringIO()
        with mock.patch.object(run, "crawl", self.fake_crawl), \
                contextlib.redirect_stdout(output):
            code = run.crawl_all("img", self.dir, self.dir / "src", "1.8.10")
        self.output = output.getvalue()
        self.report = json.loads((self.dir / "report/report.json").read_text())
        return code

    def test_order_and_arguments(self):
        self.assertEqual(self.crawl_all(), 0)
        self.assertEqual(list(self.calls)[:2], ["baseline", "full"])
        self.assertEqual(set(self.calls), {"baseline", "full", "alone-a.py", "alone-b.py"})
        self.assertEqual(self.calls["baseline"], ([], 420, False))
        self.assertEqual(self.calls["full"],
                         (["a.py", "b.py", "c.py", "plugin_manager.py"], 1500, True))
        self.assertEqual(self.calls["alone-a.py"], (["a.py"], 420, False))

    def test_untrusted_result_returns_1_and_still_writes_report(self):
        self.canary_seen = False
        self.assertEqual(self.crawl_all(), 1)
        self.assertEqual(len(self.report["problems"]), 1)
        self.assertNotIn("alone-a.py", self.calls)

    def test_failed_baseline_skips_the_other_runs(self):
        self.unfinished = ("baseline",)
        self.assertEqual(self.crawl_all(), 1)
        self.assertEqual(list(self.calls), ["baseline"])

    def test_exception_in_a_run_alone_does_not_stop_the_others(self):
        self.broken = ("alone-a.py",)
        self.assertEqual(self.crawl_all(), 0)
        self.assertIn("alone-b.py", self.calls)
        self.assertIn("a.py", [e["plugin"] for e in self.report["sections"]["not_reproduced"]])

    def test_stdout_has_no_plugin_text(self):
        self.crawl_all()
        self.assertIn("full", self.output)
        self.assertNotIn("::", self.output)


if __name__ == "__main__":
    unittest.main()
