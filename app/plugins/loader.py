"""Build every provider from settings and register it."""
from . import base, hospitals, notify, ocr, registration


def load_all():
    base.register("hospitals", hospitals.build())
    base.register("registration", registration.build())
    base.register("ocr", ocr.build())
    base.register("email", notify.build_email())
    base.register("calendar", notify.Calendar())


def reload():
    base._REGISTRY.clear()
    load_all()
