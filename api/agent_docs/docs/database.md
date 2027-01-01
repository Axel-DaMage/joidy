# Joidy - Base de Datos

## Metadata

```yaml
engine: PostgreSQL 16
extension: pgvector (vector embeddings)
container: postgres
volume: postgres_data
shared: true
```

> **Fuente de verdad:** El código en `api/models/*.py` y las migraciones de
> Alembic son la definición autoritativa del esquema. Este documento es una
> referencia legible para humanos y puede quedarse atrás respecto al código. En
> caso de duda, lee los modelos y las migraciones.

---

## 1. Configuración

### 1.1 Engine Setup

```python
# api/database.py
from sqlalchemy import create_engine, text

engine = create_engine(
    settings.database_url,  # postgresql://joidy:joidy@postgres:5432/joidy
)


# pgvector extension is created on init_db()
def init_db():
    with engine.connect() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.commit()
    _run_migrations()
```

### 1.2 Migraciones

Las migraciones se gestionan con **Alembic** (`api/alembic/versions/`). Aplicar con `make migrate`.

---

## 2. Esquema de Tablas

El esquema activo consta de **50 tablas con modelo ORM** en `api/models/` más **2 tablas gestionadas por SQLAlchemy Core** (`api_usage`, escrita por `ai-service`, y `concept_prerequisites`, aristas del DAG de learning paths). La antigua tabla huérfana `email_messages` fue eliminada por la migración `p8q9r0s1t2u3` (ver [Sección 2.19](#219-esquema-huerfano--en-desuso)).

### 2.1 Notas y Etiquetas

#### notes

```sql
CREATE TABLE notes (
    id INTEGER PRIMARY KEY,
    title VARCHAR(500) NOT NULL,
    content TEXT DEFAULT '',
    source VARCHAR(50) DEFAULT 'joidy',
    source_path VARCHAR(1000),
    crdt_state BYTEA,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_notes_source ON notes(source);
CREATE INDEX ix_notes_source_path ON notes(source_path);
CREATE INDEX ix_notes_created_at ON notes(created_at);
CREATE INDEX ix_notes_updated_at ON notes(updated_at);
```

| Campo | Tipo | Valores posibles | Descripción |
|-------|------|-----------------|-------------|
| id | INTEGER | Auto | Primary key |
| title | VARCHAR(500) | - | Título de la nota |
| content | TEXT | - | Contenido markdown |
| source | VARCHAR(50) | `joidy`, `obsidian` | Origen de la nota |
| source_path | VARCHAR(1000) | - | Ruta en el vault (nullable) |
| crdt_state | BYTEA | - | Estado binario del documento Yjs para edición colaborativa en tiempo real (#771); persiste el CRDT entre reinicios del servidor |
| created_at | DATETIME | - | Fecha de creación (UTC) |
| updated_at | DATETIME | - | Fecha de modificación (UTC) |

> La antigua columna write-only `is_embedded` fue eliminada en la migración `e7f8a9b0c1d2` (#1531); el estado de embedding se deriva de la existencia de una fila en `note_embeddings`.

---

#### tags

```sql
CREATE TABLE tags (
    id INTEGER PRIMARY KEY,
    name VARCHAR(100) UNIQUE NOT NULL,
    parent_id INTEGER REFERENCES tags(id) ON DELETE SET NULL,
    color VARCHAR(20) DEFAULT '#888888',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

| Campo | Tipo | Nullable | Descripción |
|-------|------|----------|-------------|
| id | INTEGER | No | Primary key |
| name | VARCHAR(100) | No | Nombre único |
| parent_id | INTEGER | Sí | FK a `tags.id` (`ON DELETE SET NULL`, jerarquía del árbol de habilidades) |
| color | VARCHAR(20) | No | Color hexadecimal |
| created_at | DATETIME | No | Fecha de creación |

---

#### note_tags

```sql
CREATE TABLE note_tags (
    note_id INTEGER REFERENCES notes(id) ON DELETE CASCADE,
    tag_id INTEGER REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (note_id, tag_id)
);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| note_id | INTEGER | FK a `notes.id` |
| tag_id | INTEGER | FK a `tags.id` |

> Las antiguas columnas write-only `confidence` y `source` fueron eliminadas en `e7f8a9b0c1d2` (#1531).

---

#### note_links

```sql
CREATE TABLE note_links (
    source_note_id INTEGER REFERENCES notes(id) ON DELETE CASCADE,
    target_note_id INTEGER REFERENCES notes(id) ON DELETE CASCADE,
    context_text TEXT,
    PRIMARY KEY (source_note_id, target_note_id)
);
CREATE INDEX ix_note_links_target_note_id ON note_links(target_note_id);
```

WikiLinks entre notas. El índice sobre `target_note_id` acelera consultas de backlinks.

---

#### tag_cooccurrences

```sql
CREATE TABLE tag_cooccurrences (
    tag_a_id INTEGER REFERENCES tags(id) ON DELETE CASCADE,
    tag_b_id INTEGER REFERENCES tags(id) ON DELETE CASCADE,
    weight INTEGER DEFAULT 0,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (tag_a_id, tag_b_id)
);
```

Precalcula co-ocurrencias de etiquetas en escritura (`sync_tag_cooccurrences_for_tags`) para el grafo de conocimiento.

---

#### embedding_failures

```sql
CREATE TABLE embedding_failures (
    note_id INTEGER REFERENCES notes(id) ON DELETE CASCADE,
    attempts INTEGER DEFAULT 0,
    last_error TEXT DEFAULT '',
    next_retry_at DATETIME,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (note_id)
);
CREATE INDEX ix_embedding_failures_next_retry_at ON embedding_failures(next_retry_at);
```

Registro de reintentos y dead-letter queue para embeddings fallidos (ver `api/services/embedding_service.py`).

**Limpieza:** Las filas se eliminan automáticamente al generarse el embedding con éxito; las entradas en dead-letter (intentos agotados) pueden purgarse explícitamente vía `purge_dead_letters()`.

---

#### note_embeddings

```sql
CREATE TABLE note_embeddings (
    note_id INTEGER REFERENCES notes(id) ON DELETE CASCADE PRIMARY KEY,
    embedding VECTOR(768)
);
CREATE INDEX ix_note_embeddings_hnsw ON note_embeddings USING hnsw (embedding vector_cosine_ops);
```

Vector de embeddings por nota (`pgvector`, dimensión 768 = Gemini). Un solo embedding por nota (`PK = note_id`), indexado con HNSW (`vector_cosine_ops`) para búsqueda semántica.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| note_id | INTEGER | FK a `notes.id` (PK, `ON DELETE CASCADE`) |
| embedding | VECTOR(768) | Vector semántico generado por el proveedor de embeddings |

---

#### note_shares

Enlaces de compartición por nota y roles de colaborador para la edición colaborativa en tiempo real (#771, migración `c011ab771a01`).

```sql
CREATE TABLE note_shares (
    id INTEGER PRIMARY KEY,
    note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    share_token VARCHAR(64) UNIQUE NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'viewer',  -- viewer | editor
    label VARCHAR(200),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    expires_at DATETIME
);
CREATE INDEX ix_note_shares_note_id ON note_shares(note_id);
CREATE INDEX ix_note_shares_share_token ON note_shares(share_token);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| note_id | INTEGER | FK a `notes.id` (`ON DELETE CASCADE`, indexado) |
| share_token | VARCHAR(64) | Token único del enlace de compartición (indexado) |
| role | VARCHAR(20) | Rol del colaborador: `viewer` o `editor` |
| label | VARCHAR(200) | Etiqueta opcional del enlace |
| expires_at | DATETIME | Expiración opcional del enlace |

---

### 2.2 Objetivos

#### goals

```sql
CREATE TABLE goals (
    id INTEGER PRIMARY KEY,
    title VARCHAR(500) NOT NULL,
    description TEXT DEFAULT '',
    temporality goal_temporality DEFAULT 'DAILY',
    context goal_context DEFAULT 'ANY',
    measurement_type goal_measurement DEFAULT 'COUNT',
    target_value FLOAT DEFAULT 1.0,
    current_value FLOAT DEFAULT 0.0,
    max_assignment_days INTEGER,
    state goal_state DEFAULT 'ACTIVE',
    fail_config goal_fail_config DEFAULT 'STATIC',
    fail_emoji VARCHAR(20) DEFAULT '🔴',
    color VARCHAR(20) DEFAULT '#c8a96e',
    theme VARCHAR(20) DEFAULT 'solid',
    note_id INTEGER REFERENCES notes(id) ON DELETE SET NULL,
    tag_id INTEGER REFERENCES tags(id) ON DELETE SET NULL,
    parent_id INTEGER REFERENCES goals(id) ON DELETE SET NULL,
    pending_removal BOOLEAN DEFAULT FALSE,
    priority INTEGER DEFAULT 0,
    is_completed BOOLEAN DEFAULT FALSE,
    completed_at DATETIME,
    source_path VARCHAR(1000),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_goals_context ON goals(context);
CREATE INDEX ix_goals_parent_id ON goals(parent_id);
CREATE INDEX ix_goals_note_id ON goals(note_id);
CREATE INDEX ix_goals_tag_id ON goals(tag_id);
CREATE INDEX ix_goals_state ON goals(state);
CREATE INDEX ix_goals_completed_at ON goals(completed_at);
```

| Campo | Tipo | Valores / Notas |
|-------|------|-----------------|
| temporality | Enum (`GoalTemporality`) | `DAILY`, `WEEKLY`, `MONTHLY`, `ANNUAL`, `ONEOFF` |
| context | Enum (`GoalContext`) | `ANY`, `MORNING`, `NIGHT` (cola de ejecución por franja, #1197) |
| measurement_type | Enum (`GoalMeasurement`) | `COUNT`, `BOOLEAN`, `PERCENT` |
| target_value / current_value | FLOAT | Objetivo y progreso actual (defaults `1.0` / `0.0`) |
| state | Enum (`GoalState`) | `INBOX`, `ACTIVE`, `COMPLETED`, `FAILED`, `PAUSED`, `CANCELLED` |
| fail_config | Enum (`GoalFailConfig`) | `STATIC`, `ROLLOVER`, `SNOWBALL` |
| priority | INTEGER | Mayor número = mayor prioridad (`0` = sin prioridad explícita, #1097) |
| pending_removal | BOOLEAN | Marcado para retiro diferido |
| note_id / tag_id / parent_id | INTEGER (nullable) | FKs opcionales con `ON DELETE SET NULL` |
| source_path | VARCHAR(1000) | Ruta en el vault si se sincronizó con `Objetivos/` |

#### goal_day_checks

Marcador "hecho hoy" por objetivo y por día (#2518) — gemelo diario del
check-in de rachas (`streak_checkins`). Es una capa de reconocimiento
diario ortogonal a la medición del objetivo: marcar no muta
`progress_pct`/`current_value`/`state` ni otorga XP en v1 (#1828).

```sql
CREATE TABLE goal_day_checks (
    id INTEGER PRIMARY KEY,
    goal_id INTEGER NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL DEFAULT 1,
    check_date DATE NOT NULL,
    checked_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    source VARCHAR(20) DEFAULT 'manual',
    CONSTRAINT uq_goal_day_check_date UNIQUE (goal_id, check_date)
);
CREATE INDEX ix_goal_day_checks_user_date ON goal_day_checks(user_id, check_date);
CREATE INDEX ix_goal_day_checks_goal_id ON goal_day_checks(goal_id);
```

| Campo | Tipo | Valores / Notas |
|-------|------|-----------------|
| goal_id | INTEGER | FK a `goals.id` (`ON DELETE CASCADE`) |
| check_date | DATE | Clave de día local (`localDayKey`, mismo convenio que `streak_checkins`, #1306) — única por objetivo |
| checked_at | DATETIME | Timestamp del check-off |
| source | VARCHAR(20) | `manual`, `ritual`, `system` |

---

### 2.3 Gamificación y Logros

#### xp_events

Registro inmutable de eventos de XP y ledger de escudos globales (`streak_freeze_*`).

```sql
CREATE TABLE xp_events (
    id INTEGER PRIMARY KEY,
    event_type VARCHAR(100) NOT NULL,
    xp INTEGER NOT NULL,
    metadata_json TEXT DEFAULT '{}',
    dedup_key VARCHAR(200),
    note_id INTEGER,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_xp_events_created_at ON xp_events(created_at);
CREATE INDEX ix_xp_events_type_created ON xp_events(event_type, created_at);
CREATE INDEX ix_xp_events_note_id ON xp_events(note_id);
CREATE UNIQUE INDEX uq_xp_events_type_dedup
    ON xp_events(event_type, dedup_key)
    WHERE dedup_key IS NOT NULL;
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| event_type | VARCHAR(100) | Tipo de evento (ver `DEFAULT_XP_TABLE` en `api/services/gamification_engine.py`) |
| xp | INTEGER | XP otorgado (puede ser `0` en filas de auditoría como `streak_freeze_earned`/`consumed`) |
| metadata_json | TEXT | Contexto JSON del evento (ampliado a `TEXT` en `t2u3v4w5x6y7`, #2141) |
| dedup_key | VARCHAR(200) | Clave de idempotencia opcional (#1320, ej. `pomodoro:<uuid>`, `goal:<id>`); el índice único parcial impide premiar dos veces |
| note_id | INTEGER (nullable) | Atribución a nota desnormalizada desde `metadata_json.note_id` (#2016, indexado); sin FK a propósito: las filas del ledger conservan la atribución tras borrar la nota |
| created_at | DATETIME | Timestamp UTC (indexado) |

**Eventos base principales (`DEFAULT_XP_TABLE`):**

| Evento | XP base | Descripción |
|--------|---------|-------------|
| `note_created` / `note_edited` | +10 / +5 | Creación y edición de notas (con rendimientos decrecientes ×0.65 intra-día y piso de contenido) |
| `tag_added` / `tag_accepted_ai` | +3 / +4 | Etiquetado manual o aceptado de IA |
| `topic_connected` | +8 | Conexión WikiLink en grafo |
| `pomodoro_completed` | +15 | Pomodoro completado |
| `goal_completed` | +50 | Objetivo completado |
| `daily_activity` | +15 | Primera actividad del día |
| `calendar_task_completed` / `_no_time` | +5 / +3 | Tarea de calendario completada (con/sin horario) |
| `day_fully_planned` | +15 | Última tarea abierta del día completada |
| `ritual_startup_completed` / `_fast` | +10 / +5 | Ritual de inicio completado (y bonus rápido) |
| `ritual_primary_completed` / `ritual_day_closed` | +40 / +10 | Objetivo primario del ritual / cierre del día |
| `focus_clean_session` | +25 | Sesión de Focus Mode v2 sin distracciones |
| `strava_activity` / `strava_weekly_bonus` | +5 / +25 | Actividad sincronizada de Strava / bonus semanal |
| `streak_milestone_{7,30,100,365}` | +75 / +300 / +1000 / +4000 | Hitos de racha global |
| `ritual_streak_milestone_{7,30,100,365}` | +100 | Hitos de racha del ritual diario |
| `streak_freeze_earned` / `_consumed` | 0 | Entradas de auditoría del ledger de escudos globales |

---

#### streak_records

```sql
CREATE TABLE streak_records (
    id INTEGER PRIMARY KEY,
    activity_date DATE UNIQUE NOT NULL,
    xp_earned INTEGER DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

Una fila por día con actividad para el cálculo de la racha global.

---

#### user_stats

**Tabla singleton (`id = 1`).** Resume el estado acumulado de gamificación del usuario.

```sql
CREATE TABLE user_stats (
    id INTEGER PRIMARY KEY DEFAULT 1,
    total_xp INTEGER DEFAULT 0,
    current_streak INTEGER DEFAULT 0,
    longest_streak INTEGER DEFAULT 0,
    plant_stage INTEGER DEFAULT 0,
    level INTEGER DEFAULT 1,
    streak_freezes INTEGER DEFAULT 0,
    streak_freezes_earned INTEGER DEFAULT 0,
    streak_freezes_used INTEGER DEFAULT 0,
    last_activity_date DATE,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key singleton (`1`) |
| total_xp | INTEGER | XP total acumulado |
| current_streak / longest_streak | INTEGER | Racha global actual y récord histórico |
| plant_stage | INTEGER | Etapa de la planta virtual (0–6, mapeada a la curva de niveles 1–100) |
| level | INTEGER | Nivel 1–100 desnormalizado desde `total_xp` (#1828/#1920) |
| streak_freezes | INTEGER | Escudos globales disponibles actualmente |
| streak_freezes_earned / _used | INTEGER | Escudos globales ganados / consumidos históricamente |
| last_activity_date | DATE | Último día lógico con actividad |
| updated_at | DATETIME | Última actualización |

---

#### achievements

Logros desbloqueados por el usuario; idempotente por `(user_id, achievement_key)`.

```sql
CREATE TABLE achievements (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    achievement_key VARCHAR(100) NOT NULL,
    unlocked_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    metadata_json TEXT DEFAULT '{}',
    UNIQUE (user_id, achievement_key)
);
CREATE INDEX ix_achievements_user_id ON achievements(user_id);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| user_id | INTEGER | Usuario (indexado) |
| achievement_key | VARCHAR(100) | Clave única del logro por usuario |
| unlocked_at | DATETIME | Fecha/hora de desbloqueo |
| metadata_json | TEXT | Metadatos JSON del logro (nullable, default `'{}'`) |

---

### 2.4 Rachas Personales

#### personal_streaks

```sql
CREATE TABLE personal_streaks (
    id INTEGER PRIMARY KEY,
    name VARCHAR NOT NULL,
    emoji VARCHAR DEFAULT '🔥',
    icon VARCHAR DEFAULT '',
    description VARCHAR DEFAULT '',
    color VARCHAR DEFAULT '',
    theme VARCHAR DEFAULT 'solid',
    category VARCHAR DEFAULT 'general',
    start_date DATE,
    target_date DATE,
    "offset" INTEGER DEFAULT 0,
    frequency VARCHAR DEFAULT 'daily',
    frequency_days INTEGER DEFAULT 1,
    snowball_mode BOOLEAN DEFAULT FALSE,
    is_system BOOLEAN DEFAULT FALSE,
    system_key VARCHAR,
    is_archived BOOLEAN DEFAULT FALSE,
    best_streak INTEGER DEFAULT 0,
    total_checkins INTEGER DEFAULT 0,
    freeze_count INTEGER DEFAULT 0,
    freeze_used INTEGER DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_personal_streaks_is_archived ON personal_streaks(is_archived);
CREATE INDEX ix_personal_streaks_category ON personal_streaks(category);
CREATE UNIQUE INDEX uq_personal_streaks_system_key ON personal_streaks(system_key);
CREATE INDEX ix_personal_streaks_active ON personal_streaks(id) WHERE is_archived = FALSE;
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| name / emoji / icon / description | VARCHAR | Identidad visual (`icon` = nombre Lucide alternativo al emoji) |
| color / theme / category | VARCHAR | `theme`: `solid \| gradient \| glow \| minimal`; `category`: `general`, `salud`, `estudio`, `fitness`, `creatividad`, `habito`, `trabajo` |
| start_date / target_date | DATE | Fechas opcionales de inicio y meta |
| offset | INTEGER | Compensación para migrar rachas desde otras apps |
| frequency / frequency_days | VARCHAR / INTEGER | `'daily'` o `'every_n'` cada N días |
| snowball_mode | BOOLEAN | Si `TRUE`, la racha acumula progreso sin reiniciarse al fallar días |
| is_system / system_key | BOOLEAN / VARCHAR | Rachas gestionadas por el sistema (ej. `'daily_ritual'`); `system_key` es único |
| is_archived | BOOLEAN | Archivada (índice parcial `ix_personal_streaks_active` sobre las activas) |
| best_streak / total_checkins | INTEGER | Récord histórico y total de check-ins (la racha actual se calcula desde `streak_checkins`) |
| freeze_count / freeze_used | INTEGER | Escudos disponibles y usados propios de esta racha |

---

#### streak_checkins

```sql
CREATE TABLE streak_checkins (
    id INTEGER PRIMARY KEY,
    streak_id INTEGER NOT NULL REFERENCES personal_streaks(id) ON DELETE CASCADE,
    check_date DATE NOT NULL,
    note VARCHAR DEFAULT '',
    mood INTEGER,
    failed BOOLEAN NOT NULL DEFAULT FALSE,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (streak_id, check_date)
);
CREATE INDEX ix_streak_checkins_query ON streak_checkins(streak_id, check_date);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| streak_id | INTEGER | FK a `personal_streaks.id` (`ON DELETE CASCADE`) |
| check_date | DATE | Fecha del check-in (único por `(streak_id, check_date)`) |
| note | VARCHAR | Nota opcional |
| mood | INTEGER | Estado de ánimo opcional (1–5) |
| failed | BOOLEAN | Día marcado manualmente como fallado (#1901): se excluye del cálculo de racha pero resuelve recordatorios pendientes |

---

### 2.5 Habilidades

#### skills

```sql
CREATE TABLE skills (
    id INTEGER PRIMARY KEY,
    tag_id INTEGER UNIQUE REFERENCES tags(id) ON DELETE CASCADE,
    note_count INTEGER DEFAULT 0,
    level VARCHAR(20) DEFAULT 'locked',
    xp INTEGER DEFAULT 0,
    first_unlocked_at DATETIME,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

**Niveles (`SKILL_LEVELS` en `api/models/skill.py`):**

| Level | Notas requeridas |
|-------|------------------|
| `locked` | < 3 notas |
| `apprentice` | 3–9 notas |
| `journeyman` | 10–24 notas |
| `expert` | 25–49 notas |
| `master` | ≥ 50 notas |

---

### 2.6 Planificación y Calendario

#### planning_assignments

Asignaciones diarias de objetivos en el planificador.

```sql
CREATE TABLE planning_assignments (
    id INTEGER PRIMARY KEY,
    date DATE NOT NULL,
    goal_id INTEGER NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    source_event_id VARCHAR(255),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_planning_assignments_date ON planning_assignments(date);
CREATE INDEX ix_planning_assignments_goal_id ON planning_assignments(goal_id);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| date | DATE | Día asignado (indexado) |
| goal_id | INTEGER | FK a `goals.id` (`ON DELETE CASCADE`, indexado) |
| source_event_id | VARCHAR(255) | ID de evento de Google Calendar origen (flujo objetivo-desde-evento; evita duplicar chip en planificación) |
| created_at | DATETIME | Fecha de creación |

---

#### calendar_tasks

Tareas y bloques de calendario propios de Joidy, con soporte de cola sin planificar (`date IS NULL`), recurrencia, recordatorios y espejo bidireccional opcional hacia Google Calendar (#1233, #1234, #1238, #1658).

```sql
CREATE TABLE calendar_tasks (
    id INTEGER PRIMARY KEY,
    title VARCHAR(500) NOT NULL,
    date DATE,
    start_time TIME,
    end_time TIME,
    priority calendar_task_priority NOT NULL DEFAULT 'MEDIUM',
    done BOOLEAN NOT NULL DEFAULT FALSE,
    done_at DATETIME,
    goal_id INTEGER REFERENCES goals(id) ON DELETE SET NULL,
    source calendar_task_source NOT NULL DEFAULT 'JOIDY',
    google_event_id VARCHAR(255),
    google_sync_pending BOOLEAN NOT NULL DEFAULT false,
    color VARCHAR(20),
    recurrence calendar_task_recurrence NOT NULL DEFAULT 'NONE',
    reminder_minutes INTEGER,
    description TEXT,
    location VARCHAR(500),
    attendees TEXT,
    note_id INTEGER REFERENCES notes(id) ON DELETE SET NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_calendar_tasks_date ON calendar_tasks(date);
CREATE INDEX ix_calendar_tasks_goal_id ON calendar_tasks(goal_id);
CREATE INDEX ix_calendar_tasks_date_priority ON calendar_tasks(date, priority);
CREATE INDEX ix_calendar_tasks_done ON calendar_tasks(done);
CREATE INDEX ix_calendar_tasks_start_time ON calendar_tasks(start_time);
CREATE INDEX ix_calendar_tasks_created_at ON calendar_tasks(created_at);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| title | VARCHAR(500) | Título de la tarea o evento |
| date | DATE (nullable) | Fecha planificada; `NULL` = cola "sin planificar" |
| start_time / end_time | TIME (nullable) | Horario del bloque dentro del día |
| priority | Enum (`CalendarTaskPriority`) | `LOW`, `MEDIUM`, `HIGH`, `URGENT` |
| done / done_at | BOOLEAN / DATETIME | Estado de completitud y timestamp |
| goal_id | INTEGER (nullable) | FK opcional a `goals.id` (`ON DELETE SET NULL`) |
| note_id | INTEGER (nullable) | FK opcional a `notes.id` (`ON DELETE SET NULL`, backlink de captura rápida) |
| source / google_event_id | Enum / VARCHAR(255) | `JOIDY` o `GOOGLE`; ID del evento espejo en Google Calendar |
| google_sync_pending | BOOLEAN | `true` mientras Google no ha recibido el último estado de la tarea; se envía solo al reconectar y en cada sincronización periódica |
| recurrence | Enum (`CalendarTaskRecurrence`) | `NONE`, `DAILY`, `WEEKLY`, `MONTHLY` (al completar genera la siguiente ocurrencia) |
| reminder_minutes | INTEGER (nullable) | Minutos antes de `start_time` para recordatorio en frontend |
| description / location / attendees | TEXT / VARCHAR(500) / TEXT | Campos de editor de evento; `attendees` son correos separados por coma |
| color | VARCHAR(20) | Color hexadecimal opcional |

---

#### google_calendar_events

Caché local de eventos de Google Calendar (instancias expandidas con `singleEvents=true`), actualizada por sincronización incremental (`syncToken`).

```sql
CREATE TABLE google_calendar_events (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    calendar_id VARCHAR(255) NOT NULL,
    google_id VARCHAR(255) NOT NULL,
    summary TEXT,                  -- EncryptedText (Fernet)
    description TEXT,              -- EncryptedText (Fernet)
    location TEXT,                 -- EncryptedText (Fernet)
    status VARCHAR(32) NOT NULL DEFAULT 'confirmed',
    color_id VARCHAR(8),
    all_day BOOLEAN NOT NULL DEFAULT FALSE,
    start_at TIMESTAMPTZ NOT NULL,
    end_at TIMESTAMPTZ,
    html_link TEXT,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, calendar_id, google_id)
);
CREATE INDEX ix_google_calendar_events_user_id ON google_calendar_events(user_id);
CREATE INDEX ix_gcal_events_user_start ON google_calendar_events(user_id, start_at);
CREATE INDEX ix_gcal_events_user_cal_start ON google_calendar_events(user_id, calendar_id, start_at);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| user_id / calendar_id / google_id | INTEGER / VARCHAR(255) | Clave natural única `(user_id, calendar_id, google_id)` para upserts |
| summary / description / location | `EncryptedText` (TEXT) | Contenido del evento cifrado en reposo con Fernet (#1329) |
| status | VARCHAR(32) | Estado de Google (`confirmed`, `tentative`, etc.) |
| color_id | VARCHAR(8) | Color de evento de Google (`"1"`..`"11"`); `NULL` hereda `google_calendar_sync_state.background_color` |
| all_day | BOOLEAN | Si es evento de día completo |
| start_at / end_at | TIMESTAMPTZ | Inicio y fin con zona horaria |
| html_link | TEXT | Enlace al evento en Google Calendar |

**Retención / limpieza:** Los eventos con `status = 'cancelled'` se eliminan durante la sincronización incremental; los eventos huérfanos o pertenecientes a calendarios deseleccionados/eliminados se purgan en sincronizaciones completas (`google_calendar_service.py`).

---

#### google_calendar_sync_state

Estado de sincronización incremental por calendario de Google (`nextSyncToken`).

```sql
CREATE TABLE google_calendar_sync_state (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL DEFAULT 1,
    calendar_id VARCHAR(255) NOT NULL,
    sync_token TEXT,               -- EncryptedText (Fernet)
    last_synced_at TIMESTAMPTZ,
    last_error VARCHAR(255),
    background_color VARCHAR(9),
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, calendar_id)
);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| user_id / calendar_id | INTEGER / VARCHAR(255) | Un registro por calendario sincronizado |
| sync_token | `EncryptedText` (TEXT) | `nextSyncToken` cifrado en reposo (#1329); si Google responde `410 GONE`, se invalida y se ejecuta re-sync completo |
| last_synced_at | TIMESTAMPTZ | Última sincronización exitosa |
| last_error | VARCHAR(255) | Último error de sincronización (si lo hubo) |
| background_color | VARCHAR(9) | Color `#rrggbb` de `CalendarList` usado como fallback para los eventos del calendario |

**Retención / limpieza:** Cuando un calendario deja de existir o se desactiva en la lista sincronizada, se borra su fila de `google_calendar_sync_state` junto con sus filas en `google_calendar_events`.

---

#### google_event_deletions

Eventos espejo que aún hay que borrar en Google: la tarea ya no existe en Joidy, pero Google no estaba disponible al eliminarla.

```sql
CREATE TABLE google_event_deletions (
    google_event_id VARCHAR(255) PRIMARY KEY,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

**Retención / limpieza:** La fila se borra en cuanto Google confirma la eliminación (o el evento ya no existe).

---

### 2.7 Ritual Diario

#### daily_sessions

Estado del Startup Ritual diario (#1808): exactamente una fila por usuario y día lógico de ritual (el día rota a `settings.ritual_day_cutoff_hour`, por defecto `04:00` hora local).

```sql
CREATE TABLE daily_sessions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    day DATE NOT NULL,
    startup_status VARCHAR(16) NOT NULL DEFAULT 'pending',
    startup_step VARCHAR(64),
    startup_started_at DATETIME,
    startup_completed_at DATETIME,
    skipped_at DATETIME,
    closed_at DATETIME,
    close_mode VARCHAR(8),
    plan_json JSON,
    retro_line TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, day)
);
CREATE INDEX ix_daily_sessions_user_id ON daily_sessions(user_id);
CREATE INDEX ix_daily_sessions_day ON daily_sessions(day);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| user_id / day | INTEGER / DATE | Clave única `(user_id, day)` que respalda el upsert perezoso en `ritual_service` |
| startup_status | VARCHAR(16) | Ciclo de vida: `pending` → `in_progress` → `completed` (o desvío `skipped`) |
| startup_step | VARCHAR(64) | Puntero del último paso para reanudar el takeover |
| startup_started_at / startup_completed_at | DATETIME | Inicio y fin del ritual de inicio |
| skipped_at / closed_at | DATETIME | Timestamp de omisión o cierre del día |
| close_mode | VARCHAR(8) | `'manual'` o `'auto'` |
| plan_json | JSON | Plan del día: `plan_mode` (`'committed'`\|`'open'`, #2510), `primary_goal_id` (nullable en `open`), `secondary_goal_ids`, `light_task_ids`, payload `checkin` (`energy` 1–5) y carry-over/dropped al cerrar (#1809, #1813) |
| retro_line | TEXT | Línea breve de retrospectiva al cierre del día |

---

### 2.8 Focus Mode v2

#### focus_sessions

Sesiones de trabajo profundo con seguimiento de distracciones e idempotencia en inicio (#1912).

```sql
CREATE TABLE focus_sessions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    note_id INTEGER REFERENCES notes(id) ON DELETE SET NULL,
    client_session_id VARCHAR(64) NOT NULL,
    started_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    ended_at DATETIME,
    planned_minutes INTEGER NOT NULL,
    elapsed_seconds INTEGER NOT NULL DEFAULT 0,
    pomodoros_done INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    distraction_count INTEGER NOT NULL DEFAULT 0,
    distraction_events JSON,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, client_session_id)
);
CREATE INDEX ix_focus_sessions_user_id ON focus_sessions(user_id);
CREATE INDEX ix_focus_sessions_user_started ON focus_sessions(user_id, started_at);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| user_id | INTEGER | Usuario dueño de la sesión |
| note_id | INTEGER (nullable) | FK opcional a `notes.id` (`ON DELETE SET NULL`) |
| client_session_id | VARCHAR(64) | Clave de idempotencia generada en cliente; único por `(user_id, client_session_id)` |
| started_at / ended_at | DATETIME | Inicio y cierre de la sesión |
| planned_minutes / elapsed_seconds / pomodoros_done | INTEGER | Duración planeada, tiempo transcurrido y pomodoros completados |
| status | VARCHAR(16) | `active`, `completed` o `abandoned` |
| distraction_count | INTEGER | Contador de eventos de distracción |
| distraction_events | JSON | Lista estructurada `[{"type": "blur"\|"nav"\|"idle"\|"return"\|"heartbeat", "occurred_at": iso8601, "metadata": {...}}]` |

**Retención / acotación:** `focus_service.py` acota `distraction_events` a un máximo de `MAX_DISTRACTION_EVENTS = 200` entradas por sesión (los `heartbeat` no se persisten en la lista).

---

#### focus_rulesets

Reglas deterministas de bloqueo/permiso de distracciones por usuario (una fila por usuario; consumidas por el cliente de escritorio Tauri, no filtradas por el backend).

```sql
CREATE TABLE focus_rulesets (
    id INTEGER PRIMARY KEY,
    user_id INTEGER UNIQUE NOT NULL,
    mode VARCHAR(16) NOT NULL DEFAULT 'blocklist',
    rules JSON NOT NULL DEFAULT '[]',
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    name VARCHAR(64) NOT NULL DEFAULT 'Default',
    preset VARCHAR(32),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX ix_focus_rulesets_user_id ON focus_rulesets(user_id);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| user_id | INTEGER | Único por usuario |
| mode | VARCHAR(16) | `'blocklist'` (permite por defecto) o `'allowlist'` (bloquea por defecto) |
| rules | JSON | Lista de `{"pattern": str, "type": "domain"\|"url_prefix"\|"regex"}` |
| enabled | BOOLEAN | Si el conjunto de reglas está activo |
| name | VARCHAR(64) | Nombre descriptivo |
| preset | VARCHAR(32) | Preset de origen (`"deep-work"`, `"study"`, `"open-work"`) o `NULL` si fue personalizado |

---

### 2.9 Estado de Ánimo

#### mood_entries

Registro diario de estado de ánimo (escala 1–5); una fila por usuario y fecha.

```sql
CREATE TABLE mood_entries (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    score INTEGER NOT NULL,
    note TEXT,
    entry_date DATE NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, entry_date)
);
CREATE INDEX ix_mood_entries_user_id ON mood_entries(user_id);
CREATE INDEX ix_mood_entries_entry_date ON mood_entries(entry_date);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| user_id | INTEGER | Usuario (indexado) |
| score | INTEGER | Puntuación de ánimo (1–5) |
| note | TEXT | Nota reflexiva opcional |
| entry_date | DATE | Fecha de la entrada (única por `(user_id, entry_date)`, indexada) |

---

### 2.10 Chat de IA

#### chat_sessions

Conversaciones de chat con IA persistidas por usuario (#1131) para restaurar el historial en `/ai` entre recargas y dispositivos.

```sql
CREATE TABLE chat_sessions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    title VARCHAR(200),
    messages JSON NOT NULL DEFAULT '[]',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_chat_sessions_user_id ON chat_sessions(user_id);
CREATE INDEX ix_chat_sessions_user_updated ON chat_sessions(user_id, updated_at);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| user_id | INTEGER | Usuario propietario |
| title | VARCHAR(200) | Título derivado del primer mensaje del usuario (nullable) |
| messages | JSON | Lista de turnos `{"role", "content", "ts"}` |
| created_at / updated_at | DATETIME | Timestamps UTC (`(user_id, updated_at)` indexado para listar la sesión más reciente) |

**Limpieza:** Las sesiones se eliminan a demanda desde el endpoint de borrado de historial en `api/routers/ai.py` (no hay purga automática por tiempo).

#### agent_memories

Memoria de largo plazo del agente IA, tipada y con alcance por usuario (#2551, migración `z0a1b2c3d4e5`). A diferencia de `note_embeddings` — que es un índice de recuperación semántica sobre el contenido bruto de notas — aquí se guardan **hechos destilados sobre el usuario** (fact, preference, commitment, person), extraídos de las conversaciones o destilados de una nota solo de forma opt-in (`POST /ai/memories/distill`). Cada fila es inspeccionable, editable y eliminable por el usuario; el contenido pasa por redacción de secretos y deduplicación antes de persistir. Además, el contenido y `source_label` se limpian de secuencias tipo tag XML (`</...>`) para que una memoria nunca pueda cerrar el fence `<long_term_memory>` del prompt (defensa #1330; el ai-service re-limpia al renderizar como segunda capa). Al superarse el cupo por usuario se expulsan primero las memorias extraídas (conversation/note); las `manual` solo se evictan cuando no queda otra cosa.

```sql
CREATE TABLE agent_memories (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL DEFAULT 1,
    kind ENUM('fact','preference','commitment','person') NOT NULL,
    content TEXT NOT NULL,
    source ENUM('conversation','note','manual') NOT NULL,
    source_ref VARCHAR(120),
    source_label VARCHAR(200),
    expires_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_agent_memories_user_id ON agent_memories(user_id);
CREATE INDEX ix_agent_memories_kind ON agent_memories(kind);
CREATE INDEX ix_agent_memories_user_kind ON agent_memories(user_id, kind);
CREATE INDEX ix_agent_memories_user_expires ON agent_memories(user_id, expires_at);
CREATE INDEX ix_agent_memories_user_updated ON agent_memories(user_id, updated_at);

#### agent_actions

Acciones de escritura del agente IA (#2552, migración `z9a0b1c2d3e4`): cada tool de escritura que invoca el loop del agente hace dry-run y persiste una fila aquí — ticket de confirmación y registro de auditoría a la vez. `arguments` se guarda para que `POST /agent-tools/actions/confirm` pueda re-ejecutar tras la aprobación; `args_digest` (SHA-256 truncado) permite auditar sin volcar args crudos a los logs.

```sql
CREATE TABLE agent_actions (
    id INTEGER PRIMARY KEY,
    tool VARCHAR(64) NOT NULL,
    arguments JSON,
    args_digest VARCHAR(32),
    preview JSON,
    status VARCHAR(16) NOT NULL,
    auto_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    result_summary TEXT,
    error TEXT,
    actor VARCHAR(64) NOT NULL,
    request_id VARCHAR(64),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    resolved_at DATETIME
);
CREATE INDEX ix_agent_actions_status_created ON agent_actions(status, created_at);
CREATE INDEX ix_agent_actions_tool_digest_pending ON agent_actions(tool, args_digest, status);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| user_id | INTEGER | Propietario de la memoria (default 1; alcance real multiusuario con #2554) |
| kind | ENUM | Categoría: `fact`, `preference`, `commitment`, `person` — también la unidad de los toggles por categoría |
| content | TEXT | Texto de la memoria (máx. 1000 caracteres, redactado de secretos) |
| source | ENUM | Procedencia: `conversation` (chat), `note` (destilación opt-in), `manual` (UI/CLI) |
| source_ref | VARCHAR(120) | Referencia estructurada, ej. `chat_session:<id>` / `note:<id>` |
| source_label | VARCHAR(200) | Etiqueta legible de la procedencia |
| expires_at | DATETIME | Expiración opcional; filas expiradas no se inyectan al contexto del chat |
| created_at / updated_at | DATETIME | Timestamps UTC |

**Controles de usuario:** master switch, toggle de extracción y toggles por categoría se persisten en `system_config` bajo la clave por usuario `user_settings:{user_id}:agent_memory` (JSON); la clave global legada `user_settings:agent_memory` solo se lee como semilla cuando el usuario aún no tiene fila propia. Las filas expiradas permanecen visibles pero fuera del recall.

| tool | VARCHAR(64) | Nombre del tool de escritura |
| arguments / args_digest | JSON / VARCHAR(32) | Args guardados para el replay + digest para auditoría/dedup |
| preview | JSON | Payload del dry-run que renderiza la tarjeta de confirmación |
| status | VARCHAR(16) | `pending` → `executed` \| `rejected` \| `failed` \| `expired` |
| auto_confirmed | BOOLEAN | Escritura directa vía allowlist en settings |
| actor / request_id | VARCHAR(64) | Quién resolvió (`agent`, `user:<id>`) + correlation id de la llamada interna |

**Expiración:** Las filas `pending` caducan a las 24 h (`PENDING_ACTION_TTL` en `api/services/agent_tools.py`) — una preview obsoleta nunca muta estado.

---

### 2.11 Integración GitHub

#### github_orgs

Organizaciones de GitHub a las que pertenece el usuario conectado (#766, migración `o7p8q9r0s1t2`); se pueblan desde los endpoints de exploración de organizaciones.

```sql
CREATE TABLE github_orgs (
    id INTEGER PRIMARY KEY,
    external_id INTEGER UNIQUE NOT NULL,
    login VARCHAR(200) UNIQUE NOT NULL,
    name VARCHAR(200),
    avatar_url VARCHAR(500),
    description TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX ix_github_orgs_external_id ON github_orgs(external_id);
CREATE UNIQUE INDEX ix_github_orgs_login ON github_orgs(login);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| external_id | INTEGER | ID de la organización en GitHub (único, indexado) |
| login | VARCHAR(200) | Login de la organización (único, indexado) |
| name | VARCHAR(200) | Nombre visible |
| avatar_url | VARCHAR(500) | URL del avatar |
| description | TEXT | Descripción de la organización |
| created_at | DATETIME | Fecha de registro local |

---

#### github_repos

```sql
CREATE TABLE github_repos (
    id INTEGER PRIMARY KEY,
    name VARCHAR(200) NOT NULL,
    full_name VARCHAR(200) UNIQUE NOT NULL,
    description TEXT,
    url VARCHAR(500) NOT NULL,
    default_branch VARCHAR(100) DEFAULT 'main',
    is_private BOOLEAN DEFAULT FALSE,
    status github_repo_status DEFAULT 'ACTIVE',  -- ACTIVE | PAUSED | DISABLED
    webhook_id INTEGER,
    webhook_secret TEXT,                         -- EncryptedText (Fernet, #1329)
    org_id INTEGER REFERENCES github_orgs(id) ON DELETE SET NULL,
    removed BOOLEAN DEFAULT FALSE,
    last_synced_at DATETIME,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_github_repos_org_id ON github_repos(org_id);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| name | VARCHAR(200) | Nombre del repo |
| full_name | VARCHAR(200) | `owner/repo` (único) |
| description | TEXT | Descripción del repo |
| url | VARCHAR(500) | URL del repo |
| default_branch | VARCHAR(100) | Rama por defecto |
| is_private | BOOLEAN | Si es repo privado |
| status | Enum (`GitHubRepoStatus`) | `ACTIVE`, `PAUSED` o `DISABLED` |
| webhook_id | INTEGER | ID del webhook de GitHub |
| webhook_secret | `EncryptedText` (TEXT) | Secreto para verificar firma del webhook, cifrado en reposo con Fernet (#1329) |
| org_id | INTEGER | FK opcional a `github_orgs.id` (`ON DELETE SET NULL`, indexado); `NULL` = repo de cuenta personal (#766) |
| removed | BOOLEAN | Soft-delete: la sincronización de org marca como `removed` los repos ausentes del listado completo en vez de borrarlos, conservando el historial de items/eventos |
| last_synced_at | DATETIME | Última sincronización |
| created_at / updated_at | DATETIME | Timestamps |

---

#### github_items

Items de GitHub sincronizados (issues, PRs, commits) y su vínculo opcional con objetivos y notas.

```sql
CREATE TABLE github_items (
    id INTEGER PRIMARY KEY,
    repo_id INTEGER NOT NULL REFERENCES github_repos(id) ON DELETE CASCADE,
    external_id INTEGER NOT NULL,
    item_type github_item_type NOT NULL,         -- ISSUE | PR | COMMIT
    number INTEGER NOT NULL,
    title VARCHAR(500) NOT NULL,
    body TEXT DEFAULT '',
    state VARCHAR(20) DEFAULT 'open',
    state_reason VARCHAR(50),
    author VARCHAR(100) DEFAULT '',
    assignee VARCHAR(100),
    labels VARCHAR(500) DEFAULT '',
    url VARCHAR(500) NOT NULL,
    html_url VARCHAR(500) NOT NULL,
    goal_id INTEGER REFERENCES goals(id) ON DELETE SET NULL,
    note_id INTEGER REFERENCES notes(id) ON DELETE SET NULL,
    synced_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_github_items_repo_id ON github_items(repo_id);
CREATE INDEX ix_github_items_external_id ON github_items(external_id);
CREATE INDEX ix_github_items_goal_id ON github_items(goal_id);
CREATE INDEX ix_github_items_note_id ON github_items(note_id);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| repo_id | INTEGER | FK a `github_repos.id` (`ON DELETE CASCADE`, indexado) |
| external_id | INTEGER | ID del item en GitHub (indexado) |
| item_type | Enum (`GitHubItemType`) | `ISSUE`, `PR` o `COMMIT` |
| number | INTEGER | Número en GitHub |
| title / body | VARCHAR(500) / TEXT | Título y cuerpo |
| state / state_reason | VARCHAR(20) / VARCHAR(50) | Estado (`open`/`closed`) y motivo de cierre |
| author / assignee | VARCHAR(100) | Autor y asignado |
| labels | VARCHAR(500) | Etiquetas separadas por coma |
| url / html_url | VARCHAR(500) | URLs de API y web |
| goal_id | INTEGER | FK opcional a `goals.id` (`ON DELETE SET NULL`, indexado) |
| note_id | INTEGER | FK opcional a `notes.id` (`ON DELETE SET NULL`, indexado) |

---

#### github_events

Webhook events de GitHub crudos, pendientes de procesar.

```sql
CREATE TABLE github_events (
    id INTEGER PRIMARY KEY,
    repo_id INTEGER NOT NULL REFERENCES github_repos(id) ON DELETE CASCADE,
    event_type github_event_type NOT NULL,       -- issues | pull_request | issue_comment | push
    action VARCHAR(50) NOT NULL,
    sender VARCHAR(100) NOT NULL,
    item_type github_item_type,
    item_number INTEGER,
    item_external_id INTEGER,
    payload JSON DEFAULT '{}',
    processed BOOLEAN DEFAULT FALSE,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_github_events_repo_id ON github_events(repo_id);
CREATE INDEX ix_github_events_created_at ON github_events(created_at);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| repo_id | INTEGER | FK a `github_repos.id` (`ON DELETE CASCADE`, indexado) |
| event_type | Enum (`GitHubEventType`) | `issues`, `pull_request`, `issue_comment`, `push` |
| action | VARCHAR(50) | Acción (`opened`, `closed`, etc.) |
| sender | VARCHAR(100) | Usuario que disparó el evento |
| item_type | Enum (`GitHubItemType`) | Tipo de item afectado (nullable) |
| item_number / item_external_id | INTEGER | Identificación del item |
| payload | JSON | Payload crudo del webhook |
| processed | BOOLEAN | Si ya fue procesado |
| created_at | DATETIME | Fecha de recepción (indexada) |

---

### 2.12 Integraciones Externas y Correo

#### google_tokens

Tokens OAuth de Google para Calendar, Tasks y Contacts (app mono-usuario, una fila `user_id = 1`). Las credenciales de Gmail multi-cuenta viven en `email_accounts`.

```sql
CREATE TABLE google_tokens (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL DEFAULT 1 UNIQUE,
    access_token TEXT,                 -- EncryptedText (Fernet, #1286)
    refresh_token_encrypted TEXT,      -- Fernet explícito
    token_type VARCHAR NOT NULL DEFAULT 'Bearer',
    expires_at DATETIME,
    scope TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| user_id | INTEGER | Usuario único (`1`) |
| access_token | `EncryptedText` (TEXT) | Access token OAuth cifrado en reposo con Fernet (#1286) |
| refresh_token_encrypted | TEXT | Refresh token cifrado con Fernet vía `encrypt_token()` |
| token_type | VARCHAR | `Bearer` |
| expires_at | DATETIME | Expiración del access token |
| scope | TEXT | Scopes concedidos |

---

#### integration_tokens

Almacén de tokens OAuth agnóstico al proveedor (#44, #45) para integraciones externas (Strava, Spotify y futuros proveedores OAuth sin nuevas migraciones).

```sql
CREATE TABLE integration_tokens (
    id INTEGER PRIMARY KEY,
    provider VARCHAR(50) UNIQUE NOT NULL,
    access_token TEXT,                 -- EncryptedText (Fernet)
    refresh_token_encrypted TEXT,      -- Fernet explícito
    token_type VARCHAR NOT NULL DEFAULT 'Bearer',
    expires_at DATETIME,
    scope TEXT,
    account_id VARCHAR(100),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| provider | VARCHAR(50) | Identificador único del proveedor (`strava`, `spotify`, ...) |
| access_token | `EncryptedText` (TEXT) | Access token cifrado transparentemente con Fernet |
| refresh_token_encrypted | TEXT | Refresh token cifrado explícitamente vía `integration_token_service` |
| token_type | VARCHAR | `Bearer` |
| expires_at | DATETIME | Expiración del access token |
| scope | TEXT | Scopes OAuth concedidos |
| account_id | VARCHAR(100) | ID de cuenta en el proveedor (ej. athlete ID de Strava, user ID de Spotify) para validar webhooks y mostrar estado |

---

#### email_accounts

Cuentas de correo conectadas para la integración nativa multi-cuenta (#1659, Gmail hoy; diseño agnóstico preparado para Outlook/IMAP sin cambiar esquema).

> Esta es la tabla **activa** de correo nativo. No confundir con la antigua tabla `email_messages`, ya eliminada por la migración `p8q9r0s1t2u3` (ver [Sección 2.18](#218-esquema-huérfano--en-desuso)).

```sql
CREATE TABLE email_accounts (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    provider VARCHAR(32) NOT NULL,
    email_address VARCHAR(320) NOT NULL,
    display_name VARCHAR(255),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    credentials TEXT,                  -- EncryptedText (JSON cifrado con Fernet)
    sync_cursor VARCHAR(255),
    watch_state JSON,
    last_sync_at TIMESTAMPTZ,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, provider, email_address)
);
CREATE INDEX ix_email_accounts_user_id ON email_accounts(user_id);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| user_id / provider / email_address | INTEGER / VARCHAR(32) / VARCHAR(320) | Clave única `(user_id, provider, email_address)`; `provider` ∈ `{gmail, outlook, imap}`; `__pending__` se resuelve perezosamente vía `users.getProfile` tras migración desde `google_tokens` |
| display_name | VARCHAR(255) | Nombre visible del buzón |
| is_active | BOOLEAN | Si el buzón participa en sincronización |
| credentials | `EncryptedText` (TEXT) | Blob JSON cifrado en reposo (en Gmail: `{access_token, refresh_token, expires_at, scope, token_type}`); nunca se serializa en respuestas de API |
| sync_cursor | VARCHAR(255) | Cursor opaco incremental (Gmail `historyId`) |
| watch_state | JSON | Estado de suscripción push del buzón (Gmail `users.watch`: `topic`, `expiration`, `registered_at`) |
| last_sync_at | TIMESTAMPTZ | Última sincronización del buzón |

---

#### telegram_events

Registro de auditoría, deduplicación de reintentos de webhook y depuración de interacciones recibidas en `/telegram/webhook` (#1132).

```sql
CREATE TABLE telegram_events (
    id INTEGER PRIMARY KEY,
    update_id BIGINT,
    telegram_user_id BIGINT,
    chat_id BIGINT,
    command VARCHAR(32) DEFAULT '',
    message_text TEXT DEFAULT '',
    status VARCHAR(20) DEFAULT 'received',
    response TEXT DEFAULT '',
    error TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX uq_telegram_events_update_id
    ON telegram_events(update_id)
    WHERE status <> 'ignored';
CREATE INDEX ix_telegram_events_status_created ON telegram_events(status, created_at);
CREATE INDEX ix_telegram_events_command ON telegram_events(command);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| update_id | BIGINT | ID de update de Telegram; el índice único parcial `uq_telegram_events_update_id` (#2139) garantiza claim exactly-once: como máximo una fila no-`ignored` por `update_id` (los `NULL` y las filas `ignored` quedan exentos) |
| telegram_user_id / chat_id | BIGINT | Identificadores de usuario y chat de Telegram |
| command | VARCHAR(32) | Comando invocado (indexado) |
| message_text | TEXT | Texto del mensaje entrante |
| status | VARCHAR(20) | Resultado: `received`, `processed`, `ignored`, `unauthorized`, `error` |
| response / error | TEXT | Respuesta enviada al chat y detalle de error si ocurrió |
| created_at | DATETIME | Timestamp UTC |

**Retención:** Tabla append-only de auditoría; actualmente sin purga automática programada.

#### telegram_user_links

Vinculación de remitentes de Telegram con cuentas joidy (#2594, épica #2554): un único bot sirve a todos los usuarios en despliegues multi-usuario. `POST /telegram/link` (autenticado) crea una fila *pendiente* con solo un `link_code` aleatorio; el remitente la reclama dentro de Telegram con `/link <code>`, lo que rellena `telegram_user_id`/`chat_id` y convierte la fila en la entrada de enrutado autoritativa usada por el webhook.

```sql
CREATE TABLE telegram_user_links (
    id INTEGER PRIMARY KEY,
    user_id INTEGER,
    telegram_user_id BIGINT,
    chat_id BIGINT,
    link_code VARCHAR(16),
    code_expires_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX uq_telegram_user_links_telegram_user_id ON telegram_user_links(telegram_user_id);
CREATE UNIQUE INDEX uq_telegram_user_links_link_code ON telegram_user_links(link_code);
CREATE INDEX ix_telegram_user_links_user_id ON telegram_user_links(user_id);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| user_id | INTEGER NULL | Dueño joidy; `NULL` mientras el enlace está pendiente (aún no reclamado) |
| telegram_user_id / chat_id | BIGINT NULL | Identificadores de remitente y chat de Telegram; `NULL` en filas pendientes |
| link_code | VARCHAR(16) NULL | Código de reclamación de un solo uso generado por `POST /telegram/link` (UNIQUE) |
| code_expires_at | DATETIME NULL | Caducidad del código pendiente |
| created_at / updated_at | DATETIME | Timestamps UTC |

Los índices únicos toleran múltiples `NULL` (PostgreSQL/SQLite): varias filas pendientes sin `telegram_user_id` coexisten, pero a lo sumo existe un enlace *reclamado* por remitente y por `link_code`.

---

### 2.13 Autenticación y Push Notifications

#### users

Cuentas de usuario registradas — base de identidad multi-usuario (#2586, épica #2554). La migración `y8z9a0b1c2d3` siembra el admin bootstrap `id=1` ligado a la credencial `AUTH_PASSWORD` del despliegue (username `"user"`, el default que ya envían el formulario de login y el CLI), de modo que las instalaciones single-user existentes siguen autenticando igual.

```sql
CREATE TABLE users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(150) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role userrole NOT NULL DEFAULT 'viewer',
    must_set_password BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMP NOT NULL DEFAULT now(),
    updated_at TIMESTAMP NOT NULL DEFAULT now(),
    CONSTRAINT users_username_key UNIQUE (username)
);
CREATE UNIQUE INDEX ix_users_username ON users(username);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key (serial; la secuencia se avanza tras el seed explícito de `id=1`) |
| username | VARCHAR(150) | Login único (constraint `users_username_key` + índice) |
| password_hash | VARCHAR(255) | Hash bcrypt; `""` preserva el modo dev sin contraseña |
| role | `userrole` (ENUM) | `admin` / `editor` / `commenter` / `viewer` — `commenter` reservado para el sistema de comentarios (#2575, fase 2) |
| must_set_password | BOOLEAN | Marca cuentas creadas por un admin que deben elegir contraseña en el primer acceso (#2587) |
| created_at / updated_at | DATETIME | Alta y última modificación (UTC naive, `now()`) |

---

#### refresh_tokens

Registro en servidor de refresh tokens JWT para rotación y detección de reutilización (#1457).

```sql
CREATE TABLE refresh_tokens (
    id INTEGER PRIMARY KEY,
    jti VARCHAR(64) UNIQUE NOT NULL,
    family_id VARCHAR(64) NOT NULL,
    user_id INTEGER NOT NULL,
    username VARCHAR(150) NOT NULL DEFAULT '',
    issued_at DATETIME NOT NULL,
    expires_at DATETIME NOT NULL,
    consumed_at DATETIME,
    revoked_at DATETIME,
    device_name VARCHAR(200)
);
CREATE UNIQUE INDEX ix_refresh_tokens_jti ON refresh_tokens(jti);
CREATE INDEX ix_refresh_tokens_family_id ON refresh_tokens(family_id);
CREATE INDEX ix_refresh_tokens_user_id ON refresh_tokens(user_id);
CREATE INDEX ix_refresh_tokens_expires_at ON refresh_tokens(expires_at);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| jti | VARCHAR(64) | Claim JWT `jti` único (identifica el token) |
| family_id | VARCHAR(64) | Familia de rotación creada en `POST /auth/login`; se conserva en cada `POST /auth/refresh` |
| user_id / username | INTEGER / VARCHAR(150) | Identidad del usuario |
| issued_at / expires_at | DATETIME | Emisión y expiración (UTC naive); `expires_at` indexado para purga |
| consumed_at | DATETIME (nullable) | Marcado al rotar el token; si se vuelve a presentar un `jti` ya consumido, se revoca toda la familia (`family_id`) |
| revoked_at | DATETIME (nullable) | Timestamp de revocación por logout o detección de replay |
| device_name | VARCHAR(200) (nullable) | Etiqueta del dispositivo que originó la sesión — rellenada por `POST /auth/pair/redeem` (#2741); `NULL` en sesiones de login web |

**Retención / limpieza:** Los tokens consumidos permanecen registrados hasta `expires_at` para detectar replays; `purge_expired_tokens()` en `api/services/refresh_token_service.py` elimina de forma perezosa (en login/refresh) las filas con `expires_at < now()`.

---

#### device_pairings

Códigos de emparejamiento de un solo uso para el onboarding de la app móvil (#2741): `POST /auth/pair/start` (autenticado) crea la fila *pendiente* y `POST /auth/pair/redeem` (no autenticado, rate-limit estricto) la consume atómicamente. Las filas se conservan tras redeem/expiry como rastro de auditoría de qué dispositivo mintió qué familia de sesión.

```sql
CREATE TABLE device_pairings (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    code VARCHAR(16) UNIQUE NOT NULL,
    device_name VARCHAR(200),
    refresh_family_id VARCHAR(64),
    created_at DATETIME NOT NULL DEFAULT now(),
    expires_at DATETIME NOT NULL,
    redeemed_at DATETIME
);
CREATE UNIQUE INDEX ix_device_pairings_code ON device_pairings(code);
CREATE INDEX ix_device_pairings_id ON device_pairings(id);
CREATE INDEX ix_device_pairings_user_id ON device_pairings(user_id);
CREATE INDEX ix_device_pairings_expires_at ON device_pairings(expires_at);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| user_id | INTEGER | Usuario que mintió el código (sin FK — convención de tenancy #2593) |
| code | VARCHAR(16) | Código de 8 chars (alfabeto sin ambiguos), único; se conserva para distinguir 410 (redeemed/expired) de 404 (desconocido) |
| device_name | VARCHAR(200) (nullable) | Nombre del dispositivo que redimió el código |
| refresh_family_id | VARCHAR(64) (nullable) | Familia de refresh tokens de la sesión emparejada (enlaza con `GET /auth/sessions`) |
| created_at / expires_at | DATETIME | Mint y caducidad (UTC naive); `expires_at` indexado para purga perezosa |
| redeemed_at | DATETIME (nullable) | Consume del código; `NULL` mientras siga pendiente |

---

#### push_subscriptions

Suscripciones Web Push (VAPID) por usuario.

```sql
CREATE TABLE push_subscriptions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    endpoint TEXT NOT NULL,            -- EncryptedText (Fernet, #1329)
    p256dh TEXT NOT NULL,              -- EncryptedText (Fernet, #1329)
    auth TEXT NOT NULL,                -- EncryptedText (Fernet, #1329)
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_push_subscriptions_user_id ON push_subscriptions(user_id);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| user_id | INTEGER | Usuario (indexado) |
| endpoint | `EncryptedText` (TEXT) | Endpoint de Push API cifrado en reposo (#1329) |
| p256dh | `EncryptedText` (TEXT) | Clave pública del cliente cifrada en reposo |
| auth | `EncryptedText` (TEXT) | Secreto de autenticación cifrado en reposo |

---

### 2.14 Sincronización

#### sync_state

Estado de sincronización por nota para sync bidireccional con el vault.

```sql
CREATE TABLE sync_state (
    id INTEGER PRIMARY KEY,
    note_id INTEGER UNIQUE NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    last_synced_at DATETIME,
    local_mtime DATETIME,
    remote_mtime DATETIME,
    conflict BOOLEAN NOT NULL DEFAULT FALSE,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| note_id | INTEGER | FK única a `notes.id` (`ON DELETE CASCADE`) |
| last_synced_at | DATETIME | Última sincronización |
| local_mtime | DATETIME | Modificación local |
| remote_mtime | DATETIME | Modificación remota |
| conflict | BOOLEAN | Si hay conflicto pendiente |

---

#### vault_git_link

Vínculo activo entre el vault y un repositorio de GitHub para Vault Git Sync (#768, migración `n4o5p6q7r8s9`): una fila por `vault_id` (`"default"` en el despliegue mono-vault). El worker resuelve la credencial real vía `auth_ref` en tiempo de lectura; los secretos nunca se almacenan aquí.

```sql
CREATE TABLE vault_git_link (
    id INTEGER PRIMARY KEY,
    vault_id VARCHAR(100) UNIQUE NOT NULL DEFAULT 'default',
    repo_url VARCHAR(500) NOT NULL,
    branch VARCHAR(200),
    auth_ref VARCHAR(100) NOT NULL DEFAULT 'env:GITHUB_TOKEN',
    conditions JSON,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| vault_id | VARCHAR(100) | Clave de ámbito del vault (único; un vínculo activo por vault) |
| repo_url | VARCHAR(500) | URL del repositorio GitHub del vault |
| branch | VARCHAR(200) | Rama a sincronizar; `NULL` = rama por defecto del remoto |
| auth_ref | VARCHAR(100) | Referencia a la credencial que resuelve el worker para auth HTTPS (ej. `env:GITHUB_TOKEN`); nunca contiene el secreto |
| conditions | JSON | Condiciones automatizadas de commit/push/pull por vault (#772, migración `p5q6r7s8t9u0`) |
| created_at / updated_at | DATETIME | Timestamps |

---

#### vault_git_sync_state

Último estado de sincronización reportado por el worker de Vault Git (rama, ahead/behind, dirty, conflicto, timestamps) para que `GET /vault/git/status` sea rápido y el estado sobreviva reinicios del worker; la API lo difunde por WebSocket como `vault.git.status` (#768).

```sql
CREATE TABLE vault_git_sync_state (
    id INTEGER PRIMARY KEY,
    vault_id VARCHAR(100) UNIQUE NOT NULL DEFAULT 'default',
    branch VARCHAR(200),
    commits_ahead INTEGER NOT NULL DEFAULT 0,
    commits_behind INTEGER NOT NULL DEFAULT 0,
    dirty BOOLEAN NOT NULL DEFAULT FALSE,
    conflict_state VARCHAR(50),
    detail TEXT,
    last_commit_at DATETIME,
    last_push_at DATETIME,
    last_pull_at DATETIME,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| vault_id | VARCHAR(100) | Clave de ámbito del vault (único) |
| branch | VARCHAR(200) | Rama actual reportada por el worker |
| commits_ahead / commits_behind | INTEGER | Commits por delante / por detrás del remoto |
| dirty | BOOLEAN | Si el working tree del vault tiene cambios sin commitear |
| conflict_state | VARCHAR(50) | `NULL` o `conflict` — activo mientras un pull queda detenido por conflictos de merge |
| detail | TEXT | Detalle libre del último estado/error |
| last_commit_at / last_push_at / last_pull_at | DATETIME | Timestamps de las últimas operaciones del worker |
| updated_at | DATETIME | Última actualización del estado |

---

### 2.15 Configuración

#### system_config

Configuración clave-valor del sistema (ajustes de economía XP, umbrales de planta, `user_settings:*`, `vault_inbox_folder`, etc.).

```sql
CREATE TABLE system_config (
    id INTEGER PRIMARY KEY,
    key VARCHAR UNIQUE NOT NULL,
    value VARCHAR,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX ix_system_config_key ON system_config(key);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| key | VARCHAR | Clave única (indexada) |
| value | VARCHAR | Valor (nullable) |
| updated_at | DATETIME | Última actualización |

---

### 2.16 Analítica de Uso

#### usage_events

Eventos internos de uso de la aplicación web (#250) para estadísticas de sesiones y funcionalidades más usadas en el dashboard de analítica. Solo se registran mientras la app está abierta.

```sql
CREATE TABLE usage_events (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    event_type VARCHAR(32) NOT NULL,
    event_data JSON,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_usage_events_user_id ON usage_events(user_id);
CREATE INDEX ix_usage_events_user_created ON usage_events(user_id, created_at);
CREATE INDEX ix_usage_events_type ON usage_events(event_type);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| user_id | INTEGER | Usuario |
| event_type | VARCHAR(32) | Tipo de evento (`session_start`, `session_end`, vistas de página, uso de funciones) |
| event_data | JSON | Contexto libre del evento (ej. `{"path": "/notes"}`) |
| created_at | DATETIME | Timestamp UTC (`(user_id, created_at)` cubre consultas por ventana temporal) |

**Retención:** Tabla append-only consultada por ventana temporal en `usage_service.py`; actualmente sin purga automática programada.

---

### 2.17 Métricas de IA

#### api_usage

Tracking de uso/costo de las llamadas al servicio de IA (creada en la migración `d4e5f6a7b8c9`). No tiene modelo ORM en `api/models/`; `ai-service` escribe directamente con SQLAlchemy Core.

```sql
CREATE TABLE api_usage (
    id INTEGER PRIMARY KEY,
    operation VARCHAR(50) NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT now() NOT NULL
);
CREATE INDEX ix_api_usage_created_at ON api_usage(created_at);
CREATE INDEX ix_api_usage_operation ON api_usage(operation);
```

| Campo | Tipo | Descripción |
|-------|------|-------------|
| id | INTEGER | Primary key |
| operation | VARCHAR(50) | Operación (`embed`, `classify`, `rag`) |
| input_tokens | INTEGER | Tokens de entrada |
| output_tokens | INTEGER | Tokens de salida |
| created_at | TIMESTAMPTZ | Fecha (UTC) |

---

### 2.18 Rutas de Aprendizaje (Learning Paths)

Dominio del epic #2713: maestría bottom-up sobre un **DAG de conceptos** (no un árbol — un concepto puede tener varios prerrequisitos). El catálogo (`is_system`, `user_id NULL`) es compartido y de solo lectura; cada usuario porta su propio `concept_progress` con la máquina de estados `locked → available → mastered` (one-shot, reseteable). `concept_prerequisites` es una tabla de aristas SQLAlchemy Core-style (PK compuesta, sin modelo ORM propio): `concept_id` *requiere* `prerequisite_id` dominado.

#### learning_paths

```sql
CREATE TABLE learning_paths (
    id INTEGER PRIMARY KEY,
    slug VARCHAR(100) NOT NULL UNIQUE,
    title VARCHAR(200) NOT NULL,
    description TEXT,
    domain VARCHAR(100),
    icon VARCHAR(50),
    sort_order INTEGER DEFAULT 0,
    is_system BOOLEAN DEFAULT false,
    user_id INTEGER,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX ix_learning_paths_domain ON learning_paths(domain);
CREATE INDEX ix_learning_paths_user_id ON learning_paths(user_id);
```

#### concepts

```sql
CREATE TABLE concepts (
    id INTEGER PRIMARY KEY,
    path_id INTEGER NOT NULL REFERENCES learning_paths(id) ON DELETE CASCADE,
    slug VARCHAR(150) NOT NULL,
    title VARCHAR(300) NOT NULL,
    summary TEXT,
    study_items JSON,
    sort_order INTEGER DEFAULT 0,
    is_system BOOLEAN DEFAULT false,
    user_id INTEGER,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (path_id, slug)
);
CREATE INDEX ix_concepts_path_id ON concepts(path_id);
CREATE INDEX ix_concepts_user_id ON concepts(user_id);
```

`study_items` es el checklist ordenado que el estudiante marca; `summary` siembra la nota gestionada del vault.

#### concept_prerequisites

```sql
CREATE TABLE concept_prerequisites (
    concept_id INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    prerequisite_id INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    PRIMARY KEY (concept_id, prerequisite_id),
    CHECK (concept_id != prerequisite_id)
);
CREATE INDEX ix_concept_prerequisites_prerequisite ON concept_prerequisites(prerequisite_id);
```

#### concept_progress

```sql
CREATE TABLE concept_progress (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    concept_id INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    state VARCHAR(20) DEFAULT 'locked',
    note_path VARCHAR(500),
    done_items JSON,
    mastered_at DATETIME,
    reset_count INTEGER DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, concept_id)
);
CREATE INDEX ix_concept_progress_user_state ON concept_progress(user_id, state);
```

`state` está desnormalizado para lecturas rápidas del grafo; la propagación de unlocks vive en la capa API (#2716). `done_items` guarda los índices del checklist completados; `note_path` la ruta de la nota gestionada una vez creada.

---

### 2.19 Esquema Huérfano / En Desuso

#### `email_messages` (eliminada — ver [#1990](https://github.com/Axel-DaMage/joidy/issues/1990))

La tabla `email_messages` fue creada por la migración `e6f7a8b9c0d1_add_email_messages.py` para la antigua ingesta push de correos basada en n8n. Esa integración fue reemplazada en [#1508](https://github.com/Axel-DaMage/joidy/issues/1508) y [#1659](https://github.com/Axel-DaMage/joidy/issues/1659) por la integración nativa de Gmail (`email_accounts`), y el modelo ORM, el router y el servicio fueron eliminados del código.

La tabla quedó huérfana hasta que la migración `p8q9r0s1t2u3_drop_email_messages.py` (#1990) ejecutó el `DROP TABLE` con guarda de existencia (el `downgrade` recrea el esquema original para rollback). **Ya no forma parte del esquema activo**: esta sección se conserva solo como referencia histórica para despliegues que aún no hayan aplicado las migraciones.

---

## 3. Enums

Estos tipos `enum.Enum` (subclase de `str`) respaldan columnas `Enum` de SQLAlchemy.

### `GoalTemporality` (`api/models/goal.py`)
| Valor | Descripción |
|-------|-------------|
| `DAILY` | Objetivo diario |
| `WEEKLY` | Objetivo semanal |
| `MONTHLY` | Objetivo mensual |
| `ANNUAL` | Objetivo anual |
| `ONEOFF` | Objetivo puntual (una sola vez) |

### `GoalContext` (`api/models/goal.py`)
| Valor | Descripción |
|-------|-------------|
| `ANY` | Visible en cualquier cola de ejecución |
| `MORNING` | Franja de mañana |
| `NIGHT` | Franja de noche |

### `GoalMeasurement` (`api/models/goal.py`)
| Valor | Descripción |
|-------|-------------|
| `COUNT` | Medido por conteo |
| `BOOLEAN` | Hecho / no hecho |
| `PERCENT` | Medido como porcentaje |

### `GoalState` (`api/models/goal.py`)
| Valor | Descripción |
|-------|-------------|
| `INBOX` | Capturado en bandeja de entrada |
| `ACTIVE` | En progreso |
| `COMPLETED` | Finalizado con éxito |
| `FAILED` | Fallado |
| `PAUSED` | Pausado temporalmente |
| `CANCELLED` | Cancelado |

### `GoalFailConfig` (`api/models/goal.py`)
| Valor | Descripción |
|-------|-------------|
| `STATIC` | Comportamiento de fallo estático |
| `ROLLOVER` | Arrastre al fallar |
| `SNOWBALL` | Acumulación tipo bola de nieve |

### `CalendarTaskPriority` (`api/models/calendar_task.py`)
| Valor | Descripción |
|-------|-------------|
| `LOW` | Prioridad baja |
| `MEDIUM` | Prioridad media (default) |
| `HIGH` | Prioridad alta |
| `URGENT` | Urgente |

### `CalendarTaskSource` (`api/models/calendar_task.py`)
| Valor | Descripción |
|-------|-------------|
| `JOIDY` | Tarea creada internamente en Joidy |
| `GOOGLE` | Espejada / vinculada a Google Calendar |

### `CalendarTaskRecurrence` (`api/models/calendar_task.py`)
| Valor | Descripción |
|-------|-------------|
| `NONE` | Sin recurrencia |
| `DAILY` | Diaria |
| `WEEKLY` | Semanal |
| `MONTHLY` | Mensual |

### `GitHubRepoStatus` (`api/models/github.py`)
| Valor | Descripción |
|-------|-------------|
| `ACTIVE` | El repo se está sincronizando |
| `PAUSED` | Sincronización pausada |
| `DISABLED` | Sincronización deshabilitada |

### `GitHubItemType` (`api/models/github.py`)
| Valor | Descripción |
|-------|-------------|
| `ISSUE` | Issue de GitHub |
| `PR` | Pull request |
| `COMMIT` | Commit |

### `GitHubSyncStatus` (`api/models/github.py`)
| Valor | Descripción |
|-------|-------------|
| `SYNCED` | Item sincronizado |
| `PENDING` | Sincronización pendiente |
| `FAILED` | Sincronización fallida |

### `GitHubEventType` (`api/models/github.py`)
| Valor | Descripción |
|-------|-------------|
| `issues` | Evento de issue |
| `pull_request` | Evento de pull request |
| `issue_comment` | Evento de comentario de issue |
| `push` | Evento de push |

### `UserRole` (`api/models/user.py`)
| Valor | Descripción |
|-------|-------------|
| `admin` | Acceso total al workspace |
| `editor` | Puede crear y editar contenido |
| `commenter` | Solo comentar (reservado para el sistema de comentarios, #2575 fase 2) |
| `viewer` | Solo lectura |

### `AgentMemoryKind` (`api/models/agent_memory.py`)
| Valor | Descripción |
|-------|-------------|
| `fact` | Hecho durable sobre el usuario ("vive en Madrid") |
| `preference` | Gustos/estilo de trabajo del usuario |
| `commitment` | Compromiso o deadline declarado por el usuario |
| `person` | Persona en la vida del usuario (nombre, rol, relación) |

### `AgentMemorySource` (`api/models/agent_memory.py`)
| Valor | Descripción |
|-------|-------------|
| `conversation` | Extraída de un turno de chat |
| `note` | Destilación opt-in del contenido de una nota |
| `manual` | Creada/editada por el usuario desde UI o CLI |

---

## 4. Diagrama Entidad-Relación

```mermaid
erDiagram
    notes ||--o{ note_tags : "has"
    tags   ||--o{ note_tags : "has"
    notes ||--o{ note_links : "source"
    notes ||--o{ note_links : "target"
    tags  ||--o{ tags : "parent"
    notes ||--|| note_embeddings : "embedded"
    notes ||--o{ embedding_failures : "fails"
    notes ||--o| sync_state : "synced"
    notes ||--o{ note_shares : "shares"
    notes ||--o{ focus_sessions : "note_id"
    notes ||--o{ calendar_tasks : "note_id"

    tags ||--o{ tag_cooccurrences : "tag_a"
    tags ||--o{ tag_cooccurrences : "tag_b"

    tags   ||--o| skills : "tracks"

    learning_paths ||--o{ concepts : "contains"
    concepts ||--o{ concept_prerequisites : "requires"
    concepts ||--o{ concept_progress : "tracks"
    goals  }o--o| notes : "note_id"
    goals  }o--o| tags  : "tag_id"
    goals  }o--o| goals : "parent_id"
    goals  ||--o{ planning_assignments : "assigned"
    goals  ||--o{ calendar_tasks : "goal_id"
    goals  ||--o{ github_items : "goal_id"
    notes  ||--o{ github_items : "note_id"

    github_orgs ||--o{ github_repos : "org_id"
    github_repos ||--o{ github_items : "contains"
    github_repos ||--o{ github_events : "receives"

    personal_streaks ||--o{ streak_checkins : "checkins"

    notes {
        integer id PK
        string title
        text content
        string source
        string source_path
        bytes crdt_state
        datetime created_at
        datetime updated_at
    }
    note_embeddings {
        integer note_id PK
        vector embedding
    }
    tags {
        integer id PK
        string name
        integer parent_id FK
        string color
        datetime created_at
    }
    note_tags {
        integer note_id PK
        integer tag_id PK
    }
    note_links {
        integer source_note_id PK
        integer target_note_id PK
        text context_text
    }
    tag_cooccurrences {
        integer tag_a_id PK
        integer tag_b_id PK
        integer weight
        datetime updated_at
    }
    embedding_failures {
        integer note_id PK
        integer attempts
        text last_error
        datetime next_retry_at
        datetime updated_at
    }
    sync_state {
        integer id PK
        integer note_id FK
        datetime last_synced_at
        datetime local_mtime
        datetime remote_mtime
        boolean conflict
        datetime created_at
        datetime updated_at
    }
    note_shares {
        integer id PK
        integer note_id FK
        string share_token
        string role
        string label
        datetime created_at
        datetime expires_at
    }
    vault_git_link {
        integer id PK
        string vault_id
        string repo_url
        string branch
        string auth_ref
        json conditions
        datetime created_at
        datetime updated_at
    }
    vault_git_sync_state {
        integer id PK
        string vault_id
        string branch
        integer commits_ahead
        integer commits_behind
        boolean dirty
        string conflict_state
        text detail
        datetime last_commit_at
        datetime last_push_at
        datetime last_pull_at
        datetime updated_at
    }
    goals {
        integer id PK
        string title
        text description
        enum temporality
        enum context
        enum measurement_type
        float target_value
        float current_value
        integer max_assignment_days
        enum state
        enum fail_config
        string fail_emoji
        string color
        string theme
        integer note_id FK
        integer tag_id FK
        integer parent_id FK
        boolean pending_removal
        integer priority
        boolean is_completed
        datetime completed_at
        string source_path
        datetime created_at
        datetime updated_at
    }
    planning_assignments {
        integer id PK
        date date
        integer goal_id FK
        string source_event_id
        datetime created_at
    }
    calendar_tasks {
        integer id PK
        string title
        date date
        time start_time
        time end_time
        enum priority
        boolean done
        datetime done_at
        integer goal_id FK
        integer note_id FK
        enum source
        string google_event_id
        enum recurrence
        integer reminder_minutes
        text description
        string location
        text attendees
        string color
        datetime created_at
        datetime updated_at
    }
    google_calendar_events {
        integer id PK
        integer user_id
        string calendar_id
        string google_id
        text summary
        text description
        text location
        string status
        string color_id
        boolean all_day
        datetime start_at
        datetime end_at
        text html_link
    }
    google_calendar_sync_state {
        integer id PK
        integer user_id
        string calendar_id
        text sync_token
        datetime last_synced_at
        string last_error
        string background_color
    }
    daily_sessions {
        integer id PK
        integer user_id
        date day
        string startup_status
        string startup_step
        datetime startup_started_at
        datetime startup_completed_at
        datetime skipped_at
        datetime closed_at
        string close_mode
        json plan_json
        text retro_line
    }
    focus_sessions {
        integer id PK
        integer user_id
        integer note_id FK
        string client_session_id
        datetime started_at
        datetime ended_at
        integer planned_minutes
        integer elapsed_seconds
        integer pomodoros_done
        string status
        integer distraction_count
        json distraction_events
    }
    focus_rulesets {
        integer id PK
        integer user_id
        string mode
        json rules
        boolean enabled
        string name
        string preset
    }
    mood_entries {
        integer id PK
        integer user_id
        integer score
        text note
        date entry_date
    }
    chat_sessions {
        integer id PK
        integer user_id
        string title
        json messages
        datetime created_at
        datetime updated_at
    }
    agent_memories {
        integer id PK
        integer user_id
        string kind
        text content
        string source
        string source_ref
        string source_label
        datetime expires_at
        datetime created_at
        datetime updated_at
    }
    skills {
        integer id PK
        integer tag_id FK
        integer note_count
        string level
        integer xp
        datetime first_unlocked_at
        datetime updated_at
    }
    learning_paths {
        integer id PK
        string slug
        string title
        string description
        string domain
        string icon
        integer sort_order
        boolean is_system
        integer user_id
        datetime created_at
    }
    concepts {
        integer id PK
        integer path_id FK
        string slug
        string title
        text summary
        json study_items
        integer sort_order
        boolean is_system
        integer user_id
        datetime created_at
    }
    concept_prerequisites {
        integer concept_id PK,FK
        integer prerequisite_id PK,FK
    }
    concept_progress {
        integer id PK
        integer user_id
        integer concept_id FK
        string state
        string note_path
        json done_items
        datetime mastered_at
        integer reset_count
        datetime created_at
        datetime updated_at
    }
    personal_streaks {
        integer id PK
        string name
        string emoji
        string icon
        string description
        string color
        string theme
        string category
        date start_date
        date target_date
        integer offset
        string frequency
        integer frequency_days
        boolean snowball_mode
        boolean is_system
        string system_key
        boolean is_archived
        integer best_streak
        integer total_checkins
        integer freeze_count
        integer freeze_used
        datetime created_at
    }
    streak_checkins {
        integer id PK
        integer streak_id FK
        date check_date
        string note
        integer mood
        boolean failed
        datetime created_at
    }
    xp_events {
        integer id PK
        string event_type
        integer xp
        text metadata_json
        string dedup_key
        integer note_id
        datetime created_at
    }
    streak_records {
        integer id PK
        date activity_date
        integer xp_earned
        datetime created_at
    }
    user_stats {
        integer id PK
        integer total_xp
        integer current_streak
        integer longest_streak
        integer plant_stage
        integer level
        integer streak_freezes
        integer streak_freezes_earned
        integer streak_freezes_used
        date last_activity_date
        datetime updated_at
    }
    achievements {
        integer id PK
        integer user_id
        string achievement_key
        datetime unlocked_at
        text metadata_json
    }
    system_config {
        integer id PK
        string key
        string value
        datetime updated_at
    }
    refresh_tokens {
        integer id PK
        string jti
        string family_id
        integer user_id
        string username
        datetime issued_at
        datetime expires_at
        datetime consumed_at
        datetime revoked_at
    }
    push_subscriptions {
        integer id PK
        integer user_id
        text endpoint
        text p256dh
        text auth
        datetime created_at
    }
    github_orgs {
        integer id PK
        integer external_id
        string login
        string name
        string avatar_url
        text description
        datetime created_at
    }
    github_repos {
        integer id PK
        string name
        string full_name
        text description
        string url
        string default_branch
        boolean is_private
        enum status
        integer webhook_id
        text webhook_secret
        integer org_id FK
        boolean removed
        datetime last_synced_at
        datetime created_at
        datetime updated_at
    }
    github_items {
        integer id PK
        integer repo_id FK
        integer external_id
        enum item_type
        integer number
        string title
        text body
        string state
        string state_reason
        string author
        string assignee
        string labels
        string url
        string html_url
        integer goal_id FK
        integer note_id FK
        datetime synced_at
        datetime created_at
        datetime updated_at
    }
    github_events {
        integer id PK
        integer repo_id FK
        enum event_type
        string action
        string sender
        enum item_type
        integer item_number
        integer item_external_id
        json payload
        boolean processed
        datetime created_at
    }
    google_tokens {
        integer id PK
        integer user_id
        text access_token
        text refresh_token_encrypted
        string token_type
        datetime expires_at
        text scope
        datetime created_at
        datetime updated_at
    }
    integration_tokens {
        integer id PK
        string provider
        text access_token
        text refresh_token_encrypted
        string token_type
        datetime expires_at
        text scope
        string account_id
        datetime created_at
        datetime updated_at
    }
    email_accounts {
        integer id PK
        integer user_id
        string provider
        string email_address
        string display_name
        boolean is_active
        text credentials
        string sync_cursor
        json watch_state
        datetime last_sync_at
    }
    telegram_events {
        integer id PK
        bigint update_id
        bigint telegram_user_id
        bigint chat_id
        string command
        text message_text
        string status
        text response
        text error
        datetime created_at
    }
    usage_events {
        integer id PK
        integer user_id
        string event_type
        json event_data
        datetime created_at
    }
    api_usage {
        integer id PK
        string operation
        integer input_tokens
        integer output_tokens
        datetime created_at
    }
```

---

## 5. Modelos ORM

### 5.1 Ubicados en `api/models/` (registrados en `api/models/__init__.py`)

| Archivo | Modelos | Tablas |
|---------|---------|--------|
| `achievement.py` | `Achievement` | `achievements` |
| `agent_memory.py` | `AgentMemory` | `agent_memories` |

| `agent_action.py` | `AgentAction` | `agent_actions` |
| `calendar_task.py` | `CalendarTask` | `calendar_tasks` |
| `chat_session.py` | `ChatSession` | `chat_sessions` |
| `config.py` | `SystemConfig` | `system_config` |
| `daily_session.py` | `DailySession` | `daily_sessions` |
| `email_account.py` | `EmailAccount` | `email_accounts` |
| `focus.py` | `FocusSession`, `FocusRuleSet` | `focus_sessions`, `focus_rulesets` |
| `gamification.py` | `XPEvent`, `StreakRecord`, `UserStats` | `xp_events`, `streak_records`, `user_stats` |
| `github.py` | `GitHubOrg`, `GitHubRepo`, `GitHubItem`, `GitHubEvent` | `github_orgs`, `github_repos`, `github_items`, `github_events` |
| `goal.py` | `Goal` | `goals` |
| `google_calendar_event.py` | `GoogleCalendarEvent` | `google_calendar_events` |
| `google_calendar_sync.py` | `GoogleCalendarSyncState` | `google_calendar_sync_state` |
| `google_event_deletion.py` | `GoogleEventDeletion` | `google_event_deletions` |
| `google_token.py` | `GoogleToken` | `google_tokens` |
| `integration_token.py` | `IntegrationToken` | `integration_tokens` |
| `learn.py` | `LearningPath`, `Concept`, `ConceptProgress` (+ tabla Core `concept_prerequisites`) | `learning_paths`, `concepts`, `concept_progress` |
| `mood_entry.py` | `MoodEntry` | `mood_entries` |
| `note.py` | `Note`, `Tag`, `NoteTag`, `NoteLink`, `TagCooccurrence`, `EmbeddingFailure`, `NoteEmbedding`, `NoteShare` | `notes`, `tags`, `note_tags`, `note_links`, `tag_cooccurrences`, `embedding_failures`, `note_embeddings`, `note_shares` |
| `personal_streaks.py` | `PersonalStreak`, `StreakCheckIn` | `personal_streaks`, `streak_checkins` |
| `planning.py` | `PlanningAssignment` | `planning_assignments` |
| `push_subscription.py` | `PushSubscription` | `push_subscriptions` |
| `refresh_token.py` | `RefreshToken` | `refresh_tokens` |
| `skill.py` | `Skill` | `skills` |
| `sync_state.py` | `SyncState` | `sync_state` |
| `telegram_event.py` | `TelegramEvent` | `telegram_events` |
| `telegram_user_link.py` | `TelegramUserLink` | `telegram_user_links` |
| `usage_event.py` | `UsageEvent` | `usage_events` |
| `user.py` | `User` | `users` |
| `vault_git.py` | `VaultGitLink`, `VaultGitSyncState` | `vault_git_link`, `vault_git_sync_state` |

> - `api_usage` no tiene modelo ORM; se crea vía migración (`d4e5f6a7b8c9_add_api_usage.py`) y se escribe directamente con SQLAlchemy Core en `ai-service`.
> - `email_messages` tampoco tiene modelo ORM: fue una tabla huérfana eliminada por la migración `p8q9r0s1t2u3_drop_email_messages.py` (#1990); ya no existe en el esquema activo.

### 5.2 Ejemplo de Modelo

```python
# api/models/note.py
from sqlalchemy import Integer, String, Text, DateTime, ForeignKey, Index, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from database import Base


class Note(Base):
    __tablename__ = "notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    content: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(50), default="joidy")
    source_path: Mapped[str | None] = mapped_column(String(1000), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    tags: Mapped[list["NoteTag"]] = relationship("NoteTag", back_populates="note", cascade="all, delete-orphan")
```

---

## 6. Migraciones

### 6.1 Alembic Setup

```python
# api/database.py
from alembic import command
from alembic.config import Config


def _run_migrations():
    alembic_ini = Path(__file__).resolve().parent / "alembic.ini"
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parent / "alembic"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(cfg, "head")
```

### 6.2 Comandos

```bash
# Aplicar migraciones
make migrate
# o
docker compose exec api alembic -c /app/alembic.ini upgrade head

# Ver estado
make db-health

# Crear migración
docker compose exec api alembic revision -m "description"
```

### 6.3 Historia de migraciones (`api/alembic/versions/`)

La carpeta `api/alembic/versions/` contiene las migraciones incrementales desde el esquema inicial consolidado (`2f638d55375d_schema.py`); el historial mantiene múltiples heads de Alembic que se fusionan periódicamente (p. ej. `h2i3j4k5l6m7_merge_parallel_heads.py`, `v4w5x6y7z8a9_merge_git_conditions_head.py`). Principales grupos de migraciones:

- **Base e índices:** `2f638d55375d_schema.py`, `256cd4e9a94a_db_perf_opts.py` (HNSW y parciales), `e5f6a7b8c9d0_add_missing_indexes.py`, `c6d7e8f9a0b1_add_fk_timestamp_indexes.py`, `e7f8a9b0c1d2_drop_writeonly_columns.py`, `i3j4k5l6m7n8_repair_dropped_columns.py`, `r0s1t2u3v4w5_add_query_pattern_indexes.py`, `x7y8z9a0b1c2_fk_cascade_retention_indexes.py` (#2279: índices FK faltantes + retención de eventos).
- **Objetivos, planificación y calendario:** `9f3e2d1c4b5a_add_goal_priority.py`, `c1d2e3f4a5b6_add_goal_context_and_inbox.py`, `d9a0fdaa6f90_add_oneoff_to_temporality.py`, `e4f5a6b7c8d9_planning_assignment_source_event.py`, `b7c8d9e0f1a2_add_calendar_tasks.py`, `c8d9e0f1a2b3_add_google_calendar_sync.py`, `d2e3f4a5b6c7_calendar_task_date_nullable.py`, `d3e4f5a6b7c8_gcal_event_colors.py`, `f4a5b6c7d8e9_calendar_task_recurrence_reminders.py`, `g1h2i3j4k5l6_calendar_task_event_fields.py`, `u3v4w5x6y7z8_add_google_sync_queue.py` (#2091: `calendar_tasks.google_sync_pending` + `google_event_deletions`).
- **Gamificación, rachas, ritual y foco:** `3a4b5c6d7e8f_add_snowball_mode_to_personal_streaks.py`, `a9b8c7d6e5f4_add_achievements.py`, `f7a8b9c0d1e2_add_xp_event_dedup_key.py`, `d418080a1b2c_add_daily_sessions.py`, `j1k2l3m4n5o6_add_system_streaks.py`, `k2l3m4n5o6p7_add_failed_to_streak_checkins.py`, `l3m4n5o6p7q8_add_focus_mode_v2.py`, `m3n4o5p6q7r8_add_xp_levels_and_streak_freezes.py`, `q9r0s1t2u3v4_add_xp_events_note_id.py` (#2016), `t2u3v4w5x6y7_xp_events_metadata_json_text.py` (#2141).
- **Integraciones, chat, ánimo y analítica:** `bce8f3a471d1_add_push_subscriptions_table.py`, `c3d4e5f6a7b8_add_google_tokens.py`, `d4e5f6a7b8c9_add_api_usage.py`, `8261da3f5e9d_add_sync_state.py`, `a7b8c9d0e1f2_add_usage_events.py`, `b8e9f0a1b2c3_add_chat_sessions.py`, `f5a6b7c8d9e0_add_telegram_events.py`, `s1t2u3v4w5x6_telegram_update_id_unique.py` (#2139), `f6a7b8c9d0e1_add_mood_entries.py`, `a2b3c4d5e6f7_add_integration_tokens.py`, `f0e1d2c3b4a5_add_email_accounts.py`, `e6f7a8b9c0d1_add_email_messages.py` y `p8q9r0s1t2u3_drop_email_messages.py` (#1990), `o7p8q9r0s1t2_add_github_orgs.py` (#766).
- **Vault Git y colaboración en notas:** `n4o5p6q7r8s9_add_vault_git.py` (#768: `vault_git_link`, `vault_git_sync_state`), `p5q6r7s8t9u0_add_vault_git_conditions.py` (#772), `c011ab771a01_add_note_collab_crdt_and_shares.py` (#771: `notes.crdt_state` + `note_shares`).
- **Seguridad y mantenimiento:** `b4c5d6e7f8a9_add_refresh_tokens.py`, `f8a9b0c1d2e3_encrypt_secrets_at_rest.py`, `a1b2c3d4e5f6_cleanup_hex_named_tags.py`, `h2i3j4k5l6m7_merge_parallel_heads.py`, `v4w5x6y7z8a9_merge_git_conditions_head.py`, `y8z9a0b1c2d3_add_users_table.py` (#2586: `users` + enum `userrole` + seed del admin bootstrap).

---

## 7. Índices Destacados

Además de las primary keys y los índices implícitos en columnas con `index=True` o `UNIQUE`, el esquema define los siguientes índices compuestos, parciales y vectoriales:

| Tabla | Índice | Columnas / Tipo |
|-------|--------|-----------------|
| `note_embeddings` | `ix_note_embeddings_hnsw` | `embedding` (HNSW, `vector_cosine_ops`) |
| `notes` | `ix_notes_created_at`, `ix_notes_updated_at` | `created_at`, `updated_at` |
| `note_links` | `ix_note_links_target_note_id` | `target_note_id` (backlinks) |
| `embedding_failures` | `ix_embedding_failures_next_retry_at` | `next_retry_at` |
| `goals` | `ix_goals_parent_id`, `ix_goals_note_id`, `ix_goals_tag_id`, `ix_goals_state`, `ix_goals_completed_at` | FKs, estado y fecha de cierre |
| `xp_events` | `uq_xp_events_type_dedup`, `ix_xp_events_type_created`, `ix_xp_events_note_id` | `(event_type, dedup_key)` UNIQUE parcial `WHERE dedup_key IS NOT NULL`; `(event_type, created_at)` y `note_id` para consultas por tipo y atribución a nota |
| `personal_streaks` | `ix_personal_streaks_active` | `(id)` parcial `WHERE is_archived = FALSE` |
| `personal_streaks` | `uq_personal_streaks_system_key` | `system_key` (UNIQUE) |
| `streak_checkins` | `ix_streak_checkins_query` | `(streak_id, check_date)` |
| `calendar_tasks` | `ix_calendar_tasks_date_priority`, `ix_calendar_tasks_done`, `ix_calendar_tasks_start_time`, `ix_calendar_tasks_created_at`, `ix_calendar_tasks_goal_id`, `ix_calendar_tasks_google_sync_pending` | Cola de ejecución, planificación y write-back pendiente a Google |
| `google_calendar_events` | `ix_gcal_events_user_start`, `ix_gcal_events_user_cal_start` | `(user_id, start_at)`, `(user_id, calendar_id, start_at)` |
| `focus_sessions` | `ix_focus_sessions_user_started` | `(user_id, started_at)` |
| `chat_sessions` | `ix_chat_sessions_user_updated` | `(user_id, updated_at)` |
| `telegram_events` | `uq_telegram_events_update_id`, `ix_telegram_events_status_created`, `ix_telegram_events_command` | `update_id` UNIQUE parcial `WHERE status <> 'ignored'` (#2139), `(status, created_at)`, `command` |
| `telegram_user_links` | `uq_telegram_user_links_telegram_user_id`, `uq_telegram_user_links_link_code`, `ix_telegram_user_links_user_id` | `telegram_user_id` UNIQUE, `link_code` UNIQUE, `user_id` |
| `usage_events` | `ix_usage_events_user_created`, `ix_usage_events_type` | `(user_id, created_at)`, `event_type` |
| `api_usage` | `ix_api_usage_created_at`, `ix_api_usage_operation` | `created_at`, `operation` |

---

## 8. Foreign Keys

Las relaciones padre-hijo propietarias usan `ON DELETE CASCADE` (`note_tags`, `note_links`, `tag_cooccurrences`, `embedding_failures`, `note_embeddings`, `note_shares`, `sync_state`, `skills`, `planning_assignments`, `streak_checkins`, `github_items.repo_id`, `github_events.repo_id`).

Las referencias opcionales usan `ON DELETE SET NULL`:
- `tags.parent_id` → `tags.id`
- `goals.note_id` → `notes.id`, `goals.tag_id` → `tags.id`, `goals.parent_id` → `goals.id`
- `calendar_tasks.goal_id` → `goals.id`, `calendar_tasks.note_id` → `notes.id`
- `focus_sessions.note_id` → `notes.id`
- `github_items.goal_id` → `goals.id`, `github_items.note_id` → `notes.id`
- `github_repos.org_id` → `github_orgs.id`

---

## 9. Timestamps

- Todos los timestamps se almacenan en UTC.
- La mayoría de las columnas usan `DateTime` (UTC naive) con `server_default=func.now()` y `onupdate=func.now()`; las tablas de calendario de Google (`google_calendar_events`, `google_calendar_sync_state`), `email_accounts.last_sync_at` y `api_usage.created_at` usan `DateTime(timezone=True)` (`TIMESTAMPTZ`).

---

## 10. Notas Técnicas

- **pgvector:** La columna `note_embeddings.embedding` usa `Vector(768)` (dimensión de embeddings de Gemini) con índice HNSW (`vector_cosine_ops`). Requiere la extensión `pgvector`, habilitada en el contenedor de PostgreSQL.
- **Cifrado en reposo (`EncryptedText`):** Las columnas sensibles se cifran transparentemente con Fernet derivado de `SECRET_KEY` (`api/encryption.py`, migración `f8a9b0c1d2e3`, #1286/#1329): `google_tokens.access_token`, `integration_tokens.access_token`, `email_accounts.credentials`, `github_repos.webhook_secret`, `push_subscriptions.{endpoint,p256dh,auth}`, `google_calendar_events.{summary,description,location}` y `google_calendar_sync_state.sync_token`. Además, `google_tokens.refresh_token_encrypted` e `integration_tokens.refresh_token_encrypted` se cifran explícitamente en sus servicios.
- **App mono-usuario:** `user_stats` es un singleton (`id = 1`), `google_tokens` tiene una sola fila (`user_id = 1`) y `focus_rulesets` tiene una fila por usuario. Otras tablas incluyen `user_id` (`achievements`, `chat_sessions`, `daily_sessions`, `email_accounts`, `focus_sessions`, `google_calendar_events`, `google_calendar_sync_state`, `mood_entries`, `push_subscriptions`, `refresh_tokens`, `usage_events`) para mantener consistencia y facilitar una eventual extensión multi-usuario.
- **Retención y limpieza:**
  - `refresh_tokens`: los tokens expirados se purgan de forma perezosa (`purge_expired_tokens()`) en login/refresh; los consumidos se mantienen hasta `expires_at` para detectar replays.
  - `google_calendar_events` / `google_calendar_sync_state`: eventos cancelados y calendarios eliminados se purgan durante la sincronización.
  - `embedding_failures`: se borran al reintentar con éxito; dead-letters se purgan vía `purge_dead_letters()`.
  - `focus_sessions.distraction_events`: acotado a 200 eventos por sesión.
  - `telegram_events`, `usage_events`, `xp_events`, `api_usage`: tablas append-only sin purga automática programada.

---

## 11. Backups y Restauración

`joidy up` levanta un sidecar `backup` (perfil de compose `backup`) que ejecuta
`pg_dump -Fc` automáticamente según `BACKUP_SCHEDULE` (cron, default
`0 3 * * *` — diario a las 03:00 en `USER_TIMEZONE`). Los dumps se escriben en
`data/backups/` (`JOIDY_BACKUP_DIR` para cambiarlo), fuera del volumen
`postgres_data`, con nombres `joidy-YYYYMMDD-HHMMSS.dump`.

Retención: se conservan todos los dumps de los últimos `BACKUP_RETENTION_DAYS`
días (14 por defecto), más el dump semanal (domingo, `BACKUP_WEEKLY_DAY`) de
las últimas `BACKUP_RETENTION_WEEKS` semanas (4). `BACKUP_ENABLED=false`
desactiva el sidecar.

```bash
joidy backup                                   # dump manual
joidy restore data/backups/joidy-*.dump        # restaurar (rechaza DB en vivo)
joidy restore data/backups/joidy-*.dump --force  # sobrescribir DB en vivo
make backup-verify   # verificación round-trip: dump → restaurar a
                     # joidy_test_restore (desechable) → health check
```
