"""
Run an MCP companion app beside each Heroku review app.

    python -m muckrock.mcp_server.review_app create|release|destroy

Review apps deploy only the main app, so QA of MCP changes needs a second app
built from the same commit and sharing the review app's add-ons. `create` runs
from postdeploy, once the review app's database is restored and migrated;
`release` runs from the release phase on every later deploy; `destroy` runs
from pr-predestroy. Outside a review app every command does nothing.
"""

# Standard Library
import os
import sys
from urllib.parse import urlsplit

# Third Party
import requests

HEROKU_API_URL = "https://api.heroku.com"
SOURCE_URL = "https://github.com/MuckRock/muckrock/archive/{commit}.tar.gz"
BUILDPACKS = (
    "https://github.com/SectorLabs/heroku-buildpack-git-submodule",
    "heroku/python",
    "heroku-community/multi-procfile",
)
# Heroku caps app names at 30 characters
MAX_NAME_LENGTH = 30


def companion_name(review_app):
    """The companion app's name, derived from the review app's"""
    if "-pip-" in review_app:
        return review_app.replace("-pip-", "-mcp-", 1)
    return f"{review_app[: MAX_NAME_LENGTH - 4]}-mcp"


def companion_overrides(web_url):
    """Config vars the companion sets differently from the review app"""
    return {
        "PROCFILE": "Procfile.mcp",
        "MCP_RESOURCE_URL": f"{web_url.rstrip('/')}/mcp",
        "MCP_ALLOWED_HOSTS": urlsplit(web_url).hostname,
        # One QA user at a time; a second worker would crowd a 512MB dyno
        "WEB_CONCURRENCY": "1",
        "DISABLE_COLLECTSTATIC": "1",
    }


def copied_config(config, attachment_names):
    """The review app's config vars, less those Heroku and its add-ons set"""
    prefixes = ("HEROKU_", *(f"{name}_" for name in attachment_names))
    return {key: value for key, value in config.items() if not key.startswith(prefixes)}


class Heroku:
    """A minimal Platform API client"""

    def __init__(self, api_key):
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/vnd.heroku+json; version=3",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": f"{requests.utils.default_user_agent()} review-app-mcp",
            }
        )

    def request(self, method, path, json=None, headers=None):
        """Send a request and return its decoded body"""
        resp = self.session.request(
            method, f"{HEROKU_API_URL}{path}", json=json, headers=headers, timeout=30
        )
        resp.raise_for_status()
        return resp.json()

    def find_app(self, name):
        """The app, or None if it doesn't exist"""
        try:
            return self.request("GET", f"/apps/{name}")
        except requests.HTTPError as exc:
            if exc.response.status_code == 404:
                return None
            raise

    def latest(self, path, field):
        """The newest item of a list endpoint, or None"""
        items = self.request(
            "GET", path, headers={"Range": f"{field} ..; order=desc, max=1"}
        )
        return items[0] if items else None


def create_app(heroku, name, review):
    """Create the companion in the review app's team, region and stack"""
    body = {
        "name": name,
        "region": review["region"]["name"],
        "stack": review["stack"]["name"],
    }
    if review.get("team"):
        body["team"] = review["team"]["name"]
        return heroku.request("POST", "/teams/apps", json=body)
    return heroku.request("POST", "/apps", json=body)


def attach_addons(heroku, review_name, name):
    """Attach each of the review app's add-ons to the companion, under the
    same name, and return the names now attached.

    An add-on that refuses a second attachment, such as Fixie, is left out,
    so its config vars are copied instead.
    """
    attachments = heroku.request("GET", f"/apps/{review_name}/addon-attachments")
    attached = {
        a["name"] for a in heroku.request("GET", f"/apps/{name}/addon-attachments")
    }
    for attachment in attachments:
        if attachment["name"] in attached:
            continue
        try:
            heroku.request(
                "POST",
                "/addon-attachments",
                json={
                    "addon": attachment["addon"]["id"],
                    "app": name,
                    "name": attachment["name"],
                },
            )
        except requests.HTTPError as exc:
            if exc.response.status_code != 422:
                raise
            print(f"Copying {attachment['name']} config: {exc.response.text}")
        else:
            attached.add(attachment["name"])
    return attached


def sync_config(heroku, review_name, companion, attachment_names):
    """Copy the review app's config to the companion, then apply overrides"""
    name = companion["name"]
    config = heroku.request("GET", f"/apps/{review_name}/config-vars")
    wanted = {
        **copied_config(config, attachment_names),
        **companion_overrides(companion["web_url"]),
    }
    current = heroku.request("GET", f"/apps/{name}/config-vars")
    # Every config change restarts the companion, so send only what differs
    changed = {key: value for key, value in wanted.items() if current.get(key) != value}
    if changed:
        heroku.request("PATCH", f"/apps/{name}/config-vars", json=changed)


def build(heroku, review_name, name):
    """Build the companion from the review app's current commit"""
    release = heroku.latest(f"/apps/{review_name}/releases", "version")
    slug = heroku.request("GET", f"/apps/{review_name}/slugs/{release['slug']['id']}")
    commit = slug["commit"]
    # Release phase also runs on config changes, which leave the commit as is
    last = heroku.latest(f"/apps/{name}/builds", "created_at")
    if last and last["source_blob"]["version"] == commit and last["status"] != "failed":
        print(f"MCP companion {name} already built {commit}")
        return
    result = heroku.request(
        "POST",
        f"/apps/{name}/builds",
        json={
            "source_blob": {"url": SOURCE_URL.format(commit=commit), "version": commit}
        },
    )
    print(f"Building MCP companion {name} at {commit}: {result['output_stream_url']}")


def deploy(heroku, review_name, create):
    """Bring the companion up to date with the review app"""
    name = companion_name(review_name)
    companion = heroku.find_app(name)
    if companion is None:
        if not create:
            print(f"MCP companion {name} not created yet; postdeploy creates it")
            return
        companion = create_app(heroku, name, heroku.find_app(review_name))
        print(f"Created MCP companion {name}")
    heroku.request(
        "PUT",
        f"/apps/{name}/buildpack-installations",
        json={"updates": [{"buildpack": url} for url in BUILDPACKS]},
    )
    attachment_names = attach_addons(heroku, review_name, name)
    sync_config(heroku, review_name, companion, attachment_names)
    build(heroku, review_name, name)


def destroy(heroku, review_name):
    """Delete the companion; the review app's add-ons are only detached"""
    name = companion_name(review_name)
    if heroku.find_app(name) is None:
        print(f"MCP companion {name} not found")
        return
    heroku.request("DELETE", f"/apps/{name}")
    print(f"Deleted MCP companion {name}")


def main(argv=None):
    """Run one command; return the exit code"""
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0] not in ("create", "release", "destroy"):
        print("Usage: python -m muckrock.mcp_server.review_app create|release|destroy")
        return 2
    # Heroku sets HEROKU_BRANCH only on review apps, so this also runs
    # harmlessly in production's release phase
    review_name = os.environ.get("HEROKU_APP_NAME")
    if not review_name or not os.environ.get("HEROKU_BRANCH"):
        return 0
    try:
        heroku = Heroku(os.environ["HEROKU_API_KEY"])
        if argv[0] == "destroy":
            destroy(heroku, review_name)
        else:
            deploy(heroku, review_name, create=argv[0] == "create")
    # A broken companion must not fail the review app's own release
    except Exception as exc:  # pylint: disable=broad-exception-caught
        # Heroku's reason is in the body, not the status line
        body = getattr(getattr(exc, "response", None), "text", "")
        print(f"MCP companion {argv[0]} failed: {exc!r} {body}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
