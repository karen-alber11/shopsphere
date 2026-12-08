import logging
import os
import time
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from prometheus_client import (
    Counter,
    Gauge,
    generate_latest,
    CONTENT_TYPE_LATEST,
)

from db import (
    check_database,
    get_product_by_id,
    list_products,
    create_order,
    ProductUnavailable,
    InsufficientStock,
)

VERSION = os.getenv("SHOPSPHERE_VERSION", "0.1.0")
SERVICE_NAME = "shopsphere-api"

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger(SERVICE_NAME)

REQUESTS = Counter(
    "shopsphere_api_http_requests_total",
    "Total HTTP requests handled by ShopSphere",
    ["method", "route", "status"],
)
IN_PROGRESS = Gauge(
    "shopsphere_api_http_requests_in_progress",
    "HTTP requests currently being handled by ShopSphere",
)
START_TIME = time.time()

templates = Jinja2Templates(directory="templates")

class CheckoutItem(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(gt=0, le=99)


class CheckoutRequest(BaseModel):
    items: list[CheckoutItem] = Field(min_length=1, max_length=20)





@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("event=application_start version=%s", VERSION)
    yield
    logger.info("event=application_stop version=%s", VERSION)


app = FastAPI(
    title="ShopSphere API",
    version=VERSION,
    lifespan=lifespan,
)

app.mount(
    "/static",
    StaticFiles(directory="static"),
    name="static",
)


@app.middleware("http")
async def observe_requests(request: Request, call_next):
    IN_PROGRESS.inc()
    started = time.perf_counter()
    status = 500

    try:
        response = await call_next(request)
        status = response.status_code
        return response
    except Exception:
        logger.exception(
            "event=request_failed method=%s path=%s",
            request.method,
            request.url.path,
        )
        raise
    finally:
        IN_PROGRESS.dec()
        route = request.scope.get("route")
        route_name = getattr(route, "path", request.url.path)
        REQUESTS.labels(
            method=request.method,
            route=route_name,
            status=str(status),
        ).inc()
        elapsed_ms = (time.perf_counter() - started) * 1000
        logger.info(
            "event=http_request method=%s path=%s status=%s duration_ms=%.2f",
            request.method,
            request.url.path,
            status,
            elapsed_ms,
        )


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    try:
        items = list_products()
    except (psycopg.Error, RuntimeError, ValueError):
        logger.exception("event=storefront_catalogue_load_failed")
        return HTMLResponse(
            content=(
                "<h1>ShopSphere is temporarily unavailable</h1>"
                "<p>Please try again later.</p>"
            ),
            status_code=503,
        )

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"products": items},
    )


@app.get("/products/{product_id}", response_class=HTMLResponse)
def product_page(request: Request, product_id: int):
    try:
        product = get_product_by_id(product_id)
    except (psycopg.Error, RuntimeError, ValueError):
        logger.exception(
            "event=storefront_product_load_failed product_id=%s",
            product_id,
        )
        raise HTTPException(
            status_code=503,
            detail="Product details are temporarily unavailable",
        )

    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    return templates.TemplateResponse(
        request=request,
        name="product.html",
        context={"product": product},
    )


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "service": SERVICE_NAME,
        "version": VERSION,
    }


@app.get("/ready")
def ready():
    if not check_database():
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "service": SERVICE_NAME,
                "reason": "database_unavailable",
            },
        )

    return {"status": "ready", "service": SERVICE_NAME}


@app.get("/version")
def version():
    return {"service": SERVICE_NAME, "version": VERSION}


@app.get("/api/products")
def products():
    """Return all active ShopSphere catalogue products."""
    try:
        items = list_products()
        return {
            "count": len(items),
            "currency": "EGP",
            "products": items,
        }

    except (psycopg.Error, RuntimeError, ValueError):
        logger.exception("event=product_catalogue_query_failed")
        raise HTTPException(
            status_code=503,
            detail="Product catalogue is temporarily unavailable",
        )


@app.get("/api/products/{product_id}")
def product_details(product_id: int):
    """Return one active product by its database ID."""
    try:
        product = get_product_by_id(product_id)

    except (psycopg.Error, RuntimeError, ValueError):
        logger.exception(
            "event=product_details_query_failed product_id=%s",
            product_id,
        )
        raise HTTPException(
            status_code=503,
            detail="Product details are temporarily unavailable",
        )

    if product is None:
        raise HTTPException(
            status_code=404,
            detail="Product not found",
        )

    return {
        "currency": "EGP",
        "product": product,
    }




@app.post("/api/checkout", status_code=201)
def checkout(payload: CheckoutRequest):
    """
    Place an order using current database prices and stock.

    The browser is not allowed to submit prices or an order total.
    """
    items = [item.model_dump() for item in payload.items]

    product_ids = [item["product_id"] for item in items]

    if len(product_ids) != len(set(product_ids)):
        raise HTTPException(
            status_code=400,
            detail="Duplicate products are not allowed.",
        )

    try:
        result = create_order(items)

        logger.info(
            "event=checkout_success order_id=%s total_egp=%s item_count=%s",
            result["order_id"],
            result["total_egp"],
            len(result["items"]),
        )

        return {
            "currency": "EGP",
            **result,
        }

    except ProductUnavailable as exc:
        logger.warning("event=checkout_product_unavailable")
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )

    except InsufficientStock as exc:
        logger.warning(
            "event=checkout_insufficient_stock product=%s available=%s",
            exc.product_name,
            exc.available_quantity,
        )
        raise HTTPException(
            status_code=409,
            detail={
                "message": str(exc),
                "product": exc.product_name,
                "available_quantity": exc.available_quantity,
            },
        )

    except (psycopg.Error, RuntimeError, ValueError):
        logger.exception("event=checkout_database_failure")
        raise HTTPException(
            status_code=503,
            detail="Checkout is temporarily unavailable. Please try again.",
        )


@app.get("/simulate-error")
def simulate_error():
    logger.warning("event=simulated_error_requested")
    return JSONResponse(
        status_code=500,
        content={"status": "error", "message": "Intentional test error"},
    )


@app.get("/metrics")
def metrics():
    return PlainTextResponse(
        generate_latest(),
        media_type=CONTENT_TYPE_LATEST,
    )
