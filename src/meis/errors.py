"""Typed errors with stable codes. CLI maps these to exit codes; no tracebacks leak."""

from __future__ import annotations


class MeisError(Exception):
    code = "error"
    exit_code = 2

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code


class ValidationError(MeisError):
    code = "validation"


class NotFoundError(MeisError):
    code = "not_found"
    exit_code = 3


class ConflictError(MeisError):
    code = "conflict"
    exit_code = 4


class PermissionDenied(MeisError):
    code = "permission_denied"
    exit_code = 5


class SecretDetected(MeisError):
    code = "secret_detected"
    exit_code = 6


class ExternalError(MeisError):
    code = "external"
    exit_code = 7
