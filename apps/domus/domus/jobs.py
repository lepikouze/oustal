"""The ``files`` job: pending papers older than a day go, then files no row (nor an undo) refers to, after two days."""
from __future__ import annotations

from . import files


def files_job(ctx):
    return files.cleanup(ctx.files_dir(), ctx.db)
