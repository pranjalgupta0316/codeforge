"""Offset pagination for list endpoints.

List responses stay plain JSON arrays (backward compatible); the total number of
matching rows is returned in the ``X-Total-Count`` header so clients can offer
"show more" without a second request.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import Query, Response
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

TOTAL_HEADER = "X-Total-Count"


@dataclass(frozen=True)
class Page:
    limit: int
    offset: int


def page_params(default: int = 50, maximum: int = 200) -> Callable[..., Page]:
    def dependency(
        limit: int = Query(default, ge=1, le=maximum, description="Maximum number of items to return"),
        offset: int = Query(0, ge=0, description="Number of items to skip"),
    ) -> Page:
        return Page(limit=limit, offset=offset)

    return dependency


def paginate(db: Session, stmt: Select[Any], page: Page, response: Response) -> list[Any]:
    """Run ``stmt`` for one page and set the total-count header."""
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    response.headers[TOTAL_HEADER] = str(total)
    return list(db.scalars(stmt.limit(page.limit).offset(page.offset)))
