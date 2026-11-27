"""
Task and SubTask models.

Task
  - title        : short summary (required)
  - description  : longer explanation (optional, blank allowed)
  - completed    : boolean, default False
  - due_date     : optional calendar date
  - priority     : low / medium / high  (default medium)
  - recurrence   : optional freeform string, e.g. "every month"
  - created_at   : auto timestamp
  - updated_at   : auto timestamp
  - parent       : FK to self – when set, this task is a subtask
                   CASCADE delete means removing the parent removes all children.
"""
from django.db import models


class Task(models.Model):

    class Priority(models.TextChoices):
        LOW    = "low",    "Low"
        MEDIUM = "medium", "Medium"
        HIGH   = "high",   "High"

    title       = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    completed   = models.BooleanField(default=False)
    due_date    = models.DateField(null=True, blank=True)
    priority    = models.CharField(
        max_length=10,
        choices=Priority.choices,
        default=Priority.MEDIUM,
    )
    recurrence  = models.CharField(max_length=100, blank=True, default="")

    # Self-referencing FK: a task whose parent is set is a subtask.
    # related_name="subtasks" lets us do task.subtasks.all()
    parent      = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="subtasks",
    )

    created_at  = models.DateTimeField(auto_now_add=True)
    updated_at  = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        prefix = "[subtask] " if self.parent_id else ""
        return f"{prefix}{self.title}"

    @property
    def is_subtask(self):
        """True when this task has a parent (i.e. it is itself a subtask)."""
        return self.parent_id is not None
