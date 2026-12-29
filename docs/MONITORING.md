# Monitoring

Joidy expone métricas en formato Prometheus en el endpoint `/metrics` del API.

## Métricas disponibles

- `http_requests_total` — contador de requests por método, ruta y status.
- `http_request_duration_seconds` — histograma de latencia de requests.
- Métricas por defecto de `prometheus_client` (información del proceso, GC, etc.).

## Ejecutar Prometheus + Grafana

```bash
docker compose -p joidy -f docker-compose.monitoring.yml up -d
```

Debe ejecutarse con el mismo nombre de proyecto que la app (`joidy` por
defecto) para que Prometheus y Grafana compartan la red por defecto del
stack y puedan resolver los servicios por nombre.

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
   automáticamente desde `monitoring/grafana/provisioning`.
3. Importa un dashboard para FastAPI o crea paneles con las métricas de arriba.
