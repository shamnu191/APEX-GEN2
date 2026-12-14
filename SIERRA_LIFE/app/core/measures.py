"""Exact raw measures, maintaining legacy integer serialization for pieces."""
from decimal import Decimal
from sqlalchemy import Numeric, TypeDecorator

class Measure(TypeDecorator):
    impl = Numeric(29, 9)
    cache_ok = True

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return int(value) if value == int(value) else Decimal(format(value, 'f').rstrip('0'))

def quantity_text(value):
    return format(Decimal(value or 0), ',.9f').rstrip('0').rstrip('.')
