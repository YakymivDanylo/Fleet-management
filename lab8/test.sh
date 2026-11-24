#!/usr/bin/env bash
# Smoke test: create -> get -> list -> delete -> get(404) through API Gateway.
set -euo pipefail
cd "$(dirname "$0")"
BASE="${LOCALSTACK_ENDPOINT:-http://localhost:4566}/restapis/$(cat build/api_id.txt)/dev/_user_request_/items"

echo "### POST /items"
RESP=$(curl -s -w '\n[HTTP %{http_code}]' -X POST "$BASE" -H 'Content-Type: application/json' -d '{"name":"Laptop","description":"Dell XPS"}')
echo "$RESP"
ID=$(echo "$RESP" | head -n1 | python -c "import sys,json; print(json.load(sys.stdin)['id'])")
echo "### POST /items (invalid body)"
curl -s -w '\n[HTTP %{http_code}]\n' -X POST "$BASE" -H 'Content-Type: application/json' -d '{}'
echo "### GET /items/$ID"
curl -s -w '\n[HTTP %{http_code}]\n' "$BASE/$ID"
echo "### GET /items"
curl -s -w '\n[HTTP %{http_code}]\n' "$BASE"
echo "### DELETE /items/$ID"
curl -s -w '[HTTP %{http_code}]\n' -X DELETE "$BASE/$ID"
echo "### GET /items/$ID (after delete)"
curl -s -w '\n[HTTP %{http_code}]\n' "$BASE/$ID"
