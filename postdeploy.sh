#!/bin/bash

# Check that the script is running in a Heroku review app.
#
# This is inferred from the presence of a HEROKU_APP_NAME environment variable,
# which is automatically injected by Heroku into review apps.
# 
# By checking that we're in a "staging" environment, we have confidence that we're
# only copying staging data into an environment that expects to receive it.
set -e
if [ -n "$HEROKU_APP_NAME" ] && [ "$DJANGO_ENV" = "staging" ]; then
  # Restore the data from the staging app database backup to the review app database.
  LATEST_BACKUP=$(heroku pg:backups --app muckrock-staging \
    | awk '/Completed/ {print $1}' \
    | head -n 1)
  echo "Restoring backup $LATEST_BACKUP from staging to review app $HEROKU_APP_NAME..."
  heroku pg:backups:restore "muckrock-staging::$LATEST_BACKUP" DATABASE_URL \
    --app "$HEROKU_APP_NAME" \
    --confirm "$HEROKU_APP_NAME"

  # Attach the custom domain, DNS record and certificate when a custom base domain is set
  if [ -n "$REVIEW_APP_BASE_DOMAIN" ] && [ "$REVIEW_APP_BASE_DOMAIN" != "herokuapp.com" ]; then
    python3 "$(dirname "$0")/scripts/review_app_setup/review_app_domain.py" add
    heroku certs:auto:enable --app "$HEROKU_APP_NAME"
  fi
  # Call the Python postdeploy script to add the review app redirect URI
  python3 "$(dirname "$0")/postdeploy.py" add
fi

# No matter what environment we're in, ensure we run any Django migrations.
python manage.py migrate --noinput

# Start the review app's MCP companion once its database is migrated
python -m muckrock.mcp_server.review_app create
