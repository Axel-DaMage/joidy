# Guía de Estilo

Esta guía define las convenciones de código para mantener Joidy consistente entre frontend y backend.

## Backend (Python / FastAPI)

- Usa **type hints** en parámetros y retornos de funciones.
- Prefiere `pathlib.Path` sobre manipulación de strings de ruta.
- Los nombres de variables y funciones van en `snake_case`.
- Los nombres de clases en `PascalCase`.
- Las constantes en `SCREAMING_SNAKE_CASE`.
- Separa la lógica de negocio en `services/` y los endpoints en `routers/`.
- Usa `Pydantic` para validación de configuración y request/response models.
- Usa `SQLAlchemy` con declarative mapping para modelos.
- Maneja errores con `HTTPException` y status codes apropiados.
- Los tests usan `pytest` y `TestClient` de FastAPI.

## Frontend (SvelteKit / TypeScript)

- Usa `Svelte 5 runes` (`$state`, `$derived`, `$effect`) para reactividad.
- Declara tipos explícitos en props y stores.
- Organiza imports: librerías externas primero, luego internos de `$lib/`, luego componentes relativos.
- Usa `PascalCase` para nombres de archivos de componentes (`ModalDialog.svelte`, `GoalCard.svelte`).
- Mantiene componentes pequeños y enfocados.
- Accesibilidad: incluye `aria-label`, `role`, y manejo de teclado en componentes interactivos.
- CSS: usa variables definidas en `app.css` para colores, espaciado y sombras.

## Commits

- Usa prefijos descriptivos: `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`.
- Escribe el título en imperativo: "add X", "fix Y", "update Z".
- Referencia el issue relacionado: `Relates to #123`.

## Pull Requests

- Enfoca cada PR en un solo cambio.
- Actualiza documentación si el cambio afecta arquitectura o uso.
- Asegúrate de que el CI pase antes de pedir revisión.

## Identidad visual (brand tokens)

La identidad de Joidy es deliberadamente austera: lienzo negro, tipografía
blanca y un solo acento verde esmeralda. Es la misma identidad del sitio
[joidy-web](https://joidy-web.vercel.app/). Sin gradientes, sin ilustraciones,
sin muros de badges.

| Token | Valor | Uso |
|-------|-------|-----|
| Background | `#000000` negro puro | base / lienzo |
| Foreground | `#ffffff` blanco | texto base |
| Bordes neutros | `#1a1a1a` / `#222222` / `#333333` | divisores, contornos sutiles |
| Acento primario | esmeralda `#34d399` / `#10b981` | enlaces, highlights, marca |
| Acentos semánticos | red-400 `#f87171` error, amber-400 `#fbbf24` warning | solo con significado semántico, con moderación |
| Tipografía | Inter (sans) + Fira Code / JetBrains Mono | sans para texto, mono para código/terminal |

### Reglas de aplicación

- Los assets de marca viven en `docs/assets/` (SVG preferido, PNG comprimido
  <200 KB). Nunca imágenes en la raíz del repo.
- Badges (shields.io): estilo `flat`, `labelColor=000000`, acento
  `color=10b981`. Mantener el conteo mínimo — CI, release, license.
- En markdown de GitHub solo se puede usar HTML que GitHub renderiza:
  `<picture>`, `<table>`, `<img>`, `<p align>`. Nada de CSS externo ni scripts.
- Las capturas de UI nuevas van en `docs/assets/` y se presentan enmarcadas o
  centradas sobre fondo negro.
- Restricción es parte de la marca: no colocar banners en todos los documentos;
  el tratamiento de cabecera se reserva para el README, `docs/index.md` y
  documentos de alto tráfico.
