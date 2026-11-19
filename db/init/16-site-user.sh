#!/bin/sh
# Set the password of the site user torko_web (db/init/15-schemas.sql creates the role with no password).
# docker-compose.yml passes TORKO_WEB_PASSWORD from .env. With no value, the role keeps no password and cannot log in.
set -e
if [ -n "$TORKO_WEB_PASSWORD" ]; then
    psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v pw="$TORKO_WEB_PASSWORD" <<'SQL'
ALTER ROLE torko_web PASSWORD :'pw';
SQL
fi
