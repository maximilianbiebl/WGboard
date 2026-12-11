#!/bin/sh
set -eu

python manage.py collectstatic --noinput
python manage.py migrate --noinput
exec gunicorn wgboard.wsgi:application \
  --bind 0.0.0.0:8000 \
  --workers "${GUNICORN_WORKERS:-3}" \
  --timeout 30 \
  --access-logfile - \
  --error-logfile -
