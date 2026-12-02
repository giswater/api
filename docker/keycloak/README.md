# Local Keycloak (docs OAuth2)

Dev-only IdP so the docs **Authorize** buttons work (`keycloakPassword` + `keycloakAuthCode`).

## Start

```bash
docker compose --profile keycloak up -d keycloak
# (docker compose --profile keycloak up -d keycloak also works)
```

First pull is ~500MB; Keycloak needs ~30–60s after `start-dev` before it answers on `:8080`.

- Admin console: http://auth.localhost:8080/admin (`admin` / `admin`)
- Realm: `giswater` (imported from `giswater-realm.json`)
- Test user: `test` / `test` (realm roles `basic`, `om`, `edit`, `epa`, `plan`, `admin`, `system`)

## Point a tenant at it

In `config/tenants/<id>.env`:

```env
AUTH_MODE=keycloak
KEYCLOAK_URL=http://auth.localhost:8080
KEYCLOAK_REALM=giswater
KEYCLOAK_CLIENT_ID=giswater-api
KEYCLOAK_CLIENT_SECRET=giswater-api-secret
KEYCLOAK_ADMIN_CLIENT_ID=giswater-api-admin
KEYCLOAK_ADMIN_CLIENT_SECRET=giswater-api-admin-secret
KEYCLOAK_CALLBACK_URI=http://localhost:8000/giswater/v1/docs/oauth2-redirect
KEYCLOAK_TENANT_ID_REQUIRED=false
```

This realm is not the shared hub (`giswater-api` tokens have no `tenant_id` claim). Leave the check on and every token is refused.

Reload the tenant (restart the app, or `POST ${API_ROOT}/admin/tenants/<id>/reload`).

`auth.localhost` is intentional: browsers resolve `*.localhost` → `127.0.0.1` (published `:8080`), while the API container resolves the same name via the compose network alias on the Keycloak service.

## Docs

1. Open `${API_ROOT}/v1/docs` on a tenant host (or `localhost` with `DEV_ALLOW_TENANT_HEADER=true` + `X-Tenant-ID`).
2. **Authorize** → either:
   - **keycloakPassword**: username `test`, password `test` (client id pre-filled; leave client secret empty — the API proxy injects it).
   - **keycloakAuthCode**: redirects to Keycloak login (`test` / `test`).

Auth-code redirects back to `http://<host>:8000/.../docs/oauth2-redirect` (`DEPRECATED #44`; 2.0.0 moves it to `.../docs`). Keycloak only treats a **trailing** `*` as a wildcard (prefix match); `http://*.bgeo360.localhost:...` is a literal and will not match `acme.bgeo360.localhost`. The imported client allows `http://*` for local multi-tenant hosts. In real IdPs, register the exact tenant URL(s).

## Worker client (jobs)

Imported client `giswater-worker` (`giswater-worker-secret`) is confidential and service-account only. Its access token carries realm roles and a hardcoded `tenant_id=dev` claim (replace per tenant in real realms).

Point the tenant at it with `WORKER_KEYCLOAK_CLIENT_ID` / `WORKER_KEYCLOAK_CLIENT_SECRET`. Background jobs that need a service account use that token. People log in through `giswater-api`, which has service accounts off.

## Reset realm

`start-dev` uses an ephemeral store. Recreate the container to re-import:

```bash
docker compose --profile keycloak up -d --force-recreate keycloak
```
