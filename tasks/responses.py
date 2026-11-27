"""
tasks/responses.py  –  Helpers for consistent error and success responses.

Every error response uses exactly this JSON shape:
{
    "error": {
        "code":    "SOME_CODE",
        "message": "Human-readable summary",
        "details": [{"field": "title", "issue": "must not be empty"}]
    }
}

Usage
-----
from .responses import error_response, serializer_error_response

# 400 from serializer errors:
return serializer_error_response(serializer.errors)

# 404:
return error_response("NOT_FOUND", "Task not found", status=404)

# 502 from parser:
return error_response("PARSER_ERROR", "Natural-language parser failed",
                       details=[{"field": "text", "issue": str(e)}], status=502)
"""
from rest_framework.response import Response
from rest_framework import status as http_status


def error_response(
    code: str,
    message: str,
    details: list | None = None,
    status: int = http_status.HTTP_400_BAD_REQUEST,
) -> Response:
    """
    Return a DRF Response with the standard error envelope.

    Parameters
    ----------
    code    : str   Machine-readable error code (e.g. "VALIDATION_ERROR")
    message : str   Human-readable summary
    details : list  Optional list of {"field": str, "issue": str} dicts
    status  : int   HTTP status code
    """
    return Response(
        {
            "error": {
                "code":    str(code),
                "message": str(message),
                "details": details or [],
            }
        },
        status=status,
    )


def serializer_error_response(errors: dict) -> Response:
    """
    Convert a serializer's .errors dict into the standard error shape.

    DRF serializer errors look like:
        {"title": ["must not be empty"], "due_date": ["Date has wrong format."]}

    We flatten them to:
        [{"field": "title", "issue": "must not be empty"}, ...]
    """
    details = []
    for field, messages in errors.items():
        # messages may be a list of strings or ErrorDetail objects
        if isinstance(messages, list):
            for msg in messages:
                details.append({"field": field, "issue": str(msg)})
        elif isinstance(messages, dict):
            # Nested errors (e.g. from nested serializers)
            for subfield, submsgs in messages.items():
                for msg in (submsgs if isinstance(submsgs, list) else [submsgs]):
                    details.append({"field": f"{field}.{subfield}", "issue": str(msg)})
        else:
            details.append({"field": field, "issue": str(messages)})

    return error_response(
        code="VALIDATION_ERROR",
        message="Validation failed",
        details=details,
        status=400,
    )
