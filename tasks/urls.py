"""
tasks/urls.py  –  Register TaskViewSet with a DefaultRouter.

Resulting URL patterns:
  /api/tasks/                     – list, create
  /api/tasks/{id}/                – retrieve, update, partial_update, destroy
  /api/tasks/from-text/           – from_text action
  /api/tasks/{id}/subtasks/       – subtasks action (list + create)
  /api/tasks/{id}/breakdown/      – breakdown action
"""
from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import TaskViewSet

router = DefaultRouter()
router.register(r"tasks", TaskViewSet, basename="task")

urlpatterns = [
    path("", include(router.urls)),
]
