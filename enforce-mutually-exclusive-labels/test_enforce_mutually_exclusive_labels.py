#!/usr/bin/env python3
"""Unit tests for enforce_mutually_exclusive_labels.py.

The GitHub access and the conflict rules are label_common's, tested in
shared/test_label_common.py; these tests drive main() with a real caller's
tables to check what it removes and what it reports.
"""

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

sys.path.insert(0, os.path.dirname(__file__))
import enforce_mutually_exclusive_labels as emxl

lc = emxl.lc

ACTION_YML = Path(__file__).resolve().parent / "action.yml"

# A real caller's tables: gallery-button-for-pixel-camera's, which pair with
# the orchestrate plugin's label protocol and carry a snooze ladder.
SNOOZE_LABELS = [f"snooze {days} days" for days in (3, 7, 14, 30, 90, 180)]
EXCLUSIVE_SETS = [
    ["p1", "p2", "p3", "p4"],
    ["verification needed", "verified"],
    ["changes requested", "changes done"],
    ["orchestrate", "orchestrating"],
    SNOOZE_LABELS,
]
EXCLUSIVE_PREFIXES = ["c-a-", "c-r-", "test-failure"]


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url=None, code=code, msg="err", hdrs=None, fp=None)


def _issue(labels: list[str]) -> dict:
    return {"labels": [{"name": lbl} for lbl in labels]}


def _history(*steps: str) -> list[dict]:
    """Label events one second apart, in order: "x" adds label x, "-x" removes it."""
    return [
        {
            "id": 1000 + n,
            "event": "unlabeled" if step.startswith("-") else "labeled",
            "label": {"name": step.removeprefix("-")},
            "created_at": f"2026-11-29T08:30:{n:02d}Z",
        }
        for n, step in enumerate(steps)
    ]


def _labeled_events(*labels: str) -> list[dict]:
    """A `labeled` event for each of *labels*, one second apart, in that order."""
    return _history(*labels)


class TestMain(unittest.TestCase):
    def setUp(self):
        self._env_patch = patch.dict(
            os.environ,
            {
                "GITHUB_TOKEN": "test-token",
                "GITHUB_REPOSITORY": "owner/repo",
                "ISSUE_NUMBER": "42",
                "ADDED_LABEL": "p1",
                "EXCLUSIVE_SETS": json.dumps(EXCLUSIVE_SETS),
                "EXCLUSIVE_PREFIXES": json.dumps(EXCLUSIVE_PREFIXES),
                # Keep main() from appending to a real Actions step output.
                "GITHUB_OUTPUT": "",
            },
        )
        self._env_patch.start()

    def tearDown(self):
        self._env_patch.stop()

    def _run(
        self,
        added: str,
        labels: list[str] | None,
        *responses,
        include_added: bool = True,
        events: list[dict] | None = None,
    ) -> tuple[int, list, str]:
        """Run main() for *added* on an item carrying *labels*.

        The item carries *added* as well, as it does on a real `labeled` event,
        unless *include_added* is false. *labels* None means the API is not
        expected to be called. *responses* answer the DELETE calls, one each.
        The item's events are *events*, by default a `labeled` event for each
        of *labels* in order and then, newest, one for *added*. Any other
        request fails the test. Returns (exit code, the gh_api calls, combined
        output), and leaves the step's `removed` output in self.removed (None
        when it was not written).
        """
        carried = {label.lower() for label in labels or []}
        if labels is not None and include_added and added.lower() not in carried:
            labels = [*labels, added]
        if events is None:
            others = [label for label in labels or [] if label.lower() != added.lower()]
            events = _labeled_events(*others, added)
        deletes = iter(responses)
        unexpected = []

        def fake_gh_api(path, token, method="GET", **_):
            if labels is not None and method == "GET":
                if path == "repos/owner/repo/issues/42":
                    return _issue(labels)
                if path.startswith("repos/owner/repo/issues/42/events?"):
                    return events
            if labels is not None and method == "DELETE":
                if path.startswith("repos/owner/repo/issues/42/labels/"):
                    response = next(deletes)
                    if isinstance(response, Exception):
                        raise response
                    return response
            # main() turns some exceptions into an exit code, so the request is
            # recorded and the test fails below whatever main() does with it.
            unexpected.append(f"{method} {path}")
            raise AssertionError(f"unexpected request: {method} {path}")

        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            output_path = os.path.join(tmp, "output")
            env = {"ADDED_LABEL": added, "GITHUB_OUTPUT": output_path}
            with patch.dict(os.environ, env):
                with patch.object(lc, "gh_api", side_effect=fake_gh_api) as mock_api:
                    with redirect_stdout(out), redirect_stderr(out):
                        code = emxl.main()
            self.removed = None
            if os.path.exists(output_path):
                with open(output_path, encoding="utf-8") as f:
                    (line,) = f.read().splitlines()
                name, _, value = line.partition("=")
                self.assertEqual("removed", name)
                self.removed = json.loads(value)
        self.assertEqual([], unexpected)
        return code, mock_api.call_args_list, out.getvalue()

    def _deleted(self, calls) -> list[str]:
        return [c[0][0].rsplit("/", 1)[1] for c in calls if c.kwargs.get("method") == "DELETE"]

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    def test_a_label_no_longer_on_the_item_stands_aside(self):
        # A later run for another member of the set removed this one already;
        # removing that member now would leave the item with neither.
        code, calls, out = self._run("c-a-x", ["c-a-y"], include_added=False)
        self.assertEqual(0, code)
        self.assertEqual([], self._deleted(calls))
        self.assertIn("no longer on #42", out)

    def test_an_event_other_than_labeled_is_a_skip(self):
        # An `unlabeled` event names the label removed, which must not be
        # enforced as though it had been added.
        with patch.dict(os.environ, {"EVENT_ACTION": "unlabeled"}):
            code, calls, out = self._run("verified", None)
        self.assertEqual(0, code)
        self.assertEqual([], calls)
        self.assertIn("not 'labeled'", out)

    def test_a_malformed_table_fails_even_on_an_event_it_would_skip(self):
        for env in ({"EVENT_ACTION": "unlabeled"}, {"ADDED_LABEL": ""}):
            with self.subTest(env=env):
                with patch.dict(os.environ, {**env, "EXCLUSIVE_SETS": "[p1"}):
                    with patch.object(lc, "gh_api") as mock_api:
                        with redirect_stderr(io.StringIO()):
                            self.assertEqual(1, emxl.main())
                mock_api.assert_not_called()

    def test_a_labeled_event_is_enforced(self):
        with patch.dict(os.environ, {"EVENT_ACTION": "labeled"}):
            code, calls, _ = self._run("p1", ["p1", "p2"], None)
        self.assertEqual(0, code)
        self.assertEqual(["p2"], self._deleted(calls))

    def test_exit_0_when_a_required_variable_is_missing(self):
        for name in ("GITHUB_TOKEN", "GITHUB_REPOSITORY", "ISSUE_NUMBER", "ADDED_LABEL"):
            with self.subTest(missing=name):
                with patch.dict(os.environ, {name: ""}):
                    with patch.object(lc, "gh_api") as mock_api:
                        with redirect_stderr(io.StringIO()) as err:
                            self.assertEqual(emxl.main(), 0)
                mock_api.assert_not_called()
                self.assertIn(f"{name} not set", err.getvalue())

    def test_exit_1_when_issue_number_non_integer(self):
        with patch.dict(os.environ, {"ISSUE_NUMBER": "abc"}):
            with redirect_stderr(io.StringIO()):
                self.assertEqual(emxl.main(), 1)

    def test_exit_1_when_a_table_is_invalid(self):
        cases = {
            "EXCLUSIVE_SETS": ("not json", '["p1", "p2"]', '[["p1"]]', '{"a": []}'),
            "EXCLUSIVE_PREFIXES": ("not json", '"c-a-"', '[""]'),
        }
        for name, values in cases.items():
            for value in values:
                with self.subTest(table=name, value=value):
                    with patch.dict(os.environ, {name: value}):
                        with patch.object(lc, "gh_api") as mock_api:
                            with redirect_stderr(io.StringIO()) as err:
                                self.assertEqual(emxl.main(), 1)
                    mock_api.assert_not_called()
                    self.assertIn(name, err.getvalue())

    def test_no_tables_means_nothing_is_governed(self):
        with patch.dict(os.environ, {"EXCLUSIVE_SETS": "", "EXCLUSIVE_PREFIXES": ""}):
            code, calls, output = self._run("p1", None)
        self.assertEqual(code, 0)
        self.assertEqual(calls, [])
        self.assertIn("not in any mutually exclusive set", output)

    def test_exit_0_when_label_not_in_any_set(self):
        for label in ("bug", "ci", "hold 30 days"):
            with self.subTest(label=label):
                code, calls, _ = self._run(label, None)
                self.assertEqual(code, 0)
                self.assertEqual(calls, [])

    # ------------------------------------------------------------------
    # Fixed sets
    # ------------------------------------------------------------------

    def test_removes_conflicting_priority_label(self):
        code, calls, _ = self._run("p1", ["p2", "ci"], None)
        self.assertEqual(code, 0)
        self.assertEqual(calls[0][0][0], "repos/owner/repo/issues/42")
        self.assertEqual(self._deleted(calls), ["p2"])

    def test_removes_every_other_member_of_the_set(self):
        code, calls, _ = self._run("p1", ["p2", "p3", "p4", "ci"], None, None, None)
        self.assertEqual(code, 0)
        self.assertEqual(self._deleted(calls), ["p2", "p3", "p4"])

    def test_does_not_remove_when_no_conflicts(self):
        code, calls, output = self._run("p1", ["ci", "bug", "p1"])
        self.assertEqual(code, 0)
        self.assertEqual(self._deleted(calls), [])
        self.assertIn("No conflicting labels", output)

    def test_matching_is_case_insensitive_and_deletes_by_the_carried_name(self):
        code, calls, _ = self._run("P1", ["P2", "p1"], None)
        self.assertEqual(code, 0)
        self.assertEqual(self._deleted(calls), ["P2"])

    def test_each_review_pair_is_its_own_set(self):
        cases = [
            ("verified", ["verification needed", "changes requested"], ["verification%20needed"]),
            ("changes done", ["changes requested", "verified"], ["changes%20requested"]),
            ("orchestrating", ["orchestrate", "verification needed"], ["orchestrate"]),
            ("orchestrate", ["orchestrating"], ["orchestrating"]),
        ]
        for added, carried, deleted in cases:
            with self.subTest(added=added):
                code, calls, _ = self._run(added, carried, None)
                self.assertEqual(code, 0)
                self.assertEqual(self._deleted(calls), deleted)

    def test_escalating_snooze_label_removes_shorter_one(self):
        code, calls, _ = self._run("snooze 90 days", ["snooze 30 days", "ci"], None)
        self.assertEqual(code, 0)
        self.assertEqual(self._deleted(calls), ["snooze%2030%20days"])

    def test_a_label_outside_the_snooze_set_is_left_alone(self):
        code, calls, _ = self._run("snooze 30 days", ["hold 30 days", "ci"])
        self.assertEqual(code, 0)
        self.assertEqual(self._deleted(calls), [])

    # ------------------------------------------------------------------
    # Prefix groups
    # ------------------------------------------------------------------

    def test_prefix_groups(self):
        cases = [
            ("c-a-opus", ["c-a-sonnet", "ci"], ["c-a-sonnet"]),
            ("c-r-haiku", ["c-r-opus", "bug"], ["c-r-opus"]),
            ("C-A-Opus", ["c-a-sonnet", "ci"], ["c-a-sonnet"]),
            ("c-r-sonnet", ["c-r-haiku", "c-a-opus", "ci"], ["c-r-haiku"]),
            ("test-failure-archive", ["test-failure", "automated tests"], ["test-failure"]),
            ("test-failure", ["test-failure-archive", "automated tests"], ["test-failure-archive"]),
        ]
        for added, carried, deleted in cases:
            with self.subTest(added=added, carried=carried):
                code, calls, _ = self._run(added, carried, *[None] * len(deleted))
                self.assertEqual(code, 0)
                self.assertEqual(self._deleted(calls), deleted)

    def test_a_prefix_label_with_no_sibling_does_nothing(self):
        for added, carried in (
            ("c-a-sonnet", ["ci", "c-r-haiku"]),
            ("test-failure", ["automated tests", "ci"]),
        ):
            with self.subTest(added=added):
                code, calls, _ = self._run(added, carried)
                self.assertEqual(code, 0)
                self.assertEqual(self._deleted(calls), [])

    # ------------------------------------------------------------------
    # Which label is newest
    # ------------------------------------------------------------------

    def test_both_runs_of_a_race_keep_the_newer_label(self):
        # aunger/vcs-automation#58: `verification needed`, then `verified` 4s
        # later, and each run read the labels after both were on. Whichever
        # run acts, `verified` is the one that stays.
        carried = ["verification needed", "verified"]
        events = _labeled_events("verification needed", "verified")
        for added in carried:
            with self.subTest(added=added):
                code, calls, _ = self._run(added, carried, None, events=events)
                self.assertEqual(0, code)
                self.assertEqual(["verification%20needed"], self._deleted(calls))

    def test_the_run_for_the_older_label_says_why_it_removes_its_own(self):
        events = _labeled_events("p1", "p2")
        _, calls, out = self._run("p1", ["p1", "p2"], None, events=events)
        self.assertEqual(["p1"], self._deleted(calls))
        self.assertIn("'p1' was added to #42 before 'p2', so it goes.", out)

    def test_events_are_read_for_a_governed_label_only(self):
        _, calls, _ = self._run("bug", ["p1", "p2"])
        self.assertEqual([], calls)
        _, calls, _ = self._run("p1", ["ci"])
        paths = [c[0][0] for c in calls]
        self.assertIn("repos/owner/repo/issues/42/events?per_page=100&page=1", paths)

    def test_a_label_re_added_counts_from_its_latest_addition(self):
        # p2 came first, then p1, then p2 was taken off and put back.
        events = _labeled_events("p2", "p1", "p2")
        _, calls, _ = self._run("p1", ["p1", "p2"], None, events=events)
        self.assertEqual(["p1"], self._deleted(calls))

    def test_a_tie_in_time_goes_to_the_larger_event_id(self):
        events = _labeled_events("p1", "p2")
        events[1]["created_at"] = events[0]["created_at"]
        _, calls, _ = self._run("p2", ["p1", "p2"], None, events=events)
        self.assertEqual(["p1"], self._deleted(calls))
        events[0]["id"], events[1]["id"] = events[1]["id"], events[0]["id"]
        _, calls, _ = self._run("p2", ["p1", "p2"], None, events=events)
        self.assertEqual(["p2"], self._deleted(calls))

    def test_only_the_newest_of_several_stays(self):
        events = _labeled_events("p3", "p1", "p2")
        _, calls, _ = self._run("p1", ["p1", "p2", "p3"], None, None, events=events)
        self.assertEqual(["p1", "p3"], self._deleted(calls))

    def test_a_label_without_an_event_falls_back_to_keeping_the_added_one(self):
        # Without one label's event, as after a rename, which is newer is
        # unknown, so the run keeps its own label, as it did before it read
        # events.
        for missing, events in (
            ("p2", _labeled_events("p1")),
            ("p1", _labeled_events("p2")),
        ):
            with self.subTest(missing=missing):
                code, calls, out = self._run("p1", ["p1", "p2"], None, events=events)
                self.assertEqual(0, code)
                self.assertEqual(["p2"], self._deleted(calls))
                self.assertIn(f"no labeled event found on #42 for '{missing}'", out)
                self.assertIn("keeping 'p1'", out)

    def test_a_label_in_two_sets_that_loses_one_leaves_the_other_its_member(self):
        # `a` is in both sets; `b`, newer, beats it in the first. `c` conflicts
        # with `a` alone, so with `a` gone it is the second set's only member.
        sets = json.dumps([["a", "b"], ["a", "c"]])
        with patch.dict(os.environ, {"EXCLUSIVE_SETS": sets, "EXCLUSIVE_PREFIXES": "[]"}):
            events = _labeled_events("c", "a", "b")
            _, calls, _ = self._run("a", ["a", "b", "c"], None, events=events)
        self.assertEqual(["a"], self._deleted(calls))

    def test_exit_1_when_the_events_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_path = os.path.join(tmp, "output")
            with patch.dict(os.environ, {"GITHUB_OUTPUT": output_path}):
                responses = [_issue(["p1", "p2"]), _http_error(403)]
                with patch.object(lc, "gh_api", side_effect=responses) as api:
                    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
                        self.assertEqual(1, emxl.main())
            self.assertFalse(os.path.exists(output_path))
        self.assertEqual([], self._deleted(api.call_args_list))
        self.assertIn("the events are needed to tell which label is newest", err.getvalue())

    def test_a_run_with_nothing_to_remove_does_without_the_events(self):
        # The events serve such a run only to report labels gone; without them
        # it reports none, as before it read them, and still succeeds.
        for labels in (["p1", "ci"], ["ci"]):
            with self.subTest(labels=labels):
                with tempfile.TemporaryDirectory() as tmp:
                    output_path = os.path.join(tmp, "output")
                    with patch.dict(os.environ, {"GITHUB_OUTPUT": output_path}):
                        responses = [_issue(labels), _http_error(403)]
                        err = io.StringIO()
                        with patch.object(lc, "gh_api", side_effect=responses):
                            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                                self.assertEqual(0, emxl.main())
                    self.assertFalse(os.path.exists(output_path))
                self.assertIn("Warning: could not read the events of #42", err.getvalue())

    def _survivors_by_run(self, sets, prefixes, added_in_order) -> dict[str, list[str]]:
        """Run main() for each label of *added_in_order* on the same snapshot.

        The item carries every one of them, added in that order. Returns, per
        run, the labels it removed.
        """
        env = {"EXCLUSIVE_SETS": json.dumps(sets), "EXCLUSIVE_PREFIXES": json.dumps(prefixes)}
        events = _labeled_events(*added_in_order)
        removed = {}
        with patch.dict(os.environ, env):
            for added in added_in_order:
                nones = [None] * len(added_in_order)
                _, calls, _ = self._run(added, list(added_in_order), *nones, events=events)
                removed[added] = self._deleted(calls)
        return removed

    def test_every_run_of_a_race_removes_the_same_labels_when_groups_overlap(self):
        # Each case's labels are linked through more than one set or prefix
        # group, so a run that weighed only its own label's direct conflicts
        # would pick a different survivor from another run's.
        cases = [
            ([["a", "b"], ["a", "c"]], [], ["c", "a", "b"], ["a"]),
            ([["a", "b"], ["b", "c"]], [], ["a", "b", "c"], ["b"]),
            ([["p1", "urgent"]], ["p"], ["urgent", "p1", "p2"], ["p1"]),
        ]
        for sets, prefixes, added_in_order, expected in cases:
            with self.subTest(sets=sets, prefixes=prefixes):
                removed = self._survivors_by_run(sets, prefixes, added_in_order)
                self.assertEqual({added: expected for added in added_in_order}, removed)

    # ------------------------------------------------------------------
    # The `removed` output of the run that acts second
    # ------------------------------------------------------------------

    def test_the_second_run_of_a_race_reports_the_label_the_first_removed(self):
        # On a pull request each run's check-blocking-labels step reads its own
        # event payload, which can still name the label the other run removed.
        # Whichever run acts second has nothing to remove, but must report that
        # label gone, or its merge gate counts it and goes red.
        events = _labeled_events("verification needed", "verified")
        for first, second in (
            ("verification needed", "verified"),
            ("verified", "verification needed"),
        ):
            with self.subTest(first=first):
                self._run(first, ["verification needed", "verified"], None, events=events)
                self.assertEqual(["verification needed"], self.removed)
                # The first run's removal left an `unlabeled` event.
                code, calls, _ = self._run(
                    second,
                    ["verified"],
                    include_added=second == "verified",
                    events=_history("verification needed", "verified", "-verification needed"),
                )
                self.assertEqual(0, code)
                self.assertEqual([], self._deleted(calls))
                self.assertEqual(["verification needed"], self.removed)

    def test_a_prefix_label_known_gone_is_reported_by_name(self):
        events = _history("c-a-sonnet", "c-a-opus", "-c-a-sonnet")
        self._run("c-a-opus", ["c-a-opus", "ci"], events=events)
        self.assertEqual(["c-a-sonnet"], self.removed)

    def test_only_a_label_the_events_show_removed_is_reported(self):
        # p3 is in p1's set but the item has never carried it.
        self._run("p1", ["p1"], events=_history("p2", "p1", "-p2"))
        self.assertEqual(["p2"], self.removed)
        self._run("p1", ["p1"], events=_labeled_events("p1"))
        self.assertIsNone(self.removed)
        # p2 is missing from the labels read, but its events do not show it
        # removed, so the read may be lagging: p2 is not reported.
        self._run("p1", ["p1"], events=_labeled_events("p2", "p1"))
        self.assertIsNone(self.removed)
        # p2 was removed and then added back.
        self._run("p1", ["p1"], events=_history("p2", "-p2", "p2", "p1"))
        self.assertIsNone(self.removed)

    def test_a_re_added_label_a_lagging_read_misses_is_not_reported(self):
        # `verification needed` was removed and is now added again, but the
        # labels read lags and does not show it. The run stands aside; it must
        # not report the label gone, or the merge gate could open with the
        # label on the pull request.
        events = _history("verification needed", "-verification needed", "verification needed")
        code, calls, out = self._run(
            "verification needed", ["ci"], include_added=False, events=events
        )
        self.assertEqual(0, code)
        self.assertEqual([], self._deleted(calls))
        self.assertIn("no longer on #42", out)
        self.assertIsNone(self.removed)
        # Nor when the events show it added and never removed.
        self._run(
            "verification needed",
            ["ci"],
            include_added=False,
            events=_labeled_events("verification needed"),
        )
        self.assertIsNone(self.removed)

    # ------------------------------------------------------------------
    # Failures
    # ------------------------------------------------------------------

    def test_exit_1_when_fetch_raises(self):
        with patch.object(lc, "gh_api", side_effect=Exception("network error")):
            with redirect_stderr(io.StringIO()):
                self.assertEqual(emxl.main(), 1)

    def test_exit_1_when_fetch_returns_non_dict(self):
        with patch.object(lc, "gh_api", return_value=None) as mock_api:
            with redirect_stderr(io.StringIO()):
                self.assertEqual(emxl.main(), 1)
        self.assertEqual(mock_api.call_count, 1)

    def test_exit_1_when_a_removal_fails(self):
        with redirect_stderr(io.StringIO()):
            code, _, _ = self._run("p1", ["p2", "ci"], _http_error(500))
        self.assertEqual(code, 1)

    def test_exit_0_when_removal_404_is_benign(self):
        code, _, _ = self._run("p1", ["p2", "ci"], _http_error(404))
        self.assertEqual(code, 0)

    # ------------------------------------------------------------------
    # The `removed` step output
    # ------------------------------------------------------------------

    def _main_with_output(self, side_effect) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as tmp:
            output_path = os.path.join(tmp, "output")
            open(output_path, "w").close()
            with patch.dict(os.environ, {"ADDED_LABEL": "p1", "GITHUB_OUTPUT": output_path}):
                with patch.object(lc, "gh_api", side_effect=side_effect):
                    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                        result = emxl.main()
            with open(output_path, encoding="utf-8") as f:
                return result, f.read()

    def test_removed_output_names_each_removed_label(self):
        result, output = self._main_with_output(
            [_issue(["p1", "p2", "p3", "ci"]), _labeled_events("p2", "p3", "p1"), None, None]
        )
        self.assertEqual(result, 0)
        self.assertEqual(output, 'removed=["p2", "p3"]\n')

    def test_removed_output_includes_a_label_already_gone(self):
        result, output = self._main_with_output(
            [_issue(["p1", "p2"]), _labeled_events("p2", "p1"), _http_error(404)]
        )
        self.assertEqual(result, 0)
        self.assertEqual(output, 'removed=["p2"]\n')

    def test_removed_output_includes_the_added_label_when_it_is_older(self):
        result, output = self._main_with_output(
            [_issue(["p1", "p2"]), _labeled_events("p1", "p2"), None]
        )
        self.assertEqual(result, 0)
        self.assertEqual(output, 'removed=["p1"]\n')

    def test_no_removed_output_when_a_removal_fails(self):
        result, output = self._main_with_output(
            [_issue(["p1", "p2"]), _labeled_events("p2", "p1"), _http_error(500)]
        )
        self.assertEqual(result, 1)
        self.assertEqual(output, "")

    def test_no_removed_output_when_nothing_conflicts(self):
        result, output = self._main_with_output([_issue(["p1", "ci"]), _labeled_events("p1")])
        self.assertEqual(result, 0)
        self.assertEqual(output, "")


class TestActionWiring(unittest.TestCase):
    """What action.yml hands the script, which no test of main() can see."""

    def setUp(self):
        self.action = yaml.safe_load(ACTION_YML.read_text(encoding="utf-8"))
        (self.step,) = self.action["runs"]["steps"]

    def test_the_removed_output_comes_from_the_scripts_step(self):
        self.assertEqual(
            self.action["outputs"]["removed"]["value"],
            "${{ steps.%s.outputs.removed }}" % self.step["id"],
        )

    def test_the_tables_reach_the_script(self):
        env = self.step["env"]
        self.assertEqual(env["EXCLUSIVE_SETS"], "${{ inputs.exclusive-sets }}")
        self.assertEqual(env["EXCLUSIVE_PREFIXES"], "${{ inputs.exclusive-prefixes }}")

    def test_issue_and_pull_request_events_both_reach_the_script(self):
        env = self.step["env"]
        self.assertIn("github.event.issue.number", env["ISSUE_NUMBER"])
        self.assertIn("github.event.pull_request.number", env["ISSUE_NUMBER"])
        self.assertEqual(env["ADDED_LABEL"], "${{ github.event.label.name }}")
        self.assertEqual(env["EVENT_ACTION"], "${{ github.event.action }}")

    def test_the_tables_default_to_none(self):
        for name in ("exclusive-sets", "exclusive-prefixes"):
            with self.subTest(input=name):
                self.assertEqual(json.loads(self.action["inputs"][name]["default"]), [])


if __name__ == "__main__":
    unittest.main()
