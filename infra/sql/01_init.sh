#!/bin/bash
# Runs once, on the first start of the Postgres container. One role per component.
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username postgres <<SQL
CREATE ROLE triage_owner LOGIN PASSWORD '${TRIAGE_OWNER_PASSWORD}';
CREATE ROLE triage_app   LOGIN PASSWORD '${TRIAGE_APP_PASSWORD}';
CREATE ROLE n8n          LOGIN PASSWORD '${N8N_DB_PASSWORD}';
CREATE ROLE litellm      LOGIN PASSWORD '${LITELLM_DB_PASSWORD}';
CREATE DATABASE triage  OWNER triage_owner;
CREATE DATABASE n8n     OWNER n8n;
CREATE DATABASE litellm OWNER litellm;
SQL
psql -v ON_ERROR_STOP=1 --username postgres --dbname triage -f /docker-entrypoint-initdb.d/02_schema.sql.tpl
