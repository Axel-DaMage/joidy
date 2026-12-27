# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Unit tests for scripts/check_postgres_image_sync.sh (#2034)."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO_ROOT / "scripts" / "check_postgres_image_sync.sh"

DIGEST_A = "484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f"
DIGEST_B = "0000000000000000000000000000000000000000000000000000000000000000"
CANONICAL = f"pgvector/pgvector:0.8.7-pg16@sha256:{DIGEST_A}"


def _run_check(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
    )


class TestCheckPostgresImageSync(unittest.TestCase):
    def test_repo_files_are_in_sync(self) -> None:
        result = _run_check()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("postgres image pin in sync", result.stdout)
        self.assertIn("@sha256:", result.stdout)

    def _run_with_fixtures(self, compose_yaml: str, ci_yaml: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as tmp:
            compose_path = Path(tmp) / "docker-compose.yml"
            ci_path = Path(tmp) / "ci.yml"
            compose_path.write_text(compose_yaml, encoding="utf-8")
            ci_path.write_text(ci_yaml, encoding="utf-8")
            return _run_check(str(compose_path), str(ci_path))

    def test_fails_when_ci_image_is_tag_only(self) -> None:
        compose = (
            "services:\n"
            "  postgres:\n"
            f"    image: ${{POSTGRES_IMAGE:-{CANONICAL}}}\n"
        )
        ci = (
            "jobs:\n"
            "  api-tests:\n"
            "    services:\n"
            "      postgres:\n"
            "        image: pgvector/pgvector:0.8.7-pg16\n"
        )
        result = self._run_with_fixtures(compose, ci)
        self.assertEqual(result.returncode, 1)
        self.assertIn("not digest-pinned", result.stderr)

    def test_fails_when_ci_digest_differs_from_compose(self) -> None:
        compose = (
            "services:\n"
            "  postgres:\n"
            f"    image: ${{POSTGRES_IMAGE:-{CANONICAL}}}\n"
        )
        ci = (
            "jobs:\n"
            "  api-tests:\n"
            "    services:\n"
            "      postgres:\n"
            f"        image: pgvector/pgvector:0.8.7-pg16@sha256:{DIGEST_B}\n"
        )
        result = self._run_with_fixtures(compose, ci)
        self.assertEqual(result.returncode, 1)
        self.assertIn("!= compose canonical", result.stderr)

    def test_fails_when_compose_services_diverge(self) -> None:
        compose = (
            "services:\n"
            "  postgres:\n"
            f"    image: ${{POSTGRES_IMAGE:-{CANONICAL}}}\n"
            "  backup:\n"
            f"    image: ${{POSTGRES_IMAGE:-pgvector/pgvector:0.8.7-pg16@sha256:{DIGEST_B}}}\n"
        )
        ci = (
            "jobs:\n"
            "  api-tests:\n"
            "    services:\n"
            "      postgres:\n"
            f"        image: {CANONICAL}\n"
        )
        result = self._run_with_fixtures(compose, ci)
        self.assertEqual(result.returncode, 1)
        self.assertIn("!= canonical", result.stderr)

    def test_fails_when_compose_default_is_tag_only(self) -> None:
        compose = (
            "services:\n"
            "  postgres:\n"
            "    image: ${POSTGRES_IMAGE:-pgvector/pgvector:0.8.7-pg16}\n"
        )
        ci = (
            "jobs:\n"
            "  api-tests:\n"
            "    services:\n"
            "      postgres:\n"
            "        image: pgvector/pgvector:0.8.7-pg16\n"
        )
        result = self._run_with_fixtures(compose, ci)
        self.assertEqual(result.returncode, 1)
        self.assertIn("not digest-pinned", result.stderr)

    def test_fails_when_compose_backup_uses_literal_unpinned_image(self) -> None:
        compose = (
            "services:\n"
            "  postgres:\n"
            f"    image: ${{POSTGRES_IMAGE:-{CANONICAL}}}\n"
            "  backup:\n"
            "    image: pgvector/pgvector:0.8.7-pg16\n"
        )
        ci = (
            "jobs:\n"
            "  api-tests:\n"
            "    services:\n"
            "      postgres:\n"
            f"        image: {CANONICAL}\n"
        )
        result = self._run_with_fixtures(compose, ci)
        self.assertEqual(result.returncode, 1)
        self.assertIn("not digest-pinned", result.stderr)

    def test_handles_quoted_compose_image_value(self) -> None:
        compose = (
            "services:\n"
            "  postgres:\n"
            f'    image: "${{POSTGRES_IMAGE:-{CANONICAL}}}"\n'
            "  backup:\n"
            '    image: "${POSTGRES_IMAGE:-pgvector/pgvector:0.8.7-pg16}"\n'
        )
        ci = (
            "jobs:\n"
            "  api-tests:\n"
            "    services:\n"
            "      postgres:\n"
            f"        image: {CANONICAL}\n"
        )
        result = self._run_with_fixtures(compose, ci)
        self.assertEqual(result.returncode, 1)
        self.assertIn("not digest-pinned", result.stderr)

    def test_fails_when_ci_uses_quoted_postgres_key_with_unpinned_image(self) -> None:
        compose = (
            "services:\n"
            "  postgres:\n"
            f"    image: ${{POSTGRES_IMAGE:-{CANONICAL}}}\n"
        )
        ci = (
            "jobs:\n"
            "  api-tests:\n"
            "    services:\n"
            "      postgres:\n"
            f"        image: {CANONICAL}\n"
            "  api-tests-quoted:\n"
            "    services:\n"
            '      "postgres":\n'
            "        image: pgvector/pgvector:0.8.7-pg16\n"
        )
        result = self._run_with_fixtures(compose, ci)
        self.assertEqual(result.returncode, 1)
        self.assertIn("not digest-pinned", result.stderr)

    def test_fails_when_no_ci_postgres_service_found(self) -> None:
        compose = (
            "services:\n"
            "  postgres:\n"
            f"    image: ${{POSTGRES_IMAGE:-{CANONICAL}}}\n"
        )
        ci = "jobs:\n  lint:\n    runs-on: ubuntu-latest\n"
        result = self._run_with_fixtures(compose, ci)
        self.assertEqual(result.returncode, 1)
        self.assertIn("could not parse any postgres service images", result.stderr)


if __name__ == "__main__":
    unittest.main()
