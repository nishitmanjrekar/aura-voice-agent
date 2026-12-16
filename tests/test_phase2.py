import os
import unittest

try:
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient
    from google import genai  # noqa: F401
    os.environ.update(DATABASE_URL=":memory:", DEMO_MODE="1", ADMIN_TOKEN="t" * 20)
    import main
except ImportError:
    main = None


@unittest.skipIf(main is None, "FastAPI, httpx or google-genai not installed")
class Phase2CatalogApiTests(unittest.TestCase):
    def setUp(self):
        for limiter in main.limits.values():
            limiter.hits.clear()
        self.c = TestClient(main.app, raise_server_exceptions=False)

    def test_products_endpoint_lists_and_filters(self):
        res = self.c.get("/products")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(len(body["products"]), 5)
        self.assertIn("audio", body["available_categories"])

        filtered = self.c.get("/products", params={"category": "audio", "max_price": "3000"}).json()
        self.assertEqual([p["sku"] for p in filtered["products"]], ["EAR-01"])

        query_hit = self.c.get("/products", params={"query": "laptop"}).json()
        self.assertEqual([p["sku"] for p in query_hit["products"]], ["LAP-01"])


if __name__ == "__main__":
    unittest.main()
