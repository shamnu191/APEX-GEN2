"""Row-specific validation metadata without changing stock/approval decisions."""


def line_validation_error(message, request_line_ids, *, error_type=ValueError, kind="stock"):
    error = error_type(message)
    error.line_errors = [{"request_line_id": str(value), "error": str(message), "kind": kind}
                         for value in sorted({int(value) for value in request_line_ids})]
    return error


def source_request_lines(source_ids, normalized, collective_owners=None):
    """Find every original sharing a failed canonical batch, including groups."""
    sources = {int(value) for value in source_ids}
    owners = {int(row["request_line_id"]) for row in normalized
              if any(int(source) in sources for child in row.get("fulfillments", ())
                     for source, _amount in child.get("allocations", ()))}
    return owners | {int(rid) for rid, owner in (collective_owners or {}).items() if int(owner) in owners}
