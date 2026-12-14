#!/bin/sh
set -eu

if [ "${RUN_MIGRATIONS_ON_STARTUP:-true}" = "true" ]; then
    echo "Running Alembic database migrations..."
    python -m alembic upgrade head
fi

exec "$@"
