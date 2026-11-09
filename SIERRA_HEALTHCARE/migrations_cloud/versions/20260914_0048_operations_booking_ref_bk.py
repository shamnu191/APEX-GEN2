"""Convert Operations Booking human references from ASN to BK.

Revision ID: 20260914_0048
Revises: 20260914_0047
Create Date: 2026-09-14
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20260914_0048"
down_revision: Union[str, Sequence[str], None] = "20260914_0047"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Booking relationships use operations_bookings.id BIGINT. This migration
    # changes only the human/business reference while preserving date/sequence.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM operations_bookings old
                JOIN operations_bookings existing
                  ON existing.booking_ref = 'BK-' || substring(old.booking_ref FROM 5)
                 AND existing.id <> old.id
                WHERE old.booking_ref LIKE 'ASN-%'
            ) THEN
                RAISE EXCEPTION 'Cannot convert ASN booking references: equivalent BK reference already exists.';
            END IF;
        END $$;
    """)
    # Keep linked Transfer Out business text consistent where it was derived
    # directly from the old Booking Ref. Custom external references are untouched.
    op.execute("""
        UPDATE transfer_outs AS t
        SET external_reference = CASE
                WHEN t.external_reference = b.booking_ref THEN 'BK-' || substring(b.booking_ref FROM 5)
                ELSE t.external_reference
            END,
            remarks = CASE
                WHEN t.remarks IS NOT NULL THEN replace(t.remarks, b.booking_ref, 'BK-' || substring(b.booking_ref FROM 5))
                ELSE t.remarks
            END
        FROM operations_bookings AS b
        WHERE b.transfer_out_id = t.id
          AND b.booking_ref LIKE 'ASN-%'
          AND (t.external_reference = b.booking_ref OR t.remarks LIKE '%' || b.booking_ref || '%')
    """)
    op.execute("""
        UPDATE operations_bookings
        SET booking_ref = 'BK-' || substring(booking_ref FROM 5)
        WHERE booking_ref LIKE 'ASN-%'
    """)
    # Preserve sequence continuity for future BK references on each business date.
    op.execute("""
        INSERT INTO reference_counters(prefix, business_date, last_value, updated_at)
        SELECT 'BK', business_date, last_value, now()
        FROM reference_counters
        WHERE prefix = 'ASN'
        ON CONFLICT (prefix, business_date)
        DO UPDATE SET
            last_value = GREATEST(reference_counters.last_value, EXCLUDED.last_value),
            updated_at = now()
    """)
    # Also derive the used maximum from persisted bookings so databases with
    # legacy/imported rows but no ASN counter cannot restart BK at 001.
    op.execute("""
        INSERT INTO reference_counters(prefix, business_date, last_value, updated_at)
        SELECT
            'BK',
            (created_at AT TIME ZONE 'Asia/Riyadh')::date AS business_date,
            MAX(split_part(booking_ref, '-', 3)::integer) AS last_value,
            now()
        FROM operations_bookings
        WHERE booking_ref ~ '^BK-[0-9]{6}-[0-9]+$'
        GROUP BY (created_at AT TIME ZONE 'Asia/Riyadh')::date
        ON CONFLICT (prefix, business_date)
        DO UPDATE SET
            last_value = GREATEST(reference_counters.last_value, EXCLUDED.last_value),
            updated_at = now()
    """)


def downgrade() -> None:
    # Prefix-only reversal preserves the same Booking BIGINT IDs and suffixes.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM operations_bookings old
                JOIN operations_bookings existing
                  ON existing.booking_ref = 'ASN-' || substring(old.booking_ref FROM 4)
                 AND existing.id <> old.id
                WHERE old.booking_ref LIKE 'BK-%'
            ) THEN
                RAISE EXCEPTION 'Cannot restore ASN booking references: equivalent ASN reference already exists.';
            END IF;
        END $$;
    """)
    op.execute("""
        UPDATE transfer_outs AS t
        SET external_reference = CASE
                WHEN t.external_reference = b.booking_ref THEN 'ASN-' || substring(b.booking_ref FROM 4)
                ELSE t.external_reference
            END,
            remarks = CASE
                WHEN t.remarks IS NOT NULL THEN replace(t.remarks, b.booking_ref, 'ASN-' || substring(b.booking_ref FROM 4))
                ELSE t.remarks
            END
        FROM operations_bookings AS b
        WHERE b.transfer_out_id = t.id
          AND b.booking_ref LIKE 'BK-%'
          AND (t.external_reference = b.booking_ref OR t.remarks LIKE '%' || b.booking_ref || '%')
    """)
    op.execute("""
        UPDATE operations_bookings
        SET booking_ref = 'ASN-' || substring(booking_ref FROM 4)
        WHERE booking_ref LIKE 'BK-%'
    """)
