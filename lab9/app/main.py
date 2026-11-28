"""Containerized version of the lab 8 items service (FastAPI + DynamoDB on LocalStack)."""

import asyncio
import os
import random
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import boto3
from botocore.exceptions import ClientError
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from metrics import MetricsPublisher, now_ms
from pydantic import BaseModel

INSTANCE_ID = os.environ.get("INSTANCE_ID", "instance-unknown")
TABLE_NAME = os.environ.get("TABLE_NAME", "items")
METRICS_ENABLED = os.environ.get("METRICS_ENABLED", "1") == "1"

state = {"healthy": True, "error_rate": 0.0, "delay_ms": 0}
metrics = MetricsPublisher(INSTANCE_ID)
dynamodb = boto3.resource("dynamodb")


def ensure_table() -> None:
    try:
        dynamodb.create_table(
            TableName=TABLE_NAME,
            AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceInUseException":
            raise


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await asyncio.to_thread(ensure_table)
    if METRICS_ENABLED:
        metrics.start()
    yield
    if METRICS_ENABLED:
        metrics.stop()


app = FastAPI(title="Items service", lifespan=lifespan)


class ItemIn(BaseModel):
    name: str
    description: str = ""


async def handle(request: Request, call_next):
    """Apply fault injection (lab 10) unless the request is a control-plane call."""
    if request.url.path.startswith("/chaos") or request.url.path == "/health":
        return await call_next(request)
    if state["delay_ms"]:
        await asyncio.sleep(state["delay_ms"] / 1000)
    if random.random() < state["error_rate"]:
        return JSONResponse({"error": "injected failure"}, status_code=500)
    return await call_next(request)


@app.middleware("http")
async def instrument(request: Request, call_next):
    start = now_ms()
    response = await handle(request, call_next)
    response.headers["X-Instance-Id"] = INSTANCE_ID
    if METRICS_ENABLED and request.url.path != "/health":
        metrics.record(now_ms() - start, response.status_code)
    return response


@app.get("/health")
def health():
    if not state["healthy"]:
        return JSONResponse({"status": "unhealthy", "instance": INSTANCE_ID}, status_code=503)
    return {"status": "ok", "instance": INSTANCE_ID}


@app.get("/")
def whoami():
    return {"instance": INSTANCE_ID}


@app.post("/chaos")
def chaos(healthy: bool = True, error_rate: float = 0.0, delay_ms: int = 0):
    """Fault injection: failing /health (lab 9), error rate and latency (lab 10)."""
    state.update(healthy=healthy, error_rate=error_rate, delay_ms=delay_ms)
    return {"instance": INSTANCE_ID, **state}


@app.post("/items", status_code=201)
def create_item(payload: ItemIn):
    if not payload.name.strip():
        raise HTTPException(400, "field 'name' is required")
    item = {
        "id": str(uuid.uuid4()),
        "name": payload.name.strip(),
        "description": payload.description,
        "created_at": datetime.now(UTC).isoformat(),
        "served_by": INSTANCE_ID,
    }
    dynamodb.Table(TABLE_NAME).put_item(Item=item)
    return item


@app.get("/items")
def list_items():
    return {"items": dynamodb.Table(TABLE_NAME).scan().get("Items", [])}


@app.get("/items/{item_id}")
def get_item(item_id: str):
    item = dynamodb.Table(TABLE_NAME).get_item(Key={"id": item_id}).get("Item")
    if not item:
        raise HTTPException(404, "item not found")
    return item


@app.delete("/items/{item_id}", status_code=204)
def delete_item(item_id: str):
    deleted = (
        dynamodb.Table(TABLE_NAME)
        .delete_item(Key={"id": item_id}, ReturnValues="ALL_OLD")
        .get("Attributes")
    )
    if not deleted:
        raise HTTPException(404, "item not found")
