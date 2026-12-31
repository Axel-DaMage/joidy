# ADR 006: WebSocket para Tiempo Real

## Estado
Aceptado — transporte de auth de `/ws` **parcialmente sustituido** por #1282/#1285 (ver Revisión)

## Contexto
Joidy necesita notificaciones en tiempo real para:
- Conflictos de sincronización del vault
- Actualizaciones de progreso de gamificación
- Estado de tareas del worker (daily writes, sync)
- Notificaciones push

Opciones consideradas:
- **WebSocket**: Bidireccional, persistente, baja latencia
- **Server-Sent Events (SSE)**: Unidireccional, más simple
- **Polling**: Simple, pero ineficiente

## Decisión
Usar **WebSocket** para comunicación en tiempo real entre frontend y API.

### Razones
1. **Bidireccional**: El frontend puede enviar y recibir mensajes
2. **Persistente**: Una sola conexión reutilizable
3. **Baja latencia**: Sin overhead de HTTP por mensaje
4. **FastAPI nativo**: Soporte integrado via `@app.websocket("/ws")`

## Consecuencias

### Positivas
- Notificaciones instantáneas sin polling
- Menor carga del servidor que polling
- Soporte para mensajes bidireccionales

### Negativas
- Requiere manejo de reconexión en el frontend
- Difícil de escalar horizontalmente (sticky sessions o Redis pub/sub)
- ~~Auth de WebSocket es diferente (token en query param o header inicial)~~ — **Sustituido**: el JWT viaja como subprotocolo `Sec-WebSocket-Protocol` (`["bearer", token]`), ver Revisión

## Notas
- ~~El endpoint `/ws` es público (sin JWT) pero valida la conexión después del handshake~~ — **Sustituido**: `/ws` exige JWT en el propio handshake (bypass dev solo para clientes loopback), ver Revisión
- El frontend usa reconexión automática con backoff exponencial

## Revisión (auth de `/ws` — #1282, #1285, #2339)
La descripción original del transporte de autenticación quedó sustituida:
- El JWT se ofrece como subprotocolo `Sec-WebSocket-Protocol`:
  `new WebSocket(url, ["bearer", token])`; el servidor responde con el marcador `bearer`.
- Las credenciales en query string (`?token=`) se rechazan explícitamente —
  evitan filtrar tokens a logs de proxy e historial del navegador (#1285).
- Sin `AUTH_PASSWORD`, el bypass de desarrollo aplica solo a clientes loopback;
  los peers no-loopback requieren un token válido incluso en dev (#1282).
- En producción sin `AUTH_PASSWORD` configurado, el handshake se cierra con código 4001.

## Referencias
- [FastAPI WebSocket](https://fastapi.tiangolo.com/advanced/websockets/)
- [WebSocket API - MDN](https://developer.mozilla.org/en-US/docs/Web/API/WebSocket)

---
*Fecha: Junio 2026*
