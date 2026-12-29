#!/bin/sh
# Container entrypoint: bring the database schema up to date, then start the API.
set -e
alembic upgrade head
# Hosting platforms such as Railway tell the app which port to use via $PORT.
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
