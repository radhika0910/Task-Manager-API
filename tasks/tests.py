"""
tasks/tests.py  –  Automated test suite.

Run with:  python manage.py test tasks

Tests cover:
  - Task CRUD (create, list, retrieve, update, delete)
  - Validation rules (blank title/description, bad date, bad priority, bad completed)
  - 404 handling
  - Natural-language from-text endpoint
  - Subtasks (create, list, nesting guard)
  - Breakdown action
  - Idempotency (same key+body → same response; same key+diff body → 422)
  - Filtering, search, ordering, pagination, and /api/tasks/priority/{level}/
"""
import datetime
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from .models import Task


# ── Helpers ────────────────────────────────────────────────────────────────────

def make_task(**kwargs):
    defaults = {
        "title": "Test Task",
        "description": "Default test description",
        "priority": "medium",
    }
    defaults.update(kwargs)
    return Task.objects.create(**defaults)


class BaseTestCase(TestCase):
    def setUp(self):
        self.client = APIClient()


# ── 1. Basic CRUD ──────────────────────────────────────────────────────────────

class TaskCRUDTests(BaseTestCase):

    def test_create_task_success(self):
        resp = self.client.post(
            "/api/tasks/",
            {"title": "Buy groceries", "description": "Milk and eggs", "priority": "low"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.data["title"], "Buy groceries")

    def test_list_tasks(self):
        make_task(title="Task A")
        make_task(title="Task B")
        resp = self.client.get("/api/tasks/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("results", resp.data)
        self.assertGreaterEqual(len(resp.data["results"]), 2)

    def test_retrieve_task(self):
        task = make_task(title="Specific task")
        resp = self.client.get(f"/api/tasks/{task.id}/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["title"], "Specific task")

    def test_retrieve_nonexistent_task_returns_404(self):
        resp = self.client.get("/api/tasks/99999/")
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.data["error"]["code"], "NOT_FOUND")

    def test_update_task(self):
        task = make_task(title="Old title")
        resp = self.client.put(
            f"/api/tasks/{task.id}/",
            {"title": "New title", "description": "Updated description", "priority": "high"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["title"], "New title")

    def test_partial_update_task(self):
        task = make_task(title="Partial update task")
        resp = self.client.patch(f"/api/tasks/{task.id}/", {"completed": True}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["completed"])

    def test_delete_task(self):
        task = make_task(title="Delete me")
        resp = self.client.delete(f"/api/tasks/{task.id}/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(Task.objects.filter(pk=task.id).exists())

    def test_delete_cascades_subtasks(self):
        parent = make_task(title="Parent")
        Task.objects.create(title="Child", description="Child desc", parent=parent, priority="low")
        parent.delete()
        self.assertEqual(Task.objects.filter(title="Child").count(), 0)


# ── 2. Validation ──────────────────────────────────────────────────────────────

class ValidationTests(BaseTestCase):

    def test_blank_title_rejected(self):
        resp = self.client.post("/api/tasks/", {"title": "  ", "description": "Valid desc"}, format="json")
        self.assertEqual(resp.status_code, 400)
        err = resp.data["error"]
        self.assertEqual(err["code"], "VALIDATION_ERROR")
        self.assertIn("title", [d["field"] for d in err["details"]])

    def test_empty_title_rejected(self):
        resp = self.client.post("/api/tasks/", {"title": "", "description": "Valid desc"}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_blank_description_rejected(self):
        resp = self.client.post("/api/tasks/", {"title": "Valid title", "description": "   "}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("description", [d["field"] for d in resp.data["error"]["details"]])

    def test_missing_description_rejected(self):
        resp = self.client.post("/api/tasks/", {"title": "Valid title"}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("description", [d["field"] for d in resp.data["error"]["details"]])

    def test_invalid_priority_rejected(self):
        resp = self.client.post(
            "/api/tasks/",
            {"title": "Task", "description": "Desc", "priority": "urgent"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("priority", [d["field"] for d in resp.data["error"]["details"]])

    def test_invalid_due_date_rejected(self):
        resp = self.client.post(
            "/api/tasks/",
            {"title": "Task", "description": "Desc", "due_date": "2026-02-30"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_valid_due_date_accepted(self):
        resp = self.client.post(
            "/api/tasks/",
            {"title": "Task", "description": "Desc", "due_date": "2026-12-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201)

    def test_error_shape_always_consistent(self):
        resp = self.client.post("/api/tasks/", {"title": "", "description": ""}, format="json")
        err = resp.data["error"]
        for key in ("code", "message", "details"):
            self.assertIn(key, err)
        self.assertIsInstance(err["details"], list)


# ── 3. from-text endpoint ──────────────────────────────────────────────────────

class FromTextTests(BaseTestCase):

    def test_from_text_happy_path(self):
        resp = self.client.post("/api/tasks/from-text/", {"text": "Remind me to pay rent tomorrow"}, format="json")
        self.assertEqual(resp.status_code, 201)
        self.assertNotEqual(resp.data.get("title", ""), "")

    def test_from_text_with_recurrence(self):
        resp = self.client.post("/api/tasks/from-text/", {"text": "Pay rent on the 1st of every month"}, format="json")
        self.assertEqual(resp.status_code, 201)
        self.assertNotEqual(resp.data.get("recurrence", ""), "")

    def test_from_text_empty_text_returns_400(self):
        resp = self.client.post("/api/tasks/from-text/", {"text": ""}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_from_text_missing_text_returns_400(self):
        resp = self.client.post("/api/tasks/from-text/", {}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_from_text_parser_returns_empty_title_gives_502(self):
        """Simulate bad parser output – nothing should be saved."""
        count_before = Task.objects.count()
        with patch("tasks.views.parse_task_text") as mock_parse:
            mock_parse.return_value = {"title": "", "description": "d", "due_date": None, "recurrence": ""}
            resp = self.client.post("/api/tasks/from-text/", {"text": "Bad"}, format="json")
        self.assertEqual(resp.status_code, 502)
        self.assertEqual(Task.objects.count(), count_before)

    def test_from_text_parser_raises_exception_gives_502(self):
        with patch("tasks.views.parse_task_text", side_effect=RuntimeError("boom")):
            resp = self.client.post("/api/tasks/from-text/", {"text": "Trigger error"}, format="json")
        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.data["error"]["code"], "PARSER_ERROR")


# ── 4. Subtasks ────────────────────────────────────────────────────────────────

class SubtaskTests(BaseTestCase):

    def test_create_subtask(self):
        parent = make_task(title="Parent task")
        resp = self.client.post(
            f"/api/tasks/{parent.id}/subtasks/",
            {"title": "Child task", "description": "Child desc", "priority": "low"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(Task.objects.filter(parent=parent).count(), 1)

    def test_list_subtasks(self):
        parent = make_task(title="Parent")
        Task.objects.create(title="Child 1", description="Desc 1", parent=parent, priority="low")
        Task.objects.create(title="Child 2", description="Desc 2", parent=parent, priority="high")
        resp = self.client.get(f"/api/tasks/{parent.id}/subtasks/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 2)

    def test_subtask_cannot_have_subtasks(self):
        parent = make_task(title="Parent")
        child  = Task.objects.create(title="Child", description="Desc", parent=parent, priority="low")
        resp = self.client.post(
            f"/api/tasks/{child.id}/subtasks/",
            {"title": "Grandchild", "description": "Desc", "priority": "low"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["error"]["code"], "SUBTASK_NESTING")

    def test_subtask_blank_title_rejected(self):
        parent = make_task(title="Parent")
        resp = self.client.post(
            f"/api/tasks/{parent.id}/subtasks/",
            {"title": "", "description": "Desc", "priority": "low"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)


# ── 5. Breakdown ───────────────────────────────────────────────────────────────

class BreakdownTests(BaseTestCase):

    def test_breakdown_top_level_task(self):
        task = make_task(title="Write a report")
        resp = self.client.post(f"/api/tasks/{task.id}/breakdown/")
        self.assertEqual(resp.status_code, 201)
        self.assertGreater(len(resp.data), 0)
        self.assertEqual(Task.objects.filter(parent=task).count(), len(resp.data))

    def test_breakdown_on_and_split(self):
        task = make_task(title="Buy milk and bread")
        resp = self.client.post(f"/api/tasks/{task.id}/breakdown/")
        self.assertEqual(resp.status_code, 201)
        titles = [s["title"] for s in resp.data]
        self.assertIn("Buy milk", titles)

    def test_breakdown_subtask_returns_400(self):
        parent = make_task(title="Parent")
        child  = Task.objects.create(title="Child", description="Desc", parent=parent, priority="low")
        resp = self.client.post(f"/api/tasks/{child.id}/breakdown/")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["error"]["code"], "SUBTASK_NESTING")

    def test_breakdown_nonexistent_task_returns_404(self):
        resp = self.client.post("/api/tasks/99999/breakdown/")
        self.assertEqual(resp.status_code, 404)


# ── 6. Idempotency ─────────────────────────────────────────────────────────────

class IdempotencyTests(BaseTestCase):

    def setUp(self):
        super().setUp()
        import tasks.idempotency as idem
        idem._store.clear()

    def test_same_key_same_body_no_duplicate(self):
        data    = {"title": "Idempotent task", "description": "Desc", "priority": "low"}
        headers = {"HTTP_IDEMPOTENCY_KEY": "test-key-001"}
        resp1 = self.client.post("/api/tasks/", data, format="json", **headers)
        resp2 = self.client.post("/api/tasks/", data, format="json", **headers)
        self.assertEqual(resp1.status_code, 201)
        self.assertEqual(resp2.status_code, 201)
        self.assertEqual(Task.objects.filter(title="Idempotent task").count(), 1)
        self.assertEqual(resp1.data["id"], resp2.data["id"])

    def test_same_key_different_body_returns_422(self):
        headers = {"HTTP_IDEMPOTENCY_KEY": "test-key-002"}
        self.client.post("/api/tasks/", {"title": "First body", "description": "Desc", "priority": "low"}, format="json", **headers)
        resp2 = self.client.post("/api/tasks/", {"title": "Different body", "description": "Desc", "priority": "high"}, format="json", **headers)
        self.assertEqual(resp2.status_code, 422)
        self.assertEqual(resp2.data["error"]["code"], "IDEMPOTENCY_CONFLICT")

    def test_no_key_allows_duplicates(self):
        data = {"title": "No key task", "description": "Desc", "priority": "low"}
        self.client.post("/api/tasks/", data, format="json")
        self.client.post("/api/tasks/", data, format="json")
        self.assertEqual(Task.objects.filter(title="No key task").count(), 2)


# ── 7. Filtering, search, ordering, pagination & priority endpoint ─────────────

class FilteringTests(BaseTestCase):

    def setUp(self):
        super().setUp()
        Task.objects.create(title="High priority task", description="Desc", priority="high", completed=False)
        Task.objects.create(title="Low priority task", description="Desc", priority="low", completed=True)
        Task.objects.create(
            title="Medium task search me",
            description="Desc",
            priority="medium",
            completed=False,
            due_date=datetime.date(2026, 12, 1),
        )

    def test_filter_by_priority(self):
        resp = self.client.get("/api/tasks/?priority=high")
        self.assertEqual(resp.status_code, 200)
        for task in resp.data["results"]:
            self.assertEqual(task["priority"], "high")

    def test_priority_endpoint_valid(self):
        resp = self.client.get("/api/tasks/priority/high/")
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(len(resp.data["results"]), 1)
        for task in resp.data["results"]:
            self.assertEqual(task["priority"], "high")

    def test_priority_endpoint_invalid_returns_400(self):
        resp = self.client.get("/api/tasks/priority/urgent/")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["error"]["code"], "VALIDATION_ERROR")

    def test_filter_by_completed(self):
        resp = self.client.get("/api/tasks/?completed=true")
        self.assertEqual(resp.status_code, 200)
        for task in resp.data["results"]:
            self.assertTrue(task["completed"])

    def test_search(self):
        resp = self.client.get("/api/tasks/?search=search+me")
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(len(resp.data["results"]), 1)

    def test_ordering_by_due_date(self):
        resp = self.client.get("/api/tasks/?ordering=due_date")
        self.assertEqual(resp.status_code, 200)

    def test_pagination(self):
        resp = self.client.get("/api/tasks/?page=1")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("count", resp.data)
        self.assertIn("results", resp.data)

    def test_all_query_params_together(self):
        resp = self.client.get("/api/tasks/?priority=medium&completed=false&search=task&ordering=-created_at&page=1")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("results", resp.data)
