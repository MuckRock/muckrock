"""Tests for the config var drift check between the main and MCP apps"""

# Django
from django.test import SimpleTestCase

# Standard Library
import io
from contextlib import redirect_stdout
from unittest import mock

# MuckRock
from muckrock.mcp_server import heroku_config_diff
from muckrock.mcp_server.heroku_config_diff import compare


class CompareTests(SimpleTestCase):
    """Which config vars count as drift"""

    def test_matching_apps_have_no_drift(self):
        config = {"SECRET_KEY": "s", "SENTRY_DSN": "d"}
        assert compare(config, dict(config), ()) == ([], [], [])

    def test_a_rotated_secret_is_reported_as_different(self):
        drift = compare({"SECRET_KEY": "new"}, {"SECRET_KEY": "old"}, ())
        assert drift == ([], [], ["SECRET_KEY"])

    def test_vars_on_one_app_only_are_reported_by_side(self):
        drift = compare(
            {"STRIPE_SECRET_KEY": "k", "A": "1"}, {"STALE": "x", "A": "1"}, ()
        )
        assert drift == (["STRIPE_SECRET_KEY"], ["STALE"], [])

    def test_ignored_patterns_are_skipped_on_both_sides(self):
        drift = compare(
            {"GUNICORN_WORKERS": "3", "MCP_THREAD_LIMIT": "4"},
            {"MCP_THREAD_LIMIT": "8", "PROCFILE": "Procfile.mcp"},
            ("GUNICORN_*", "MCP_*", "PROCFILE"),
        )
        assert drift == ([], [], [])


class MainTests(SimpleTestCase):
    """The command line entry point"""

    def run_main(self, main_config, mcp_config, main_addon_vars=()):
        responses = {
            ("addons", "-a", "main"): [{"config_vars": list(main_addon_vars)}],
            ("addons", "-a", "mcp"): [],
            ("config", "-a", "main"): main_config,
            ("config", "-a", "mcp"): mcp_config,
        }
        out = io.StringIO()
        with mock.patch.object(
            heroku_config_diff, "heroku_json", side_effect=lambda *a: responses[a]
        ), mock.patch("sys.argv", ["diff", "main", "mcp"]), redirect_stdout(out):
            with self.assertRaises(SystemExit) as exit_:
                heroku_config_diff.main()
        return exit_.exception.code, out.getvalue()

    def test_drift_exits_nonzero_without_printing_values(self):
        code, out = self.run_main(
            {"SECRET_KEY": "hunter2", "GUNICORN_WORKERS": "3"},
            {"SECRET_KEY": "swordfish", "PROCFILE": "Procfile.mcp"},
        )
        assert code == 1
        assert "SECRET_KEY" in out
        assert "hunter2" not in out and "swordfish" not in out

    def test_addon_vars_are_not_drift(self):
        code, out = self.run_main(
            {"SECRET_KEY": "s", "MEMCACHIER_SERVERS": "m"},
            {"SECRET_KEY": "s"},
            main_addon_vars=["MEMCACHIER_SERVERS"],
        )
        assert code == 0, out
        assert "match" in out
