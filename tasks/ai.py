"""
tasks/ai.py  –  Natural-language task parser and task breakdown helper.

Public interface
----------------

parse_task_text(text: str, today: datetime.date) -> dict
    Parses a plain-English task description and returns a dictionary that
    is suitable for passing directly into TaskSerializer as input data.

    Returned keys (all required by the brief):
        title      (str)
        description (str)
        due_date   (str | None)  – "YYYY-MM-DD" or None
        recurrence (str)         – "" when not recurring

    The function NEVER raises for bad text; it always returns a dict.
    When something genuinely unexpected happens (bug), it raises an
    exception so the caller can return HTTP 502.

    To swap in an LLM later, replace just this function.  Its signature
    and return contract must stay the same.

break_down_task(task) -> list[dict]
    Given a Task instance, returns a list of subtask dicts.
    Each dict contains at minimum: title, description, priority.
    Raises ValueError for tasks that cannot be broken down.
"""

import re
import datetime


# ── Helpers ────────────────────────────────────────────────────────────────────

_ORDINAL_RE = re.compile(r"\b(\d{1,2})(st|nd|rd|th)\b", re.IGNORECASE)

_MONTH_MAP = {
    "january": 1, "february": 2, "march": 3,     "april": 4,
    "may": 5,     "june": 6,     "july": 7,       "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4,
    "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

_WEEKDAY_MAP = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
}

# ── Recurrence detection ───────────────────────────────────────────────────────

def _detect_recurrence(text: str) -> str:
    """
    Returns a human-readable recurrence string or "" if none detected.
    Handles phrases like:
        "every day", "daily", "every week", "weekly",
        "every month", "monthly", "every year", "annually",
        "every Monday", "every 1st", "every 15th"
    """
    low = text.lower()

    if re.search(r"\bevery\s+day\b|\bdaily\b", low):
        return "daily"
    if re.search(r"\bevery\s+week\b|\bweekly\b", low):
        return "weekly"
    if re.search(r"\bevery\s+month\b|\bmonthly\b", low):
        return "every month"
    if re.search(r"\bevery\s+year\b|\byearly\b|\bannually\b", low):
        return "annually"

    # "every Monday", "every Tuesday", …
    for day_name in _WEEKDAY_MAP:
        if re.search(rf"\bevery\s+{day_name}\b", low):
            return f"every {day_name.capitalize()}"

    # "every 1st", "every 15th", …
    m = re.search(r"\bevery\s+(\d{1,2})(st|nd|rd|th)\b", low)
    if m:
        return f"every {m.group(1)}{m.group(2)}"

    return ""


# ── Date extraction ────────────────────────────────────────────────────────────

def _extract_due_date(text: str, today: datetime.date) -> str | None:
    """
    Tries to find a date reference in *text* and returns "YYYY-MM-DD" or None.

    Handled patterns (in priority order):
        - "today"
        - "tomorrow"
        - "next week"       (+7 days)
        - "next month"      (same day, +1 month)
        - "next Monday" etc.
        - "on the 5th"  / "on the 1st of every month" → current/next month
        - "15 December" / "December 15"
        - ISO date "2026-12-01"
    """
    low = text.lower()

    # Explicit ISO date
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", low)
    if m:
        try:
            d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return d.isoformat()
        except ValueError:
            pass

    if "today" in low:
        return today.isoformat()

    if "tomorrow" in low:
        return (today + datetime.timedelta(days=1)).isoformat()

    if "next week" in low:
        return (today + datetime.timedelta(days=7)).isoformat()

    if "next month" in low:
        month = today.month + 1
        year  = today.year + (1 if month > 12 else 0)
        month = month if month <= 12 else month - 12
        import calendar
        day = min(today.day, calendar.monthrange(year, month)[1])
        return datetime.date(year, month, day).isoformat()

    # "next Monday" etc.
    for day_name, weekday_num in _WEEKDAY_MAP.items():
        if re.search(rf"\bnext\s+{day_name}\b", low):
            days_ahead = (weekday_num - today.weekday() + 7) % 7
            if days_ahead == 0:
                days_ahead = 7
            return (today + datetime.timedelta(days=days_ahead)).isoformat()

    # Ordinal day: "on the 1st", "on the 15th", "every 1st"
    m = _ORDINAL_RE.search(low)
    if m:
        day = int(m.group(1))
        import calendar
        # Use current month if that day hasn't passed, otherwise next month
        if day >= today.day:
            year, month = today.year, today.month
        else:
            month = today.month + 1
            year  = today.year + (1 if month > 12 else 0)
            month = month if month <= 12 else month - 12
        try:
            max_day = calendar.monthrange(year, month)[1]
            day     = min(day, max_day)
            return datetime.date(year, month, day).isoformat()
        except ValueError:
            pass

    # "15 December" or "December 15"
    for month_name, month_num in _MONTH_MAP.items():
        # "15 december" or "december 15"
        m = re.search(
            rf"\b(\d{{1,2}})\s+{month_name}\b|\b{month_name}\s+(\d{{1,2}})\b",
            low,
        )
        if m:
            day = int(m.group(1) or m.group(2))
            year = today.year
            try:
                d = datetime.date(year, month_num, day)
                if d < today:
                    d = datetime.date(year + 1, month_num, day)
                return d.isoformat()
            except ValueError:
                pass

    return None


# ── Title extraction ────────────────────────────────────────────────────────────

_DATE_NOISE = re.compile(
    r"\b(tomorrow|today|next\s+\w+|on\s+the\s+\d{1,2}(st|nd|rd|th)|"
    r"every\s+\w+|daily|weekly|monthly|annually|yearly|\d{4}-\d{2}-\d{2}|"
    r"\d{1,2}(st|nd|rd|th)\s+of\s+\w+|remind\s+(me\s+)?to|"
    r"please|could\s+you|can\s+you)\b",
    re.IGNORECASE,
)


def _extract_title(text: str) -> str:
    """Remove scheduling noise and return a clean title."""
    cleaned = _DATE_NOISE.sub("", text)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,;.")
    # Capitalise first letter
    if cleaned:
        cleaned = cleaned[0].upper() + cleaned[1:]
    return cleaned or text.strip()


# ── Public API ─────────────────────────────────────────────────────────────────

def parse_task_text(text: str, today: datetime.date) -> dict:
    """
    Parse a plain-English task description.

    Parameters
    ----------
    text  : str            The user's raw input, e.g. "Remind me to pay rent
                            on the 1st of every month"
    today : datetime.date  Caller-supplied "today" – makes the function
                            testable without time-travel.

    Returns
    -------
    dict with keys: title, description, due_date, recurrence
         title      – cleaned non-empty string
         description – the original text (preserved for context)
         due_date   – "YYYY-MM-DD" string or None
         recurrence – recurrence string or ""

    This function does NOT raise for bad text; it always returns a dict.
    It may raise only for unexpected programming errors (bugs), in which
    case the caller should return HTTP 502.

    Swap this function for an LLM-backed version by replacing only the
    body while keeping the same signature and return shape.
    """
    if not isinstance(text, str):
        raise TypeError(f"parse_task_text expects str, got {type(text).__name__}")

    text = text.strip()
    if not text:
        return {
            "title": "",
            "description": "",
            "due_date": None,
            "recurrence": "",
        }

    title      = _extract_title(text)
    due_date   = _extract_due_date(text, today)
    recurrence = _detect_recurrence(text)

    return {
        "title":       title,
        "description": text,          # keep original as description
        "due_date":    due_date,
        "recurrence":  recurrence,
    }


# ── Task breakdown ─────────────────────────────────────────────────────────────

_BREAKDOWN_TEMPLATES = {
    # keyword → list of generic subtask titles
    "project": ["Plan and define scope", "Research requirements", "Implement solution", "Test and review", "Deploy or deliver"],
    "event":   ["Choose date and venue", "Create guest list", "Send invitations", "Arrange catering", "Confirm attendance"],
    "report":  ["Gather data", "Analyse findings", "Write first draft", "Review and edit", "Submit report"],
    "meeting": ["Set agenda", "Book calendar invite", "Prepare materials", "Run meeting", "Send follow-up notes"],
    "default": ["Prepare", "Execute", "Review"],
}


def break_down_task(task) -> list[dict]:
    """
    Break a task into subtask dictionaries using rule-based logic.

    Strategy (in order):
    1. If the title contains " and " or commas, split on those.
    2. Match a keyword in the title against _BREAKDOWN_TEMPLATES.
    3. Fall back to the "default" template.

    Returns
    -------
    list[dict]  – each dict has: title, description, priority
                  priority inherits from the parent task.

    Raises
    ------
    ValueError  – if the task is itself a subtask (cannot be broken down).
    """
    if task.is_subtask:
        raise ValueError("A subtask cannot be broken down further.")

    title_low = task.title.lower()

    # Strategy 1: split on "and" or commas
    parts = None
    if " and " in title_low:
        parts = [p.strip() for p in task.title.split(" and ") if p.strip()]
    elif "," in task.title:
        parts = [p.strip() for p in task.title.split(",") if p.strip()]

    if parts and len(parts) >= 2:
        return [
            {
                "title":       part,
                "description": f"Subtask of: {task.title}",
                "priority":    task.priority,
            }
            for part in parts
        ]

    # Strategy 2: keyword template
    for keyword, templates in _BREAKDOWN_TEMPLATES.items():
        if keyword == "default":
            continue
        if keyword in title_low:
            return [
                {
                    "title":       step,
                    "description": f"Part of '{task.title}': {step}",
                    "priority":    task.priority,
                }
                for step in templates
            ]

    # Strategy 3: generic default
    return [
        {
            "title":       step,
            "description": f"Part of '{task.title}': {step}",
            "priority":    task.priority,
        }
        for step in _BREAKDOWN_TEMPLATES["default"]
    ]
