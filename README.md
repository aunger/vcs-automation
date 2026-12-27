# vcs-automation

Composite GitHub Actions and reusable workflows for repository upkeep: pull request and issue hygiene, dependency audits and CI test running.
Each action is a directory with its `action.yml`, its script and its tests.

Consumers call an action by path and a full commit SHA:

```yaml
uses: aunger/vcs-automation/<action>@<40-character-sha>
```

## Actions

| Action | What it does |
| --- | --- |
| `run-python-tests` | Runs a repository's `test_*.sh` and `test_*.py` tests, each Python directory discovered on its own, after an optional hash-pinned install. |
| `install-pinned-requirements` | Installs a hash-pinned pip lock with `--require-hashes` and `--force-reinstall`, into a new virtual environment or the Python on `PATH`. |
| `dependency-audit` | Runs `pip-audit` over every requirements lock, with an ignore list whose stale entries fail the run. |
| `privileged-checkout-guard` | Fails when a job with write permissions, in a pull-request-triggered or reusable workflow, checks out pull request code. |
| `strip-session-bylines` | Removes Claude session-URL bylines from issues, pull requests, comments and reviews as they are written, or from a whole issue or pull request on request. |
| `branch-cleanup-report` | Sorts branches into Delete, Review and Keep in a job summary, then deletes the ones a reviewer names when approving. |
| `archive-stale-test-failures` | Swaps the `test-failure` label for `test-failure-archive` on issues with no recent activity. |
| `label-by-title` | Adds the labels whose regular expression matches an issue's or pull request's title. |
| `label-by-files` | Adds and removes a pull request's labels by the files it changes. |
| `enforce-mutually-exclusive-labels` | Keeps only the newest label of a mutually exclusive set or prefix group when one is added. |
| `check-blocking-labels` | Fails, holding a merge, while any open pull request at the head commit carries a blocking label. |
| `propagate-issue-labels` | Copies the labels of the issues a pull request closes onto it. |
| `reconcile-issue-labels` | Applies `propagate-issue-labels` to every open pull request, on demand. |
| `snooze-issues` | Closes an issue as not planned when a snooze label is added. |
| `wake-snoozed-issues` | Returns each issue carrying a snooze label to triage once the label's days have passed, reopening it whatever its close reason. |

Each action's `action.yml` documents its inputs, and the permissions and triggers its caller needs.
`install-pinned-requirements` and `dependency-audit` also have a `README.md`: the first says how to write an idempotent installer for places other than CI, and the second documents the ignore file.

## Reusable workflows

A reusable workflow is a whole workflow but for its triggers: the job, its steps and its label tables.
A repository that calls one keeps only a short file saying when it runs, and shares the rest.

| Workflow | Job | Action it runs | Triggers the caller gives it | Inputs, all optional |
| --- | --- | --- | --- | --- |
| `reusable-label-propagate.yml` | `propagate` | [`propagate-issue-labels`](propagate-issue-labels/action.yml) | `pull_request` `[opened, edited, reopened]` | `excluded-labels`, `exclusive-sets`, `exclusive-prefixes` |
| | `propagate-batch` | [`reconcile-issue-labels`](reconcile-issue-labels/action.yml) | `workflow_dispatch` | the same three |
| `reusable-session-byline-strip.yml` | `strip` | [`strip-session-bylines`](strip-session-bylines/action.yml) | those its `action.yml` lists | `number` |
| `reusable-snooze-issue.yml` | `sleep` | [`snooze-issues`](snooze-issues/action.yml) | `issues` `[labeled]` | `snooze-labels` |
| | `wake` | [`wake-snoozed-issues`](wake-snoozed-issues/action.yml) | `schedule`, daily | `snooze-labels`, `remove-on-wake` |
| `reusable-test-failure-archive.yml` | `archive` | [`archive-stale-test-failures`](archive-stale-test-failures/action.yml) | `schedule`, daily | `stale-days` |

A workflow with two jobs picks one by the event, so its caller is one file with both jobs' triggers, and gives each table once.
The other job shows as skipped.
Their names run from general to specific, so that related ones sort together.
Every caller grants `issues: write`, and those of `reusable-label-propagate.yml` and `reusable-session-byline-strip.yml` also `pull-requests: write`.
This repository's own [`snooze-issues.yml`](.github/workflows/snooze-issues.yml) is a caller in full.
Another repository's differs only in `uses:`, which names this repository and a full commit SHA:

```yaml
uses: aunger/vcs-automation/.github/workflows/reusable-snooze-issue.yml@<40-character-sha>
```

- The default label tables cover the snooze, priority and orchestrate labels; each workflow's file has its own.
  An override replaces a whole table, so it must repeat the defaults it keeps.
  Every caller of `reusable-snooze-issue.yml`, with the default snooze labels or its own, also lists those labels as one of `enforce-mutually-exclusive-labels`' `exclusive-sets`.
- In a public repository with no activity for 60 days, GitHub disables workflows that have a `schedule`.
  A caller of `reusable-snooze-issue.yml` then wakes nothing until someone enables it again; a manual run after that wakes every issue whose snooze has run out.
  Giving `issues` and `schedule` a caller each does not avoid this, and is worse: a new snooze label would still close its issue, and nothing would reopen it.
  With one caller the label may do nothing, which leaves the issue open where it can be seen; GitHub's documentation does not say whether a disabled file's other triggers stop too.
- `reusable-snooze-issues.yml` and `reusable-wake-snoozed-issues.yml`, the names v1.5.0 released, still work but are deprecated: each passes its inputs on to `reusable-snooze-issue.yml`.
  A caller of the two moves to one file with both triggers, like `snooze-issues.yml` here, before a later release removes them.
- A called job's check is named `<caller's job> / <called job>`, which matters where a required status check or a check-name pattern names it.
  The workflow's name is not part of it, so the caller's job says what the called one acts on: `label`, `session-byline`, `snooze-issue` or `test-failure`, as in `snooze-issue / wake`.
- Inside a reusable workflow, `uses: $/<action>` is this repository's action at the commit the caller pinned, so one pin covers both.
  `./<action>` there would be the caller's own checkout.
- In this repository, only reusable workflows use `$/<action>`, and no workflow a pull request triggers calls one by local path: `$/` would then be the pull request's own commit, so its unreviewed code would run.
  Such a workflow calls `aunger/vcs-automation/.github/workflows/<workflow>@main`, the reviewed copy, so a new reusable workflow has to be on `main` before one here can call it that way.
  `tests/test_workflows.py` checks both.

## Layout

- `<action>/action.yml`, the script it runs, and that script's tests.
- `.github/workflows/reusable-*.yml` are the reusable workflows, which GitHub requires to be in that directory; the others there are this repository's own.
- `shared/` holds the modules more than one script imports: `github_api.py`, `github_headers.py`, `https_only.py`, `session_bylines.py`, `path_globs.py`, and for the label actions `label_common.py` and `workflow_inputs.py`.
  An action reaches them by relative path, which works because a `uses:` fetches this whole repository at the pinned commit.
- `requirements.in` and `requirements.txt` are the Python dependencies of the scripts, as a hash-pinned lock.
  `dependency-audit/requirements-audit.in` and `.txt` are the lock for `pip-audit` alone.
- `tests/test_action_files.py` checks every `action.yml` for the mistakes the actions' own tests cannot see.
- `tests/test_workflows.py` checks this repository's own workflows: that every action runs in one, that each `./` step has a checkout holding what it needs, that each reusable workflow is called correctly, and that the copies of each shared label table agree.
- `.claude/` and `AGENTS.md` set up Claude Code sessions: the plugins they install from aunger/dot-and-tilde, with its install script fetched at the commit they pin, and the orchestrate plugin's settings.
  `tests/test_session_start.sh`, `tests/test_plugin_marketplace.sh` and `tests/test_orchestrate_config.py` test them.
- `tests/claude-code/` pins the Claude Code CLI that CI installs for `tests/test_plugin_marketplace.sh`'s `claude plugin validate`.

An action that needs a third-party package installs the lock into a virtual environment first, with `install-pinned-requirements`, so no job depends on what its runner image ships.
The scripts of the other actions use only the standard library.

## Label actions

The eight label actions each take the caller's label tables as `with:` inputs, in JSON, so a table lives in the caller's workflow and the action needs no checkout.
Each `action.yml` gives its tables' format; label names match case-insensitively.
A malformed table fails the step, whatever the action does with other errors.

Some tables are read by more than one action, so a caller that uses several gives each the same table and keeps them in step:

- the mutually exclusive sets and prefixes: `enforce-mutually-exclusive-labels`, `propagate-issue-labels` and `reconcile-issue-labels`;
- the snooze labels: `snooze-issues`, `wake-snoozed-issues`, and one of `enforce-mutually-exclusive-labels`' sets, so an issue carries at most one;
- the labels `label-by-files` decides with an `any-file` rule: `label-by-title`'s `skip-on-pull-requests`, and `propagate-issue-labels`' and `reconcile-issue-labels`' `excluded-labels`, so neither a title nor a linked issue re-adds one the files removed.

Two command-line tools apply a label action's rules to history: `label-by-title/backfill_labels_by_title.py` to every issue's and pull request's title, and `label-by-files/audit_labels_by_files.py` to every merged pull request's files.
Each reports what it would change with `-n` and changes it with `-f`, and reads the rules from the caller's workflow with `--workflow`, which needs `requirements.txt` installed:

```sh
GITHUB_TOKEN=... GITHUB_REPOSITORY=owner/repo \
  python3 label-by-files/audit_labels_by_files.py -n --limit 50 --workflow ../repo/.github/workflows/label-by-files.yml
```

### The merge gate and orchestrate's labels

`check-blocking-labels` is the merge gate that the label protocol of the [orchestrate plugin](https://github.com/aunger/dot-and-tilde/tree/main/plugins/orchestrate) relies on.
The Orchestrator puts `orchestrating` on a pull request for the whole cycle, and marks open review and verification work with `changes requested`, `changes done` and `verification needed`; it never merges, and nothing in the cycle opens the gate early.
A project using both pairs them like this:

- One job, on `pull_request` `[opened, reopened, synchronize, labeled, unlabeled, closed]` and `issues` `[labeled]`, runs `enforce-mutually-exclusive-labels` on `labeled` events, then `check-blocking-labels` on pull request events, passing the first step's `removed` output as `removed-labels`.
  The job's name is a required status check.
- `blocking-labels` is `["orchestrating", "verification needed", "changes requested", "changes done"]`.
- `exclusive-sets` holds `["orchestrate", "orchestrating"]`, `["verification needed", "verified"]` and `["changes requested", "changes done"]` as three separate sets, and `exclusive-prefixes` holds orchestrate's role labels' prefixes, `model-author-`, `model-reviewer-`, `effort-author-` and `effort-reviewer-`.
  The two review pairs stay apart because they track different things, the before-merging items and the Author and Reviewer round: one set would let `verified` remove `changes requested` and open the gate.
- Enforcement runs first because it can remove a blocking label (adding `orchestrate` removes `orchestrating`), and a removal made with `GITHUB_TOKEN` starts no new run, so the gate must hear about it in the same job.
- The project's `.claude/orchestrate.json` leaves the gate's check off `named_checks` and matches it with `ignored_check_regex`: it is red by design for the whole cycle, so the cycle neither waits for it to pass nor treats it as a failure.
- `propagate-issue-labels` lists the protocol's six labels (`orchestrate`, `orchestrating`, `verification needed`, `verified`, `changes requested` and `changes done`) in `excluded-labels`, since an issue and its pull request carry them separately, and `wake-snoozed-issues` lists them in `remove-on-wake`, so a woken issue does not resume mid-cycle.
  The snooze label decides when an issue wakes, not its state: a closed issue is reopened even if it was closed as completed or as a duplicate after a reopen by hand, and an issue reopened by hand is stripped of these labels even mid-cycle.
  Remove the snooze label from an issue that should not wake.

The orchestrate plugin's README lists the protocol's labels from its side.

## Tests

Run from the repository root:

```sh
run-python-tests/run_tests.sh
```

`.github/workflows/test.yml` does the same through the `run-python-tests` action, and runs `dependency-audit` and `privileged-checkout-guard` over this repository.
The tests need Python 3.11 or later, `bash` and `git`.
A case that needs the `claude` CLI or GitHub skips without it, except in CI.

## This repository's own workflows

Every action runs on this repository too, so each is exercised the way a consumer calls it.
Most are called by local path (`uses: ./<action>`) from a checkout of it; those with a reusable workflow are called through it:

| Workflow | Actions | Runs on |
| --- | --- | --- |
| `test.yml` | `run-python-tests`, `dependency-audit`, `privileged-checkout-guard`, and through them `install-pinned-requirements` | pushes to `main`, pull requests, Mondays, or by hand |
| `strip-session-bylines.yml` | `strip-session-bylines` | issues, pull requests, comments and reviews as they are written; by hand with a number, that whole issue or pull request |
| `administrative-merge-holds.yml` | `enforce-mutually-exclusive-labels`, then `check-blocking-labels` | labels added to issues; pull request events |
| `label-by-title.yml` | `label-by-title` | a new or retitled issue or pull request |
| `label-by-files.yml` | `label-by-files` | a pull request opened or pushed to |
| `propagate-issue-labels.yml` | `propagate-issue-labels` or `reconcile-issue-labels` | a pull request opened, reopened or with its body edited; by hand, every open pull request |
| `snooze-issues.yml` | `snooze-issues` or `wake-snoozed-issues` | a snooze label added to an issue; daily, or by hand, to wake |
| `archive-stale-test-failures.yml` | `archive-stale-test-failures` | daily, or by hand |
| `branch-cleanup-report.yml` | `branch-cleanup-report`, in a report job and an approved delete job | Mondays, or by hand |

`test.yml`'s jobs hold only `contents: read`, so they check out what the event names, which on a pull request is its merge ref: a change to one of its four actions runs on the pull request that makes it.
`strip-session-bylines.yml` and `propagate-issue-labels.yml`, which pull requests trigger, call their reusable workflows at `@main`, so those and their actions are the default branch's.
The other workflows that call a reusable one run it and its action at their own commit: the default branch's, except on a manual run from another branch.
Every other workflow that runs one of these actions checks out the default branch by name, so the action it runs is the reviewed copy.
A change to one of the actions that runs from the default branch is therefore run by its workflow only once it is merged; its own tests are what exercise it before then.
That is no protection against a change to the workflow itself: on the `pull_request`, `pull_request_review`, and `pull_request_review_comment` events, GitHub reads the workflow from the pull request's merge ref, so a pull request from a branch in this repository can change what a job holding write access runs.

`administrative-merge-holds.yml` is wired as "The merge gate and orchestrate's labels" above describes, since this repository uses that protocol: its job is `Administrative merge holds (not failure)`.
The label tables of `administrative-merge-holds.yml`, `propagate-issue-labels.yml`, `snooze-issues.yml`, `label-by-title.yml` and `label-by-files.yml` share the copies "Label actions" lists, and `tests/test_workflows.py` fails when they differ.

`branch-cleanup-report.yml`'s delete job runs in the `branch-deletion` environment, which needs required reviewers and should be limited to deployments from `main`; without reviewers the job starts unapproved and deletes nothing.

## Copies in other repositories

Three modules in `shared/` have intentional copies in [aunger/dot-and-tilde](https://github.com/aunger/dot-and-tilde)'s `github-supplement` plugin, which imports nothing from here.
`session_bylines.py`'s byline pattern must match the one in `verify_github_write.py`, so a change to either is made in both in the same pass.
`shared/test_plugin_copies.py` compares them at the dot-and-tilde commit `.claude/vcs-automation-tools` pins its plugins at, so a change lands in dot-and-tilde first, then here with a bump of that pin.
`github_headers.py` and `https_only.py` have copies in `_gh_rest.py` and `verify_github_write.py` too, and orchestrate's `ci_monitor.py` has a third copy of `_after_https_scheme`, which dot-and-tilde's own tests hold equal to github-supplement's.
