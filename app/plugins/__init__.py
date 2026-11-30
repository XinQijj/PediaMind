"""Pluggable providers (hospital search, registration, OCR, e-mail, calendar).

Each provider declares a manifest (what data it touches, which hosts it calls, whether a user
confirmation is required) so the UI and the audit log can show exactly what happens.
"""
