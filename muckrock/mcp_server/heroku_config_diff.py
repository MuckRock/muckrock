"""
Report config var drift between the main Heroku app and the MCP app.

    python -m muckrock.mcp_server.heroku_config_diff muckrock muckrock-mcp

The MCP app runs the same settings, so it needs the main app's config vars,
and a secret rotated on one app but not the other breaks it. Values are
compared by hash and never printed. Exits 1 if anything drifted.
"""

# Standard Library
import argparse
import fnmatch
import hashlib
import json
import subprocess
import sys

# Set per app on purpose, or used only by the main app's own processes
IGNORED = (
    # MCP app only
    "PROCFILE",
    "MCP_*",
    "WEB_CONCURRENCY",
    "CONN_MAX_AGE",
    # Main app's gunicorn, nginx, celery and asset build
    "GUNICORN_*",
    "NGINX_*",
    "CELERY_*",
    "BROKER_POOL_LIMIT",
    "BUILDPACK_URL",
    "DISABLE_COLLECTSTATIC",
    "COMPRESS_OFFLINE",
    "NPM_CONFIG_PRODUCTION",
    "VITE_ASSET_BASE",
    # Set by buildpacks and Heroku itself
    "PATH",
    "LD_LIBRARY_PATH",
    "LIBRARY_PATH",
    "HEROKU_*",
)


def heroku_json(*args):
    """Run a heroku CLI command and parse its JSON output"""
    output = subprocess.run(
        ["heroku", *args, "--json"], check=True, capture_output=True, text=True
    ).stdout
    return json.loads(output)


def addon_vars(app):
    """Names of the config vars an app's add-ons set"""
    return {
        name
        for addon in heroku_json("addons", "-a", app)
        for name in addon["config_vars"]
    }


def is_ignored(name, ignored):
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in ignored)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def compare(main_config, mcp_config, ignored):
    """Compare two apps' config vars, skipping ignored names.

    Returns the names only on the main app, only on the MCP app, and on both
    with different values, each sorted.
    """
    main_vars = {k: v for k, v in main_config.items() if not is_ignored(k, ignored)}
    mcp_vars = {k: v for k, v in mcp_config.items() if not is_ignored(k, ignored)}
    shared = main_vars.keys() & mcp_vars.keys()
    return (
        sorted(main_vars.keys() - mcp_vars.keys()),
        sorted(mcp_vars.keys() - main_vars.keys()),
        sorted(k for k in shared if digest(main_vars[k]) != digest(mcp_vars[k])),
    )


def report(main_app, mcp_app, only_main, only_mcp, different):
    """Print the drift; return whether there was any"""
    sections = (
        (f"Only on {main_app} (missing from {mcp_app}):", only_main),
        (f"Only on {mcp_app}:", only_mcp),
        ("Different values:", different),
    )
    for heading, names in sections:
        if names:
            print(heading)
            for name in names:
                print(f"  {name}")
    drifted = any(names for _, names in sections)
    if not drifted:
        print(f"{main_app} and {mcp_app} match.")
    return drifted


def main():
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n", maxsplit=1)[0].strip()
    )
    parser.add_argument("main_app")
    parser.add_argument("mcp_app")
    args = parser.parse_args()

    ignored = (*IGNORED, *addon_vars(args.main_app), *addon_vars(args.mcp_app))
    drift = compare(
        heroku_json("config", "-a", args.main_app),
        heroku_json("config", "-a", args.mcp_app),
        ignored,
    )
    sys.exit(1 if report(args.main_app, args.mcp_app, *drift) else 0)


if __name__ == "__main__":
    main()
