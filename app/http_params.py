"""Shared bounds for request values that reach SQLite integer columns."""

from typing import Annotated

from fastapi import Path
from pydantic import Field

SQLITE_INT_MAX = 2**63 - 1
DatabaseId = Annotated[int, Path(ge=1, le=SQLITE_INT_MAX)]
DatabaseIdValue = Annotated[int, Field(ge=1, le=SQLITE_INT_MAX)]
