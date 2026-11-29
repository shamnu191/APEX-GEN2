from dataclasses import dataclass
from math import ceil

from sqlalchemy import Select, func, select

from SIERRA_HEALTHCARE.app.extensions import db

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
        """Canonical desktop maximum; presentation may show fewer on narrow views."""
        return self.windowed_page_numbers(10)

    def windowed_page_numbers(self, window: int = 10) -> list[int]:
        """A contiguous, bounded window containing the selected server page."""
        window = min(10, max(1, int(window)))
        if self.pages <= window:
            return list(range(1, self.pages + 1))
        current = min(max(1, int(self.page)), self.pages)
        start = current - window // 2
        end = start + window - 1
        if start < 1:
            end += 1 - start
            start = 1
        if end > self.pages:
            start -= end - self.pages
            end = self.pages
        start = max(1, start)
        return list(range(start, end + 1))


def paginate(statement: Select, page: int, per_page: int = PAGE_SIZE, *, max_per_page: int = PAGE_SIZE) -> Page:
    from .list_pagination import pagination
    if pagination.identity():
        per_page = pagination.size()
        max_per_page = pagination.maximum()
    max_per_page = max(1, int(max_per_page))
    per_page = min(max(1, int(per_page)), max_per_page)
    try:
        requested_page = max(1, int(page or 1))
    except (TypeError, ValueError):
        requested_page = 1
    from .queue_sort import order_entity_queue
    statement = order_entity_queue(statement)
    count_stmt = select(func.count()).select_from(statement.order_by(None).subquery())
    total = db.session.execute(count_stmt).scalar_one()
    pages = max(1, ceil(total / per_page)) if total else 1
    # If active search/filter parameters shrink the result set below the
    # previously requested page, return to page 1 instead of rendering an
    # empty/invalid late page.
    page = requested_page if requested_page <= pages else 1
    items = list(db.session.execute(statement.limit(per_page).offset((page - 1) * per_page)).scalars())
    return Page(items=items, page=page, per_page=per_page, total=total)
