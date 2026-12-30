# Joidy - Solución de Problemas

## Metadata

```yaml
last_updated: 2026-12-30
version: 2.6.1
```

---

## 1. Problemas de Inicio

### 1.1 Docker Not Found

**Síntoma:**
```
bash: docker: command not found
```

**Causa:** Docker no está instalado o no está en PATH.

**Solución:**

1. **Instalar Docker Desktop:**
   - macOS: https://docs.docker.com/desktop/install/mac-install/
   - Windows: https://docs.docker.com/desktop/install/windows-install/
   - Linux: https://docs.docker.com/engine/install/

2. **Verificar instalación:**
   ```bash
   docker --version
   docker compose version
   ```

3. **Reiniciar terminal** después de instalar.

---

### 1.2 Port Already in Use

**Síntoma:**
```
Error response from daemon: port is already allocated
```

**Causa:** Otro servicio está usando el puerto.

**Solución:**

Editar `.env` y cambiar los puertos publicados (solo `frontend` y `api`
exponen puertos al host):

```env
FRONTEND_PORT=3001
API_PORT=8080
```

Los puertos 8001 (worker) y 8002 (ai-service) son **internos** de la red de
compose: no se publican al host (#1277), por lo que no pueden colisionar ni
remapearse con variables de `.env`.

Luego reiniciar:
```bash
make dev-reset
```

---

### 1.3 .env File Not Found

**Síntoma:**
```
Error: .env file not found
```

**Causa:** El archivo `.env` no existe.

**Solución:**

```bash
make setup
```

Esto copia `.env.example` a `.env`.

---

### 1.4 OBSIDIAN_VAULT_PATH Not Set

**Síntoma:**
```
⚠ OBSIDIAN_VAULT_PATH not set in .env
```

**Causa:** La ruta del vault no está configurada.

**Solución:**

1. Editar `.env`:
   ```env
   OBSIDIAN_VAULT_PATH=/home/usuario/Documents/Obsidian
   ```

2. O usar el setup interactivo:
   ```bash
   make start  # Linux/Mac
   scripts/start.ps1   # Windows
   ```

---

### 1.5 Problemas comunes en Windows

#### A. Error de política de ejecución de scripts en PowerShell (PSSecurityException)

**Síntoma:**
```text
joidy : No se puede cargar el archivo ...\joidy.ps1 porque la ejecución de scripts está deshabilitada en este sistema.
```

**Causa:** En Windows 10 y 11, la directiva de ejecución predeterminada para scripts PowerShell es `Restricted`.

**Solución:**
- Habilitar la ejecución de scripts locales para tu usuario:
  ```powershell
  Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
  ```
- O utilizar el ejecutable shim `joidy.cmd` desde cualquier terminal (CMD o PowerShell):
  ```cmd
  joidy.cmd up
  ```
- O ejecutar explícitamente con bypass temporal:
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts/start.ps1
  ```

#### B. Docker Desktop no responde o falta WSL 2

**Síntoma:**
```text
failed to connect to the docker API at npipe:////./pipe/docker_engine
✗ Docker daemon is not responding or Docker Desktop is not running.
```

**Causa:** Docker Desktop no está iniciado, no se han aceptado los términos de uso en la primera apertura, o el backend de WSL 2 no está instalado.

**Solución:**
1. Si WSL 2 no está instalado, abre PowerShell como Administrador e instala WSL:
   ```powershell
   wsl --install
   ```
   Reinicia el equipo si el instalador lo solicita.
2. Inicia **Docker Desktop** desde el Menú Inicio.
3. Si aparece una ventana con el acuerdo de suscripción ("Docker Subscription Service Agreement"), haz clic en **Accept**.
4. Espera a que el motor de Docker esté completamente iniciado (el ícono en la bandeja del sistema se pondrá en verde: *Engine running*).

#### C. Formato de rutas para Obsidian Vault en Windows

**Síntoma:** Errores de sintaxis al montar volúmenes en Docker Compose debido a barras invertidas (`\`).

**Solución:** En el archivo `.env`, utiliza barras inclinadas (`/`) o rutas relativas con `~`:
```env
OBSIDIAN_VAULT_PATH=C:/Users/tu_usuario/Documents/Obsidian
# o:
OBSIDIAN_VAULT_PATH=~/Documents/Obsidian
```

---

---

## 2. Problemas de la API

### 2.1 Service 'api' Failed to Start

**Síntoma:**
```
api_1  | Error: Service failed to start
```

**Causa:** Error en la base de datos o migraciones.

**Solución:**

1. Ver logs:
   ```bash
   make logs-api
   ```

2. Verificar DB:
   ```bash
   make db-health
   ```

3. Reconstruir desde cero:
   ```bash
   make dev-reset
   ```

---

### 2.2 GEMINI_API_KEY Not Configured

**Síntoma:**
```
⚠ GEMINI_API_KEY not set in .env
```

**Causa:** Falta la API key de Gemini.

**Solución:**

1. Obtener key: https://aistudio.google.com/app/apikey
2. Editar `.env`:
   ```env
   GEMINI_API_KEY=AIzaSy...
   ```
3. Reiniciar:
   ```bash
   make dev-reset
   ```

---

### 2.3 Lock Errors en PostgreSQL (deadlock / lock timeout)

**Síntoma:**
```
psycopg2.errors.DeadlockDetected: deadlock detected
```
o
```
psycopg2.errors.LockNotAvailable: canceling statement due to lock timeout
```

**Causa:** La base de datos es PostgreSQL 16 — no emite `database is locked`
(ese error era de SQLite, arquitectura eliminada). Un `deadlock detected`
indica que dos transacciones se bloquean mutuamente; un `lock timeout` indica
que una consulta esperó demasiado un lock de otra transacción.

**Solución:**

1. Reintentar la operación — PostgreSQL aborta una de las transacciones del
   deadlock y la otra continúa, por lo que el reintento suele resolverlo.
2. Si se repite, revisar qué proceso retiene locks:
   ```bash
   make logs-api
   docker compose exec postgres psql -U joidy -d joidy -c \
     "SELECT pid, state, query FROM pg_stat_activity WHERE state <> 'idle';"
   ```
3. Reiniciar los servicios si una transacción quedó colgada:
   ```bash
   docker compose restart api worker
   ```

---

### 2.4 Migrations Not Applied

**Síntoma:**
```
psycopg2.errors.UndefinedTable: relation "table_name" does not exist
```

**Causa:** Migraciones no se ejecutaron.

**Solución:**

```bash
make migrate
```

O verificar estado:
```bash
make db-health
```

---

### 2.5 Health Check Failed

**Síntoma:**
```
healthcheck failed
```

**Causa:** La API no responde al health check.

**Solución:**

```bash
# Verificar manualmente
curl http://localhost:8000/health

# Ver logs
make logs-api
```

---

---

## 3. Problemas del Frontend

### 3.1 Cannot Connect to API

**Síntoma:**
```
Failed to fetch
NetworkError
```

**Causa:** El frontend no puede comunicarse con la API.

**Solución:**

1. Verificar que la API esté corriendo:
   ```bash
   make logs-api
   ```

2. Verificar `VITE_API_URL` — es una variable de entorno del contenedor
   `frontend` (derivada de `API_PORT` en `.env`), no del shell del host:
   ```bash
   docker compose exec frontend env | grep VITE_API_URL
   # Debe ser: http://localhost:8000 (o el valor de API_PORT)
   ```

3. Reiniciar servicios:
   ```bash
   make dev-reset
   ```

---

### 3.2 Module Not Found

**Síntoma:**
```
Cannot find module './lib/...'
```

**Causa:** Dependencias no instaladas.

**Solución:**

```bash
cd frontend
npm install
```

---

### 3.3 TypeScript Errors

**Síntoma:**
```
Type error: ...
```

**Solución:**

```bash
cd frontend
npm run check
```

---

### 3.4 Frontend container crash-loop / dead UI (`.svelte-kit` EACCES)

**Síntoma:**
- `make dev` arranca pero la UI en `http://localhost:3000` no carga (carga infinita o
  conexión rechazada).
- `docker compose ps` muestra el contenedor `frontend` en `unhealthy` (con el
  healthcheck de `docker-compose.dev.yml`).
- Los logs del frontend muestran un error de permisos al hacer `svelte-kit sync`:
  ```
  ERROR EACCES: permission denied, open '/app/.svelte-kit/env.d.ts'
  ```
- Nada parece roto si solo se revisa `make dev` (el contenedor reinicia en bucle).

**Causa:** `frontend/.svelte-kit` quedó propiedad de `root` (o de otro UID) en el
host, por lo que `svelte-kit sync` no puede reescribir `env.d.ts` y Vite nunca
llega a levantar. Desde #886 los contenedores dev corren con el UID/GID del host,
así que esto **ya no ocurre en arranques nuevos** — solo aparece en checkouts
heredados de antes del fix o si se ejecutó `sudo` contra el árbol.

**Solución:**

1. Comprobar la propiedad de `.svelte-kit`:
   ```bash
   ls -la frontend/.svelte-kit | head
   ```

2. Devolverle la propiedad a tu usuario (limpieza **única**, el healthcheck se
   apagará solo):
   ```bash
   sudo chown -R "$(id -u):$(id -g)" frontend/.svelte-kit
   ```

3. Reiniciar el frontend:
   ```bash
   docker compose restart frontend
   ```

4. Verificar:
   ```bash
   docker compose ps
   docker compose logs frontend
   ```

**Prevención:** Desde #886 `make dev` pasa tu UID/GID a los contenedores dev, así
`frontend/.svelte-kit` se genera propiedad de tu usuario y **nunca más** hace falta
`sudo`. `make fix-permissions` tampoco requiere `sudo`. `make doctor` sigue
detectando un `.svelte-kit` no escribible (heredado) antes de levantar la pila.

---

## 4. Problemas del Worker

### 4.1 Vault Path Does Not Exist

**Síntoma:**
```
FileNotFoundError: /vault
```

**Causa:** La ruta del vault en OBSIDIAN_VAULT_PATH es inválida.

Desde #2260, `joidy up`/`joidy restart`/`joidy update` y los targets `make`
equivalentes **validan la ruta antes de levantar el stack**: si el directorio
no existe, el comando aborta con un error y lista los vaults detectados
(carpetas que contienen `.obsidian/`) en lugar de dejar que Docker cree el
directorio automáticamente como root. Los valores de ejemplo
(`~/Documentos/notas/mi-vault` de `.env.example` y el heredado
`/path/to/your/obsidian/vault`) se tratan como "sin configurar" y usan el vault
interno (`data/vault`) — incluido el caso en que el directorio ya existe pero
está vacío, que es la firma de una fabricación previa de Docker.

**Solución:**

1. Verificar que el path exista:
   ```bash
   ls -la /path/to/vault
   ```

2. Usar ruta absoluta (no relativa):
   ```env
   OBSIDIAN_VAULT_PATH=/home/user/Documents/Obsidian
   ```

3. Corregir la ruta en `.env` (o borrar `OBSIDIAN_VAULT_PATH` para usar el
   almacenamiento interno) y volver a intentar:
   ```bash
   make dev-reset
   ```

---

### 4.2 Permission Denied on Vault

**Síntoma:**
```
PermissionError: [Errno 13] Permission denied
```

**Causa:** El worker no tiene permisos de lectura.

**Solución:**

```bash
# Linux: dar permisos
chmod -R 755 /path/to/vault

# O cambiar owner
sudo chown -R $USER:$USER /path/to/vault
```

---

### 4.3 Notes Not Syncing

**Síntoma:** Notas de Obsidian no aparecen en Joidy.

**Solución:**

1. Verificar worker logs:
   ```bash
   make logs-worker
   ```

2. Verificar vault mount:
   ```bash
   docker compose exec worker ls -la /vault
   ```

3. El watcher del worker sincroniza automáticamente los `.md` del vault con
   un debounce de ~2 segundos — **no existe un endpoint manual de sync** (los
   únicos endpoints `/vault/*` de la API disparan escrituras de archivos
   generados, no un rescan). Comprobar en los logs que el watcher esté
   procesando los cambios:
   ```bash
   make logs-worker
   ```

   Si el worker no registra eventos al editar una nota, reiniciarlo:
   ```bash
   docker compose restart worker
   ```

---

---

## 5. Problemas del AI Service

### 5.1 Rate Limit Exceeded

**Síntoma:**
```
429 Too Many Requests
Rate limit exceeded
```

**Causa:** Demasiadas requests a la API de Gemini.

**Solución:**

1. Esperar un minuto
2. Reducir uso de clasificación automática
3. Ver detalles:
   ```bash
   make logs-ai
   ```

---

### 5.2 Invalid API Key

**Síntoma:**
```
400 Bad Request
Invalid API key
```

**Causa:** La API key de Gemini es inválida o está revocada.

**Solución:**

1. Verificar en Google AI Studio: https://aistudio.google.com/
2. Si está revocada, crear nueva
3. Actualizar `.env`:
   ```env
   GEMINI_API_KEY=NuevaKey
   ```
4. Reiniciar:
   ```bash
   make dev-reset
   ```

---

### 5.3 AI Service Unreachable

**Síntoma:**
```
Connection refused to ai-service:8002
```

**Solución:**

```bash
make logs-ai
# Verificar que el servicio esté corriendo
```

---

---

## 6. Problemas de Base de Datos

### 6.1 Table Not Found

**Síntoma:**
```
psycopg2.errors.UndefinedTable: relation "table_name" does not exist
```

**Causa:** Migraciones no aplicadas o base corrupta.

**Solución:**

```bash
make migrate
make db-health
```

O reconstruir (borra datos):
```bash
make dev-reset
```

---

### 6.2 Integrity Constraint Failed

**Síntoma:**
```
psycopg2.errors.ForeignKeyViolation: insert or update on table "..." violates foreign key constraint
```

**Causa:** Violación de foreign key.

**Solución:**

El código usa CASCADE deletes. Esto no debería ocurrir. Reportar como bug con logs.

---

### 6.3 Database Corrupted

**Síntoma:**
```
ERROR: data page checksum verification failed
```

**Solución:**

1. Backup del volumen:
   ```bash
   joidy backup   # dump comprimido en data/backups/
   ```

2. Eliminar y recrear:
   ```bash
   docker compose down -v
   make dev-reset
   ```

3. Restaurar si hay backup:
   ```bash
   joidy restore data/backups/joidy-YYYYMMDD-HHMMSS.dump --force
   ```

---

---

## 7. Comandos de Diagnóstico

### 7.1 Verificar Salud de Servicios

```bash
# API
curl http://localhost:8000/health

# Verificar DB
make db-health
```

### 7.2 Ver Logs

```bash
# Todos los servicios
make logs

# Solo errores
make logs 2>&1 | grep -i error

# Específicos
make logs-api
make logs-ai
make logs-worker
```

### 7.3 Reiniciar Desde Cero

```bash
make dev-reset
```

---

---

## 8. Información para Bugs

Al reportar un problema, incluir:

1. **Sistema operativo:** `uname -a`
2. **Docker:** `docker --version` y `docker compose version`
3. **Output de logs:** `make logs`
4. **Contenido de .env** (sin claves sensibles):
   ```bash
   cat .env | grep -v KEY
   ```
5. **Pasos para reproducir**
6. **Comportamiento esperado vs actual**

---

---

## 9. Quick Fixes

### 9.1 Reset Completo

```bash
make dev-reset
```

### 9.2 Solo API

```bash
docker compose restart api
```

### 9.3 Solo Frontend

```bash
docker compose restart frontend
```

### 9.4 Verificar Puertos

```bash
# Solo :3000 (frontend) y :8000 (api) se publican al host; 8001/8002 son
# internos de la red de compose (#1277) y nunca aparecerán aquí.
lsof -i :3000 -i :8000
```