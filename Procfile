web: DB_STATEMENT_TIMEOUT=25000 bin/start-nginx gunicorn -c config/gunicorn.conf muckrock.wsgi:application
scheduler: celery -A muckrock.core.celery worker -E -B --loglevel=INFO
worker: celery -A muckrock.core.celery worker -E -Q celery,phaxio --loglevel=INFO
release: python manage.py migrate --no-input && python manage.py collectstatic --no-input && python -m muckrock.mcp_server.review_app release
