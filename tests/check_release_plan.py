"""Host-only release checks requiring Git; run with python -m unittest tests.check_release_plan."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from tools import plan_release as plan

REPOSITORY = "example/bridge"
SHA = "a" * 40


def ci(**changes):
    return {
        "id": 10,
        "run_number": 20,
        "run_attempt": 1,
        "head_sha": SHA,
        "head_repository": {"full_name": REPOSITORY},
        "event": "push",
        "head_branch": "main",
        "path": ".github/workflows/ci.yml",
        "status": "completed",
        "conclusion": "success",
        **changes,
    }


class ReleasePlanTests(unittest.TestCase):
    def wait(self, fetch, jobs=None, timeout=90):
        now = [0]
        self.sleeps = []

        def sleep(seconds):
            self.sleeps.append(seconds)
            now[0] += seconds

        return plan.wait_for_ci(
            fetch,
            jobs or Mock(),
            REPOSITORY,
            SHA,
            "main",
            timeout=timeout,
            clock=lambda: now[0],
            sleep=sleep,
        )

    def test_schedule_selects_only_numerically_newest_stable_version(self):
        tags = ["v2.9.9", "v2.10.0", "v1.99.0", "v3.0.0-rc.1", "v03.0.0", "v4.0.0+build"]
        for ordered in (tags, list(reversed(tags))):
            self.assertEqual(plan.select_tag(ordered, "schedule", "tag", "v2.9.9"), "v2.10.0")
        self.assertEqual(
            plan.select_tag(["v9.0.0", "v10.0.0"], "schedule", "branch", "main"), "v10.0.0"
        )

    def test_schedule_without_stable_tag_has_no_release(self):
        for tags in ([], ["v2.0.0-rc.1", "latest", "v1.02.3", "v1.0", "v1.0.0\n"]):
            self.assertIsNone(plan.select_tag(tags, "schedule", "branch", "main"))

    def test_manual_old_stable_tag_remains_supported(self):
        for event in ("push", "workflow_dispatch"):
            self.assertEqual(
                plan.select_tag(["v1.0.0", "v2.0.0"], event, "tag", "v1.0.0"), "v1.0.0"
            )
        for event, kind, name in (
            ("workflow_dispatch", "branch", "main"),
            ("push", "tag", "v1.0.0-rc.1"),
            ("push", "tag", "v9.0.0"),
            ("pull_request", "tag", "v1.0.0"),
        ):
            with self.subTest(event=event, name=name), self.assertRaises(ValueError):
                plan.select_tag(["v1.0.0"], event, kind, name)

    def test_missing_queued_and_running_ci_wait_before_success(self):
        fetch = Mock(
            side_effect=[[], [ci(status="queued")], [ci(status="in_progress")], [ci()], [ci()]]
        )
        jobs = Mock()
        self.assertEqual(self.wait(fetch, jobs, timeout=120), ci())
        self.assertEqual(self.sleeps, [30, 30, 30])
        jobs.assert_called_once_with(ci())

    def test_newest_run_and_attempt_override_old_success(self):
        for change in ({"run_number": 21, "id": 11}, {"run_attempt": 2}):
            for conclusion in ("failure", "cancelled", "skipped", "timed_out", None):
                with (
                    self.subTest(change=change, conclusion=conclusion),
                    self.assertRaises(ValueError),
                ):
                    self.wait(
                        lambda change=change, conclusion=conclusion: [
                            ci(**change, conclusion=conclusion),
                            ci(),
                        ]
                    )
                self.assertEqual(self.sleeps, [])

    def test_new_attempt_queued_after_old_success_must_finish(self):
        pending = ci(run_attempt=2, status="queued", conclusion=None)
        done = ci(run_attempt=2)
        fetch = Mock(side_effect=[[ci(), pending], [ci(), done], [ci(), done]])
        self.assertEqual(self.wait(fetch), done)
        self.assertEqual(self.sleeps, [30])

    def test_rerun_started_during_job_verification_is_rechecked(self):
        failed = ci(run_attempt=2, conclusion="failure")
        fetch = Mock(side_effect=[[ci()], [failed], [failed]])
        with self.assertRaises(ValueError):
            self.wait(fetch)

    def test_untrusted_or_other_commit_ci_never_authorizes_release(self):
        for changes in (
            {"head_sha": "b" * 40},
            {"event": "pull_request"},
            {"head_branch": "feature"},
            {"head_repository": {"full_name": "other/bridge"}},
            {"path": ".github/workflows/other.yml"},
        ):
            with (
                self.subTest(changes=changes),
                self.assertRaisesRegex(ValueError, "budget expired"),
            ):
                self.wait(lambda changes=changes: [ci(**changes)], timeout=31)
            self.assertEqual(self.sleeps, [30, 1])

    def test_wait_timeout_covers_missing_and_pending_runs(self):
        for runs in ([], [ci(status="in_progress")]):
            with self.subTest(runs=runs), self.assertRaisesRegex(ValueError, "budget expired"):
                self.wait(lambda runs=runs: runs, timeout=31)
            self.assertEqual(self.sleeps, [30, 1])

    def test_invalid_api_or_ci_data_fails_immediately(self):
        for runs in (None, [{}, None], [ci(id="10")], [ci(status="unknown")]):
            with self.subTest(runs=runs), self.assertRaises(ValueError):
                self.wait(lambda runs=runs: runs)
            self.assertEqual(self.sleeps, [])
        with self.assertRaises(RuntimeError):
            self.wait(Mock(side_effect=RuntimeError("API unavailable")))
        with self.assertRaises(ValueError):
            self.wait(lambda: [ci()], Mock(side_effect=ValueError("Missing aggregate check")))

    def test_attempt_specific_aggregate_check_is_required(self):
        job = {
            "name": "CI required",
            "status": "completed",
            "conclusion": "success",
            "head_sha": SHA,
        }
        with patch.object(plan, "api", return_value=[{"total_count": 1, "jobs": [job]}]) as api:
            plan.require_jobs(REPOSITORY, ci(run_attempt=2))
            self.assertIn("/runs/10/attempts/2/jobs?", api.call_args.args[0])
        for jobs in (
            [],
            [job, job],
            [{**job, "conclusion": "skipped"}],
            [{**job, "head_sha": "b" * 40}],
        ):
            with patch.object(plan, "api", return_value=[{"total_count": len(jobs), "jobs": jobs}]):
                with self.assertRaises(ValueError):
                    plan.require_jobs(REPOSITORY, ci())

    def test_paginated_runs_and_jobs_fail_closed_on_incomplete_data(self):
        with patch.object(
            plan,
            "api",
            return_value=[
                {"total_count": 2, "workflow_runs": [ci()]},
                {"total_count": 2, "workflow_runs": [ci(id=11)]},
            ],
        ):
            self.assertEqual(len(plan.fetch_runs(REPOSITORY, SHA, "main")), 2)
        for value in (None, [], [{}], [{"total_count": 2, "workflow_runs": [ci()]}]):
            with patch.object(plan, "api", return_value=value), self.assertRaises(ValueError):
                plan.fetch_runs(REPOSITORY, SHA, "main")
        for value in (None, [], [{}], [{"total_count": 1, "jobs": []}]):
            with patch.object(plan, "api", return_value=value), self.assertRaises(ValueError):
                plan.require_jobs(REPOSITORY, ci())

    def test_gh_failure_and_invalid_json_are_not_missing_ci(self):
        with patch.object(plan, "command", side_effect=subprocess.CalledProcessError(1, "gh")):
            with self.assertRaises(subprocess.CalledProcessError):
                plan.api("repos/example/bridge/actions")
        with patch.object(plan, "command", return_value="invalid"):
            with self.assertRaises(json.JSONDecodeError):
                plan.api("repos/example/bridge/actions")

    def test_planner_resolves_annotated_tag_instead_of_default_branch_head(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            env = dict(os.environ)
            env.update(
                GIT_DIR=str(root / ".git"),
                GIT_WORK_TREE=str(root),
                GIT_CONFIG_GLOBAL="/dev/null",
                GIT_CONFIG_NOSYSTEM="1",
                GIT_TEMPLATE_DIR=directory,
                GIT_AUTHOR_NAME="Fixture",
                GIT_COMMITTER_NAME="Fixture",
                GIT_AUTHOR_EMAIL="test@example.invalid",
                GIT_COMMITTER_EMAIL="test@example.invalid",
                GITHUB_EVENT_NAME="schedule",
                GITHUB_REF_TYPE="branch",
                GITHUB_REF_NAME="main",
                GITHUB_OUTPUT=str(root / "outputs"),
                GITHUB_STEP_SUMMARY=str(root / "summary"),
                GITHUB_REPOSITORY=REPOSITORY,
                SMAB_DEFAULT_BRANCH="main",
            )
            with patch.dict(os.environ, env, clear=True):
                plan.command("git", "init", "--quiet")
                context = root / "resources/sma-mqtt-bridge"
                context.mkdir(parents=True)
                (context / "Dockerfile").write_text("FROM scratch\n")
                plan.command("git", "add", ".")
                plan.command("git", "commit", "-qm", "release")
                sha = plan.command("git", "rev-parse", "HEAD")
                plan.command("git", "tag", "-a", "v2.10.0", "-m", "release")
                (context / "Dockerfile").write_text("FROM scratch\n# default branch only\n")
                plan.command("git", "commit", "-qam", "unreleased")
                plan.command("git", "tag", "v99.0.0-rc.1")
                plan.command("git", "tag", "v2.9.0")
                with patch.object(plan, "wait_for_ci", return_value=ci(head_sha=sha)) as wait:
                    plan.main()
                self.assertEqual(wait.call_args.args[3], sha)
                self.assertEqual(
                    (root / "outputs").read_text(),
                    f"has_release=true\ntag=v2.10.0\nsha={sha}\nversion=2.10.0\n",
                )
                # With no stable tags, even API validation must not run.
                plan.command("git", "tag", "-d", "v2.10.0", "v2.9.0")
                (root / "outputs").write_text("")
                with patch.object(plan, "wait_for_ci") as wait:
                    plan.main()
                    wait.assert_not_called()
                self.assertEqual((root / "outputs").read_text(), "has_release=false\n")


if __name__ == "__main__":
    unittest.main()
