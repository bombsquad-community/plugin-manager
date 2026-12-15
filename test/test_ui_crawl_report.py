"""Unit tests for test/ui_crawl/report.py, which reads the logs of the UI crawl."""

import json
import pathlib
import sys
import tempfile
import unittest

CRAWL_DIR = pathlib.Path(__file__).resolve().parent / "ui_crawl"
if str(CRAWL_DIR) not in sys.path:
    sys.path.insert(0, str(CRAWL_DIR))

import report  # noqa: E402

MODS = "/crawl/cfg/mods/"
GAME = "/home/ubuntu/ballistica/ba_data/python/"


def marker(kind, **fields):
    return "@@CRAWL " + json.dumps({"k": kind, "t": 1.0, **fields}) + "\n"


def click(name, kind="click", origin="menu.py:1"):
    return marker(kind, s="main_menu", id=name, o=origin, lab=f"Label {name}")


def traceback(exception, *frames):
    """Each frame is (path, line, function); a function of None leaves it out."""
    text = "Traceback (most recent call last):\n"
    for path, line, function in frames:
        where = "" if function is None else f", in {function}"
        text += f'  File "{path}", line {line}{where}\n    some code\n    ~~~~^^\n'
    return text + exception + "\n"


UPDOWN = traceback(
    "ZeroDivisionError: division by zero",
    (GAME + "babase/_general.py", 414, "__call__"), (MODS + "updown.py", 46, "_p"))


class ReportTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)


class TestLoadRun(ReportTestCase):
    def load(self, plugins, *logs, outcomes=None):
        run_dir = self.dir / "full"
        (run_dir / "box/cfg/mods").mkdir(parents=True)
        for name in (*plugins, *report.HARNESS):
            (run_dir / "box/cfg/mods" / name).touch()
        launches = []
        for i, text in enumerate(logs, 1):
            (run_dir / f"log{i}.txt").write_text(text)
            outcome = outcomes[i - 1] if outcomes else "finished"
            launches.append({"log": f"log{i}.txt", "outcome": outcome,
                             "returncode": 0, "seconds": 10.0})
        (run_dir / "launches.json").write_text(json.dumps(launches))
        return report.load_run(run_dir)

    def only_error(self, run):
        self.assertEqual(len(run.errors), 1, run.errors)
        return run.errors[0]

    def test_blames_last_plugin_frame(self):
        error = self.only_error(self.load(
            ["rejoin.py", "advanced_party_window.py"],
            click("a", origin="rejoin.py:25") + traceback(
                "TypeError: 'int' object is not iterable",
                (MODS + "rejoin.py", 19, "j"),
                (MODS + "advanced_party_window.py", 103, "newconnect_to_party"),
                (GAME + "bascenev1/_net.py", 159, "connect_to_party"))))
        self.assertEqual(error.kind, "traceback")
        self.assertEqual(error.plugin, "advanced_party_window.py")
        self.assertEqual(error.location, "advanced_party_window.py:103 newconnect_to_party")
        self.assertEqual(error.exc, "TypeError")
        self.assertEqual(error.message, "TypeError: 'int' object is not iterable")
        self.assertEqual(error.others, ["rejoin.py"])
        self.assertEqual(error.where, "main_menu > click 'Label a' (rejoin.py:25)")
        self.assertEqual(error.log, "log1.txt:2")

    def test_same_error_is_grouped(self):
        error = self.only_error(self.load(
            ["updown.py"], click("a") + UPDOWN + click("b") + UPDOWN))
        self.assertEqual(error.count, 2)
        self.assertEqual(error.point, "click:a")

    def test_syntax_error_is_blamed(self):
        error = self.only_error(self.load(["bad.py"], traceback(
            "SyntaxError: invalid syntax",
            (GAME + "babase/_plugin.py", 10, "load"), (MODS + "bad.py", 3, None))))
        self.assertEqual((error.plugin, error.location), ("bad.py", "bad.py:3"))
        self.assertEqual(error.point, "startup")

    def test_chained_exception_is_one_error(self):
        error = self.only_error(self.load(
            ["first.py", "second.py"],
            traceback("KeyError: 'a'", (MODS + "first.py", 1, "f"))
            + "\nDuring handling of the above exception, another exception occurred:\n\n"
            + traceback("ValueError: b", (MODS + "second.py", 2, "g"))))
        self.assertEqual(error.exc, "ValueError")
        self.assertEqual((error.plugin, error.others), ("second.py", ["first.py"]))

    def test_lines_from_other_threads_inside_a_traceback(self):
        header, rest = UPDOWN.split("\n", 1)
        frames, exception = rest.rsplit("ZeroDivisionError", 1)
        run = self.load(["updown.py"], (
            f"{header}\n4.458 WARNING root: efro.logging.LogHandler emit took too long\n"
            f"{frames}{click('a')}ZeroDivisionError{exception}"))
        error = self.only_error(run)
        self.assertEqual((error.plugin, error.exc), ("updown.py", "ZeroDivisionError"))
        self.assertEqual(error.point, "startup")
        self.assertEqual(run.clicks, 1)

    def test_game_only_traceback_is_unattributed(self):
        error = self.only_error(self.load(["a.py"], traceback(
            "AttributeError: x", (GAME + "bascenev1/_actor.py", 107, "__del__"))))
        self.assertIsNone(error.plugin)
        self.assertEqual(error.location, "_actor.py:107 __del__")

    def test_crawler_is_never_blamed(self):
        error = self.only_error(self.load(["a.py"], traceback(
            "ValueError: x", (MODS + "a.py", 5, "f"), (MODS + report.HARNESS[0], 9, "g"))))
        self.assertEqual((error.plugin, error.others), ("a.py", []))

    def test_not_loaded_without_traceback(self):
        error = self.only_error(self.load(
            ["forest_v2.py"], marker("not_loaded", p="forest_v2.Plugin")))
        self.assertEqual((error.kind, error.plugin), ("not_loaded", "forest_v2.py"))
        self.assertEqual(error.point, "startup")

    def test_not_loaded_with_traceback_is_not_doubled(self):
        error = self.only_error(self.load(
            ["forest_v2.py"],
            traceback("Exception: map already registered", (MODS + "forest_v2.py", 9, "<module>"))
            + marker("not_loaded", p="forest_v2.Plugin")))
        self.assertEqual(error.kind, "traceback")

    def test_crash_and_hang_use_last_click(self):
        run = self.load(
            ["one.py", "two.py"],
            click("a", origin="one.py:1"), click("b", origin="two.py:2"),
            outcomes=["crashed", "hung"])
        self.assertEqual([(e.kind, e.plugin, e.point) for e in run.errors],
                         [("crash", "one.py", "click:a"), ("hang", "two.py", "click:b")])
        self.assertFalse(run.finished)

    def test_crash_before_any_marker(self):
        error = self.only_error(self.load(["a.py"], "", outcomes=["crashed"]))
        self.assertEqual((error.kind, error.plugin, error.point), ("crash", None, "startup"))

    def test_canary_is_separate(self):
        run = self.load(["a.py"], click("c") + traceback(
            "RuntimeError: " + report.CANARY_MESSAGE, (MODS + report.HARNESS[1], 9, "fail")))
        self.assertTrue(run.canary_seen)
        self.assertEqual(run.errors, [])

    def test_totals(self):
        run = self.load(
            ["a.py", "b.py"],
            marker("start", specs=2, active=1, scenes=3)
            + marker("open", s="main_menu") + marker("window", sig="A")
            + click("a") + click("a", "replay") + marker("window", sig="B") + click("b")
            + marker("window", sig="A") + marker("scene_cap", s="main_menu")
            + marker("crawler_error", e="x") + marker("done", clicks=3, left=["party_window"]))
        self.assertEqual(run.plugins, {"a.py", "b.py"})
        self.assertEqual((run.specs, run.active, run.clicks, run.windows), (2, 1, 2, 2))
        self.assertEqual((run.seconds, run.finished, run.crawler_errors), (10.0, True, 1))
        self.assertEqual(run.not_reached, ["main_menu", "party_window"])
        self.assertEqual(run.points, {"startup", "open:main_menu", "click:a", "click:b"})

    def test_missing_main_menu_is_noticed(self):
        self.assertTrue(self.load([], marker("no_menu")).menu_missing)

    def test_damaged_marker_is_ignored(self):
        self.assertEqual(self.load([], '@@CRAWL {"k": "cli').clicks, 0)

    def test_long_message_is_cut(self):
        error = self.only_error(self.load(["a.py"], traceback(
            "ValueError: " + "x" * 5000, (MODS + "a.py", 1, "f"))))
        self.assertEqual(len(error.message), 200)


def error(plugin, exc="ValueError", point="click:p", message="ValueError: x", line=1):
    return report.Error("traceback", plugin, exc, f"{plugin}:{line} f", message, 1, point,
                        "main_menu > click", [], "log1.txt:1")


def made_up_run(name, errors=(), points=("click:p",), finished=True, canary=False):
    return report.Run(name, plugins={"x.py"}, clicks=5, finished=finished,
                      points=set(points), canary_seen=canary, errors=list(errors))


BASE = made_up_run("baseline")


class TestClassify(unittest.TestCase):
    def names(self, sections, key):
        return [e.plugin for e in sections[key]]

    def test_sections(self):
        full = made_up_run("full", [error(f"{x}.py") for x in "abcde"])
        alone = {
            "a.py": made_up_run("alone-a.py", [error("a.py")]),
            "b.py": made_up_run("alone-b.py"),
            "c.py": made_up_run("alone-c.py", points=()),
            "d.py": made_up_run("alone-d.py", finished=False),
        }
        sections = report.classify(full, BASE, alone)
        self.assertEqual(list(sections), list(report.SECTIONS))
        self.assertEqual(self.names(sections, "own"), ["a.py"])
        self.assertEqual(self.names(sections, "together"), ["b.py"])
        self.assertEqual(self.names(sections, "not_reproduced"), ["c.py", "d.py", "e.py"])

    def test_baseline_errors_are_left_out(self):
        base = made_up_run("baseline", [error("a.py")])
        full = made_up_run("full", [error("a.py")])
        self.assertFalse(any(report.classify(full, base, {}).values()))
        self.assertEqual(report.blamed_plugins(full, base), [])

    def test_unattributed(self):
        full = made_up_run("full", [error(None)])
        self.assertEqual(self.names(report.classify(full, BASE, {}), "unattributed"), [None])
        self.assertEqual(report.blamed_plugins(full, BASE), [])

    def test_setup_needs_matching_exception(self):
        full = made_up_run("full", [
            error("quick_chat.py", "OSError"), error("quick_chat.py", "KeyError", line=2)])
        sections = report.classify(full, BASE, {})
        self.assertEqual([e.exc for e in sections["setup"]], ["OSError"])
        self.assertEqual([e.exc for e in sections["not_reproduced"]], ["KeyError"])
        self.assertEqual(report.blamed_plugins(full, BASE), ["quick_chat.py"])

    def test_plugin_manager_without_network_is_setup(self):
        full = made_up_run("full", [error("plugin_manager.py", "URLError")])
        self.assertEqual(self.names(report.classify(full, BASE, {}), "setup"),
                         ["plugin_manager.py"])

    def test_own_wins_even_if_alone_run_did_not_finish(self):
        full = made_up_run("full", [error("a.py")])
        alone = {"a.py": made_up_run("alone-a.py", [error("a.py")], finished=False)}
        self.assertEqual(self.names(report.classify(full, BASE, alone), "own"), ["a.py"])

    def test_blamed_plugins_are_sorted_and_unique(self):
        full = made_up_run("full", [error("b.py"), error("a.py"), error("a.py", line=2)])
        self.assertEqual(report.blamed_plugins(full, BASE), ["a.py", "b.py"])


class TestProblems(unittest.TestCase):
    def test_problems(self):
        good = made_up_run("full", canary=True)
        self.assertEqual(report.problems(BASE, good), [])
        self.assertEqual(len(report.problems(None, None)), 2)
        self.assertEqual(len(report.problems(made_up_run("baseline", finished=False), good)), 1)
        self.assertEqual(len(report.problems(BASE, made_up_run("full"))), 1)
        self.assertEqual(
            len(report.problems(BASE, made_up_run("full", finished=False, canary=True))), 1)


class TestWriteReport(ReportTestCase):
    def write(self, errors=(), full=True):
        run = made_up_run("full", errors, canary=True) if full else None
        alone = {e.plugin: made_up_run(f"alone-{e.plugin}", [e]) for e in errors[:3]}
        report.write_report(self.dir, BASE, run, alone, "1.8.10")
        return ((self.dir / "report.md").read_text(),
                json.loads((self.dir / "report.json").read_text()))

    def test_plugin_text_is_escaped(self):
        text, _data = self.write([error(
            "a.py", message="<img src=x> | `code` [a](http://b) @someone " + "x" * 100)])
        self.assertNotIn("<img", text)
        self.assertNotIn("@someone", text)
        self.assertNotIn("[a](http://b)", text)
        self.assertNotIn("`code`", text)
        row = next(x for x in text.split("\n") if "img src" in x)
        self.assertEqual(row.replace("\\|", "").count("|"), 7)

    def test_summary_stays_under_github_limit(self):
        text, data = self.write([
            error("a.py", message="<" * 200, line=i) for i in range(5000)])
        self.assertLess(len(text.encode()), 900_000)
        self.assertIn("more in report.json", text)
        self.assertEqual(sum(len(x) for x in data["sections"].values()), 5000)

    def test_empty_sections_say_none(self):
        text, data = self.write()
        for title in report.SECTIONS.values():
            self.assertIn(title, text)
        self.assertEqual(text.count("None."), len(report.SECTIONS))
        self.assertEqual(data["problems"], [])

    def test_problems_are_shown_first(self):
        report.write_report(self.dir, BASE, made_up_run("full"), {}, "1.8.10")
        text = (self.dir / "report.md").read_text()
        self.assertLess(text.index("canary"), text.index("| Run |"))

    def test_missing_main_menu_is_reported(self):
        run = made_up_run("full", canary=True)
        run.menu_missing = True
        report.write_report(self.dir, BASE, run, {}, "1.8.10")
        self.assertIn("main menu did not open", (self.dir / "report.md").read_text())

    def test_report_without_full_run(self):
        text, data = self.write(full=False)
        self.assertIn("| Stock game |", text)
        self.assertEqual(len(data["problems"]), 1)


if __name__ == "__main__":
    unittest.main()
