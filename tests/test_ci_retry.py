import unittest
from unittest.mock import Mock

from ci.retry_unassigned import MAX_ATTEMPTS, retry


START = "2027-01-02T11:00:00Z"
NO_RUNNER = "The job was not acquired by Runner of type hosted even after multiple attempts"


def run(**changes):
    return {
        "id": 10, "workflow_id": 1, "run_attempt": 1, "conclusion": "failure",
        "event": "push", "head_branch": "staging", "run_started_at": START, **changes,
    }


def job(id, conclusion="cancelled", completed="2027-01-02T11:15:00Z", steps=()):
    return {"id": id, "conclusion": conclusion, "completed_at": completed, "steps": list(steps)}


class RetryTests(unittest.TestCase):
    def attempt(self, jobs, annotations=None, workflow_run=None, runs=()):
        workflow_run = workflow_run or run()
        annotations = annotations or {}

        def pages(path, key=None):
            if path.startswith("check-runs/"):
                return iter([{"message": m} for m in annotations.get(int(path.split("/")[1]), [])])
            return iter(jobs)

        api = Mock()
        api.pages.side_effect = pages
        api.request.side_effect = lambda path, method="GET", data=None: (
            {"workflow_runs": [workflow_run, *runs]} if method == "GET" else None
        )
        result = retry(api, workflow_run)
        posts = [call.args for call in api.request.call_args_list if "POST" in call.args]
        self.assertEqual(posts, [("actions/runs/10/rerun-failed-jobs", "POST")] if result else [])
        return result

    def test_retries_unassigned_jobs(self):
        self.assertTrue(self.attempt([job(1), job(2, "failure"), job(3, "success")], {1: [NO_RUNNER]}))

    def test_ignores_ordinary_failures(self):
        self.assertFalse(self.attempt([job(1, "failure"), job(2, "success")]))

    def test_respects_deliberate_cancellation(self):
        self.assertFalse(self.attempt([job(1)]))
        self.assertFalse(self.attempt([job(1), job(2)], {1: [NO_RUNNER]}))
        self.assertFalse(self.attempt([job(1, steps=["Build"])], {1: [NO_RUNNER]}))

    def test_jobs_copied_by_a_partial_rerun_still_need_a_retry(self):
        copied = job(1, completed="2027-01-02T10:50:00Z")
        partial = run(run_attempt=2, conclusion="cancelled")
        self.assertTrue(self.attempt([copied, job(2, "success")], workflow_run=partial))
        # Cancelling that partial rerun by hand still wins.
        self.assertFalse(self.attempt([copied, job(2)], workflow_run=partial))

    def test_stops_at_the_attempt_limit(self):
        for attempt, expected in ((MAX_ATTEMPTS - 1, True), (MAX_ATTEMPTS, False)):
            with self.subTest(attempt=attempt):
                self.assertEqual(self.attempt([job(1)], {1: [NO_RUNNER]}, run(run_attempt=attempt)), expected)

    def test_never_cancels_a_newer_run(self):
        starved = {1: [NO_RUNNER]}
        self.assertFalse(self.attempt([job(1)], starved, runs=[run(id=11, event="workflow_dispatch")]))
        # Older runs and PR runs belong to no or another concurrency group.
        self.assertTrue(self.attempt([job(1)], starved, runs=[run(id=9), run(id=11, event="pull_request")]))


if __name__ == "__main__":
    unittest.main()
