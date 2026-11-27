"""
tasks/views.py  –  All API view logic.

Endpoints provided by TaskViewSet (via DefaultRouter at /api/tasks/):
  GET    /api/tasks/                 – list tasks (filtered, searched, ordered, paginated)
  POST   /api/tasks/                 – create a task (Idempotency-Key supported)
  GET    /api/tasks/{id}/            – retrieve one task
  PUT    /api/tasks/{id}/            – full update
  PATCH  /api/tasks/{id}/            – partial update
  DELETE /api/tasks/{id}/            – delete task (cascades to subtasks)

Custom actions:
  POST   /api/tasks/from-text/            – create task from plain-English text
  GET    /api/tasks/{id}/subtasks/        – list subtasks
  POST   /api/tasks/{id}/subtasks/        – add one subtask
  POST   /api/tasks/{id}/breakdown/       – auto-generate subtasks (Idempotency-Key)
"""
import datetime

import django_filters
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from .ai import break_down_task, parse_task_text
from .idempotency import check_idempotency, store_response
from .models import Task
from .responses import error_response, serializer_error_response
from .serializers import SubTaskCreateSerializer, TaskSerializer


# ── FilterSet ──────────────────────────────────────────────────────────────────

class TaskFilter(django_filters.FilterSet):
    """
    Allows filtering like:
        ?completed=true
        ?priority=high
        ?due_date=2026-12-01
        ?due_date_after=2026-11-01&due_date_before=2026-12-31
    """
    due_date_after  = django_filters.DateFilter(field_name="due_date", lookup_expr="gte")
    due_date_before = django_filters.DateFilter(field_name="due_date", lookup_expr="lte")

    class Meta:
        model  = Task
        fields = ["completed", "priority", "due_date", "parent"]


# ── ViewSet ────────────────────────────────────────────────────────────────────

class TaskViewSet(viewsets.ModelViewSet):
    """
    Full CRUD for Tasks plus custom actions for NLP creation, subtasks,
    and task breakdown.
    """
    serializer_class   = TaskSerializer
    filter_backends    = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_class    = TaskFilter
    search_fields      = ["title", "description"]
    ordering_fields    = ["created_at", "due_date", "priority"]
    ordering           = ["-created_at"]

    def get_queryset(self):
        """Return only top-level tasks; subtasks come via /subtasks/."""
        return Task.objects.filter(parent__isnull=True).prefetch_related("subtasks")

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _get_task_or_404(self, pk):
        """Return (task, None) or (None, error_response)."""
        try:
            return Task.objects.get(pk=pk), None
        except Task.DoesNotExist:
            return None, error_response(
                "NOT_FOUND",
                f"Task with id {pk} does not exist.",
                status=status.HTTP_404_NOT_FOUND,
            )

    # ── Standard CRUD overrides ────────────────────────────────────────────────

    def retrieve(self, request, *args, **kwargs):
        task, err = self._get_task_or_404(kwargs["pk"])
        if err:
            return err
        serializer = self.get_serializer(task)
        return Response(serializer.data)

    def create(self, request, *args, **kwargs):
        idem_key, cached = check_idempotency(request)
        if cached is not None:
            return cached

        serializer = TaskSerializer(data=request.data)
        if not serializer.is_valid():
            return serializer_error_response(serializer.errors)

        task = serializer.save()
        response = Response(
            TaskSerializer(task).data,
            status=status.HTTP_201_CREATED,
        )
        store_response(idem_key, response)
        return response

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        task, err = self._get_task_or_404(kwargs["pk"])
        if err:
            return err

        serializer = TaskSerializer(task, data=request.data, partial=partial)
        if not serializer.is_valid():
            return serializer_error_response(serializer.errors)

        task = serializer.save()
        return Response(TaskSerializer(task).data)

    def partial_update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        task, err = self._get_task_or_404(kwargs["pk"])
        if err:
            return err
        task.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    # ── GET /api/tasks/priority/{level}/ ───────────────────────────────────────

    @action(detail=False, methods=["get"], url_path=r"priority/(?P<level>[^/.]+)")
    def by_priority(self, request, level=None):
        """
        Return tasks matching the given priority level (low, medium, high).
        Returns 400 in the standard error shape for invalid levels.
        """
        allowed = [c[0] for c in Task.Priority.choices]
        if level not in allowed:
            return error_response(
                "VALIDATION_ERROR",
                "Validation failed",
                details=[{"field": "level", "issue": f"must be one of {', '.join(allowed)}"}],
                status=status.HTTP_400_BAD_REQUEST,
            )

        queryset = self.filter_queryset(self.get_queryset().filter(priority=level))
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    # ── POST /api/tasks/from-text/ ─────────────────────────────────────────────

    @action(detail=False, methods=["post"], url_path="from-text")
    def from_text(self, request):
        """
        Accept {"text": "Remind me to pay rent on the 1st of every month"}
        and create a Task by passing the parsed data through TaskSerializer.
        Idempotency-Key header is supported.
        """
        idem_key, cached = check_idempotency(request)
        if cached is not None:
            return cached

        text = request.data.get("text", "")
        if not text or not str(text).strip():
            return error_response(
                "VALIDATION_ERROR",
                "Validation failed",
                details=[{"field": "text", "issue": "must not be empty"}],
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            parsed = parse_task_text(str(text), today=datetime.date.today())
        except Exception as exc:
            return error_response(
                "PARSER_ERROR",
                "Natural-language parser raised an unexpected error.",
                details=[{"field": "text", "issue": str(exc)}],
                status=status.HTTP_502_BAD_GATEWAY,
            )

        # "Never trust the output" – validate parsed dict just like user input
        serializer = TaskSerializer(data=parsed)
        if not serializer.is_valid():
            return error_response(
                "PARSER_OUTPUT_INVALID",
                "Natural-language parser returned invalid data.",
                details=[
                    {"field": f, "issue": str(msgs[0]) if msgs else ""}
                    for f, msgs in serializer.errors.items()
                ],
                status=status.HTTP_502_BAD_GATEWAY,
            )

        task = serializer.save()
        response = Response(
            TaskSerializer(task).data,
            status=status.HTTP_201_CREATED,
        )
        store_response(idem_key, response)
        return response

    # ── GET/POST /api/tasks/{id}/subtasks/ ─────────────────────────────────────

    @action(detail=True, methods=["get", "post"], url_path="subtasks")
    def subtasks(self, request, pk=None):
        task, err = self._get_task_or_404(pk)
        if err:
            return err

        if task.is_subtask:
            return error_response(
                "SUBTASK_NESTING",
                "A subtask cannot have its own subtasks.",
                details=[{"field": "parent", "issue": "task is itself a subtask"}],
                status=status.HTTP_400_BAD_REQUEST,
            )

        if request.method == "GET":
            children = task.subtasks.all()
            serializer = SubTaskCreateSerializer(children, many=True)
            return Response(serializer.data)

        # POST – create one subtask
        serializer = SubTaskCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return serializer_error_response(serializer.errors)

        subtask = serializer.save(parent=task)
        return Response(
            SubTaskCreateSerializer(subtask).data,
            status=status.HTTP_201_CREATED,
        )

    # ── POST /api/tasks/{id}/breakdown/ ───────────────────────────────────────

    @action(detail=True, methods=["post"], url_path="breakdown")
    def breakdown(self, request, pk=None):
        """
        Auto-generate subtasks for a task using break_down_task().
        All subtasks are validated first; if any fail, none are saved.
        Idempotency-Key is supported.
        """
        idem_key, cached = check_idempotency(request)
        if cached is not None:
            return cached

        task, err = self._get_task_or_404(pk)
        if err:
            return err

        if task.is_subtask:
            return error_response(
                "SUBTASK_NESTING",
                "A subtask cannot be broken down.",
                details=[{"field": "parent", "issue": "task is itself a subtask"}],
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            subtask_dicts = break_down_task(task)
        except ValueError as exc:
            return error_response(
                "BREAKDOWN_ERROR",
                str(exc),
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as exc:
            return error_response(
                "BREAKDOWN_ERROR",
                "Task breakdown raised an unexpected error.",
                details=[{"field": "__all__", "issue": str(exc)}],
                status=status.HTTP_502_BAD_GATEWAY,
            )

        # Validate ALL subtasks first; save NONE if any fail
        serializers_list = []
        all_errors = []
        for i, item in enumerate(subtask_dicts):
            ser = SubTaskCreateSerializer(data=item)
            if ser.is_valid():
                serializers_list.append(ser)
            else:
                for field, msgs in ser.errors.items():
                    for msg in (msgs if isinstance(msgs, list) else [msgs]):
                        all_errors.append({
                            "field": f"subtasks[{i}].{field}",
                            "issue": str(msg),
                        })

        if all_errors:
            return error_response(
                "VALIDATION_ERROR",
                "One or more generated subtasks failed validation. Nothing was saved.",
                details=all_errors,
                status=status.HTTP_400_BAD_REQUEST,
            )

        created = [ser.save(parent=task) for ser in serializers_list]
        response = Response(
            SubTaskCreateSerializer(created, many=True).data,
            status=status.HTTP_201_CREATED,
        )
        store_response(idem_key, response)
        return response
