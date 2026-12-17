"""Tests for the review app's MCP companion"""

# Django
from django.test import SimpleTestCase

# Standard Library
import io
import os
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

# Third Party
import requests_mock

# MuckRock
from muckrock.mcp_server.review_app import companion_name, main

API = "https://api.heroku.com"
REVIEW = "muckrock-pip-2393-mcp-r-abc123"
COMPANION = "muckrock-mcp-2393-mcp-r-abc123"
WEB_URL = f"https://{COMPANION}-0123456789ab.herokuapp.com/"
COMMIT = "5d6f2f0d9" + "0" * 31
REVIEW_ENV = {"HEROKU_APP_NAME": REVIEW, "HEROKU_BRANCH": "b", "HEROKU_API_KEY": "k"}
REVIEW_CONFIG = {
    "SECRET_KEY": "s",
    "DATABASE_URL": "postgres://review",
    "REDIS_URL": "redis://review",
    "FIXIE_URL": "http://fixie",
    "HEROKU_APP_NAME": REVIEW,
    "HEROKU_BRANCH": "b",
    "WEB_CONCURRENCY": "3",
}
COMPANION_CONFIG = {
    "SECRET_KEY": "s",
    "FIXIE_URL": "http://fixie",
    "PROCFILE": "Procfile.mcp",
    "MCP_RESOURCE_URL": f"{WEB_URL}mcp",
    "MCP_ALLOWED_HOSTS": f"{COMPANION}-0123456789ab.herokuapp.com",
    "WEB_CONCURRENCY": "1",
    "DISABLE_COLLECTSTATIC": "1",
}


class CompanionNameTests(SimpleTestCase):
    """Naming the companion within Heroku's 30 character limit"""

    def test_a_pipeline_review_app_swaps_pip_for_mcp(self):
        assert companion_name(REVIEW) == COMPANION

    def test_other_names_are_cut_to_fit_the_suffix(self):
        name = companion_name("muckrock-staging-pr-2416-abcdefgh")
        assert name == "muckrock-staging-pr-2416-a-mcp"
        assert len(name) == 30


class FakeHerokuTestCase(SimpleTestCase):
    """Runs commands against a fake Heroku API"""

    def setUp(self):
        self.heroku = requests_mock.Mocker()
        self.heroku.start()
        self.addCleanup(self.heroku.stop)
        self.stderr = io.StringIO()

    def fake_heroku(
        self,
        companion_exists=True,
        companion_attachments=(),
        companion_config=None,
        last_build=None,
    ):
        """Mock the endpoints the commands use"""
        m = self.heroku
        m.get(
            f"{API}/apps/{REVIEW}",
            json={
                "name": REVIEW,
                "team": {"name": "muckrock"},
                "region": {"name": "us"},
                "stack": {"name": "heroku-24"},
            },
        )
        companion = {"name": COMPANION, "web_url": WEB_URL}
        if companion_exists:
            m.get(f"{API}/apps/{COMPANION}", json=companion)
        else:
            m.get(f"{API}/apps/{COMPANION}", status_code=404, json={})
        m.post(f"{API}/teams/apps", json=companion)
        m.delete(f"{API}/apps/{COMPANION}", json=companion)
        m.put(f"{API}/apps/{COMPANION}/buildpack-installations", json=[])
        m.get(
            f"{API}/apps/{REVIEW}/addon-attachments",
            json=[
                {"name": "DATABASE", "addon": {"id": "pg-id"}},
                {"name": "REDIS", "addon": {"id": "redis-id"}},
                {"name": "FIXIE", "addon": {"id": "fixie-id"}},
            ],
        )
        m.get(
            f"{API}/apps/{COMPANION}/addon-attachments",
            json=[{"name": name} for name in companion_attachments],
        )
        m.post(f"{API}/addon-attachments", json=self.attach)
        m.get(f"{API}/apps/{REVIEW}/config-vars", json=REVIEW_CONFIG)
        m.get(f"{API}/apps/{COMPANION}/config-vars", json=companion_config or {})
        m.patch(f"{API}/apps/{COMPANION}/config-vars", json={})
        m.get(f"{API}/apps/{REVIEW}/releases", json=[{"slug": {"id": "slug-id"}}])
        m.get(f"{API}/apps/{REVIEW}/slugs/slug-id", json={"commit": COMMIT})
        m.get(
            f"{API}/apps/{COMPANION}/builds",
            json=[last_build] if last_build else [],
        )
        m.post(
            f"{API}/apps/{COMPANION}/builds", json={"output_stream_url": "https://out"}
        )

    @staticmethod
    def attach(request, context):
        """Attach an add-on, refusing Fixie as Heroku does"""
        if request.json()["name"] == "FIXIE":
            context.status_code = 422
            return {"id": "invalid_params", "message": "can only be attached once"}
        return {}

    def run_main(self, command, env=None):
        """Run a command as a review app would, returning its exit code"""
        env = REVIEW_ENV if env is None else env
        with mock.patch.dict(os.environ, env), redirect_stdout(
            io.StringIO()
        ), redirect_stderr(self.stderr):
            return main([command])

    def sent(self, method, path):
        """Bodies of the requests sent to one endpoint"""
        return [
            r.json() if r.body else None
            for r in self.heroku.request_history
            if r.method == method and r.path == path.lower()
        ]


class DeployTests(FakeHerokuTestCase):
    """Creating and updating the companion"""

    def test_create_builds_a_companion_from_the_review_apps_commit(self):
        self.fake_heroku(companion_exists=False)

        assert self.run_main("create") == 0

        assert self.sent("POST", "/teams/apps") == [
            {
                "name": COMPANION,
                "team": "muckrock",
                "region": "us",
                "stack": "heroku-24",
            }
        ]
        assert self.sent("PUT", f"/apps/{COMPANION}/buildpack-installations") == [
            {
                "updates": [
                    {
                        "buildpack": "https://github.com/SectorLabs/"
                        "heroku-buildpack-git-submodule"
                    },
                    {"buildpack": "heroku/python"},
                    {"buildpack": "heroku-community/multi-procfile"},
                ]
            }
        ]
        assert self.sent("POST", "/addon-attachments") == [
            {"addon": "pg-id", "app": COMPANION, "name": "DATABASE"},
            {"addon": "redis-id", "app": COMPANION, "name": "REDIS"},
            {"addon": "fixie-id", "app": COMPANION, "name": "FIXIE"},
        ]
        assert self.sent("PATCH", f"/apps/{COMPANION}/config-vars") == [
            COMPANION_CONFIG
        ]
        assert self.sent("POST", f"/apps/{COMPANION}/builds") == [
            {
                "source_blob": {
                    "url": "https://github.com/MuckRock/muckrock/archive/"
                    f"{COMMIT}.tar.gz",
                    "version": COMMIT,
                }
            }
        ]
        assert self.stderr.getvalue() == ""

    def test_the_commit_comes_from_the_newest_release(self):
        self.fake_heroku()

        self.run_main("release")

        (request,) = [
            r
            for r in self.heroku.request_history
            if r.path == f"/apps/{REVIEW}/releases"
        ]
        assert request.headers["Range"] == "version ..; order=desc, max=1"

    def test_create_reuses_an_existing_companion(self):
        self.fake_heroku()

        self.run_main("create")

        assert self.sent("POST", "/teams/apps") == []
        assert len(self.sent("POST", f"/apps/{COMPANION}/builds")) == 1

    def test_release_leaves_creating_the_companion_to_postdeploy(self):
        self.fake_heroku(companion_exists=False)

        assert self.run_main("release") == 0

        assert [r.method for r in self.heroku.request_history] == ["GET"]

    def test_release_rebuilds_the_companion_at_a_new_commit(self):
        self.fake_heroku(
            last_build={"source_blob": {"version": "old"}, "status": "succeeded"}
        )

        self.run_main("release")

        assert len(self.sent("POST", f"/apps/{COMPANION}/builds")) == 1

    def test_release_skips_a_commit_the_companion_already_built(self):
        self.fake_heroku(
            last_build={"source_blob": {"version": COMMIT}, "status": "succeeded"}
        )

        self.run_main("release")

        assert self.sent("POST", f"/apps/{COMPANION}/builds") == []

    def test_release_retries_a_failed_build_of_the_same_commit(self):
        self.fake_heroku(
            last_build={"source_blob": {"version": COMMIT}, "status": "failed"}
        )

        self.run_main("release")

        assert len(self.sent("POST", f"/apps/{COMPANION}/builds")) == 1

    def test_only_changed_config_vars_are_sent(self):
        self.fake_heroku(companion_config={**COMPANION_CONFIG, "SECRET_KEY": "old"})

        self.run_main("release")

        assert self.sent("PATCH", f"/apps/{COMPANION}/config-vars") == [
            {"SECRET_KEY": "s"}
        ]

    def test_config_in_sync_is_left_alone(self):
        self.fake_heroku(companion_config=COMPANION_CONFIG)

        self.run_main("release")

        assert self.sent("PATCH", f"/apps/{COMPANION}/config-vars") == []

    def test_add_ons_already_attached_are_skipped(self):
        self.fake_heroku(companion_attachments=["DATABASE"])

        self.run_main("release")

        assert self.sent("POST", "/addon-attachments") == [
            {"addon": "redis-id", "app": COMPANION, "name": "REDIS"},
            {"addon": "fixie-id", "app": COMPANION, "name": "FIXIE"},
        ]

    def test_an_add_on_that_cannot_be_shared_has_its_config_copied(self):
        self.fake_heroku(companion_attachments=["DATABASE", "REDIS"])

        self.run_main("release")

        (patch,) = self.sent("PATCH", f"/apps/{COMPANION}/config-vars")
        assert patch["FIXIE_URL"] == "http://fixie"
        assert "DATABASE_URL" not in patch
        assert len(self.sent("POST", f"/apps/{COMPANION}/builds")) == 1
        assert self.stderr.getvalue() == ""

    def test_other_attachment_errors_stop_the_deploy(self):
        self.fake_heroku()
        self.heroku.post(f"{API}/addon-attachments", status_code=403, text="denied")

        self.run_main("release")

        assert "denied" in self.stderr.getvalue()
        assert self.sent("PATCH", f"/apps/{COMPANION}/config-vars") == []


class DestroyAndGuardTests(FakeHerokuTestCase):
    """Deleting the companion, and when the commands do nothing"""

    def test_destroy_deletes_the_companion(self):
        self.fake_heroku()

        assert self.run_main("destroy") == 0

        assert self.sent("DELETE", f"/apps/{COMPANION}") == [None]

    def test_destroy_without_a_companion_deletes_nothing(self):
        self.fake_heroku(companion_exists=False)

        self.run_main("destroy")

        assert self.sent("DELETE", f"/apps/{COMPANION}") == []

    def test_outside_a_review_app_nothing_is_called(self):
        # Dyno metadata sets HEROKU_APP_NAME on ordinary apps too
        app_env = {"HEROKU_APP_NAME": "muckrock", "HEROKU_API_KEY": "k"}
        with mock.patch.dict(os.environ, app_env):
            os.environ.pop("HEROKU_BRANCH", None)
            for command in ("create", "release", "destroy"):
                assert self.run_main(command, env={}) == 0

        assert self.heroku.request_history == []
        assert self.stderr.getvalue() == ""

    def test_an_api_failure_is_reported_without_failing_the_release(self):
        self.fake_heroku()
        self.heroku.get(
            f"{API}/apps/{REVIEW}/addon-attachments", status_code=500, text="outage"
        )

        assert self.run_main("release") == 0

        assert "MCP companion release failed" in self.stderr.getvalue()
        assert "outage" in self.stderr.getvalue()
        assert self.sent("POST", f"/apps/{COMPANION}/builds") == []
