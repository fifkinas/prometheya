---
name: backend-tests
description: Run the backend pytest suite — locally against dev db/redis, or inside the backend container via the docker-cp dance (tests are deliberately excluded from the image)
---

# Running backend tests

Backend tests use the real schema, so **db + redis must be up** (`docker-compose up -d db redis` is enough for a local run).

## Locally (fastest loop)

```bash
cd Backend
pip install --no-deps -r requirements-dev.txt
python -m pytest                          # everything
python -m pytest tests/test_daily_export.py -q
python -m pytest -k "ownership"           # by name
```

## Inside the backend container

`docker compose exec backend pytest` does NOT work on its own: `.dockerignore` keeps `tests/`, `pytest.ini` and `requirements-dev.txt` out of the image deliberately, so pytest itself is not installed either. Copy them in first. Since «M2-20i» (03.10.2026) the container runs as uid 1000, so installing and running the suite inside it takes `-u 0`; reading a script copied in (the two checks below) works as that user:

```bash
docker compose cp Backend/tests backend:/app/
docker compose cp Backend/pytest.ini backend:/app/
docker compose cp Backend/requirements-dev.txt backend:/app/
docker compose exec -T -u 0 backend pip install -q --no-deps -r /app/requirements-dev.txt
docker compose exec -T -u 0 backend python -m pytest -q
```

**The backend image bakes the code in**, so after editing anything under `Backend/`, rebuild before running tests against the container — `docker-compose restart backend` runs the *old* code:

```bash
docker compose up -d --build backend
```

## Related CI-parity checks

```bash
# Does a migration survive a database that is already broken? (docs/database.md)
docker compose cp scripts/check_migration_repairs.py backend:/app/
docker compose exec -T -w /app backend python check_migration_repairs.py

# Does the nightly backup restore? Must run in the backend container —
# it is the client version there that matters. (docs/backups.md)
docker compose cp scripts/check_backup_restore.py backend:/app/
docker compose exec -T -w /app backend python check_backup_restore.py
```

Safety note: the test suite must never reach api.telegram.org — an autouse fixture stubs `telegram_service.send_message`. Before touching notification code or fixtures, read `docs/testing.md`.
