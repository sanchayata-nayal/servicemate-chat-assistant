"""Run a session 'on' a given date.

The tool input models (servicemate/schemas/actions.py) reject past dates
using datetime.now(Asia/Kolkata). To replay a dated session reproducibly we
temporarily replace that module's `datetime` with a subclass whose now()
returns the session date at 08:00 IST. Nothing else is changed.
"""
from contextlib import contextmanager
from datetime import datetime as _real_datetime, date as _date, time as _time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
PATCH_TARGETS = ["servicemate.schemas.actions"]


def make_frozen_datetime(session_date, at=_time(8, 0)):
    fixed = _real_datetime.combine(_date.fromisoformat(session_date), at, tzinfo=IST)

    class FrozenDatetime(_real_datetime):
        @classmethod
        def now(cls, tz=None):
            value = fixed if tz is None else fixed.astimezone(tz)
            return value if tz is not None else value.replace(tzinfo=None)

    return FrozenDatetime


@contextmanager
def frozen_clock(session_date, at=_time(8, 0)):
    import importlib
    frozen = make_frozen_datetime(session_date, at)
    patched = []
    try:
        for name in PATCH_TARGETS:
            module = importlib.import_module(name)
            patched.append((module, module.datetime))
            module.datetime = frozen
        yield frozen
    finally:
        for module, original in patched:
            module.datetime = original
