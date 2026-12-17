# The MCP app

MuckRock's MCP server runs as its own Heroku app, built from this repo, serving
`mcp.muckrock.com`. It shares the main app's Postgres and Redis through add-on
attachments. The main site is unchanged and still runs gunicorn under WSGI.

|                | Main app (`muckrock`)               | MCP app (`muckrock-mcp`)                  |
| -------------- | ----------------------------------- | ----------------------------------------- |
| Procfile       | `Procfile`                          | `Procfile.mcp` (via `PROCFILE`)           |
| Web process    | nginx + gunicorn, `muckrock.wsgi`   | uvicorn, `muckrock.asgi_mcp:application`  |
| Release phase  | `migrate`, `collectstatic`          | `migrate --check`                         |
| Celery         | `worker`, `scheduler`               | none; tasks go to the main app's workers  |
| Staging        | `muckrock-staging`                  | `muckrock-mcp-staging`                    |

Code: `muckrock/mcp_server/` (server, auth, tools, middleware) and
`muckrock/asgi_mcp.py` (entrypoint).

## Running it locally

```bash
docker compose -f local.yml up muckrock_mcp
npx @modelcontextprotocol/inspector   # connect to http://localhost:8001/mcp
```

`/mcp` takes the same bearer token as api_v2: a JWT your local Squarelet issues
for MuckRock. Until the OAuth proxy lands (#2401), clients
need that token pasted in; OAuth sign-in from hosted clients doesn't work yet.

## Setting up an app

Staging shown; production is the same with `muckrock` / `muckrock-mcp`.

```bash
heroku create muckrock-mcp-staging --team muckrock

# Share the main app's database and Redis, rather than copies
heroku addons -a muckrock-staging            # find the add-on names
heroku addons:attach <postgres-addon> -a muckrock-mcp-staging --as DATABASE
heroku addons:attach <redis-addon>    -a muckrock-mcp-staging --as REDIS
heroku addons:attach <papertrail-addon> -a muckrock-mcp-staging

heroku buildpacks:add -a muckrock-mcp-staging https://github.com/SectorLabs/heroku-buildpack-git-submodule
heroku buildpacks:add -a muckrock-mcp-staging heroku/python
heroku buildpacks:add -a muckrock-mcp-staging heroku-community/multi-procfile
```

The MCP app needs no Node, nginx or Heroku CLI buildpacks, and no `Aptfile`
packages: it renders no templates or assets. It does need the git-submodule
buildpack, because filing imports the private `gloo` submodule.

### Config vars

Settings read the main app's config at import, so copy all of the main app's
vars except those its add-ons set, then add these:

| Var                      | Value                                     |
| ------------------------ | ----------------------------------------- |
| `PROCFILE`               | `Procfile.mcp`                            |
| `DJANGO_SETTINGS_MODULE` | same as the main app                      |
| `MCP_RESOURCE_URL`       | `https://mcp.muckrock.com/mcp`            |
| `MCP_ALLOWED_HOSTS`      | `mcp.muckrock.com` (comma separated)      |
| `MCP_ALLOWED_ORIGINS`    | empty unless browsers call it directly    |
| `MCP_THREAD_LIMIT`       | tool threads per worker; see below        |
| `WEB_CONCURRENCY`        | uvicorn workers per dyno                  |
| `CONN_MAX_AGE`           | e.g. `60`, shorter than the main app's    |

`MCP_ALLOWED_HOSTS` must list the app's hostname; requests for any other host
are refused with 421.

### Domain

```bash
heroku domains:add mcp.muckrock.com -a muckrock-mcp   # then CNAME it at DNS
heroku certs:auto:enable -a muckrock-mcp
```

## Deploys

Both apps auto-deploy from GitHub. The main app owns migrations: the MCP app's
release phase only runs `migrate --check`, which fails while the main app's
migrations are unapplied. If the MCP release fails that way, redeploy it once
the main app has released.

Smoke test after a deploy:

```bash
curl https://mcp.muckrock.com/health                                    # 200
curl https://mcp.muckrock.com/.well-known/oauth-protected-resource/mcp  # 200
curl -X POST https://mcp.muckrock.com/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'                    # 401
```

Then call `whoami` from the MCP Inspector with a token.

## Review apps

Each review app gets a companion MCP app, named like the review app with
`-pip-` swapped for `-mcp-` (`muckrock-mcp-2393-mcp-r-abc123`), so MCP changes
are QA'd on the PR's review app. `muckrock/mcp_server/review_app.py` runs it:

| Hook            | Command   | What it does                                                    |
| --------------- | --------- | --------------------------------------------------------------- |
| `postdeploy.sh` | `create`  | creates the companion once the review app's database is migrated |
| release phase   | `release` | on each later push, syncs config and rebuilds at the new commit |
| `teardown.sh`   | `destroy` | deletes the companion                                           |

The companion attaches the review app's own add-ons, copies its config (less
`HEROKU_*` and add-on vars), sets the MCP vars and builds the same commit from
GitHub. Production's release phase runs the `release` command too; it does
nothing outside a review app.

To QA, find the companion's URL with `heroku apps:info -a <companion>` and point
the MCP Inspector at `<url>/mcp` with a staging Squarelet token. The companion
finishes building a few minutes after the review app.

Failures never fail the review app. Search its release or postdeploy log for
`MCP companion`: the line names the error, or links the companion's build log.

## Keeping config in sync

Heroku can't share config between apps, so a rotated secret has to be set on
both. After changing any config var on the main app, run:

```bash
python -m muckrock.mcp_server.heroku_config_diff muckrock muckrock-mcp
```

It lists vars missing from either app and vars whose values differ, without
printing values, and exits 1 on any drift. Add-on vars, and the per-app vars
listed in `IGNORED` in that module, are skipped.

## Database connections

Each tool call runs in a worker thread that holds its own Postgres
connection, for up to `CONN_MAX_AGE` seconds. The most the MCP app can hold is:

```
dynos × WEB_CONCURRENCY × MCP_THREAD_LIMIT
```

That, plus the main app's web and Celery connections, must stay under the
Postgres plan's limit (500 on Standard-2). Check peak use in Papertrail
(`sample#active-connections`) before raising any of the three.

## Logs and monitoring

- Every tool call logs one line, `mcp tool <name> user=<uuid> <ms>ms <outcome>`,
  where outcome is `ok`, `error` or `exception`. Search Papertrail for
  `mcp tool` to see volume and latency per tool.
- Sentry events from this app carry the tag `service=mcp`.
- Django's logging config silences uvicorn's own startup and access logs;
  the Heroku router still logs each request.
- Scout doesn't instrument this app yet.
