import logging
import os

import psycopg
from psycopg.rows import dict_row

logger = logging.getLogger("shopsphere-api.database")


def get_connection():
    """
    Open a PostgreSQL connection using environment variables.

    Credentials are supplied by the environment and must never
    be hardcoded in application source code.
    """
    required = (
        "DB_HOST",
        "DB_PORT",
        "DB_NAME",
        "DB_USER",
        "DB_PASSWORD",
    )

    missing = [
        name for name in required
        if not os.getenv(name)
    ]

    if missing:
        raise RuntimeError(
            "Missing database configuration: "
            + ", ".join(missing)
        )

    return psycopg.connect(
        host=os.environ["DB_HOST"],
        port=int(os.environ["DB_PORT"]),
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        connect_timeout=int(
            os.getenv("DB_CONNECT_TIMEOUT", "3")
        ),
        application_name="shopsphere-api",
        row_factory=dict_row,
    )


def check_database() -> bool:
    """
    Check whether PostgreSQL is reachable and can execute a query.
    """
    try:
        with get_connection() as connection:
            connection.execute("SELECT 1").fetchone()

        return True

    except (psycopg.Error, RuntimeError, ValueError):
        logger.exception("event=database_readiness_check_failed")
        return False


def list_products():
    """
    Return active catalogue products.

    Prices are converted to strings to preserve decimal precision
    when returned through the API.
    """
    query = """
        SELECT
            id,
            name,
            slug,
            description,
            category,
            price_egp,
            stock_quantity,
            image_url,
            image_source_url,
            image_attribution
        FROM products
        WHERE is_active = TRUE
        ORDER BY id
    """

    with get_connection() as connection:
        rows = connection.execute(query).fetchall()

    for product in rows:
        product["price_egp"] = str(product["price_egp"])

    return rows


def get_product_by_id(product_id: int):
    """
    Return one active product, or None if it does not exist.
    """
    query = """
        SELECT
            id,
            name,
            slug,
            description,
            category,
            price_egp,
            stock_quantity,
            image_url,
            image_source_url,
            image_attribution
        FROM products
        WHERE id = %s
          AND is_active = TRUE
    """

    with get_connection() as connection:
        product = connection.execute(
            query,
            (product_id,),
        ).fetchone()

    if product is not None:
        product["price_egp"] = str(product["price_egp"])

    return product


class ProductUnavailable(Exception):
    """Raised when a requested product is missing or inactive."""


class InsufficientStock(Exception):
    """Raised when the requested quantity exceeds available stock."""

    def __init__(self, product_name, available_quantity):
        self.product_name = product_name
        self.available_quantity = available_quantity
        super().__init__(
            f"Insufficient stock for {product_name}. "
            f"Available quantity: {available_quantity}."
        )


def create_order(items):
    """
    Create an order and decrease stock in one PostgreSQL transaction.

    The caller supplies product IDs and quantities only.
    Prices are always retrieved from the database.
    """

    from decimal import Decimal

    product_ids = sorted(item["product_id"] for item in items)
    quantities = {
        item["product_id"]: item["quantity"]
        for item in items
    }

    if not items:
        raise ValueError("The cart is empty.")

    if len(product_ids) != len(quantities):
        raise ValueError("Duplicate products are not allowed.")

    with get_connection() as connection:

        # Lock products in a consistent order to reduce deadlock risk.
        products = connection.execute(
            """
            SELECT
                id,
                name,
                price_egp,
                stock_quantity
            FROM products
            WHERE id = ANY(%s)
              AND is_active = TRUE
            ORDER BY id
            FOR UPDATE
            """,
            (product_ids,),
        ).fetchall()

        if len(products) != len(product_ids):
            raise ProductUnavailable(
                "One or more products are unavailable."
            )

        products_by_id = {
            product["id"]: product
            for product in products
        }

        order_items = []
        total = Decimal("0.00")

        # Validate all stock before writing the order.
        for product_id in product_ids:
            product = products_by_id[product_id]
            quantity = quantities[product_id]

            if quantity > product["stock_quantity"]:
                raise InsufficientStock(
                    product["name"],
                    product["stock_quantity"],
                )

            unit_price = product["price_egp"]
            line_total = unit_price * quantity
            total += line_total

            order_items.append({
                "product_id": product_id,
                "product_name": product["name"],
                "quantity": quantity,
                "unit_price_egp": unit_price,
            })

        # Create the order using the server-calculated total.
        order = connection.execute(
            """
            INSERT INTO orders (total_egp, status)
            VALUES (%s, 'placed')
            RETURNING id, total_egp, status, created_at
            """,
            (total,),
        ).fetchone()

        # Insert order lines and decrease stock.
        for item in order_items:
            connection.execute(
                """
                INSERT INTO order_items (
                    order_id,
                    product_id,
                    product_name,
                    quantity,
                    unit_price_egp
                )
                VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    order["id"],
                    item["product_id"],
                    item["product_name"],
                    item["quantity"],
                    item["unit_price_egp"],
                ),
            )

            updated = connection.execute(
                """
                UPDATE products
                SET stock_quantity = stock_quantity - %s
                WHERE id = %s
                  AND stock_quantity >= %s
                """,
                (
                    item["quantity"],
                    item["product_id"],
                    item["quantity"],
                ),
            )

            if updated.rowcount != 1:
                raise RuntimeError(
                    "Stock update failed; checkout transaction cancelled."
                )

        # Leaving the connection context commits the transaction.
        # Any exception above causes PostgreSQL to roll it back.

        return {
            "order_id": order["id"],
            "total_egp": str(order["total_egp"]),
            "status": order["status"],
            "items": [
                {
                    "product_id": item["product_id"],
                    "product_name": item["product_name"],
                    "quantity": item["quantity"],
                    "unit_price_egp": str(item["unit_price_egp"]),
                    "line_total_egp": str(
                        item["unit_price_egp"] * item["quantity"]
                    ),
                }
                for item in order_items
            ],
        }
