# Monitoring

Joidy expone métricas en formato Prometheus en el endpoint `/metrics` del API.

## Métricas disponibles

- `http_requests_total` — contador de requests por método, ruta y status.
- `http_request_duration_seconds` — histograma de latencia de requests.
- Métricas por defecto de `prometheus_client` (información del proceso, GC, etc.).

## Ejecutar Prometheus + Grafana

El stack principal debe estar levantado primero: Prometheus y Grafana se
unen a la red externa `${COMPOSE_PROJECT_NAME:-joidy}_default` (#2375),
donde resuelven `api`, `ai-service` y `worker` por nombre de servicio.

```bash
docker compose -f docker-compose.monitoring.yml up -d
```

Si el stack principal corre bajo otro nombre de proyecto de Compose,
exporta `COMPOSE_PROJECT_NAME` con ese nombre para que la red externa
apunte a `<proyecto>_default`.

URLs:
- Prometheus: http://localhost:9090
- Grafana: http://localhost:3001 (usuario `admin`, contraseña =
  `GRAFANA_ADMIN_PASSWORD` de tu `.env`)

Prometheus scrapea `/metrics` de `api:8000`, `ai-service:8002` y
`worker:8001` (ver `monitoring/prometheus.yml`).

## Exposición de `/metrics`

`/metrics` se sirve **sin autenticación JWT** en los tres servicios para que
Prometheus pueda scrapearlo sin credenciales (#2321) — la misma postura que
`ai-service` (#406) y el servidor de métricas del worker.

El límite de confianza es la red interna de Docker Compose:

- `worker` y `ai-service` no publican ningún puerto al host (#1277); solo son
  alcanzables dentro de la red del proyecto.
- El API publica `8000` únicamente en loopback por defecto
  (`BIND_ADDR=127.0.0.1`). Si se configura `BIND_ADDR=0.0.0.0`, `/metrics`
  queda accesible desde la LAN igual que el resto de la API.
- El payload contiene solo contadores e histogramas agregados por ruta
  normalizada (`path="notes"`, `path="other"`, …, #1323) — sin datos de
  usuarios ni secretos.

Si se prefiere no exponer `/metrics` sin auth, la alternativa es configurar
`bearer_token_file` o `basic_auth` en el scrape config de
`monitoring/prometheus.yml` y restaurar `Depends(get_current_user)` en el
router de métricas de `api/main.py`.

## Grafana

1. Inicia sesión con `admin` y tu `GRAFANA_ADMIN_PASSWORD`.
2. El datasource de Prometheus (`http://prometheus:9090`) se provisiona
   automáticamente desde
   `monitoring/grafana/provisioning/datasources/prometheus.yml`.
3. El dashboard **Joidy Overview** (`uid: joidy-overview`) también se
   provisiona solo — no hace falta importarlo:
   `monitoring/grafana/provisioning/dashboards/joidy.yml` registra un
   provider de tipo `file` que apunta a `/var/lib/grafana/dashboards`,
   donde el compose monta `monitoring/grafana/dashboards/` en solo
   lectura. Aparece en el folder **Joidy** con paneles de request rate
   del API y del ai-service y un panel de salud por servicio (`up`).
   Se refresca cada 30 s desde el JSON (`updateIntervalSeconds`), así
   que los cambios a `joidy-overview.json` se reflejan sin reiniciar.
   Si quieres más vistas, importa dashboards adicionales o crea paneles
   encima.

## Alertas

`monitoring/alerts.yml` se monta en `/etc/prometheus/alerts.yml` y se carga
vía `rule_files` en `monitoring/prometheus.yml`. Incluye cuatro reglas
predefinidas que se evalúan cada 15 s (`evaluation_interval`):

| Alerta | Condición | Severidad |
|--------|-----------|-----------|
| `JoidyApiDown` | `up{job="joidy-api"} == 0` durante 2 min | critical |
| `JoidyAiServiceDown` | `up{job="joidy-ai-service"} == 0` durante 2 min | critical |
| `JoidyWorkerDown` | `up{job="joidy-worker"} == 0` durante 5 min | warning |
| `JoidyAiDailyRecapErrorRateHigh` | tasa de errores del daily-recap > 10% en 5 min, sostenida 10 min | warning |

Las reglas activas y su estado se inspeccionan en Prometheus → Alerts
(http://localhost:9090/alerts). Para entregar notificaciones (email,
Slack, …) añade un Alertmanager al compose o configura alertas de Grafana
sobre el datasource provisionado.
