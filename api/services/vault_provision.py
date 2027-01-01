"""Zero-config vault provisioning (#2491).

A fresh Joidy install must produce a working, structured vault without the
user ever creating a folder by hand — no Obsidian, no Notion, nothing. The
host-side layer (``scripts/joidy.sh``, ``make setup``) only materializes the
bind-mount directory with host-user ownership; the *content* seed lives here
so there is exactly one provisioning implementation.

Trigger rule (documented choice): seeding runs only while the vault root is
**missing or completely empty**. Any directory that already holds an entry —
visible or hidden — is treated as an existing vault and left untouched beyond
the managed-folder ensure paths that already exist today
(``ensure_inbox_folder`` at startup, lazy managed dirs in
``joidy_vault_writer``). That keeps the "Joidy never modifies files outside
its configured managed folders" invariant intact for real user vaults: a
seeded ``README.md``/``.gitignore`` at the vault root can only ever land in a
vault Joidy itself provisioned.

Seeding is therefore naturally idempotent: a second run sees a non-empty
vault and no-ops. Every seeded file is also guarded individually — existing
files are never overwritten.

Runs at API startup (lifespan), on ``POST /config/setup`` and on demand via
``POST /vault/provision`` (``joidy vault provision``).
"""

import logging
from pathlib import Path

from config import settings
from services.joidy_vault_writer import (
    DAILY_DIR,
    OBJECTIVES_DIR,
    SKILLS_DIR,
    _atomic_write_text,
    validate_managed_folder,
    write_daily,
)
from services.locale_service import get_user_locale
from services.vault_paths import get_effective_vault_path, resolve_confined_source_path
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

README_NAME = "README.md"
GITIGNORE_NAME = ".gitignore"

# Same cruft list the worker's git sync writes on init/adopt
# (worker/services/git_service.py DEFAULT_GITIGNORE, #768) — kept in sync so a
# provisioned vault behaves identically once the user links a git remote.
# ``.users/`` (the per-user tenancy container, #2595) is added only for the
# bootstrap vault — sibling roots must never be committed to its repo.
SEED_GITIGNORE = """\
# joidy vault sync defaults
.obsidian/workspace.json
.obsidian/workspace-mobile.json
.obsidian/workspace*
.obsidian/cache
.trash/
_joidy/
.DS_Store
"""

_TENANCY_GITIGNORE_LINE = ".users/\n"


def seed_gitignore(user_id: int | None = 1) -> str:
    """Seed ``.gitignore`` for the vault of ``user_id`` (#2595)."""
    if user_id and int(user_id) > 1:
        return SEED_GITIGNORE
    return SEED_GITIGNORE + _TENANCY_GITIGNORE_LINE


def managed_folder_names(db: Session, user_id: int | None = 1) -> dict[str, str]:
    """The configured managed-folder skeleton as vault-relative names.

    Every value passes through the same validators the write paths use —
    a corrupted persisted setting falls back to the safe default instead of
    reaching the filesystem (#2481). The inbox name lives in
    ``system_config`` (``vault_inbox_folder``, #1811) and is already
    re-validated on read by ``inbox_service``. The inbox key is per-user
    (#2595) so each tenancy root keeps its own folder name.
    """
    from services import inbox_service, learn_vault_service

    return {
        "inbox": inbox_service.get_inbox_folder(db, user_id),
        "objectives": validate_managed_folder(settings.vault_objectives_folder, OBJECTIVES_DIR),
        "daily": validate_managed_folder(settings.daily_notes_folder, DAILY_DIR),
        "skills": validate_managed_folder(settings.vault_skills_folder, SKILLS_DIR),
        # Learning-path notes root (#2717): DB-backed per-user key like the
        # inbox — every tenancy root seeds its own folder name.
        "learn": learn_vault_service.get_learn_folder(db, user_id),
    }


# Seed README body per locale (#2571). ``es`` is the historical hardcoded
# text; ``{inbox}``/``{objectives}``/``{daily}``/``{skills}``/``{learn}``
# placeholders take the configured managed-folder names at render time.
_README_BODY: dict[str, str] = {
    "es": """\
Este directorio es tu vault de Joidy: markdown plano que puedes abrir con
Obsidian, cualquier editor de texto o el propio Joidy. Nada aquí requiere una
herramienta externa — Joidy lo creó y lo mantiene por ti.

## Estructura

- `{inbox}/` — bandeja de entrada gestionada: capturas rápidas que
  el ritual diario triagea.
- `{objectives}/` — archivos gestionados de objetivos
  (`joidy_managed: true`; puedes editarlos, Joidy los sincroniza).
- `{daily}/` — notas diarias generadas por Joidy.
- `{skills}/` — resumen generado del árbol de habilidades.
- `{learn}/` — notas gestionadas de rutas de aprendizaje: una nota por
  concepto y un índice por ruta (`joidy_managed`/`joidy_generated`; edita
  fuera de las secciones marcadas).

Los archivos marcados `joidy_generated: true` son propiedad de Joidy y se
regeneran solos; los marcados `joidy_managed: true` son editables. Todo lo
demás que crees aquí es tuyo — Joidy solo escribe dentro de las carpetas
gestionadas de arriba.

Para apuntar Joidy a otro directorio, cambia `JOIDY_VAULT_PATH` en `.env`
(o en Ajustes → Vault) y reinicia con `joidy restart`.
""",
    "en": """\
This directory is your Joidy vault: plain markdown you can open with
Obsidian, any text editor, or Joidy itself. Nothing here requires an
external tool — Joidy created it and maintains it for you.

## Structure

- `{inbox}/` — managed inbox: quick captures the daily ritual triages.
- `{objectives}/` — managed objective files
  (`joidy_managed: true`; you can edit them, Joidy syncs them).
- `{daily}/` — daily notes generated by Joidy.
- `{skills}/` — generated summary of the skill tree.
- `{learn}/` — managed learning-path notes: one note per concept plus a
  per-path index (`joidy_managed`/`joidy_generated`; edit outside the
  marked sections).

Files marked `joidy_generated: true` are owned by Joidy and regenerate
themselves; files marked `joidy_managed: true` are editable. Everything
else you create here is yours — Joidy only writes inside the managed
folders above.

To point Joidy at a different directory, change `JOIDY_VAULT_PATH` in `.env`
(or in Settings → Vault) and restart with `joidy restart`.
""",
}


def _render_readme(folders: dict[str, str], locale: str = "es") -> str:
    """Seed ``README.md`` explaining the vault layout.

    ``joidy_generated: true`` marks it machine-owned so the vault watcher
    never imports it as a user note (same marker the generated daily/skills
    files carry, #1821). Body copy follows the user's UI locale at
    provisioning time (#2571).
    """
    body = _README_BODY.get(locale, _README_BODY["es"]).format(
        inbox=folders["inbox"],
        objectives=folders["objectives"],
        daily=folders["daily"],
        skills=folders["skills"],
        learn=folders["learn"],
    )
    return f"---\njoidy_generated: true\n---\n# Joidy Vault\n\n{body}"


def _is_empty_dir(root: Path) -> bool:
    """True when the vault root holds no entries at all (hidden included)."""
    try:
        return not any(root.iterdir())
    except OSError:
        return False


def provision_vault(db: Session, user_id: int | None = 1) -> dict:
    """Materialize + seed the vault root of ``user_id`` when it is missing or empty.

    For a non-bootstrap user the root is ``{mount}/.users/{id}`` (#2595) —
    ``mkdir(parents=True)`` materializes the tenancy container on first use.

    Returns a summary dict:

    - ``{"status": "no_vault"}`` — no vault path configured;
    - ``{"status": "not_a_directory"}`` — the path exists but is not a dir;
    - ``{"status": "existing", "provisioned": False}`` — non-empty vault,
      left untouched;
    - ``{"status": "provisioned", "provisioned": True, "vault", "seeded"}`` —
      fresh vault seeded.
    """
    vault = get_effective_vault_path(user_id)
    if not vault:
        return {"status": "no_vault", "provisioned": False}

    root = Path(vault)
    if root.exists() and not root.is_dir():
        logger.warning("Vault path %s exists but is not a directory", vault)
        return {"status": "not_a_directory", "provisioned": False, "vault": str(root)}
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.exception("Could not create vault root %s", vault)
        return {"status": "unwritable", "provisioned": False, "vault": str(root)}

    if not _is_empty_dir(root):
        return {"status": "existing", "provisioned": False, "vault": str(root)}

    seeded: list[str] = []
    folders = managed_folder_names(db, user_id)
    for rel in dict.fromkeys(folders.values()):
        target = resolve_confined_source_path(str(root / rel), require_markdown=False, user_id=user_id)
        if target is None:
            logger.warning("Provisioning: refusing managed folder outside confinement: %s", rel)
            continue
        try:
            Path(target).mkdir(parents=True, exist_ok=True)
            seeded.append(rel)
        except OSError:
            logger.exception("Provisioning: could not create managed folder %s", rel)

    # Seed files land only in a vault Joidy itself provisioned — never in a
    # directory that already held user content (checked above). Each write is
    # still guarded individually so a lost race never clobbers a user file.
    readme = root / README_NAME
    if not readme.exists():
        _atomic_write_text(readme, _render_readme(folders, get_user_locale(db, user_id or 1)))
        seeded.append(README_NAME)

    gitignore = root / GITIGNORE_NAME
    if not gitignore.exists():
        _atomic_write_text(gitignore, seed_gitignore(user_id))
        seeded.append(GITIGNORE_NAME)

    # Starter daily note for today — same generator the scheduled daily write
    # uses, so the filename honors daily_notes_date_format and the file is
    # collision-safe by design.
    try:
        write_daily(db, user_id=user_id)
    except Exception:
        logger.exception("Provisioning: could not write starter daily note")

    logger.info("Provisioned fresh Joidy vault at %s (%d seed entries)", root, len(seeded))
    return {"status": "provisioned", "provisioned": True, "vault": str(root), "seeded": seeded}
