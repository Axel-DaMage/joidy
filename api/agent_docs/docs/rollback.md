# Runbook — Backup y Rollback de Release

Procedimiento operativo para tomar un backup pre-release, verificarlo y revertir
un release si algo sale mal. Pensado para ejecutarse **antes** de taggear: un
plan de rollback inventado durante un incidente no es un plan.

> **Regla de oro:** la vía de rollback de base de datos es **restaurar el dump
> pre-release**. `alembic downgrade` **no** es la ruta de rollback — las
> migraciones destructivas (drops, rewrites) no son reversibles con datos.

## 1. Backup pre-release (obligatorio)

Ejecutar en **cada instalación** que se vaya a actualizar, antes de aplicar el
nuevo tag:

```bash
make db-backup          # o `joidy backup`
# produce data/backups/joidy-YYYYMMDD-HHMMSS.dump  (pg_dump -Fc)
```

Registrar el artefacto (nombre, tamaño en bytes, timestamp) en el issue de
tracking del release. Un backup sin registrar es un backup que no existe.

## 2. Verificación de restore (obligatorio)

Un backup que nunca se restauró no está verificado. Dos niveles:

```bash
make backup-verify      # round-trip: dump → restore a joidy_test_restore → health check
```

Verificación manual adicional en una DB descartable:

```bash
docker exec joidy-postgres-1 psql -U joidy -c 'CREATE DATABASE joidy_test_restore2'
docker exec -i joidy-postgres-1 pg_restore -U joidy -d joidy_test_restore2 < data/backups/<dump>.dump
docker exec joidy-postgres-1 psql -U joidy -d joidy_test_restore2 -c '\dt'   # tablas presentes
docker exec joidy-postgres-1 psql -U joidy -d joidy_test_restore2 \
  -c 'SELECT count(*) FROM notes'                                          # conteos plausibles
docker exec joidy-postgres-1 psql -U joidy -c 'DROP DATABASE joidy_test_restore2'
```

## 3. Rollback del release

Si el release `vX.Y.Z` falla en una instalación real:

```bash
# 1. Volver al tag anterior (artefactos del release anterior)
git checkout v<tag-anterior>
#    (o pull de la imagen Docker del tag anterior, si aplica)

# 2. Restaurar el dump tomado ANTES del release — NO alembic downgrade
docker compose up -d postgres        # asegurar postgres arriba
make db-restore FILE=data/backups/<dump-pre-release>.dump FORCE=1

# 3. Levantar el stack con el código del tag anterior y verificar
docker compose up -d
curl -fsS http://localhost:8000/health
```

Notas:

- `make db-restore` restaura sobre la DB `joidy` — requiere `FORCE=1` porque es
  destructivo. Los datos escritos entre el backup y el rollback se pierden.
- Si el release incluyó migraciones de schema, el código del tag anterior
  **necesita** el dump pre-release: el schema nuevo no es compatible hacia atrás.
- Verificar post-rollback: `GET /health` → 200, login, una nota y una racha.

## 4. Checks previos al bump (drift que mata el boot)

- **`.env` / `POSTGRES_PASSWORD`:** el password en `.env` debe coincidir con el
  que tiene el volumen `postgres_data` (el password solo aplica en `initdb`; un
  `.env` regenerado después no cambia el volumen). Drift → `FATAL: password
  authentication failed for user "joidy"` al bootear la API. Fix sin pérdida:
  ```bash
  docker exec -it joidy-postgres-1 psql -U joidy -d joidy
  # luego, en el prompt de psql (mantiene el password fuera del argv, #2373):
  ALTER USER joidy WITH PASSWORD '<valor en .env>';
  ```
- **Lockfile placeholders:** `scripts/release_bump.sh --check "$(cat VERSION)"`
  debe reportar cero `${...}` sin expandir en
  `frontend/package-lock.json` — regresión cubierta por #1693/#1703; el guard
  existe y hay que ejecutarlo, no asumirlo.
- **Alembic upgrade path:** el upgrade debe probarse sobre un dump del schema
  del release anterior (restaurado en una DB descartable), no sobre una DB
  fresca — `alembic upgrade head` sobre schema real es lo que corre en
  producción.

## 5. Criterios de "rollback ejecutado con éxito"

- `GET /health` → 200 con el código del tag anterior.
- Las tablas del dump están presentes y los conteos son plausibles.
- Frontend sirve `/` y una vista de datos (`/notes`) sin errores de consola.
