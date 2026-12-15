# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `deploy/docker-compose.yml` publishes `${PORT:-8000}` on all interfaces, sets `ADMIN_PASSWORD` from the environment, and stores tenant files in the named volume `config`. `install.sh` copies the first tenant into that volume. The local `docker-compose.yml` still bind-mounts `./config` and listens on `127.0.0.1:8000`.
- **Unreleased `${API_ROOT}/v2`**, off unless the tenant sets `API_V2=true`. `API_V1` (default `true`) gates the whole `/v1` prefix the same way. A tagged router also needs its existing `API_*` toggle (`API_MINCUT`, `API_FEATURES`, …), on every version. v2 endpoints: `GET /om/mincuts`, `GET /om/mincuts/{id}` (flat body, optional GeoJSON), and feature edit reviews under `/features/reviews`.
- Plugins declare `API_VERSIONS` (default `("v1",)`) and are registered on each declared mount.
- MCP tools take a `version` (default `v1`). A tool is exposed only when that version's toggle and its feature toggle are both on. The server stays at `${API_ROOT}/v1/mcp/`.

### Changed

- `deploy/docker-compose.yml` is compatible with Swarm. The app starts before the previous one stops. The worker, beat and Redis stop first so the queue is not split. The app healthcheck `start_period` is 300s. Compose ignores the Swarm block.
- `JOBS_RECONCILE_INTERVAL_SECONDS` sets how often the job check runs and how long a `created` job must wait before that check enqueues it again. The default is 300 seconds. Restart the worker and beat after changing it.
- A tenant can set `JOBS_STALE_AFTER_SECONDS` and `JOBS_MAX_RUNNING_SECONDS` (`job_type:seconds`) from the admin `jobs` object. Omitted values keep the process default and the job class limit. `0` disables that ceiling. Restart the worker and beat after changing them.
- Admin tenant create and update accept `extra`, a map of env keys this API does not model. Those keys are stored on the tenant and written to `config/tenants/<id>.env`. Omit `extra` to keep the current map; send `{}` or `null` to clear it. A key this API already owns is rejected. Plugins read their tenant keys from that file. Process-wide plugin settings stay in the API `.env`.

### Fixed

- Celery worker and beat set `PYTHONPATH=/app` so `import plugins.<id>` succeeds after Celery removes the working directory from `sys.path`.
- Production `celery-worker` and `celery-beat` drop to the non-root `app` user after fixing volume permissions (same entrypoint as `app`), so Celery no longer warns about running with superuser privileges.
- On worker start, jobs left in `created` are enqueued again, jobs left in `running` are repaired and rerun on the same id, and jobs left in `cancelling` are closed.
- A `created` job whose queue message is gone stays `created` when Redis rejects the enqueue. The 5-minute check enqueues it again once it is older than that interval. Creating a job through the API still marks it `failed` when Redis rejects the first enqueue.

### Security

- **Keycloak tokens are accepted only for this tenant.** Hub tenants share issuer, signing key, client, and role names, so a token was valid on every host that used the same realm. `verify_token` now requires the `tenant_id` claim to equal `KEYCLOAK_TENANT_ID` (admin `auth.keycloak.tenant_id`). **Breaking:** an empty id refuses every Bearer token while `KEYCLOAK_TENANT_ID_REQUIRED` is `true` (the default). A realm of its own, including the local `giswater` realm, sets `KEYCLOAK_TENANT_ID_REQUIRED=false`. A set id is still compared when that flag is `false`. Audience was already `KEYCLOAK_CLIENT_ID`.

## [1.10.1] - 2026-11-13

### Fixed

- **`version` shape on database error** (no duplicate db key).

## [1.10.0] - 2026-11-11

### Added

- **`page` on `GET /features` collections** (nodes, arcs, links, connecs, gullies, and their GeoJSON routes). 1-based. Omit `orderBy` and rows are ordered by the feature id. Walk pages until `currentPage` >= `lastPage`. `page` > 1 needs Giswater DB ≥ 4.18.0 (`OFFSET` in `gw_fct_getfeatures`).

### Changed

- **`GISWATER_DB_MIN_VERSION`** default raised to **4.17.8**. Compatibility table: **1.10.x → Giswater DB ≥ 4.17.8**.
- **`GET /features` collections** order by the feature id when `orderBy` is omitted. `lastPage` is the last 1-based page (`ceil(total / limit)`).
- API docs (`${API_ROOT}/v1/docs` and `${API_ROOT}/admin/docs`) use Scalar instead of Swagger UI. Tag groups start collapsed. The sidebar search covers endpoints, tags, and models. Schemas are in the Models section.

### Deprecated

- **`${API_ROOT}/v1/docs/oauth2-redirect`** as the docs OAuth redirect URI (`DEPRECATED #44`; removal in **2.0.0**). The docs still use it, so existing Keycloak clients keep working. Add `https://<tenant>.<BASE_DOMAIN>${API_ROOT}/v1/docs` to *Valid redirect URIs* now; 2.0.0 switches to it and drops the old route.

### Fixed

- Pooled connections that Postgres or a firewall closed while idle (often after ~2h with one worker) are detected on checkout and replaced, instead of failing the next request. TCP keepalives default to 60s unless `DATABASE_URL` sets them.

## [1.9.1] - 2026-11-05

### Fixed

- Plugins folder is now a Python module.

## [1.9.0] - 2026-11-05

### Added

- **`/cmms` visits and attachments** (list, get, create, update, delete, file download), gated by `API_CMMS`. Writes go to the singleton `cmms` schema; the DB user needs `role_cmms`. Uploads are stored under `FILES_DIR` (default `data/files`, Docker volume `giswater_api_files`) at `{dir}/{tenant_id}/cmms/{attachment_id}/`, capped by `FILES_MAX_UPLOAD_MB` (default 100, 413 over the limit). `FILES_PUBLIC_URL` is the optional public base for stored paths. Admin tenant JSON exposes the three settings as `files`. Images and PDFs get a thumbnail; large images and HEIC/HEIF are resized (Pillow, pillow-heif, pypdfium2).
- Tenant setting `KEYCLOAK_USERNAME_CLAIM` (default `preferred_username`, admin `auth.keycloak.username_claim`). The named JWT claim is the DB role for `SET ROLE`. If it is missing, the API falls back to `preferred_username`, then `sub`.
- **CMMS MCP tools**: `list_visits`, `get_visit`, `create_visit`, `update_visit`, `delete_visit`, `list_attachments`, `get_attachment`. File upload stays on the REST API.
- Tenant settings `ROLE_BASIC`, `ROLE_OM`, `ROLE_EDIT`, `ROLE_EPA`, `ROLE_PLAN`, `ROLE_ADMIN` and `ROLE_SYSTEM` (defaults are the capability ids, admin `roles.<id>`). `require_capability` resolves the Keycloak or basic-auth role name from the matching setting. Comma-separated names are OR. Unset keeps the capability id. Checks are exact names; a higher Giswater role does not imply a lower one.
- **Alembic revision `0003_gwapi_capability_roles`**: replaces the unused `gwapi.roles` rows from `0001` (`role_basic`, `role_edit`, `role_om`, `role_epa`, `role_master`) with `basic`, `om`, `edit`, `epa`, `plan`, `admin` and `system`.
- Worker Keycloak client settings `WORKER_KEYCLOAK_CLIENT_ID` / `WORKER_KEYCLOAK_CLIENT_SECRET` (fallback: `KEYCLOAK_CLIENT_*`). Jobs that need a service account use that `client_credentials` token.
- `role_connection` in `app/db/execution.py`: one `SET ROLE` for a multi-statement transaction. Callers commit on success; an exception rolls the transaction back, which clears both the role and the statements. `execute_sql*` signatures are unchanged.
- **Celery + Redis** background job transport: `app/celery_app.py`, `app/tasks/` (`execute_job`, `reconcile_stale_jobs`, worker runtime). Postgres (`gwapi.jobs`) remains the source of truth; Redis is broker-only.
- **Alembic revision `0002_gwapi_jobs`**: creates `gwapi.jobs` (progress column, indexes) as part of the API-owned schema.
- Job progress reporting (`app/jobs/progress.py`) and background-job Keycloak auth (`app/jobs/worker_auth.py`). Jobs use a service account (`client_credentials`), preferring `WORKER_KEYCLOAK_CLIENT_*` and falling back to `KEYCLOAK_CLIENT_*`.
- Docker Compose services: `redis`, `celery-worker`, `celery-beat` (dev and production `deploy/docker-compose.yml`).
- Tests: `test_jobs_execute_task`, `test_jobs_reconcile`, `test_jobs_registry`.

### Fixed

- Drop session temp tables when a pooled connection is returned, so a later request does not fail on objects owned by another role (mincut and other graph functions).

## [1.8.1] - 2026-09-28

### Fixed

- Only upgrade once, don't let all workers try to upgrade at the same time.

## [1.8.0] - 2026-09-23

### Added

- **Curated MCP server** at `${API_ROOT}/v1/mcp/` (Streamable HTTP). One FastMCP instance per tenant, task-shaped tools over the REST API, gated by process `MCP_ENABLED` and per-tenant `API_MCP`.
- **`GET ${API_ROOT}/v1/schemas`**: list Giswater project schemas (`sys_version`) with `project_type`, version, and optional `epsg`.
- **`GET ${API_ROOT}/v1/crm/hydrometers`**: read hydrometers (`code` / `connecId` / `dmaId` / `mincutId` / `customerCode` / `limit`). Joins `v_hydrometer` / `ve_connec`; rows expose `connec_id`, `dma_id`, `customer_code`.
- **`/features` endpoints**: typed filters for nodes/arcs/links/connecs/gullies (list + GeoJSON collection + by-id fields, form, and GeoJSON Feature), gated by `API_FEATURES`.
- **`GET ${API_ROOT}/v1/streets`** and **`GET ${API_ROOT}/v1/streets/{id}/arcs`**: street-axis search and candidate arcs (`streetaxis_id` union spatial buffer). Gated by `API_BASIC`.

### Changed

- **`GISWATER_DB_MIN_VERSION`** default raised to **4.17.0** (refactored `gw_fct_getfeatures` with `featureType` / `outputFormat`). Compatibility table: **1.7.x → Giswater DB ≥ 4.17.0**.
- **`gw_fct_getprofilevalues` extras key** `midNodes` → `midFeatures` (`app/services/om/profile_service.py`).
- **Profile arc `omunit_id`** is optional (widen). Rows that omit it no longer 500.
- **Hydrometer writes** map REST camelCase to `gw_fct_set_hydrometers` keys (`hydro_number`, `feature_customer_code`, `state_id`, …). `customerCode` is the CRM link; `connecId` is resolved to `ve_connec.customer_code`.
- **Mincut request bodies** (`POST /om/mincuts`, `PATCH /om/mincuts/{id}`, `POST .../start`, `end`, valve toggles) take a JSON object (`Mincut*Params`). Create takes `arcId` or `coordinates` (exactly one). Toggle routes still accept a bare boolean.

### Deprecated

- **`GET /om/dmas/{dma_id}/connecs`**: prefer `GET /features/connecs?dma_id={dma_id}`.
- **`middle_nodes`** on `POST /om/profiles` (`DEPRECATED #37`; removal in **2.0.0**). Use `middle_features`. If both are sent, `middle_features` wins.
- **Hydrometer `connecId` on write**: prefer `customerCode`. `connecId` is still resolved to the connec's `customer_code`.
- **Bare boolean body** on `POST /om/mincuts/{id}/valves/{valve_id}/toggle-unaccess` and `toggle-status`. Prefer `{"use_psectors": false}`. Scalar `true`/`false` is still accepted.

## [1.7.0] - 2026-08-05

### Added

- **Swagger UI OAuth2** for tenant docs (`${API_ROOT}/v1/docs`): Authorize schemes follow `AUTH_MODE` — `keycloakPassword` (direct access grant) and `keycloakAuthCode` (authorization-code + PKCE redirect) when `AUTH_MODE=keycloak`, plus existing Basic schemes. See [`app/core/openapi.py`](app/core/openapi.py).
- **`POST ${API_ROOT}/v1/auth/token`** Keycloak token proxy (`app/api/v1/endpoints/auth.py`): password / authorization_code / refresh_token grants; injects `KEYCLOAK_CLIENT_SECRET` server-side so the browser never sees it. Rate-limited.
- **Local Keycloak** Compose profile (`docker compose --profile keycloak up -d keycloak`): imports realm `giswater` / client `giswater-api` / user `test`/`test` for Swagger Authorize. Docs: [`docker/keycloak/README.md`](docker/keycloak/README.md).
- **[`docs/API_REQUESTS.md`](docs/API_REQUESTS.md)**: curl/httpx examples for every `AUTH_MODE` and the platform admin API.

### Changed

- Dependency bumps: `cryptography` 46.0.7 → 50.0.0, `pyjwt` 2.12.1 → 2.13.0, `pytest` 8.3.4 → 9.0.3; add `python-multipart` (required by the token proxy form body).

### Fixed

- Keycloak Docker realm import and valid redirect URIs for the Swagger OAuth2 redirect path.

## [1.6.2] - 2026-07-30

### Fixed

- Commit after SET ROLE to fix connection pooling.

## [1.6.1] - 2026-07-30

### Fixed

- Drop session-level SET ROLE before the connection goes back into the pool.

## [1.6.0] - 2026-06-22

### Added

- **Alembic-managed `gwapi` schema** (`alembic/`, `app/db/migrate.py`): the API-owned schema (basic-auth tables + audit logs) is now versioned with plain-SQL migrations instead of runtime DDL. psycopg remains the runtime driver; SQLAlchemy is only the engine Alembic needs. New CLI: `giswater-api db upgrade|current|history`. See [`docs/DATABASE_MIGRATIONS.md`](docs/DATABASE_MIGRATIONS.md).
- **`DB_AUTO_MIGRATE`** (default `true`, no `.env` change required) and **`DB_MIGRATE_TIMEOUT`** (default `30`): control whether `alembic upgrade head` runs per tenant on startup or is deferred to a manual `giswater-api db upgrade` in a maintenance window.
- **Legacy `log` schema compatibility resolver** (`app/db/schema.py` `resolve_log_targets`): audit reads/writes target `gwapi.http_logs` / `gwapi.db_logs` once migrated and transparently fall back to legacy `log.gw_api_logs*` table names until then (`DEPRECATED #28`; removed in 2.0.0).
- Migration integration tests (`tests/test_db_migrations.py`) and CLI `db` smoke tests.

### Changed

- **`app/db/`** — `schema.py` (constants + schema resolver), `partitions.py` (runtime partition DDL), and `migrate.py` (Alembic runner) added; runtime DDL bootstrap (`bootstrap/{log,gwapi}.py`) removed in favor of Alembic.
- **API-owned audit log tables moved from the `log` schema to `gwapi`** (`gwapi.http_logs`, `gwapi.db_logs`; renamed from legacy `gw_api_logs` / `gw_api_logs_db`). On upgrade, the tables and their rows are relocated automatically; 1.6.0 keeps reading/writing `log.gw_api_logs*` until the migration runs, so there is no HTTP/API contract change. `gwapi` is now the single API-owned schema (auth + audit logs).

### Deprecated

- **`log` schema** for API audit tables (`DEPRECATED #28`; removal in **2.0.0**). After upgrading, move any external SQL/reporting that reads `log.gw_api_logs*` to `gwapi.http_logs` / `gwapi.db_logs`.

### Removed

- Runtime DDL bootstrap modules (`app/db/bootstrap/`); schema creation is now handled by Alembic.

### Migration notes

- **1.5.0 -> 1.6.0 with unchanged `.env`:** restart only. Auto-migrate relocates the audit tables into `gwapi`; tenants keep working.
- **Controlled window:** set `DB_AUTO_MIGRATE=false`, deploy, then run `giswater-api db upgrade --all`. The API serves against `log.*` until the upgrade completes.
- Rolling back the image alone is insufficient once a schema move has completed — run `alembic downgrade` or restore from backup first.

## [1.5.0] - 2026-06-19

### Added

- **Service layer** (`app/services/`): business logic extracted from FastAPI routes into HTTP-agnostic services (`ServiceContext`, domain services for basic/CRM/OM/EPA/routing/system/admin). HTTP handlers and the CLI share the same code path.
- **`giswater-api` CLI** (`app/cli/`, Click): console script entry point after `pip install -e .`. Commands:
  - `admin tenants list|get` — platform tenant registry
  - `admin users list|create` — gwapi user management (basic-auth tenants)
  - `tenant --tenant … --schema … ready` — tenant readiness probe (exit code 1 when not ready)
  - `tenant … crm insert-hydrometer` — example tenant-scoped CRM operation
  - Global `--tenants-dir` overrides `TENANTS_DIR` outside the FastAPI lifespan
- **`app/api/exception_handlers.py`**: centralized mapping of service-layer exceptions to HTTP responses (replaces per-route error handling).
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) (package map, dependency rules, where to add code) and [`docs/VERSIONING.md`](docs/VERSIONING.md) (API/DB versioning policy).
- CLI smoke test (`tests/test_cli_smoke.py`).

### Changed

- **FastAPI-aligned internal layout** (no HTTP path, env var, or behavior changes). `app/` is now split into standard subpackages:
  - `app/api/` — `deps.py` (was `dependencies.py`), `v1/` (`router.py` wiring + `endpoints/` tenant routers), and `admin/` (`tenants.py`, `users.py`, `router.py`).
  - `app/core/` — `config.py`, `constants.py`, `exceptions.py` (dependency-free leaf). `AUTH_MODES` / `DEPRECATED_KEYCLOAK_ENABLED_ISSUE` now live in `core/config.py`, fixing a latent `config`<=>`auth` import cycle.
  - `app/auth/` — `session.py` (was `auth.py`), `keycloak.py`, `users.py` (was `gwapi_users.py`), `schemas.py` (`ApiUser` + gwapi user DTOs), `constants.py`.
  - `app/db/` — `manager.py` (was `database.py`), `context.py`, `execution.py`, `version.py`, `log_store.py`, and `bootstrap/{log,gwapi}.py` (the old `app/schemas.py` DDL).
  - `app/tenancy/` — `registry.py` (was `tenant.py`), `state.py`, `host_middleware.py`.
  - `app/middleware/request_logging.py` (was `app/logging.py`, no longer shadows stdlib `logging`).
  - `app/schemas/` now holds all Pydantic request/response models (was `app/models/`).
  - `app/utils/` slimmed into focused modules: `body.py`, `version.py` (merges `giswater_version.py`), `rate_limit.py`, `plugins.py`, `log_setup.py`, `routing.py`.
- All v1 and admin route handlers are now thin wrappers: `CommonsDep` → `get_service_context()` → service method → JSON response.
- OpenAPI `description` metadata added or improved across admin, system, and tenant endpoints.
- README updated with CLI usage examples and the new package layout.

### Fixed

- Service-layer exceptions are re-raised after handling so FastAPI's registered exception handlers produce the correct HTTP status and body (instead of being swallowed or mapped inline in routes).

### Removed

- `app/api/http_errors.py` (superseded by `exception_handlers.py`).

## [1.4.0] - 2026-06-12

### Added

- Per-tenant **`AUTH_MODE`** (`none` | `basic` | `keycloak`) for tenant API authentication.
- **`basic`** mode: HTTP Basic auth backed by the `gwapi` schema (`gwapi.users`, roles, user CRUD via admin API).
- Unified **`ApiUser`** identity with **`require_role()`** FastAPI dependency.
- [`app/schemas.py`](app/schemas.py) centralizes DDL bootstrap for `log` and `gwapi` schemas.
- Install script for production deployment (single-tenant)

### Deprecated

- **`KEYCLOAK_ENABLED`** per-tenant env var (shim maps to `AUTH_MODE`; removal in **2.0.0**, `# DEPRECATED #22`).
- Admin API top-level **`keycloak`** block (use **`auth.mode`** + **`auth.keycloak`**).

## [1.3.2] - 2026-06-08

### Fixed

- Sector and expl ID fields are lists of integers

## [1.3.1] - 2026-05-28

### Fixed

- Skip DB logging for tenant health probes (`${API_ROOT}/v1/health`), matching global and admin health.

## [1.3.0] - 2026-05-19

### Added

- **`LOG_DB_RESPONSE_MAX_BYTES`** (default `8192`): truncate the raw DB function payload stored in `log.gw_api_logs_db.response_json` (captured by `execute_procedure`). Prevents huge JSON responses from bloating the API DB log table. Set to `0` to disable truncation. Independent from `LOG_DB_MAX_BODY_BYTES`, which only caps HTTP request/response bodies in `log.gw_api_logs`.

## [1.2.0] - 2026-05-19

### Added

- **Single-tenant routing mode** (`SINGLE_TENANT_ID`): when set, all `${API_ROOT}/v1/*` requests resolve to that tenant regardless of `Host`, and `${API_ROOT}/admin/*` is reachable on the same host/IP. Enables IP-only or single-host production deployments without DNS or fake `Host` headers. `BASE_DOMAIN` is ignored for routing in this mode. When unset, DNS-based multi-tenant routing via `BASE_DOMAIN` is unchanged.

### Changed

- **Configurable API root**: all surfaces now live under a single env-driven prefix (`API_ROOT`, default `/giswater`). Tenant API at `${API_ROOT}/v1`, admin at `${API_ROOT}/admin`, global health at `${API_ROOT}/health`, static at `${API_ROOT}/static`. Set `API_ROOT=/gw-api` to keep legacy v1.1 URLs.
- Log viewer (`/logs/ui`) now resolves its static asset URLs from `STATIC_PREFIX` instead of hardcoded `/gw-api/static`.
- `deploy/nginx.conf.example`, `scripts/smoke_test.sh`, and `docker-compose.yml` healthcheck updated to use `${API_ROOT}` (default `/giswater`).
- Public URLs moved from `/gw-api/...` to `/giswater/...` by default. Deployments that need the old paths must set `API_ROOT=/gw-api`; clients, Keycloak callbacks, probes, and any hardcoded URLs must be updated accordingly.

## [1.1.0] - 2026-05-11

### Changed

- Serve everything under `/gw-api`.

## [1.0.0] - 2026-05-07

### Added

- **Production runtime**: `gunicorn` + `uvicorn.workers.UvicornWorker` with `gunicorn.conf.py` (workers from `WEB_CONCURRENCY`, timeouts, max-requests).
- **Logging defaults**: `LOG_HTTP_BODY_CAPTURE` default **on** (bodies truncated via `LOG_DB_MAX_BODY_BYTES`); `LOG_DB_SAMPLE_RATE` default **1.0** for full request audit; response buffering only when capture enabled.
- **DB compatibility gate**: `GISWATER_DB_VERSION_CHECK` / `GISWATER_DB_MIN_VERSION` integrated into tenant `GET /gw-api/v1/ready`.
- **Golden prod env**: `.env.prod.example`; deployment checklist `docs/DEPLOYMENT_CHECKLIST.md`.
- **Post-deploy smoke**: `scripts/smoke_test.sh`; pytest operability smoke (`tests/test_operability.py`).
- **Version parsing helper**: `app/giswater_version.py`.

### Changed

- **Dockerfile** CMD uses Gunicorn instead of bare `uvicorn`.
- **Hot paths**: narrower `psycopg.Error` handling in DB/SQL utilities and admin log queries; routing/Valhalla helpers avoid bare `except`.
- **Documentation**: README deployment, compatibility table for 1.x, logging and probe guidance.

### Security

- Payload retention is truncated and skippable: set `LOG_HTTP_BODY_CAPTURE=false` for metadata-only, or lower `LOG_DB_SAMPLE_RATE` if the DB log table is under pressure.

### Removed

- Runtime `print(...)` usage in favor of structured logging.

## [0.9.0] - 2026-04-08

### Added

- Multi-tenant support (host-based routing, tenant registry, admin API).
- Keycloak admin client id.
- Execute upsert on utils and new upsert endpoint for dscenario objects.

## [0.8.3] - 2026-03-26

### Added

- Github workflow to publish on Docker Hub

### Security

- Bumped `requests` version

## [0.8.2] - 2026-03-25

### Changed

- Dscenario object_id management & various fixes
- App icon

## [0.8.1] - 2026-03-24

### Security

- Bumped dependencies versions

## [0.8.0] - 2026-03-17

### Added

- Scripts to do releases
- pyproject.toml file
- EPA Dscenario endpoints

### Changed

- Profile validation model: node_id/arc_id are integers

## [0.7.0] - 2026-02-10

### Added

- DMA connecs endpoints
- Waterbalance endpoint
- Tests
- Database logging + endpoint to see them

### Changed

- DMA endpoints prefix

### Removed

- Hydraulic engine endpoints

## [0.6.0] - 2026-01-29

### Added

- Toggle valve status endpoint
- Get mincut valves endpoint
- Get mincut dialog endpoint
- Get features from polygon endpoint
- Profile endpoint
- Flow endpoint
- Get arc audit values endpoint

### Changed

- Valve unaccess endpoint
- Message level allowed values
- Linter (ruff)
- Configuration to .env file

## [0.5.0] - 2025-12-11

### Added

- This CHANGELOG file.
- Keycloak authorization support.
- `X-Device` and `X-Lang` headers.
- Functionality on mincut endpoints (start, end, cancel, delete)
- New endpoint: getlist.
- Exception handler class & function.

### Changed

- CI files and workflows.
- Hydrometer models.
- Mincut endpoints to be RESTful.
- Mincut models to be Pydantic objects.
- Mincut parameters & return models following gw_fct_setmincut refactor.
- Group common dependencies.

### Removed

- Deprecated code.
- Unused imports.

## [0.4.0] - 2025-11-05

### Added

- Option to fetch all feature types in getfeaturechanges.
- CRM endpoints and models (6 new endpoints).

### Changed

- Models for getfeaturechanges.
- Type of connecId to int.

## [0.3.4] - 2025-07-10

### Added

- DMA models.
- Fetch DMAs from database.
- Hydrometer models.

### Fixed

- Send parameters properly in getsearch endpoint.

## [0.3.3] - 2025-07-09

### Added

- Support for circular routes.

### Changed

- Start following [SemVer](https://semver.org) properly.
- Geometry field type in GetSelectorsData model.

### Fixed

- getsearch endpoint.
- Procedure call to gw_fct_getfeatures.

## [0.3.2] - 2025-06-27

### Added

- Call to gw_fct_getsearch.

### Changed

- GetFeatureChanges models to include node and connec features.

## [0.3.1] - 2025-06-26

### Added

- Maneuvers support for routing endpoints.

### Changed

- GetFeatureChanges response.

## [0.3.0] - 2025-06-19

### Added

- Routing endpoints.
- Search endpoint.

### Changed

- Group routers by Giswater toolbars.

## [0.2.0] - 2025-06-16

### Added

- Basic endpoint code structure for Features, Hydraulic engine, Mincut
  & Water balance.
- Docker configuration file.
- Plugin support.
- Basic test with pytest.
- Basic CI workflow.

[unreleased]: https://github.com/Giswater/giswater-api/compare/v1.10.0...main
[1.10.0]: https://github.com/Giswater/giswater-api/compare/v1.9.1...v1.10.0
[1.9.1]: https://github.com/Giswater/giswater-api/compare/v1.9.0...v1.9.1
[1.9.0]: https://github.com/Giswater/giswater-api/compare/v1.8.1...v1.9.0
[1.8.1]: https://github.com/Giswater/giswater-api/compare/v1.8.0...v1.8.1
[1.8.0]: https://github.com/Giswater/giswater-api/compare/v1.7.0...v1.8.0
[1.7.0]: https://github.com/Giswater/giswater-api/compare/v1.6.2...v1.7.0
[1.6.2]: https://github.com/Giswater/giswater-api/compare/v1.6.1...v1.6.2
[1.6.1]: https://github.com/Giswater/giswater-api/compare/v1.6.0...v1.6.1
[1.6.0]: https://github.com/Giswater/giswater-api/compare/v1.5.0...v1.6.0
[1.5.0]: https://github.com/Giswater/giswater-api/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/Giswater/giswater-api/compare/v1.3.2...v1.4.0
[1.3.2]: https://github.com/Giswater/giswater-api/compare/v1.3.1...v1.3.2
[1.3.0]: https://github.com/Giswater/giswater-api/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/Giswater/giswater-api/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/Giswater/giswater-api/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/Giswater/giswater-api/compare/v0.9.0...v1.0.0
[0.9.0]: https://github.com/Giswater/giswater-api/compare/v0.8.3...v0.9.0
[0.8.3]: https://github.com/Giswater/giswater-api/compare/v0.8.2...v0.8.3
[0.8.2]: https://github.com/giswater/giswater-api/compare/v0.8.1...0.8.2
[0.8.1]: https://github.com/giswater/giswater-api/compare/v0.8.0...0.8.1
[0.8.0]: https://github.com/giswater/giswater-api/compare/v0.7.0...0.8.0
[0.7.0]: https://github.com/giswater/giswater-api/compare/v0.6.0...0.7.0
[0.6.0]: https://github.com/giswater/giswater-api/compare/v0.5.0...0.6.0
[0.5.0]: https://github.com/giswater/giswater-api/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/giswater/giswater-api/compare/v0.3.4...v0.4.0
[0.3.4]: https://github.com/giswater/giswater-api/compare/v0.3.3...v0.3.4
[0.3.3]: https://github.com/giswater/giswater-api/compare/mv0.3.2...v0.3.3
[0.3.2]: https://github.com/giswater/giswater-api/compare/mv0.3.1...mv0.3.2
[0.3.1]: https://github.com/giswater/giswater-api/compare/mv0.3.0...mv0.3.1
[0.3.0]: https://github.com/giswater/giswater-api/compare/mv0.2.0...mv0.3.0
[0.2.0]: https://github.com/giswater/giswater-api/releases/tag/mv0.2.0
