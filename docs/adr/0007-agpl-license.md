# ADR 007: Migración de licencia GPL-3.0-or-later → AGPL-3.0-or-later

## Estado
Aceptado (decisión del mantenedor registrada en [#1396](https://github.com/Axel-DaMage/joidy/issues/1396), 2026-11-20)

## Contexto
Joidy es una aplicación de red (backend FastAPI + UI web). Bajo GPL-3.0,
un tercero puede hacer fork, modificarlo y ofrecerlo como servicio alojado
sin distribuir jamás el código fuente: el copyleft de GPL solo se activa
con la *conveyance* (distribución), no con la interacción por red.

Opciones consideradas (evaluadas en #1396):
- **AGPL-3.0-or-later**: cierra la laguna SaaS/red (§13 exige ofrecer el
  código fuente a usuarios remotos de versiones modificadas). Es la opción
  estándar para este modelo de amenaza (Grafana, Nextcloud, etc.).
- **Permanecer en GPL-3.0-or-later**: máxima permisividad para
  autoalojadores; acepta que forks alojados pueden permanecer cerrados.

## Decisión
Migrar el proyecto a **AGPL-3.0-or-later**.

### Razones
1. **Cierra la laguna SaaS** para la edición comunitaria: los forks
   modificados ofrecidos como servicio deben publicar su fuente.
2. **Preserva una vía de licenciamiento comercial/corporativa** futura
   (dual-licensing sigue siendo posible mientras los términos inbound lo
   permitan — ver #1385).
3. **Cambio temprano**: hoy no hay CLA (solo DCO, #1385) y el proyecto tiene
   un número pequeño de contribuyentes; cuanto más se difiera, más
   consentimientos requeriría un cambio futuro.

## Consecuencias

### Positivas
- Las instancias alojadas por terceros deben ofrecer el código fuente de
  sus modificaciones a sus usuarios (AGPL §13).
- Compatibilidad conservada con GPLv3: AGPLv3 §13 / GPLv3 §13 permiten
  combinar obras GPLv3 con AGPLv3 — las dependencias GPL-3.0-* siguen
  permitidas en la política de SBOM.

### Negativas
- Fricción de adopción: algunos usuarios corporativos se autoexcluyen de
  software AGPL.
- Relicenciamiento requiere consentimiento de contribuyentes: el DCO
  (inbound = outbound, CONTRIBUTING.md) certifica que las contribuciones
  entraron bajo la licencia del proyecto en el momento de la contribución;
  el proyecto es mayoritariamente obra del mantenedor. Esto se documenta
  como hecho, no como consejo legal.

### Cambios técnicos ejecutados
- `LICENSE` y copias por servicio (`api/`, `ai-service/`, `frontend/`,
  `worker/`) → texto canónico AGPL-3.0 (gnu.org).
- `LICENSES/AGPL-3.0-or-later.txt` añadido (texto SPDX);
  `LICENSES/GPL-3.0-or-later.txt` eliminado (sin referencias restantes).
- `REUSE.toml` (anotación global + `CODE_OF_CONDUCT.md`), `NOTICE`,
  cabeceras SPDX en archivos que las llevan.
- Metadatos: `pyproject.toml` ×2, `aur/PKGBUILD` + `.SRCINFO`
  (`AGPL3`), etiqueta OCI `org.opencontainers.image.licenses` en
  `publish.yml`, badges de README/COMMUNITY.
- `scripts/check_licenses.py`: AGPL-3.0-* pasa a ALLOWED (nuestra propia
  licencia); AGPL-1.0* permanece DENIED (incompatible); SSPL, GPL-1.0*,
  GPL-2.0-only y las familias no-libres sin cambios.

## Referencias
- Issue de decisión: [#1396](https://github.com/Axel-DaMage/joidy/issues/1396)
- DCO/inbound: [#1385](https://github.com/Axel-DaMage/joidy/issues/1385), `DCO`, `CONTRIBUTING.md`
- [GNU AGPL-3.0](https://www.gnu.org/licenses/agpl-3.0.html)
- [SPDX: AGPL-3.0-or-later](https://spdx.org/licenses/AGPL-3.0-or-later.html)

---
*Fecha: Diciembre 2026*
