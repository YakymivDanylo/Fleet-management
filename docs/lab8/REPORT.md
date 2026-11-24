# Лабораторна робота №8

**Тема:** Розгортання серверного застосунку в локальному AWS-середовищі за допомогою LocalStack

**Результат:** serverless CRUD-застосунок (API Gateway → Lambda → DynamoDB), повністю розгорнутий у LocalStack одним скриптом AWS CLI.

## 1. Архітектура

```
 HTTP-клієнт (curl)
        │
        ▼
 Amazon API Gateway (REST, stage "dev")
   POST   /items         ─┐
   GET    /items          │  AWS_PROXY integration
   GET    /items/{id}     │
   DELETE /items/{id}    ─┘
        │
        ▼
 AWS Lambda  items-handler  (python3.12, handler.handler)
        │  boto3
        ▼
 Amazon DynamoDB  таблиця "items" (PK: id, String, PAY_PER_REQUEST)
```

Усе працює в одному Docker-контейнері LocalStack (`localhost:4566`), сервіси: `lambda, apigateway, dynamodb, iam, logs`.

| Операція | Метод і шлях | Успіх | Помилки |
|---|---|---|---|
| Створення | `POST /items` `{"name","description?"}` | 201 + запис | 400 (невалідне тіло / немає `name`) |
| Список | `GET /items` | 200 | — |
| Отримання | `GET /items/{id}` | 200 | 404 |
| Видалення | `DELETE /items/{id}` | 204 | 404 |

## 2. Структура файлів

```
lab8/
├── docker-compose.yml   # LocalStack
├── lambda/handler.py    # код Lambda (маршрутизація за httpMethod + pathParameters)
├── deploy.sh            # автоматизація: AWS CLI (таблиця, роль, Lambda, API Gateway)
└── test.sh              # наскрізна перевірка через HTTP
docs/lab8/REPORT.md      # цей звіт
```

## 3. Послідовність розгортання

### 3.1 Інструменти
```bash
pip install awscli awscli-local          # AWS CLI (+ awslocal)
cd lab8 && docker compose up -d          # LocalStack 3.8
```
Облікові дані фіктивні (`AWS_ACCESS_KEY_ID=test`, `AWS_SECRET_ACCESS_KEY=test`, регіон `us-east-1`); усі виклики йдуть з `--endpoint-url=http://localhost:4566`.

```text
$ docker compose up -d
NAME         IMAGE                       COMMAND                  SERVICE      CREATED         STATUS                   PORTS
localstack   localstack/localstack:3.8   "docker-entrypoint.sh"   localstack   2 minutes ago   Up 2 minutes (healthy)   0.0.0.0:4566->4566/tcp, [::]:4566->4566/tcp

$ curl localhost:4566/_localstack/health (selected)
{
  "lambda": "running",
  "apigateway": "running",
  "dynamodb": "running",
  "iam": "running",
  "logs": "running"
}

aws-cli/1.46.3 Python/3.13.15 Windows/11 botocore/1.43.62
```

### 3.2 Автоматичне розгортання — `deploy.sh`
Скрипт ідемпотентний (повторний запуск оновлює код Lambda й перестворює API) і виконує:

1. пакування `handler.py` у `build/function.zip`;
2. `aws dynamodb create-table` (ключ `id`, `PAY_PER_REQUEST`);
3. `aws iam create-role` для Lambda;
4. `aws lambda create-function` (runtime `python3.12`, змінна `TABLE_NAME=items`) + `wait function-active-v2`;
5. API Gateway: `create-rest-api` → ресурси `/items`, `/items/{id}` → `put-method` + `put-integration --type AWS_PROXY` для чотирьох методів → `lambda add-permission` → `create-deployment --stage-name dev`.

```text
$ bash deploy.sh
==> 1. Package Lambda
==> 2. DynamoDB table
table exists
==> 3. IAM role
role exists
==> 4. Lambda function
==> 5. API Gateway
==> Done. Base URL:
http://localhost:4566/restapis/vfb9aqj3dn/dev/_user_request_/items
```

### 3.3 Створені ресурси
```text
$ aws dynamodb describe-table --table-name items
{
    "Name": "items",
    "Status": "ACTIVE",
    "Key": [
        {
            "AttributeName": "id",
            "KeyType": "HASH"
        }
    ],
    "Billing": "PAY_PER_REQUEST"
}
$ aws lambda get-function-configuration --function-name items-handler
{
    "Name": "items-handler",
    "Runtime": "python3.12",
    "Handler": "handler.handler",
    "State": "Active",
    "Env": {
        "TABLE_NAME": "items"
    }
}
$ aws apigateway get-resources
[
    {
        "path": "/",
        "methods": []
    },
    {
        "path": "/items",
        "methods": [
            "POST",
            "GET"
        ]
    },
    {
        "path": "/items/{id}",
        "methods": [
            "GET",
            "DELETE"
        ]
    }
]
```

## 4. Реалізація Lambda
`lambda/handler.py` — одна функція-обробник у форматі API Gateway proxy. За `httpMethod` та наявністю `pathParameters.id` викликається `create_item / list_items / get_item / delete_item`. Особливості:

- валідація тіла запиту (JSON-об'єкт, обов'язкове непорожнє `name`) → 400;
- `id` генерується як UUID4, `created_at` — UTC ISO-8601;
- `delete_item` використовує `ReturnValues="ALL_OLD"`, щоб відрізнити видалення від відсутнього запису (404);
- `Decimal` з DynamoDB серіалізується у JSON через `_default`;
- ендпоінт DynamoDB береться з `LOCALSTACK_HOSTNAME` (в AWS — стандартний, без змін коду).

## 5. Перевірка HTTP-клієнтом
Базова адреса: `http://localhost:4566/restapis/<api-id>/dev/_user_request_/items`. Скрипт `test.sh` виконує повний цикл:

```text
### POST /items
{"id": "abc5567e-8843-49e9-b877-13fd9f258cf7", "name": "Laptop", "description": "Dell XPS", "created_at": "2026-11-24T20:13:00.830137+00:00"}
[HTTP 201]
### POST /items (invalid body)
{"error": "field 'name' is required"}
[HTTP 400]
### GET /items/abc5567e-8843-49e9-b877-13fd9f258cf7
{"name": "Laptop", "description": "Dell XPS", "created_at": "2026-11-24T20:13:00.830137+00:00", "id": "abc5567e-8843-49e9-b877-13fd9f258cf7"}
[HTTP 200]
### GET /items
{"items": [{"name": "Laptop", "description": "Dell XPS", "created_at": "2026-11-24T20:13:00.830137+00:00", "id": "abc5567e-8843-49e9-b877-13fd9f258cf7"}]}
[HTTP 200]
### DELETE /items/abc5567e-8843-49e9-b877-13fd9f258cf7
[HTTP 204]
### GET /items/abc5567e-8843-49e9-b877-13fd9f258cf7 (after delete)
{"error": "item not found"}
[HTTP 404]
```

Дані фізично зберігаються в DynamoDB — перевірка через `aws dynamodb scan`:

```text
$ curl -X POST .../items (Monitor)
{"id": "9cb576c1-fb63-4380-b5c6-cf4ff1900643", "name": "Monitor", "description": "4K", "created_at": "2026-11-24T20:13:17.831855+00:00"}

$ aws dynamodb scan --table-name items
[
    {
        "id": "5a6469d4-e393-4cc5-a34d-19aa93605160",
        "name": "Phone",
        "description": ""
    },
    {
        "id": "9cb576c1-fb63-4380-b5c6-cf4ff1900643",
        "name": "Monitor",
        "description": "4K"
    }
]
```

## 6. Запуск з нуля
```bash
cd lab8
docker compose up -d
bash deploy.sh        # виведе Base URL
bash test.sh
```
Якщо `aws` недоступний як команда, можна задати `AWS_CLI="python -m awscli"` (або `awslocal`-обгортку).

## 7. Висновки
Розгорнуто повний serverless-стек локально без хмарного акаунта: HTTP API на API Gateway маршрутизує запити до Lambda, яка виконує операції створення, отримання (одиничного й списку) та видалення записів у DynamoDB. Розгортання повністю відтворюване скриптом AWS CLI; той самий код і команди застосовні до реального AWS після заміни endpoint і облікових даних.
