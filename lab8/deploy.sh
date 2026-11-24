#!/usr/bin/env bash
# Deploys DynamoDB table + Lambda + API Gateway to LocalStack using only AWS CLI.
set -euo pipefail

cd "$(dirname "$0")"
export AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_DEFAULT_REGION=us-east-1
ENDPOINT="${LOCALSTACK_ENDPOINT:-http://localhost:4566}"
AWS="${AWS_CLI:-aws} --endpoint-url=$ENDPOINT"
TABLE=items
FUNCTION=items-handler
API_NAME=items-api
STAGE=dev

echo "==> 1. Package Lambda"
rm -f build/function.zip && mkdir -p build
python -c "import zipfile; z=zipfile.ZipFile('build/function.zip','w',zipfile.ZIP_DEFLATED); z.write('lambda/handler.py','handler.py'); z.close()"

echo "==> 2. DynamoDB table"
$AWS dynamodb create-table --table-name "$TABLE" \
  --attribute-definitions AttributeName=id,AttributeType=S \
  --key-schema AttributeName=id,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST >/dev/null 2>&1 || echo "table exists"

echo "==> 3. IAM role"
TRUST='{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
$AWS iam create-role --role-name lambda-role --assume-role-policy-document "$TRUST" >/dev/null 2>&1 || echo "role exists"
ROLE_ARN=arn:aws:iam::000000000000:role/lambda-role

echo "==> 4. Lambda function"
if $AWS lambda get-function --function-name "$FUNCTION" >/dev/null 2>&1; then
  $AWS lambda update-function-code --function-name "$FUNCTION" --zip-file fileb://build/function.zip >/dev/null
else
  $AWS lambda create-function --function-name "$FUNCTION" --runtime python3.12 \
    --handler handler.handler --role "$ROLE_ARN" --zip-file fileb://build/function.zip \
    --environment "Variables={TABLE_NAME=$TABLE}" --timeout 15 >/dev/null
fi
$AWS lambda wait function-active-v2 --function-name "$FUNCTION"
LAMBDA_ARN=$($AWS lambda get-function --function-name "$FUNCTION" --query Configuration.FunctionArn --output text)

echo "==> 5. API Gateway"
OLD_ID=$($AWS apigateway get-rest-apis --query "items[?name=='$API_NAME'].id | [0]" --output text)
if [ "$OLD_ID" != "None" ] && [ -n "$OLD_ID" ]; then
  $AWS apigateway delete-rest-api --rest-api-id "$OLD_ID"
fi
API_ID=$($AWS apigateway create-rest-api --name "$API_NAME" --query id --output text)
ROOT_ID=$($AWS apigateway get-resources --rest-api-id "$API_ID" --query "items[?path=='/'].id | [0]" --output text)
ITEMS_ID=$($AWS apigateway create-resource --rest-api-id "$API_ID" --parent-id "$ROOT_ID" --path-part items --query id --output text)
ITEM_ID=$($AWS apigateway create-resource --rest-api-id "$API_ID" --parent-id "$ITEMS_ID" --path-part "{id}" --query id --output text)

URI="arn:aws:apigateway:us-east-1:lambda:path/2015-03-31/functions/$LAMBDA_ARN/invocations"
add_method() { # resource-id http-method
  $AWS apigateway put-method --rest-api-id "$API_ID" --resource-id "$1" --http-method "$2" --authorization-type NONE >/dev/null
  $AWS apigateway put-integration --rest-api-id "$API_ID" --resource-id "$1" --http-method "$2" \
    --type AWS_PROXY --integration-http-method POST --uri "$URI" >/dev/null
}
add_method "$ITEMS_ID" POST
add_method "$ITEMS_ID" GET
add_method "$ITEM_ID" GET
add_method "$ITEM_ID" DELETE

$AWS lambda add-permission --function-name "$FUNCTION" --statement-id apigw-invoke \
  --action lambda:InvokeFunction --principal apigateway.amazonaws.com >/dev/null 2>&1 || true
$AWS apigateway create-deployment --rest-api-id "$API_ID" --stage-name "$STAGE" >/dev/null

echo "$API_ID" > build/api_id.txt
echo "==> Done. Base URL:"
echo "$ENDPOINT/restapis/$API_ID/$STAGE/_user_request_/items"
