"""Website timestamps use Beijing time for upstream dates without a timezone."""
from datetime import datetime, timedelta, timezone

ZONE = timezone(timedelta(hours=8))


def now():
    return datetime.now(ZONE)


def parse_time(value):
    parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=ZONE)
