"""Self-tests for verify.py's result reconciliation. Run: python3 -m unittest discover -s scripts/dev/tests -v"""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import verify  # noqa: E402

FINISHED = "********* Start testing of tst *********\nPASS   : tst::a()\n********* Finished testing of tst *********\n"


# The element layout QXmlTestLogger (Qt 6.12 libQt6Test) writes for `-o file,xml`.
def qtest_xml(functions: list[tuple[str, list[str]]], close: bool = True) -> str:
    body = ['<?xml version="1.0" encoding="UTF-8"?>', '<TestCase name="tst">',
            "<Environment><QtVersion>6.12.1</QtVersion><QTestVersion>6.12.1</QTestVersion></Environment>"]
    for name, incidents in functions:
        body.append(f'  <TestFunction name="{name}">')
        body += incidents
        body.append('    <Duration msecs="1.5"/>')
        body.append("  </TestFunction>")
    if close:
        body += ['  <Duration msecs="9"/>', "</TestCase>"]
    return "\n".join(body)


def incident(kind: str, tag: str = "", desc: str = "") -> str:
    inner = (f"<DataTag><![CDATA[{tag}]]></DataTag>" if tag else "") + \
            (f"<Description><![CDATA[{desc}]]></Description>" if desc else "")
    return f'<Incident type="{kind}" file="t.cpp" line="1">{inner}</Incident>' if inner else \
           f'<Incident type="{kind}" file="" line="0" />'


def green(extra: list[tuple[str, list[str]]] = ()) -> str:
    return qtest_xml([("initTestCase", [incident("pass")]), ("a", [incident("pass")]), *extra,
                      ("cleanupTestCase", [incident("pass")])])


def reconcile(code, xml, txt=FINISHED, unsupported=(), mandatory=(), case=None):
    results, problems = verify.reconcile_qtest("S", code, xml, txt, list(unsupported), list(mandatory), case)
    return results, problems, verify.exit_code_for(problems)


def kinds(problems):
    return {p["kind"] for p in problems}


class Reconcile(unittest.TestCase):
    def test_green_run_passes(self):
        results, problems, code = reconcile(0, green([("rows", [incident("pass", "r1"), incident("pass", "r2")])]))
        self.assertEqual(code, verify.OK, problems)
        self.assertIn("rows:r2", {r["id"] for r in results})

    def test_empty_selection(self):
        _, problems, code = reconcile(0, qtest_xml([("initTestCase", [incident("pass")]),
                                                    ("cleanupTestCase", [incident("pass")])]), case="nope")
        self.assertEqual(code, verify.INCOMPLETE)
        self.assertIn("empty-selection", kinds(problems))

    def test_failed_process_with_green_xml(self):
        _, problems, code = reconcile(139, green())
        self.assertEqual(code, verify.FAILED)
        self.assertIn("failed-process-green-xml", kinds(problems))

    def test_missing_report(self):
        _, problems, code = reconcile(0, None)
        self.assertEqual(code, verify.INCOMPLETE)
        self.assertIn("missing-report", kinds(problems))

    def test_truncated_xml_and_output(self):
        xml = qtest_xml([("initTestCase", [incident("pass")]), ("a", [])], close=False)
        _, problems, code = reconcile(0, xml, txt="********* Start testing of tst *********\n")
        self.assertEqual(code, verify.INCOMPLETE)
        self.assertEqual({"truncated-report", "truncated-output"}, kinds(problems))

    def test_crash_with_truncated_xml_is_a_failure(self):
        xml = qtest_xml([("initTestCase", [incident("pass")])], close=False)
        _, problems, code = reconcile(-11, xml, txt="")
        self.assertEqual(code, verify.FAILED)
        self.assertIn("truncated-report", kinds(problems))

    def test_unexpected_qskip(self):
        _, problems, code = reconcile(0, green([("audio", [incident("skip", desc="no audio output device")])]))
        self.assertEqual(code, verify.INCOMPLETE)
        self.assertIn("unexpected-skip", kinds(problems))

    def test_declared_unsupported_is_the_only_passing_skip(self):
        declared = [{"suite": "S", "case": "audio", "reason": "no audio stack on this platform"}]
        results, problems, code = reconcile(0, green([("audio", [incident("skip", desc="no device")])]), unsupported=declared)
        self.assertEqual(code, verify.OK, problems)
        audio = next(r for r in results if r["function"] == "audio")
        self.assertEqual(audio["outcome"], "unsupported")
        self.assertEqual(audio["declaredReason"], "no audio stack on this platform")

        undeclared = [{"suite": "S", "case": "audio", "reason": ""}]
        _, _, code = reconcile(0, green([("audio", [incident("skip")])]), unsupported=undeclared)
        self.assertEqual(code, verify.INCOMPLETE, "an entry without a reason does not declare anything")

    def test_duplicate_result(self):
        _, problems, code = reconcile(0, green([("rows", [incident("pass", "r1"), incident("pass", "r1")])]))
        self.assertEqual(code, verify.INCOMPLETE)
        self.assertIn("duplicate-result", kinds(problems))

    def test_duplicate_keeps_the_failure(self):
        _, problems, code = reconcile(1, green([("rows", [incident("pass", "r1"), incident("fail", "r1", "cleanup")])]))
        self.assertEqual(code, verify.FAILED)
        self.assertTrue({"duplicate-result", "failed"} <= kinds(problems))

    def test_xfail_then_pass_is_one_result(self):
        results, problems, code = reconcile(0, green([("known", [incident("xfail", desc="bug"), incident("pass")])]))
        self.assertEqual(code, verify.OK, problems)
        self.assertEqual(next(r for r in results if r["function"] == "known")["outcome"], "xfail")

    def test_init_test_case_failure_fails_the_suite(self):
        xml = qtest_xml([("initTestCase", [incident("fail", desc="no fixture")]), ("cleanupTestCase", [incident("pass")])])
        _, problems, code = reconcile(1, xml)
        self.assertEqual(code, verify.FAILED)
        fail = next(p for p in problems if p["kind"] == "failed")
        self.assertIn("initTestCase failed", fail["detail"])
        self.assertNotIn("empty-selection", kinds(problems))

    def test_failure_with_zero_exit(self):
        _, problems, code = reconcile(0, green([("b", [incident("fail", desc="x")])]))
        self.assertEqual(code, verify.FAILED)
        self.assertIn("green-process-failed-xml", kinds(problems))

    def test_missing_mandatory_entry_point(self):
        _, problems, code = reconcile(0, green(), mandatory=["mustRun"])
        self.assertEqual(code, verify.INCOMPLETE)
        self.assertIn("missing-entry-point", kinds(problems))


INVENTORY = {"kind": "ctestInfo", "version": {"major": 1, "minor": 0}, "tests": [
    {"name": "Json", "command": ["/b/tests/tst_json"], "properties": [
        {"name": "LABELS", "value": ["qtest"]}, {"name": "WORKING_DIRECTORY", "value": "/b/tests"}]},
    {"name": "Translations", "command": ["cmake", "-P", "x.cmake"], "properties": []},
    {"name": "Playback", "properties": [{"name": "ENVIRONMENT", "value": ["QT_QPA_PLATFORM=offscreen"]}]},
]}


class Selection(unittest.TestCase):
    def setUp(self):
        self.inv = verify.parse_inventory(INVENTORY)

    def test_inventory(self):
        self.assertEqual(self.inv["Json"]["labels"], ["qtest"])
        self.assertIsNone(self.inv["Playback"]["command"])
        self.assertEqual(self.inv["Playback"]["env"], ["QT_QPA_PLATFORM=offscreen"])

    def test_missing_required_registration(self):
        with self.assertRaisesRegex(verify.SelectionError, "required suite not registered: Manip"):
            verify.select_suites(self.inv, [], ["Json", "Manip"])

    def test_empty_profile(self):
        with self.assertRaisesRegex(verify.SelectionError, "empty selection"):
            verify.select_suites(self.inv, [], [])

    def test_invalid_filter_lists_alternatives(self):
        with self.assertRaises(verify.SelectionError) as e:
            verify.select_suites(self.inv, ["Jsonn"], ["Json"])
        self.assertIn("unknown --suite: Jsonn", str(e.exception))
        self.assertIn("valid suites: Json, Playback, Translations", str(e.exception))

    def test_invalid_filter_exits_2(self):
        err = io.StringIO()
        with mock.patch.object(verify, "resolve_config", return_value=({}, False, "Debug")), \
             mock.patch.object(verify, "load_inventory", return_value=self.inv), \
             mock.patch.object(verify, "load_targets", return_value={"tests": {}, "sources": {}}), \
             contextlib.redirect_stderr(err):
            code = verify.main(["quick", "--build-dir", "/nonexistent", "--suite", "Nope"])
        self.assertEqual(code, verify.INCOMPLETE)
        self.assertIn("valid suites: Json, Playback, Translations", err.getvalue())


class ChangedSelection(unittest.TestCase):
    targets = {
        "tests": {"Playback": "tst_playback", "Json": "tst_json", "Core": "tst_core", "Translations": None},
        "sources": {"tst_playback": ["tests/tst_playback.cpp", "src/playback/PlaybackClock.cpp"],
                    "tst_json": ["tests/tst_json.cpp"], "tst_core": ["tests/tst_core.cpp"]},
    }
    profile = ["Playback", "Json"]

    def test_test_source_selects_its_suite_only(self):
        names, reasons = verify.select_changed(["tests/tst_core.cpp"], self.targets, self.profile)
        self.assertEqual((names, reasons), (["Core"], []))

    def test_product_source_broadens_to_the_profile(self):
        names, reasons = verify.select_changed(["src/playback/PlaybackClock.cpp"], self.targets, self.profile)
        self.assertEqual(names, self.profile)
        self.assertIn("PlaybackClock.cpp", reasons[0])

    def test_mixed_change_keeps_the_affected_suite_and_the_profile(self):
        names, reasons = verify.select_changed(["tests/tst_core.cpp", "CMakeLists.txt"], self.targets, self.profile)
        self.assertEqual(names, ["Core", "Playback", "Json"])
        self.assertEqual(len(reasons), 1)

    def test_suite_targets(self):
        self.assertEqual(verify.suite_targets(self.targets, ["Playback", "Translations"]), (["tst_playback"], ["Translations"]))

    def test_pr_profile_refuses_changed(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), mock.patch.object(verify, "resolve_config", return_value=({}, False, None)), \
                mock.patch.object(verify, "load_inventory", return_value={"Json": {}}), \
                mock.patch.object(verify, "load_targets", return_value=self.targets):
            code = verify.main(["quick", "--build-dir", "/x", "--profile", "pr", "--changed", "HEAD"])
        self.assertEqual(code, verify.INCOMPLETE)
        self.assertIn("pr profile", err.getvalue())


class Ninja(unittest.TestCase):
    def test_last_session_only(self):
        log = "# ninja log v6\n" + "\n".join([
            "0\t5000\t1\told.o\taaa",
            "0\t100\t1\ta.o\th1",
            "50\t400\t1\tb.o\th2",
            "400\t900\t1\tlib.so\th3",
            "400\t900\t1\tlib.so.1\th3",
        ])
        t = verify.ninja_last_session(log)
        self.assertEqual(t["steps"], 3)
        self.assertEqual(t["wallMs"], 900)
        self.assertEqual(t["summedMs"], 100 + 350 + 500)
        self.assertEqual(t["slowest"][0], {"output": "lib.so", "ms": 500})


if __name__ == "__main__":
    unittest.main()
