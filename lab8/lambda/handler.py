"""HTTP handler for AWS Lambda (API Gateway proxy integration) backed by DynamoDB."""

import json
import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import boto3

TABLE_NAME = os.environ.get("TABLE_NAME", "items")


def _endpoint() -> str | None:
    explicit = os.environ.get("DYNAMODB_ENDPOINT")
    if explicit:
        return explicit
    host = os.environ.get("LOCALSTACK_HOSTNAME")
    if host:
        return f"http://{host}:{os.environ.get('EDGE_PORT', '4566')}"
    return None


def _table():
    return boto3.resource("dynamodb", endpoint_url=_endpoint()).Table(TABLE_NAME)


def _default(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"not serializable: {type(value)}")


def _response(status: int, body=None) -> dict:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": "" if body is None else json.dumps(body, default=_default, ensure_ascii=False),
    }


def create_item(event: dict) -> dict:
    try:
        payload = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return _response(400, {"error": "body must be valid JSON"})
    if not isinstance(payload, dict):
        return _response(400, {"error": "body must be a JSON object"})
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip():
        return _response(400, {"error": "field 'name' is required"})
    item = {
        "id": str(uuid.uuid4()),
        "name": name.strip(),
        "description": str(payload.get("description", "")),
        "created_at": datetime.now(UTC).isoformat(),
    }
    _table().put_item(Item=item)
    return _response(201, item)


def list_items(_event: dict) -> dict:
    return _response(200, {"items": _table().scan().get("Items", [])})


def get_item(item_id: str) -> dict:
    item = _table().get_item(Key={"id": item_id}).get("Item")
    return _response(200, item) if item else _response(404, {"error": "item not found"})


def delete_item(item_id: str) -> dict:
    deleted = _table().delete_item(Key={"id": item_id}, ReturnValues="ALL_OLD").get("Attributes")
    return _response(204) if deleted else _response(404, {"error": "item not found"})


def handler(event: dict, _context=None) -> dict:
    method = event.get("httpMethod")
    item_id = (event.get("pathParameters") or {}).get("id")
    if item_id is None:
        if method == "POST":
            return create_item(event)
        if method == "GET":
            return list_items(event)
    else:
        if method == "GET":
            return get_item(item_id)
        if method == "DELETE":
            return delete_item(item_id)
    return _response(405, {"error": "method not allowed"})
