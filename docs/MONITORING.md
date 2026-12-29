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

## Grafana

1. Inicia sesión con `admin` y tu `GRAFANA_ADMIN_PASSWORD`.
2. El datasource de Prometheus (`http://prometheus:9090`) se provisiona
   automáticamente desde `monitoring/grafana/provisioning`.
3. Importa un dashboard para FastAPI o crea paneles con las métricas de arriba.
