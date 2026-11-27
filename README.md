# TaskManagerAPI

A REST API where you type a task in **plain English** – like *"Remind me to pay rent on the 1st of every month"* – and get a fully structured task back. Built with Django + Django REST Framework + Postgres.

---

## Table of Contents

1. [Features](#features)
2. [Quick Setup](#quick-setup)
3. [Environment Variables](#environment-variables)
4. [Endpoints Reference](#endpoints-reference)
   - [Create Task](#1-create-a-task)
   - [List Tasks](#2-list-tasks)
   - [Retrieve Task](#3-retrieve-one-task)
   - [Update Task](#4-update-a-task)
   - [Delete Task](#5-delete-a-task)
   - [Create from Text](#6-create-task-from-plain-english)
   - [Subtasks](#7-subtasks)
   - [Breakdown](#8-task-breakdown)
5. [Idempotency](#idempotency)
6. [Filtering, Search, Ordering, Pagination](#filtering-search-ordering-pagination)
7. [Error Response Shape](#error-response-shape)
8. [AI Parser — Swapping for an LLM](#ai-parser--swapping-for-an-llm)
9. [Testing Notes](#testing-notes)

---

## Features

| Step | What it covers |
|------|---------------|
| Task CRUD | ModelViewSet, router, Postgres |
| Validation | Consistent `{"error": {...}}` envelope on every 4xx |
| NLP creation | Rule-based parser → `parse_task_text()` swappable for LLM |
| Subtasks | FK self-reference, cascade delete, nesting guard |
| Idempotency | In-memory key store; retries never duplicate rows |
| Filtering | `?priority=high&completed=false&search=rent&ordering=-due_date&page=2` |
| Testing | 30+ automated tests; AI-generated checklist hardened |
| Docs | This README + `openapi.yaml` |

---

## Quick Setup

### 1. Clone & create virtual environment

```bash
git clone <your-repo-url>
cd TaskManagerAPI
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Start Postgres with Docker

```bash
docker run --name taskdb \
  -e POSTGRES_DB=taskmanager \
  -e POSTGRES_USER=taskuser \
  -e POSTGRES_PASSWORD=taskpass \
  -p 5432:5432 \
  -d postgres:16
```

### 3. Configure environment

```bash
cp .env.example .env
# Edit .env if you changed any Docker values above
```

### 4. Apply migrations & run

```bash
python manage.py makemigrations
python manage.py migrate
python manage.py runserver
```

The API is now live at **http://127.0.0.1:8000/api/**.

---

## Environment Variables

| Variable | Default | Notes |
|----------|---------|-------|
| `SECRET_KEY` | insecure default | **Change in production** |
| `DEBUG` | `True` | Set `False` in production |
| `DB_NAME` | `taskmanager` | |
| `DB_USER` | `taskuser` | |
| `DB_PASSWORD` | `taskpass` | |
| `DB_HOST` | `localhost` | |
| `DB_PORT` | `5432` | |
| `LLM_API_KEY` | *(empty)* | Optional; see [AI Parser](#ai-parser--swapping-for-an-llm) |

> **Never commit `.env`.** It is listed in `.gitignore`.

---

## Endpoints Reference

### 1. Create a Task

```
POST /api/tasks/
Content-Type: application/json
Idempotency-Key: (optional)
```

**Request body**
```json
{
  "title": "Buy groceries",
  "description": "Milk, eggs, bread",
  "priority": "high",
  "due_date": "2026-12-01",
  "completed": false
}
```

**Response 201**
```json
{
  "id": 1,
  "title": "Buy groceries",
  "description": "Milk, eggs, bread",
  "completed": false,
  "due_date": "2026-12-01",
  "priority": "high",
  "recurrence": "",
  "parent": null,
  "subtasks": [],
  "created_at": "2026-11-27T17:05:00Z",
  "updated_at": "2026-11-27T17:05:00Z"
}
```

**Validation error 400**
```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Validation failed",
    "details": [
      { "field": "title", "issue": "must not be empty" },
      { "field": "due_date", "issue": "Date has wrong format. Use YYYY-MM-DD." }
    ]
  }
}
```

---

### 2. List Tasks

```
GET /api/tasks/
```

Returns paginated top-level tasks (subtasks excluded from list).

**Response 200**
```json
{
  "count": 42,
  "next": "http://127.0.0.1:8000/api/tasks/?page=2",
  "previous": null,
  "results": [ { "id": 1, "title": "Buy groceries", ... } ]
}
```

---

### 3. Retrieve One Task

```
GET /api/tasks/{id}/
```

**Response 200** – single task object (includes `subtasks` array)

**Response 404**
```json
{
  "error": {
    "code": "NOT_FOUND",
    "message": "Task with id 999 does not exist.",
    "details": []
  }
}
```

---

### 4. Update a Task

```
PUT   /api/tasks/{id}/    ← full update (all fields required)
PATCH /api/tasks/{id}/    ← partial update (only send changed fields)
```

---

### 5. Delete a Task

```
DELETE /api/tasks/{id}/
```

**Response 204** – No Content. Subtasks are **cascade-deleted** automatically.

---

### 6. Create Task from Plain English

```
POST /api/tasks/from-text/
Content-Type: application/json
Idempotency-Key: (optional)
```

**Request body**
```json
{ "text": "Remind me to pay rent on the 1st of every month" }
```

**Response 201**
```json
{
  "id": 2,
  "title": "Pay rent",
  "description": "Remind me to pay rent on the 1st of every month",
  "due_date": "2026-12-01",
  "recurrence": "every month",
  "priority": "medium",
  "completed": false,
  ...
}
```

**Parser error 502** *(if the parser crashes or returns invalid data)*
```json
{
  "error": {
    "code": "PARSER_OUTPUT_INVALID",
    "message": "Natural-language parser returned invalid data.",
    "details": [{ "field": "title", "issue": "must not be empty" }]
  }
}
```

**How it works:**
1. Text is passed to `parse_task_text(text, today)` in `tasks/ai.py`.
2. The returned dict goes **through TaskSerializer validation** – same rules as a normal POST. This is the "never trust the output" rule.
3. If the parser crashes → 502. If it returns bad data → 502. Only valid data is saved.

---

### 7. Subtasks

**List subtasks**
```
GET /api/tasks/{id}/subtasks/
```

**Create one subtask**
```
POST /api/tasks/{id}/subtasks/
Content-Type: application/json
```

```json
{ "title": "Call the landlord", "priority": "high" }
```

**Response 201**
```json
{ "id": 5, "title": "Call the landlord", "parent": 2, ... }
```

**Guard: a subtask cannot have subtasks**

Sending `POST /api/tasks/5/subtasks/` when task 5 is itself a subtask:
```json
{
  "error": {
    "code": "SUBTASK_NESTING",
    "message": "A subtask cannot have its own subtasks.",
    "details": [{ "field": "parent", "issue": "task is itself a subtask" }]
  }
}
```

---

### 8. Task Breakdown

Automatically split a task into subtasks.

```
POST /api/tasks/{id}/breakdown/
Idempotency-Key: (optional)
```

**Response 201**
```json
[
  { "id": 6, "title": "Gather data",       "parent": 2, ... },
  { "id": 7, "title": "Analyse findings",  "parent": 2, ... },
  { "id": 8, "title": "Write first draft", "parent": 2, ... }
]
```

Rules:
- If the title contains `" and "` or commas → split on those.
- Keywords like `report`, `project`, `meeting`, `event` → use a template.
- Otherwise → generic `Prepare / Execute / Review`.
- If **any** generated subtask fails validation → **nothing is saved**, 400 is returned.

---

## Idempotency

Send `Idempotency-Key: <uuid>` on `POST /api/tasks/`, `POST /api/tasks/from-text/`, and `POST /api/tasks/{id}/breakdown/`.

| Scenario | Result |
|----------|--------|
| Same key + same body (first time) | Processed normally, response cached |
| Same key + same body (retry) | Cached response returned, **no new DB row** |
| Same key + **different** body | **422** `IDEMPOTENCY_CONFLICT` |
| No key | Processed normally, no deduplication |

**Prove it:** send the same request twice with the same key, then check your DB client – only one row exists.

---

## Filtering, Search, Ordering, Pagination

All work together in one request:

```
GET /api/tasks/?priority=high&completed=false&search=rent&ordering=-due_date&page=2
```

| Parameter | Example | Effect |
|-----------|---------|--------|
| `priority` | `?priority=high` | Exact match |
| `completed` | `?completed=false` | Boolean filter |
| `due_date` | `?due_date=2026-12-01` | Exact date |
| `due_date_after` | `?due_date_after=2026-11-01` | >= date |
| `due_date_before` | `?due_date_before=2026-12-31` | <= date |
| `search` | `?search=groceries` | Full-text in title + description |
| `ordering` | `?ordering=-due_date` | Prefix `-` for descending |
| `page` | `?page=2` | Page number (10 items/page default) |

---

## Error Response Shape

**Every** 4xx and 5xx response from this API uses exactly this shape:

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Validation failed",
    "details": [
      { "field": "title", "issue": "must not be empty" }
    ]
  }
}
```

| Field | Type | Notes |
|-------|------|-------|
| `code` | string | Machine-readable constant |
| `message` | string | Human summary |
| `details` | array | Zero or more `{field, issue}` objects |

---

## AI Parser — Swapping for an LLM

The natural-language endpoint calls exactly one function:

```python
# tasks/ai.py
def parse_task_text(text: str, today: datetime.date) -> dict:
    """
    Parameters
    ----------
    text  : str            Raw user input
    today : datetime.date  Caller-supplied "today" (keeps tests deterministic)

    Returns
    -------
    dict with keys:
        title      : str         Non-empty task title
        description: str         Original text preserved as description
        due_date   : str | None  "YYYY-MM-DD" or None
        recurrence : str         e.g. "every month" or ""

    Contract
    --------
    - Never raises for bad text; always returns a dict.
    - May raise only for unexpected bugs → caller returns HTTP 502.
    - Returned data is ALWAYS re-validated by TaskSerializer before saving.
    """
```

**To plug in an LLM**, replace just the body of `parse_task_text` while keeping the same signature and return contract. Read `LLM_API_KEY` from `django.conf.settings.LLM_API_KEY`. If the key is missing, raise an exception → the view returns 503.

---

## Testing Notes

### Running the tests

```bash
python manage.py test tasks
```

### What the AI-generated checklist missed (and what I fixed)

| Gap | Fix |
|-----|-----|
| Did not test same Idempotency-Key with **different** body | Added `test_same_key_different_body_returns_422` |
| Did not test parser returning empty title without crashing | Added mock-based `test_from_text_parser_returns_empty_title_gives_502` |
| Did not check that subtask **of a subtask** is rejected on /breakdown/ | Added `test_breakdown_subtask_returns_400` |
| Did not test cascade delete | Added `test_delete_cascades_subtasks` |
| Did not combine all query params in one request | Added `test_all_query_params_together` |
| Did not test 404 on /breakdown/ with unknown id | Added `test_breakdown_nonexistent_task_returns_404` |
| Did not test blank subtask title | Added `test_subtask_blank_title_rejected` |

### Simulating bad parser output (without an LLM)

```python
# In tasks/tests.py – already included
with patch("tasks.views.parse_task_text") as mock_parse:
    mock_parse.return_value = {"title": "", "description": "d", "due_date": None, "recurrence": ""}
    resp = self.client.post("/api/tasks/from-text/", {"text": "Bad"}, format="json")
assert resp.status_code == 502          # parser output invalid
assert Task.objects.count() == 0        # nothing saved
```
