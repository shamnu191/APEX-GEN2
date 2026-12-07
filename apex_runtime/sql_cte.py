"""SQL construction helpers that preserve anonymous CTE identity."""
from sqlalchemy.sql.selectable import CTE


def materialized_cte(cte: CTE, *, materialized: bool = True, dialect: str = "*") -> CTE:
    """Prefix an existing CTE without losing its anonymous-name owner.

    SQLAlchemy derives an anonymous CTE name from the original object's ID.
    ``prefix_with`` returns a generative copy without retaining that original;
    a later temporary CTE can then reuse the ID and collide in the same query.
    Keep the original alive for the lifetime of its prefixed copy. This private
    application attribute is not part of SQL traversal or the statement cache
    key; names, recursive/nesting options and emitted SQL remain unchanged.
    """
    result = cte.prefix_with("MATERIALIZED" if materialized else "NOT MATERIALIZED", dialect=dialect)
    result._apex_anonymous_cte_origin = cte
    return result
