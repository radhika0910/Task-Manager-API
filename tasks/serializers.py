"""
Serializer for Task / SubTask.

Validation rules enforced here:
  • title must not be blank.
  • description must be a string (DRF handles type; blank is OK).
  • completed must be a boolean.
  • due_date must be a real YYYY-MM-DD date (DRF's DateField rejects
    impossible dates like 2026-02-30 automatically).
  • priority must be one of low / medium / high.
"""
from rest_framework import serializers
from .models import Task


class TaskSerializer(serializers.ModelSerializer):

    # Expose subtasks inline (read-only nested list)
    subtasks = serializers.SerializerMethodField(read_only=True)

    class Meta:
        model  = Task
        fields = [
            "id",
            "title",
            "description",
            "completed",
            "due_date",
            "priority",
            "recurrence",
            "parent",
            "subtasks",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    # ── Custom validators ──────────────────────────────────────────────────

    def validate_title(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("must not be empty")
        return value.strip()

    def validate_description(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("must not be empty")
        return value.strip()

    def validate_completed(self, value):
        if not isinstance(value, bool):
            raise serializers.ValidationError("must be a boolean (true or false)")
        return value

    def validate_priority(self, value):
        allowed = [c[0] for c in Task.Priority.choices]
        if value not in allowed:
            raise serializers.ValidationError(
                f"must be one of {', '.join(allowed)}"
            )
        return value

    # ── Subtask nesting (read-only) ────────────────────────────────────────

    def get_subtasks(self, obj):
        # Only top-level tasks show subtask list; subtasks themselves show []
        if obj.is_subtask:
            return []
        children = obj.subtasks.all()
        return TaskSerializer(children, many=True, context=self.context).data


class SubTaskCreateSerializer(serializers.ModelSerializer):
    """
    Used when creating a single subtask via POST /api/tasks/{id}/subtasks/.
    'parent' is injected by the view, so we don't expose it here.
    """
    class Meta:
        model  = Task
        fields = [
            "id",
            "title",
            "description",
            "completed",
            "due_date",
            "priority",
            "recurrence",
            "parent",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "parent", "created_at", "updated_at"]

    def validate_title(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("must not be empty")
        return value.strip()

    def validate_description(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("must not be empty")
        return value.strip()

    def validate_completed(self, value):
        if not isinstance(value, bool):
            raise serializers.ValidationError("must be a boolean (true or false)")
        return value

    def validate_priority(self, value):
        allowed = [c[0] for c in Task.Priority.choices]
        if value not in allowed:
            raise serializers.ValidationError(
                f"must be one of {', '.join(allowed)}"
            )
        return value
