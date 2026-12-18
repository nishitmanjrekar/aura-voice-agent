import unittest
from pathlib import Path
from unittest import mock

from store.db import DB


class Phase6DeploymentAndDocsTests(unittest.TestCase):
    def test_postgres_scheme_normalized_to_postgresql(self):
        with mock.patch("psycopg.connect") as fake_connect:
            db = DB("postgres://user:pass@host.neon.tech/neondb?sslmode=require")
            self.assertTrue(db.postgres)
            self.assertTrue(db.url.startswith("postgresql://"))
            fake_connect.assert_called_once()

    def test_deployment_and_documentation_artifacts_exist_without_secrets(self):
        env_example = Path(".env.example").read_text(encoding="utf-8")
        for key in ("GEMINI_API_KEY=", "DATABASE_URL=", "DEMO_MODE=", "ADMIN_TOKEN=", "TRUST_PROXY="):
            self.assertIn(key, env_example)

        render_yaml = Path("render.yaml").read_text(encoding="utf-8")
        self.assertIn("plan: free", render_yaml)
        self.assertIn("healthCheckPath: /health", render_yaml)

        readme = Path("README.md").read_text(encoding="utf-8")
        self.assertIn("Aura Voice Agent", readme)
        self.assertIn("Known Limitations", readme)


if __name__ == "__main__":
    unittest.main()
