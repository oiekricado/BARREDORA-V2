"""Excepciones de dominio compartidas por controlador y API."""

from __future__ import annotations


class ConflictError(RuntimeError):
    """La operación choca con una misión activa o con el estado actual (HTTP 409)."""


class NotFoundError(LookupError):
    """Recurso inexistente (HTTP 404)."""
