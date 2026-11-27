# WMS API (Django REST Framework)

Backend for the 5×5 warehouse management system. The primary docs (overview, design,
AI usage, hosted links) are in the UI repository: **[wms-ui](https://github.com/ShaanSolanki/wms-ui)**
(`README.md`, `DESIGN.md`, `AI_USAGE.md`).

## Runtime

- Python **3.12** (CI) and 3.13 (development). Django 5.1, DRF 3.15.
- SQLite locally / in evaluation, PostgreSQL (Neon) when hosted.

## Local setup

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

export SQLITE_PATH=./db.sqlite3    # optional; defaults to ./db.sqlite3
export EVAL_ADMIN_PASSWORD=...     # choose your own disposable values
export EVAL_AUDITOR_PASSWORD=...
export EVAL_TECHNICIAN_PASSWORD=...

python manage.py migrate --noinput
python manage.py seed_demo
python manage.py runserver 127.0.0.1:8000 --noreload
```

- Health: `GET /health/` returns `200 {"status": "ok"}` without auth (the evaluator's `ready_path`).
- API docs (Swagger): `/api/docs/`. OpenAPI schema: `/api/schema/`.

## Commands

| Command | What it does |
|---|---|
| `python manage.py seed_demo` | **Idempotent.** Creates or updates the 3 demo users from `EVAL_*` env vars (a role with no password var is skipped with a warning; there is no default password), ensures 25 locations and shuttle `SH-01`, and adds 7 days of sample history **only if no movements exist yet**. Never deletes data. |
| `python manage.py reset_demo --yes` | **Destructive.** Deletes all pallets and movements, then re-seeds. Refuses unless the DB is SQLite at an explicitly set `SQLITE_PATH`, so it cannot touch the hosted database. |
| `python -m pytest` | API test suite (permissions matrix, load/unload rules, concurrency guards, users, seed, history). |

The 25 locations are also created by data migration `warehouse/0002`, so a freshly migrated
database always has the floor.

## Environment variables

| Name | Default | Purpose |
|---|---|---|
| `SQLITE_PATH` | `./db.sqlite3` | SQLite file (local/evaluation). Ignored when `DATABASE_URL` is set. |
| `DATABASE_URL` | unset | Hosted Postgres, e.g. Neon with `sslmode=require`. |
| `DJANGO_SECRET_KEY` | random per process (warning logged) | Set it when hosted. Without it, tokens stop working after a restart. |
| `DJANGO_DEBUG` | `0` | `1` for local debugging only. |
| `DJANGO_ALLOWED_HOSTS` | `127.0.0.1,localhost` | Comma-separated. |
| `CORS_ALLOWED_ORIGINS` | `http://127.0.0.1:5173,http://localhost:5173` | The UI origin(s). |
| `CSRF_TRUSTED_ORIGINS` | empty | Only needed for `/admin/` behind HTTPS. |
| `EVAL_{ADMIN,AUDITOR,TECHNICIAN}_USERNAME` | `demo_admin`, `demo_auditor`, `demo_technician` | Demo usernames. |
| `EVAL_{ADMIN,AUDITOR,TECHNICIAN}_PASSWORD` | none | Demo passwords. Never committed. |
| `LOGIN_RATE` | `30/min` | Login throttle per client. |

See `.env.example` (placeholders only).

## Local vs hosted

| | Local / evaluation | Hosted |
|---|---|---|
| Database | SQLite at `SQLITE_PATH` | Neon Postgres via `DATABASE_URL` |
| Locking | SQLite serialises writers (database-level lock) | `SELECT ... FOR UPDATE` row lock on the location |
| Secret key | random per process if unset | fixed `DJANGO_SECRET_KEY` |
| Server | `runserver` | `gunicorn config.wsgi`, static files via WhiteNoise |

In both, the partial unique constraints are the final guarantee against two pallets in one location.

## Hosting (free tier)

- **Database:** Neon Postgres (free). `DATABASE_URL` with `sslmode=require`.
- **API:** Render free web service.
  - Build: `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate --noinput && python manage.py seed_demo`
  - Start: `gunicorn config.wsgi`
  - Env: `DATABASE_URL`, `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS=<service>.onrender.com`,
    `CORS_ALLOWED_ORIGINS=https://<ui-host>`, `PYTHON_VERSION=3.12.8`, and the six `EVAL_*` values
    (hosted demo passwords are entered in the Render dashboard only).
- The free service sleeps after ~15 minutes idle; the first request then takes ~50 s.
  Data lives in Neon, not on Render's ephemeral disk.

## Endpoints

```
GET  /health/                               no auth
POST /api/auth/login/  /api/auth/refresh/  /api/auth/logout/      GET /api/auth/me/
GET  /api/warehouse/                        25 cells, ETag / If-None-Match -> 304
POST /api/pallets/load/                     technician, admin; optional Idempotency-Key header
POST /api/locations/{code}/unload/          technician, admin; body {expected_pallet_id}
GET  /api/pallets/?status=&q=&location=     all roles      GET /api/pallets/{id}/
GET  /api/movements/?limit=                 auditor, admin
GET  /api/shuttle/                          all roles
GET  /api/dashboard/summary/                auditor, admin
GET  /api/dashboard/history/?days=7         auditor, admin
GET/POST /api/users/   GET/PATCH /api/users/{id}/   POST /api/users/{id}/reset-password/   admin
```

Errors always use one shape: `{"error": {"code", "message", "fields"}}`.
