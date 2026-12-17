#!/bin/bash

if [ -n "$HEROKU_APP_NAME" ] && [ "$DJANGO_ENV" = "staging" ]; then
  python3 "$(dirname "$0")/scripts/review_app_setup/review_app_domain.py" remove
  python3 "$(dirname "$0")/postdeploy.py" remove
  python -m muckrock.mcp_server.review_app destroy
fi