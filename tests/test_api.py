import json
import os
import unittest
import urllib.error
import urllib.request

BASE_URL = os.getenv(
    "SHOPSPHERE_TEST_URL",
    "http://127.0.0.1:18000",
)


def get_json(path):
    request = urllib.request.Request(
        BASE_URL + path,
        headers={"Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        body = response.read().decode("utf-8")
        return response.status, json.loads(body)


def get_page(path):
    request = urllib.request.Request(
        BASE_URL + path,
        headers={"Accept": "text/html"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return (
            response.status,
            response.headers.get("Content-Type", ""),
            response.read().decode("utf-8"),
        )


class ShopSphereAPITests(unittest.TestCase):
    def test_home(self):
        status, content_type, body = get_page("/")

        self.assertEqual(status, 200)
        self.assertIn("text/html", content_type)
        self.assertIn("ShopSphere", body)
        self.assertIn("Your cart", body)

    def test_health(self):
        status, body = get_json("/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "healthy")

    def test_ready(self):
        status, body = get_json("/ready")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ready")

    def test_version(self):
        status, body = get_json("/version")
        self.assertEqual(status, 200)
        self.assertIn("version", body)

    def test_metrics(self):
        request = urllib.request.Request(BASE_URL + "/metrics")
        with urllib.request.urlopen(request, timeout=5) as response:
            body = response.read().decode("utf-8")
        self.assertIn("shopsphere_api_http_requests_total", body)

    def test_products_list(self):
        status, body = get_json("/api/products")

        self.assertEqual(status, 200)
        self.assertEqual(body["currency"], "EGP")
        self.assertGreater(body["count"], 0)
        self.assertEqual(body["count"], len(body["products"]))

        first_product = body["products"][0]
        self.assertIn("id", first_product)
        self.assertIn("name", first_product)
        self.assertIn("price_egp", first_product)
        self.assertIsInstance(first_product["price_egp"], str)

    def test_product_details(self):
        _, catalogue = get_json("/api/products")
        product_id = catalogue["products"][0]["id"]

        status, body = get_json(f"/api/products/{product_id}")

        self.assertEqual(status, 200)
        self.assertEqual(body["currency"], "EGP")
        self.assertEqual(body["product"]["id"], product_id)

    def test_product_not_found(self):
        with self.assertRaises(urllib.error.HTTPError) as error:
            get_json("/api/products/999999999")

        self.assertEqual(error.exception.code, 404)

    def test_storefront_product_page(self):
        _, catalogue = get_json("/api/products")
        product = catalogue["products"][0]

        status, content_type, body = get_page(
            f"/products/{product['id']}"
        )

        self.assertEqual(status, 200)
        self.assertIn("text/html", content_type)
        self.assertIn(product["name"], body)
        self.assertIn("Add to cart", body)

    def test_storefront_product_not_found(self):
        with self.assertRaises(urllib.error.HTTPError) as error:
            get_page("/products/999999999")

        self.assertEqual(error.exception.code, 404)

    def test_static_stylesheet(self):
        status, content_type, body = get_page("/static/styles.css")

        self.assertEqual(status, 200)
        self.assertIn("text/css", content_type)
        self.assertIn(".product-grid", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
