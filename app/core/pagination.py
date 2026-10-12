from dataclasses import dataclass
from math import ceil

from sqlalchemy import Select, func, select

from app.extensions import db

PAGE_SIZE = 10


@dataclass(frozen=True)
class Page:
    items: list
    page: int
    per_page: int
    total: int

    @property
    def pages(self) -> int:
        return max(1, ceil(self.total / self.per_page)) if self.total else 1

    @property
    def has_prev(self) -> bool:
        return self.page > 1

    @property
    def has_next(self) -> bool:
        return self.page < self.pages

    @property
    def page_numbers(self) -> list[int]:
        """Forward-sliding window with at most ten numeric page buttons.

        The active page starts the window while enough later pages exist:
        page 1 -> 1..10, page 2 -> 2..11, page 10 -> 10..19. Near
        the end, the window anchors to the final ten valid pages.
        """
        window = 10
        if self.pages <= window:
            return list(range(1, self.pages + 1))
        start = min(max(1, int(self.page)), self.pages - window + 1)
        return list(range(start, start + window))


def paginate(statement: Select, page: int, per_page: int = PAGE_SIZE, *, max_per_page: int = PAGE_SIZE) -> Page:
    max_per_page = max(1, int(max_per_page))
    per_page = min(max(1, int(per_page)), max_per_page)
    try:
        requested_page = max(1, int(page or 1))
    except (TypeError, ValueError):
        requested_page = 1
    count_stmt = select(func.count()).select_from(statement.order_by(None).subquery())
    total = db.session.execute(count_stmt).scalar_one()
    pages = max(1, ceil(total / per_page)) if total else 1
    # If active search/filter parameters shrink the result set below the
    # previously requested page, return to page 1 instead of rendering an
    # empty/invalid late page.
    page = requested_page if requested_page <= pages else 1
    items = list(db.session.execute(statement.limit(per_page).offset((page - 1) * per_page)).scalars())
    return Page(items=items, page=page, per_page=per_page, total=total)
