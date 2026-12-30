<!--
SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Importar desde Notion

Joidy puede importar un export de Notion en formato **"Markdown & CSV"** (el
único formato soportado actualmente) dentro de una carpeta del vault. El
importer normaliza los nombres (elimina el sufijo `<32-hex-page-id>` que Notion
añade a cada archivo y carpeta), convierte callouts HTML (`<aside>`) a la
sintaxis de callouts de Obsidian (`> [!note]`), reemplaza embeds no soportados
(`<unknown …/>`) por un callout `> [!warning]`, re-mapea los enlaces internos
al árbol destino y convierte las bases de datos CSV en una página índice en
Markdown (`<db>/<db> — index.md`).

Los adjuntos (imágenes, PDFs, …) se copian tal cual al árbol destino.

## Flujo de importación

1. En Notion: `Settings → Export all workspace content → Markdown & CSV` y
   descarga el `.zip`.
2. Descomprime el `.zip` **dentro del vault**, en una carpeta de staging, por
   ejemplo `<vault>/staging/notion-export`. El directorio debe ser visible
   para el contenedor de la API (la ruta siempre se resuelve *dentro* del
   vault — la API nunca lee rutas arbitrarias del host). Si prefieres subir
   el `.zip` tal cual, salta a la sección siguiente.
3. Ejecuta el import:

   ```bash
   # simulacro: calcula el reporte sin escribir nada
   joidy import notion staging/notion-export --dry-run

   # import real (carpeta destino por defecto: Notion/)
   joidy import notion staging/notion-export --folder Notion
   ```

   También existe el endpoint `POST /vault/import/notion` con body
   `{export_path, target_folder?, dry_run?}`.

4. Revisa el reporte (`created`, `updated`, `skipped`, `failed`, `warnings`).
   Las listas contienen rutas relativas al vault.
5. El vault watcher ingiere automáticamente los `.md` nuevos como notas
   (`source: obsidian`, sin XP — igual que cualquier archivo tocado en disco).
6. Borra la carpeta de staging cuando el resultado sea correcto.

## Desde la UI (Settings → Vault)

La sección **Importar desde Notion** dentro de `Settings → Vault` ofrece las
dos variantes sin CLI:

- **Ruta preparada**: un input de texto para la ruta del export
  descomprimido (debe resolver dentro del montaje del vault — el endpoint lo
  exige igual que en la variante por ruta).
- **Subir `.zip`**: sube el `.zip` de Notion directamente. La API lo
  descomprime en un directorio de staging oculto dentro del vault
  (`.joidy-notion-import-*`, invisible para el watcher), ejecuta el mismo
  pipeline y borra el staging al terminar. Equivalente a
  `POST /vault/import/notion/upload` (multipart, campos `file`,
  `target_folder`, `dry_run`) y a `joidy import notion --zip <archivo>`.

Ambas variantes aceptan carpeta destino (por defecto `Notion/`) y un modo
**simulacro** que calcula el reporte sin escribir nada. El resultado se
muestra bajo los controles: contadores de `created`/`updated`/`skipped`/
`failed` y la lista de warnings.

Seguridad del upload: cada entrada del zip se valida antes de extraerse —
se rechazan rutas absolutas, segmentos `..` (zip-slip), symlinks y otros
tipos no regulares, y hay límites de número de entradas y tamaño total
expandido. Un miembro inseguro aborta el import completo con un 400.

## Política de colisiones

El importer **nunca sobrescribe contenido del usuario**:

- destino inexistente → `created`;
- destino idéntico → `skipped` (re-imports son idempotentes);
- destino con contenido distinto → `skipped` + warning — la única excepción
  son los índices generados por el propio importer (marcados con
  `<!-- notion-import:index -->`), que se regeneran → `updated`.

## Degradaciones conocidas

- Enlaces internos a páginas que no están en el export: se conserva el enlace
  original y se añade un warning al reporte.
- CSV que no se puede parsear: se omite con warning (`skipped`).
- Archivos que no son UTF-8: `failed`.
- Los embeds no exportables quedan como `> [!warning] Unsupported Notion
  embed: <url>` en el cuerpo de la nota.
