import logging

from config import settings
from database import engine
from sqlalchemy import inspect

REQUIRED_TABLES = {
    "alembic_version",
    "notes",
    "tags",
    "note_tags",
    "tag_cooccurrences",
    "embedding_failures",
    # pgvector table backing all AI embedding/RAG features — must be present
    # for `make db-health` to mean "AI-ready" (#2280).
    "note_embeddings",
    # Gamification core tables (#2280).
    "xp_events",
    "goals",
    # Agent long-term memory (#2551) — recall injection into /ai/chat and the
    # memory-management UI depend on it.
    "agent_memories",
}

logger = logging.getLogger(__name__)


def check_db_health() -> None:
    inspector = inspect(engine)
    existing = set(inspector.get_table_names())
    missing = sorted(REQUIRED_TABLES - existing)
    if missing:
        raise SystemExit(f"Missing tables: {missing}")

    logger.info("DB health OK (engine=%s)", settings.database_url.split("@")[-1])


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    check_db_health()
