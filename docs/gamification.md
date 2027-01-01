# Joidy - Sistema de Gamificación

## Metadata

```yaml
module: api/services/gamification_engine.py
xp_curve_module: api/services/xp_curve.py
xp_events_table: xp_events
user_stats_table: user_stats
streak_records_table: streak_records
economy_rebuilt_in: "#1828 / #1920"
```

---

## 1. Resumen del Sistema

El sistema de gamificación de Joidy motiva el uso consistente a través de:

1. **XP (Experience Points):** Puntos obtenidos por acciones, con decaimiento
   dentro del día y pisos de sustancia
2. **Niveles:** Progresión 1–100 sobre una curva geométrica (`xp_curve.py`)
3. **Streaks:** Rachas de actividad diaria sobre el "día lógico" (cutoff
   configurable), con grace period y freezes automáticos
4. **Planta:** Evolución visual anclada a la curva de niveles

Toda mutación gamificada pasa por `process_event()` en
`api/services/gamification_engine.py`, que: otorga XP → actualiza la racha →
recalcula nivel y etapa de planta → devuelve un `GamificationResult` para que
el frontend anime el resultado.

---

## 2. Sistema de XP

### 2.1 Eventos que Otorgan XP

**Ubicación:** `DEFAULT_XP_TABLE` en `api/services/gamification_engine.py`.
Cada valor es sobreescribible vía la clave `xp_<event_type>` en
`system_config`, o en bloque con la variable de entorno `xp_table_json`.

| Evento | XP base | Trigger | Notas |
|--------|---------|---------|-------|
| note_created | +10 | Creación de nota | Sujeto a piso de sustancia (`content_length`) |
| note_edited | +5 | Edición de nota | Sujeto a piso de sustancia (`delta_chars`) |
| tag_added | +3 | Tag añadido a nota | Comparte el piso de sustancia de la nota |
| tag_accepted_ai | +4 | Tag sugerido por IA aceptado | |
| topic_connected | +8 | Conexión en grafo | |
| pomodoro_completed | +15 | POST /gamification/pomodoro | Mín. 20 min; dedup por `pomodoro_id` |
| goal_completed | +50 | POST /goals/{id}/complete | |
| daily_activity | +15 | Bonus de primer evento del día | Ver §2.4 — el ping solo no minta XP |
| note_imported_obsidian | +2 | Import desde vault Obsidian | Exento de decaimiento |
| calendar_task_completed | +5 | Tarea de calendario completada | |
| calendar_task_completed_no_time | +3 | Ídem sin hora | |
| day_fully_planned | +15 | Última tarea abierta del día completada | El nombre es histórico (#1235): paga por *ejecución*, no por planificar |
| strava_activity | +5 | Actividad Strava sincronizada | Dedup — re-syncs no re-pagan |
| strava_weekly_bonus | +25 | Bonus una vez por semana ISO | Dedup |
| ritual_startup_completed | +10 | Ritual diario: startup completado | Ver §2.5 |
| ritual_startup_fast | +5 | Ritual diario: startup rápido | |
| ritual_primary_completed | +40 | Ritual diario: objetivo primario ejecutado | |
| ritual_day_closed | +10 | Ritual diario: cierre del día | |
| ritual_streak_milestone_7/30/100/365 | +100 | Milestones de racha de ritual | |
| streak_milestone_7 | +75 | Racha global de 7 días | Ver §3.3 |
| streak_milestone_30 | +300 | Racha global de 30 días | |
| streak_milestone_100 | +1000 | Racha global de 100 días | |
| streak_milestone_365 | +4000 | Racha global de 365 días | |
| focus_clean_session | +25 | Sesión de Focus Mode con 0 distracciones | Dedup por session id (#1912) |
| streak_freeze_earned | 0 | Freeze ganado en milestone de racha | Fila de ledger (auditoría) |
| streak_freeze_consumed | 0 | Freeze consumido (auto o manual) | Fila de ledger (auditoría) |
| note_deleted | −XP | Borrado de nota | Reversa el XP de lifetime de la nota; fila de ledger negativa, no pasa por `process_event` |

### 2.2 Curva de Niveles (1–100)

**Ubicación:** `api/services/xp_curve.py`

Los niveles ya no usan una tabla fija: el coste de cada transición
`nivel → nivel+1` crece geométricamente.

```python
MAX_LEVEL = 100
DEFAULT_CURVE_BASE_XP = 2.5  # XP de la transición nivel 1 → 2
DEFAULT_CURVE_GROWTH = 2**0.1  # ≈ 1.0718 — ratio entre niveles consecutivos


def xp_for_level(level):  # coste de level → level+1
    return base * growth ** (level - 1)


def cumulative_xp_for_level(level):  # XP total para *alcanzar* level (nivel 1 = 0)
    return base * (growth ** (level - 1) - 1) / (growth - 1)
```

Propiedades de la curva por defecto:

- Nivel 1 empieza en 0 XP; el cap es nivel 100.
- `cumulative_xp_for_level(100)` ≈ **33 244 XP** totales.
- Llegar a nivel 90 cuesta ~50 % del viaje completo — los últimos 10 niveles
  concentran la mitad de la economía (endgame de prestigio).
- Al alcanzar `max_level`, `process_event` deja de otorgar XP.

Funciones públicas: `level_for_xp()`, `xp_to_next_level()` (`None` en el cap),
`level_progress()` (fracción 0–1 del nivel actual). El nivel se denormaliza en
`user_stats.level` para que los clientes nunca recalculen la curva.

### 2.3 Diminishing Returns (Decaimiento Dentro del Día)

Cada repetición del **mismo tipo de evento** dentro de un día lógico paga
menos: el n-ésimo award se multiplica por `decay_factor ** (n-1)`, redondeado
half-up. La primera ocurrencia del día siempre paga precio completo.

```python
DEFAULT_DECAY_FACTOR = 0.65  # xp_decay_factor
DEFAULT_DECAY_FREE_AFTER = 12  # xp_decay_free_after — más allá paga 0
```

Ejemplo con `note_created` (10 XP base):

| Ocurrencia del día | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8+ |
|--------------------|---|---|---|---|---|---|---|----|
| XP otorgado | 10 | 7 | 4 | 3 | 2 | 1 | 1 | 0 |

El decaimiento premia la **variedad**, no penaliza el volumen: el ingreso
diario por tipo queda acotado (~`base · 1/(1−decay)`), así el techo de un
power user se mantiene ~2× el de un usuario mediano aunque su actividad cruda
difiera en un orden de magnitud.

**Eventos exentos** (`WEIGHTING_EXEMPT_EVENTS`): los awards intrínsecamente
una-vez-por-período (ritual, bonus semanal Strava, `daily_activity`,
`day_fully_planned`), milestones de racha, filas de ledger
(`note_deleted`, `streak_freeze_*`) e imports del vault.

### 2.4 Bonus Diario y Ping de Apertura

`POST /gamification/ping` (evento `daily_activity`) **ya no minta XP por sí
solo**: el bonus de +15 se paga una vez por día lógico *junto* al primer
evento significativo. Las aperturas pasivas de la app no pueden farmear XP ni
mantener viva una racha.

### 2.5 Eventos de Ritual

Los eventos `ritual_*` se otorgan vía `award_ritual_event()`, con dedup key
`ritual:<user_id>:<day>:<event_type>` — **máximo un award por evento por día
de ritual y por usuario** (#2592; la key legacy `ritual:<day>:<event_type>`
se mantiene para llamadas sin contexto de usuario). Reintentos, replays y
segundos dispositivos colapsan en un único award.

Invariante (#1816, verificado por tests): la suma de XP de planificación de un
día (`day_fully_planned` + `ritual_startup_completed` + `ritual_startup_fast`
+ `ritual_day_closed`) nunca supera a `ritual_primary_completed` — ejecutar el
objetivo primario siempre paga al menos tanto como todo el loop de
planificación junto.

`plan_mode` (#2510): completar el Startup en modo `open` (sin objetivo
primario) paga `ritual_startup_completed`/`_fast` igual que `committed` — los
dedup keys no cambian. `ritual_primary_completed` sólo puede pagar cuando el
día tiene un plan real (`plan.primary_goal_id` no nulo), es decir tras
`POST /ritual/startup/plan`; el propio commit no minta XP — el invariante de
planificación ya está saturado (40 ≤ 40), así que la recompensa de comprometer
es desbloquear el award de ejecución.

### 2.6 Pisos de Sustancia

Contenido trivial nunca minta XP, no cuenta como acción significativa y no
deja fila en el ledger:

| Evento | Metadata | Piso por defecto | Clave de config |
|--------|----------|------------------|-----------------|
| note_created / tag_added (en creación) | `content_length` | < 12 chars → 0 XP | `xp_min_note_chars` |
| note_edited | `delta_chars` (abs) | < 50 chars → 0 XP | `xp_min_edit_delta_chars` |

Los eventos que no llevan la metadata (p.ej. `tag_added` desde el router de
tags) no se floorean — la sustancia solo aplica donde fue medida.

### 2.7 Awards Idempotentes (dedup_key)

Los callers que nunca deben pagar dos veces pasan un `dedup_key` estable
(`pomodoro:<uuid>`, `goal:<id>`, `ritual:<day>:<type>`). Un índice único
parcial sobre `(event_type, dedup_key)` en `xp_events` es la garantía dura:
una inserción en carrera se traduce en `IntegrityError` → no-op.

---

## 3. Sistema de Rachas

### 3.1 Rachas de Actividad Global

| Métrica | Descripción |
|---------|-------------|
| current_streak | Días consecutivos con actividad significativa |
| longest_streak | Récord histórico |
| last_activity_date | Último día lógico activo |
| streak_freezes | Stock de freezes disponibles |
| streak_freezes_earned / streak_freezes_used | Contadores lifetime |

### 3.2 Día Lógico y Eventos que Avanzan la Racha

El "día" es **cutoff-aware**: rueda a la hora configurable
`ritual_day_cutoff_hour` (default 04:00) en la zona horaria del usuario
(`user_timezone`). La actividad entre medianoche y el cutoff cuenta para el
día lógico anterior.

Solo los eventos de `DEFAULT_STREAK_ADVANCING_EVENTS` (acciones
significativas: notas, tags, pomodoros, goals, tareas de calendario, Strava,
ritual) avanzan la racha, marcan el día como activo y disparan el bonus
`daily_activity`. Tráfico pasivo/sistema — ping de apertura, imports,
milestones, filas de ledger — no mantiene la racha. Lista sobreescribible con
la clave `streak_advancing_events` (separada por comas).

### 3.3 Grace Period y Streak Freezes

```python
GRACE_PERIOD_DAYS = 1  # Un día perdido perdonado por semana
```

Al llegar el primer evento significativo tras un gap de `gap_days`:

- `gap_days == 1` → racha +1 (día consecutivo).
- `missed = gap_days − 1 ≤ GRACE_PERIOD_DAYS` → racha preservada (no crece).
- Más allá del grace: los **freezes** en stock cubren los días no perdonados,
  uno por día (`streak_freeze_consumed`); la racha se preserva sin crecer.
- Sin stock suficiente → la racha reinicia a 1.

**Economía de freezes:** se ganan en milestones de racha global
(`streak_freeze_per_milestone` = 1 por milestone, stock máximo
`streak_freeze_max_stock` = 3). También se puede gastar uno manualmente con
`POST /gamification/streak/freeze` — cubre el día actual sin pagar el bonus
diario. Los freezes por-racha de `PersonalStreak` son un mecanismo separado
(§6).

### 3.4 Milestones de Racha

| Días | Bonus XP | Evento | Freeze |
|------|----------|--------|--------|
| 7 | +75 | streak_milestone_7 | +1 (hasta stock máx.) |
| 30 | +300 | streak_milestone_30 | +1 |
| 100 | +1000 | streak_milestone_100 | +1 |
| 365 | +4000 | streak_milestone_365 | +1 |

Los milestones escalan con la magnitud de la hazaña (#1828): una semana es un
empujón, un año completo es un cuarto del endgame temprano.

---

## 4. Sistema de Planta

### 4.1 Etapas (Ancladas a la Curva de Niveles)

Las etapas ya no son una tabla estática de XP: desde #1828 se generan con
`_default_plant_stages()` a partir de la curva efectiva, distribuyendo las 7
etapas a lo largo de todo el viaje 1–100.

| Index | Nombre | Nivel | XP por defecto |
|-------|--------|-------|----------------|
| 0 | semilla | 1 | 0 |
| 1 | brote | 15 | 57 |
| 2 | plantón | 30 | 225 |
| 3 | joven | 50 | 1 005 |
| 4 | madura | 70 | 4 125 |
| 5 | floreciendo | 88 | 14 451 |
| 6 | árbol | 100 | 33 244 |

Los umbrales son los niveles `_PLANT_STAGE_LEVELS = (1, 15, 30, 50, 70, 88,
100)` resueltos con `cumulative_xp_for_level()`. Cada umbral y nombre es
sobreescribible con las claves `plant_stage_<i>` / `plant_stage_<i>_name` en
`system_config`; las claves no definidas caen al default derivado de la curva
*efectiva* — si se sobreescribe `xp_curve_*`, el crecimiento de la planta se
mantiene coherente.

### 4.2 Código

```python
def _compute_plant_stage(total_xp, db) -> tuple[int, str]:
    stages = get_plant_stages(db)  # [(threshold_xp, name), ...] ordenados
    stage_idx = 0
    for i, (threshold, _name) in enumerate(stages):
        if total_xp >= threshold:
            stage_idx = i
    return stage_idx, stages[stage_idx][1]
```

---

## 5. API de Gamificación

### 5.1 GET /gamification/stats

**Response:**
```json
{
  "total_xp": 1500,
  "current_streak": 7,
  "longest_streak": 30,
  "plant_stage": 3,
  "plant_stage_name": "joven",
  "next_stage_xp": 4125,
  "xp_to_next_stage": 2625,
  "level": 53,
  "xp_to_next_level": 95,
  "level_progress": 0.42,
  "streak_freezes": 2,
  "streak_freezes_earned": 4,
  "streak_freezes_used": 2,
  "last_activity_date": "2024-01-15"
}
```

Respuesta cacheada (TTL corto) e invalidada en cada award vía
`invalidate_cache_groups("gamification")`.

### 5.2 POST /gamification/ping

**Propósito:** notificar apertura de la app. Ya no otorga XP por sí solo
(§2.4); devuelve el estado actual completo, incluyendo `level`,
`xp_to_next_level`, `level_progress` y `streak_freezes`.

### 5.3 POST /gamification/pomodoro

```json
{ "duration_minutes": 25, "pomodoro_id": "<client-uuid>" }
```

Anti-farm: duración mínima `MIN_POMODORO_XP_MINUTES` = 20; `pomodoro_id` es la
clave de idempotencia — reenviar el mismo id nunca paga dos veces. Respuesta
incluye `status` (`awarded` / `duplicate` / `too_short`).

### 5.4 POST /gamification/streak/freeze

Gasta un freeze en stock para cubrir el día lógico actual (§3.3). Rechaza si
no hay stock o el día ya está cubierto/activo.

### 5.5 GET /gamification/streak-history?days=30

Últimos `streak_records` (fecha + XP ganado), más reciente primero.

### 5.6 GET /gamification/recent-events?limit=20

Últimos `xp_events` (`type`, `xp`, `at`), más reciente primero.

---

## 6. Rachas Personales

### 6.1 Estructura

Las rachas personales son independientes de la racha global de actividad. Sus
freezes (`freeze_count`) son por-racha y no comparten el stock global.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| name | VARCHAR(100) | Nombre de la racha |
| emoji | VARCHAR(10) | Emoji representativo |
| frequency | VARCHAR(20) | daily, weekly, monthly |
| frequency_days | INTEGER | Días entre check-ins |
| freeze_count | INTEGER | Congelamientos disponibles (por-racha) |
| current_streak | INTEGER | Racha actual |
| longest_streak | INTEGER | Mejor racha |

### 6.2 Check-in

```text
POST /personal-streaks/{id}/checkin
```

```json
{
  "note": "Notas del día (opcional)",
  "mood": 4,
  "check_date": "2024-01-15"
}
```

### 6.3 Freeze

```text
POST /personal-streaks/{id}/freeze
```

Usa un freeze por-racha para mantenerla cuando no se puede hacer check-in.

---

## 7. Base de Datos

### 7.1 Tablas

**xp_events:**
```sql
CREATE TABLE xp_events (
    id INTEGER PRIMARY KEY,
    event_type VARCHAR(100) NOT NULL,
    xp INTEGER NOT NULL,
    metadata_json VARCHAR(500) DEFAULT '{}',
    dedup_key VARCHAR(200),                -- NULL = sin guarda de idempotencia
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
-- Índice único parcial: UNIQUE (event_type, dedup_key) WHERE dedup_key IS NOT NULL
```

**streak_records:**
```sql
CREATE TABLE streak_records (
    id INTEGER PRIMARY KEY,
    activity_date DATE UNIQUE NOT NULL,
    xp_earned INTEGER DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

**user_stats:**
```sql
CREATE TABLE user_stats (
    id INTEGER PRIMARY KEY DEFAULT 1,
    total_xp INTEGER DEFAULT 0,
    current_streak INTEGER DEFAULT 0,
    longest_streak INTEGER DEFAULT 0,
    plant_stage INTEGER DEFAULT 0,
    level INTEGER DEFAULT 1,                 -- nivel denormalizado (#1828)
    streak_freezes INTEGER DEFAULT 0,        -- stock global
    streak_freezes_earned INTEGER DEFAULT 0,
    streak_freezes_used INTEGER DEFAULT 0,
    last_activity_date DATE,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

---

## 8. Configuración

### 8.1 Parámetros Ajustables

**En `api/config.py`:**

```python
xp_table_json: str = ""  # Override en bloque de la tabla de XP (JSON dict)
user_timezone  # Zona horaria del día lógico
ritual_day_cutoff_hour  # Hora de rollover del día lógico (default 4)
```

**Claves `system_config` (leídas por `gamification_engine.py`, cache 30 s):**

| Clave | Default | Efecto |
|-------|---------|--------|
| `xp_<event_type>` | `DEFAULT_XP_TABLE` | XP base por evento |
| `xp_curve_base_xp` | 2.5 | Escala de toda la economía |
| `xp_curve_growth` | 2**0.1 | Ratio geométrico del coste por nivel |
| `xp_decay_factor` | 0.65 | Decaimiento por repetición intra-día |
| `xp_decay_free_after` | 12 | Ocurrencias/día tras las cuales paga 0 |
| `xp_min_note_chars` | 12 | Piso de sustancia para notas |
| `xp_min_edit_delta_chars` | 50 | Piso de sustancia para ediciones |
| `streak_freeze_max_stock` | 3 | Tope de freezes almacenables |
| `streak_freeze_per_milestone` | 1 | Freezes ganados por milestone |
| `streak_advancing_events` | lista default | Eventos que avanzan la racha |
| `plant_stage_<i>` / `plant_stage_<i>_name` | derivado de la curva | Umbral y nombre de etapa |

**Constantes en `gamification_engine.py`:**

```python
STREAK_MILESTONES = {7, 30, 100, 365}
GRACE_PERIOD_DAYS = 1
```

---

## 9. Frontend

### 9.1 Stores

```typescript
// lib/stores/gamification.ts
totalXP: Writable<number>
globalLevel: Writable<number>          // nivel del server (o estimado fallback)
xpToNextLevel: Writable<number | null> // null solo en el cap real
levelProgress: Writable<number>        // 0–100 dentro del nivel
plantStage: Writable<number>
nextStageXP: Writable<number | null>
streakFreezes: Writable<number>
```

`hasServerLevel` indica si el backend envía `level` (post-#1828); sin él, el
store estima localmente (600 XP/nivel, clamp a `MAX_LEVEL - 1`) para seguir
renderizando contra backends antiguos.

### 9.2 Componentes

| Componente | Descripción |
|------------|-------------|
| XPBar | Barra de progreso hacia siguiente nivel |
| Plant | Visualización de la planta según etapa |
| StreakCounter | Contador de racha actual |

---

## 10. Diagramas de Flujo

### 10.1 Flujo de un Evento

```
Mutation (nota, goal, ritual, ...)
    │
    ▼
process_event(event_type, metadata, dedup_key?)
    │
    ├──► daily_activity?        ──► no-op pasivo (§2.4)
    ├──► dedup_key ya existe?   ──► no-op idempotente
    ├──► level >= MAX_LEVEL?    ──► cap alcanzado, no XP
    ├──► piso de sustancia?     ──► 0 XP, sin ledger
    ├──► weighted_xp()          ──► decay intra-día por tipo
    │
    ├──► Guardar XPEvent (dedup_key)
    ├──► total_xp += xp
    │
    ├──► ¿evento significativo y día nuevo?
    │       ├──► _advance_streak_for_gap() (grace + freezes)
    │       ├──► +daily_activity bonus (1×/día)
    │       └──► milestone? → +XP escalado + freeze(s)
    │
    ├──► _compute_plant_stage() / level_snapshot()
    ├──► invalidate_cache_groups("gamification")
    └──► GamificationResult (+ broadcasts WebSocket)
```

### 10.2 Cálculo de Racha (gap entre días lógicos)

```
Primer evento significativo del día
    │
    ├──► last_activity_date == hoy?   ──► sin cambio
    ├──► gap = 1 día                  ──► streak + 1
    ├──► missed ≤ grace (1)           ──► streak preservada
    ├──► freezes ≥ días no cubiertos  ──► consume freezes, preservada
    └──► sin stock                    ──► streak = 1
```
