#!/usr/bin/env python3
"""Keep at most one label of each mutually exclusive set on an issue or pull request.

When a label is added that belongs to one of the caller's EXCLUSIVE_SETS, or
starts with one of its EXCLUSIVE_PREFIXES, the labels the item carries from
the same set, or with the same prefix, are narrowed to the newest: the one
whose latest `labeled` event comes last stays, and the others are removed.
Matching is case-insensitive. keep_newest says what happens to a label in
more than one set or prefix group.

The newest is read from the item's events, not taken to be the label the run
was started for, because the runs for two labels of one set added seconds
apart can each see both. Each weighs the same labels (see linked_labels) and
picks the same newest, whichever acts first, so a later choice is not undone
by an earlier run; the run for the older label removes its own label. This
assumes the events are current: a `labeled` event the API does not show yet
can make a run keep an older label. A run whose label is no longer on the
item, or that finds nothing left to remove, removes nothing, but still
reports in `removed` the labels of its own label's sets and groups that are
off the item and whose events show them removed since they were last added,
by whoever removed them (see known_gone).

If a label involved has no `labeled` event under its current name, as after a
rename (an event keeps the name the label had when added), which is newest is
unknown. The run says so and falls back to keeping the label it was started
for, as though it were the newest, and removing the labels that conflict with
it directly. An undated label linked to the run's own only through another
(see linked_labels) triggers the fallback too, and then the runs for
different labels of a race can remove different labels.

Usage:
    python3 enforce_mutually_exclusive_labels.py

Exit code:
    0  the added label is in no set and has no listed prefix, nothing
       conflicted, or every label to remove was removed, the added label
       among them when a newer label of its set is on the item (a 404 on
       removal means it was already gone, such as through a race with another
       process, and is not a failure). Also 0, with a warning, when the
       token, repository, number or label is missing, so an event without a
       label is a skip, and when a run with nothing to remove cannot read
       the events; it then reports no label gone.
    1  ISSUE_NUMBER is not an integer, a table is invalid, the item's labels
       could not be read, its events could not be read when a conflict needs
       them, or a removal failed for a reason other than 404. A transient
       GitHub failure (a 5xx, a 429, a network error) is retried with backoff
       first, so a nonzero exit reflects a persistent failure.

Required environment variables:
    GITHUB_TOKEN        Token with issues: write (and pull-requests: write for
                        a pull request); it reads the item's events too
    GITHUB_REPOSITORY   Owner/repo (e.g. "octocat/hello-world")
    ISSUE_NUMBER        Number of the issue or pull request
    ADDED_LABEL         Name of the label just added

Optional environment variables:
    EVENT_ACTION        github.event.action; any value but "labeled" is a skip,
                        since an `unlabeled` event names the label removed
    EXCLUSIVE_SETS      JSON array of arrays of labels; at most one member of
                        each array belongs on an item
    EXCLUSIVE_PREFIXES  JSON array of prefixes; at most one label starting
                        with each belongs on an item
    GITHUB_OUTPUT       Set by Actions. Once every removal has succeeded, the
                        labels removed, and those of the added label's sets
                        and groups known_gone gives, are written there
                        as the step output `removed`, a JSON array (see
                        write_removed_output).
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared"))

import label_common as lc


def write_removed_output(removed: list[str]) -> None:
    """Record *removed* as this step's `removed` output, a JSON array.

    Written only once every removal has succeeded or found the label already
    gone, so each name in it is off the item as far as this run can tell: the
    labels this run removed and those known_gone gives. A later step in the same job whose
    event payload predates the removal, such as the check-blocking-labels
    action, drops these names from that payload. A removal made with
    GITHUB_TOKEN starts no new workflow run, so without this the later step
    would count a label that is gone. Nothing is written when *removed* is
    empty.
    """
    if removed:
        lc.write_output("removed", json.dumps(removed))


def known_gone(
    rules: lc.ExclusiveRules, added: str, current: list[str], events: dict[str, dict[str, dict]]
) -> list[str]:
    """Return the labels of *added*'s sets and prefix groups shown to be off the item.

    *events* is what lc.fetch_latest_label_events gives. A label counts, and
    *added* itself can, when *current*, read from the item just now, does not
    hold it and its latest `unlabeled` event is newer than its latest
    `labeled` one: both sources agree it was removed after it was last added.
    One source alone is not enough, since either can lag; a label left out
    errs toward a held merge. When two runs race, the one that acts second
    finds nothing left to remove, but its event payload may still name the
    label the first run removed; reporting it lets check-blocking-labels drop
    it.
    """
    on_item = {label.lower() for label in current}
    added_last, removed_last = events["labeled"], events["unlabeled"]
    ever_removed = [event["label"]["name"] for event in removed_last.values()]
    gone = []
    for label in [added, *rules.conflicts(added, ever_removed)]:
        key = label.lower()
        if key in on_item or key not in removed_last:
            continue
        last_added = added_last.get(key)
        if last_added and lc.event_order(last_added) > lc.event_order(removed_last[key]):
            continue
        gone.append(label)
    return gone


def linked_labels(rules: lc.ExclusiveRules, label: str, current: list[str]) -> list[str]:
    """Return *label* and the labels of *current* linked to it by conflicts.

    A label is linked if it conflicts with *label* or with a label already
    linked, so the result is the same whichever of its members *label* is,
    and each run of a race weighs the same labels.
    """
    linked = [label]
    for member in linked:
        linked.extend(other for other in rules.conflicts(member, current) if other not in linked)
    return linked


def keep_newest(rules: lc.ExclusiveRules, labels: list[str], events: dict[str, dict]) -> list[str]:
    """Return which of *labels* to remove so that the newest choices stay.

    *events* maps each label's lowercased name to its latest `labeled` event,
    as lc.fetch_latest_labeled_events gives it, and must hold every one of
    *labels*. Newest first, each label is kept unless it conflicts with one
    already kept. When every label conflicts with every other, as when all
    are of one set or prefix group, that keeps the newest alone. When some do
    not, as when a label is in two sets, in two prefix groups, or in a set and
    a prefix group, a label is removed only for a newer one it conflicts with:
    when a label in two sets loses to a newer member of one, the other set
    keeps its own newest remaining member.
    """
    def newness(label: str) -> tuple[str, int]:
        return lc.event_order(events[label.lower()])

    kept: list[str] = []
    for label in sorted(labels, key=newness, reverse=True):
        if not rules.conflicts(label, kept):
            kept.append(label)
    return [label for label in labels if label not in kept]


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    issue_number_str = os.environ.get("ISSUE_NUMBER", "")
    added_label = os.environ.get("ADDED_LABEL", "")

    # The tables are read first, so a malformed one fails the step on every
    # event, not only on the next one that has work to do.
    try:
        rules = lc.ExclusiveRules.parse(
            "EXCLUSIVE_SETS",
            os.environ.get("EXCLUSIVE_SETS", ""),
            "EXCLUSIVE_PREFIXES",
            os.environ.get("EXCLUSIVE_PREFIXES", ""),
        )
    except lc.InputError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    event_action = os.environ.get("EVENT_ACTION", "")
    if event_action and event_action != "labeled":
        print(f"Event action '{event_action}' is not 'labeled'--skipping enforcement.")
        return 0

    for name, value in (
        ("GITHUB_TOKEN", token),
        ("GITHUB_REPOSITORY", repo),
        ("ISSUE_NUMBER", issue_number_str),
        ("ADDED_LABEL", added_label),
    ):
        if not value:
            print(f"Warning: {name} not set--skipping enforcement.", file=sys.stderr)
            return 0

    try:
        issue_number = int(issue_number_str)
    except ValueError:
        print(f"Error: ISSUE_NUMBER is not a valid integer: {issue_number_str!r}", file=sys.stderr)
        return 1

    if not rules.governs(added_label):
        print(f"Label '{added_label}' is not in any mutually exclusive set--nothing to do.")
        return 0

    try:
        current_labels = lc.fetch_label_names(repo, issue_number, token)
    except Exception as exc:  # noqa: BLE001
        print(f"Error fetching issue #{issue_number}: {exc}", file=sys.stderr)
        return 1

    # A run with nothing to remove reads the events only to report labels
    # gone, so it can do without them: reporting none errs toward a held merge.
    try:
        events = lc.fetch_latest_label_events(repo, issue_number, token)
        gone = known_gone(rules, added_label, current_labels, events)
    except Exception as exc:  # noqa: BLE001
        print(f"Warning: could not read the events of #{issue_number}: {exc}", file=sys.stderr)
        events, gone = None, []

    # A run whose label is already gone stands aside: it was removed since it
    # was added, most likely by another run for a newer label, and acting on
    # it now could only undo that.
    if added_label.lower() not in {label.lower() for label in current_labels}:
        print(f"Label '{added_label}' is no longer on #{issue_number}--nothing to do.")
        write_removed_output(gone)
        return 0

    # The added label under the name the item gives it, for the DELETE.
    carried = next(label for label in current_labels if label.lower() == added_label.lower())
    involved = linked_labels(rules, carried, current_labels)
    if len(involved) == 1:
        print(f"No conflicting labels found for '{added_label}' on #{issue_number}--nothing to do.")
        write_removed_output(gone)
        return 0

    if events is None:
        print("Error: the events are needed to tell which label is newest.", file=sys.stderr)
        return 1

    added_last = events["labeled"]
    undated = [label for label in involved if label.lower() not in added_last]
    if undated:
        names = ", ".join(f"'{label}'" for label in undated)
        print(
            f"Warning: no labeled event found on #{issue_number} for {names}, so which "
            f"label is newest is unknown--keeping '{carried}', the label this run is for.",
            file=sys.stderr,
        )
        to_remove = rules.conflicts(carried, current_labels)
    else:
        to_remove = keep_newest(rules, involved, added_last)
        if carried in to_remove:
            kept = [label for label in involved if label not in to_remove]
            newer = ", ".join(f"'{label}'" for label in rules.conflicts(carried, kept))
            print(f"'{carried}' was added to #{issue_number} before {newer}, so it goes.")

    if not lc.remove_labels(issue_number, to_remove, repo, token):
        return 1
    write_removed_output(to_remove + gone)
    return 0


if __name__ == "__main__":
    sys.exit(main())
