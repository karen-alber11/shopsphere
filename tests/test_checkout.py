import json
import os
import urllib.error
import urllib.request
import unittest

import psycopg
from psycopg.rows import dict_row


BASE_URL = os.getenv(
    "SHOPSPHERE_TEST_URL",
    "http://127.0.0.1:8000",
)


def get_db_connection():
    database = os.environ.get("DB_NAME")

    if database != "shopsphere_test":
        raise RuntimeError(
            f"SAFETY STOP: Checkout tests require shopsphere_test, "
            f"not {database!r}"
        )

    return psycopg.connect(
        host=os.environ["DB_HOST"],
        port=os.environ.get("DB_PORT", "5432"),
        dbname=database,
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        row_factory=dict_row,
    )


def post_json(path, payload):
    request = urllib.request.Request(
        BASE_URL + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(
                response.read().decode("utf-8")
            )

    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8")
        return error.code, json.loads(body)


class ShopSphereCheckoutTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if os.environ.get("DB_NAME") != "shopsphere_test":
            raise RuntimeError(
                "Refusing to run checkout tests outside shopsphere_test"
            )

        with get_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT id, name, price_egp, stock_quantity, is_active
                    FROM products
                    ORDER BY id
                """)
                products = cursor.fetchall()

                cursor.execute("SELECT id FROM orders ORDER BY id")
                orders = cursor.fetchall()

        if not products:
            raise RuntimeError(
                "Test database has no products; refusing to continue"
            )

        cls.baseline_products = {
            product["id"]: product["stock_quantity"]
            for product in products
        }

        cls.baseline_order_ids = {
            order["id"] for order in orders
        }

        cls.baseline_products_data = products
        cls.created_order_ids = set()

        print(
            "\nCheckout test baseline captured:",
            len(cls.baseline_products),
            "products and",
            len(cls.baseline_order_ids),
            "existing orders.",
        )

    @classmethod
    def tearDownClass(cls):
        if not hasattr(cls, "created_order_ids"):
            return

        created_ids = sorted(cls.created_order_ids)

        if not created_ids:
            print("\\nCheckout test cleanup: no successful test orders to remove.")
            return

        # Restore only quantities deducted by orders created by this test suite.
        with get_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT product_id, SUM(quantity) AS quantity
                    FROM order_items
                    WHERE order_id = ANY(%s::bigint[])
                    GROUP BY product_id
                    """,
                    (created_ids,),
                )
                deductions = cursor.fetchall()

                for item in deductions:
                    cursor.execute(
                        """
                        UPDATE products
                        SET stock_quantity = stock_quantity + %s
                        WHERE id = %s
                        """,
                        (item["quantity"], item["product_id"]),
                    )

                # Delete only orders created by this test suite.
                # Their order_items are removed by the foreign-key cascade.
                cursor.execute(
                    """
                    DELETE FROM orders
                    WHERE id = ANY(%s::bigint[])
                    """,
                    (created_ids,),
                )

        print(
            "\\nCheckout test cleanup completed: "
            "test orders removed and their stock deductions restored."
        )

    def read_product(self, product_id):
        with get_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, name, price_egp, stock_quantity, is_active
                    FROM products
                    WHERE id = %s
                    """,
                    (product_id,),
                )
                return cursor.fetchone()

    def read_order_ids(self):
        with get_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT id FROM orders")
                return {row["id"] for row in cursor.fetchall()}

    def assert_no_order_or_stock_change(self, product_id, original_stock):
        self.assertEqual(
            self.read_order_ids(),
            self.baseline_order_ids,
            "A rejected checkout must not create an order.",
        )

        product = self.read_product(product_id)

        self.assertEqual(
            product["stock_quantity"],
            original_stock,
            "A rejected checkout must not change stock.",
        )

    def test_checkout_rejects_invalid_quantities(self):
        product_id = next(iter(self.baseline_products))
        original_stock = self.read_product(product_id)["stock_quantity"]

        for quantity in (0, 100):
            with self.subTest(quantity=quantity):
                status, body = post_json(
                    "/api/checkout",
                    {
                        "items": [
                            {
                                "product_id": product_id,
                                "quantity": quantity,
                            }
                        ]
                    },
                )

                self.assertEqual(status, 422, body)
                self.assert_no_order_or_stock_change(
                    product_id,
                    original_stock,
                )

    def test_checkout_rejects_duplicate_products(self):
        product_id = next(iter(self.baseline_products))
        original_stock = self.read_product(product_id)["stock_quantity"]

        status, body = post_json(
            "/api/checkout",
            {
                "items": [
                    {"product_id": product_id, "quantity": 1},
                    {"product_id": product_id, "quantity": 1},
                ]
            },
        )

        self.assertEqual(status, 400, body)
        self.assert_no_order_or_stock_change(
            product_id,
            original_stock,
        )

    def test_checkout_rejects_insufficient_stock(self):
        product = min(
            (
                item for item in self.baseline_products_data
                if item["stock_quantity"] > 0
            ),
            key=lambda item: item["stock_quantity"],
        )

        product_id = product["id"]
        original_stock = product["stock_quantity"]

        status, body = post_json(
            "/api/checkout",
            {
                "items": [
                    {
                        "product_id": product_id,
                        "quantity": original_stock + 1,
                    }
                ]
            },
        )

        self.assertEqual(status, 409, body)
        self.assert_no_order_or_stock_change(
            product_id,
            original_stock,
        )

    def test_checkout_rejects_unavailable_product(self):
        product_id = max(self.baseline_products) + 10000

        status, body = post_json(
            "/api/checkout",
            {
                "items": [
                    {"product_id": product_id, "quantity": 1}
                ]
            },
        )

        self.assertEqual(status, 404, body)
        self.assertEqual(
            self.read_order_ids(),
            self.baseline_order_ids,
        )

    def test_checkout_uses_database_price_and_updates_stock(self):
        product = next(
            item for item in self.baseline_products_data
            if item["is_active"] and item["stock_quantity"] >= 2
        )

        product_id = product["id"]
        quantity = 2
        original_stock = self.read_product(product_id)["stock_quantity"]

        status, body = post_json(
            "/api/checkout",
            {
                "items": [
                    {
                        "product_id": product_id,
                        "quantity": quantity,
                        "price_egp": "0.01",
                    }
                ],
                "total_egp": "0.01",
            },
        )

        # Track the order before later assertions so cleanup can remove it
        # even if an assertion below fails.
        if (
            status == 201
            and isinstance(body, dict)
            and isinstance(body.get("order_id"), int)
        ):
            self.created_order_ids.add(body["order_id"])

        self.assertEqual(status, 201, body)
        self.assertEqual(body["currency"], "EGP")

        expected_total = product["price_egp"] * quantity

        self.assertEqual(
            body["total_egp"],
            str(expected_total),
        )

        self.assertEqual(len(body["items"]), 1)

        returned_item = body["items"][0]

        self.assertEqual(returned_item["product_id"], product_id)
        self.assertEqual(returned_item["quantity"], quantity)
        self.assertEqual(
            returned_item["unit_price_egp"],
            str(product["price_egp"]),
        )
        self.assertEqual(
            returned_item["line_total_egp"],
            str(expected_total),
        )

        order_id = body["order_id"]

        with get_db_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, total_egp, status
                    FROM orders
                    WHERE id = %s
                    """,
                    (order_id,),
                )
                order = cursor.fetchone()

                cursor.execute(
                    """
                    SELECT product_id, quantity, unit_price_egp
                    FROM order_items
                    WHERE order_id = %s
                    """,
                    (order_id,),
                )
                order_items = cursor.fetchall()

        self.assertIsNotNone(order)
        self.assertEqual(order["total_egp"], expected_total)
        self.assertEqual(order["status"], "placed")
        self.assertEqual(len(order_items), 1)
        self.assertEqual(order_items[0]["product_id"], product_id)
        self.assertEqual(order_items[0]["quantity"], quantity)
        self.assertEqual(
            order_items[0]["unit_price_egp"],
            product["price_egp"],
        )

        updated_product = self.read_product(product_id)

        self.assertEqual(
            updated_product["stock_quantity"],
            original_stock - quantity,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
