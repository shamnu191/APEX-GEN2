"""Canonical Item units and the four-field Life Item Master.

Only the Life migration lineage owns this internal reference catalog. Existing
item identities, quantities, financial values and transaction snapshots remain
unchanged. Catalog installation occurs here, never on application startup.
"""
from datetime import datetime, timezone
import hashlib
import json
import re
from pathlib import Path
import unicodedata
from uuid import uuid4

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert, JSONB

revision = "life_0016_item_units"
down_revision = "life_0015_stock_indexes"
branch_labels = None
depends_on = None

CATALOG_SHA256 = "3fdced06443edf03719b0a48a83d4e4262fee2a0cdfd21ffd4499f43b903ac23"


def _clean(value):
    return " ".join(unicodedata.normalize("NFC", str(value or "")).split())


def _key(value):
    return _clean(value).casefold()


def _catalog():
    path = Path(__file__).resolve().parents[2] / "app" / "data" / "uom_catalog_0292.json"
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != CATALOG_SHA256:
        raise RuntimeError("The packaged Life measurement-unit catalog failed its reviewed SHA256 integrity check.")
    catalog = json.loads(payload)
    rows = catalog.get("units", [])
    codes = [row["code"] for row in rows]
    if len(rows) != 2144 or len(set(codes)) != len(codes):
        raise RuntimeError("The official Life unit catalog has an unexpected count or duplicate codes.")
    return catalog


def _schema(connection):
    inspector = sa.inspect(connection)
    if not inspector.has_table("item_measurement_units"):
        op.create_table("item_measurement_units",
            sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
            sa.Column("code", sa.String(64), nullable=False),
            sa.Column("name", sa.Text(), nullable=False),
            sa.Column("symbol", sa.String(160)),
            sa.Column("display_label", sa.Text(), nullable=False),
            sa.Column("kind", sa.String(16), nullable=False),
            sa.Column("source_standard", sa.String(32)),
            sa.Column("source_revision", sa.String(64)),
            sa.Column("source_code", sa.String(64)),
            sa.Column("custom_identity_key", sa.String(240)),
            sa.Column("priority", sa.Integer(), nullable=False, server_default="1000"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
            sa.Column("updated_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("code", name="uq_item_measurement_units_code"),
            sa.UniqueConstraint("custom_identity_key", name="uq_item_measurement_units_custom_identity"),
            sa.CheckConstraint("kind IN ('STANDARD', 'CUSTOM')", name="ck_item_measurement_units_kind"),
        )
        op.create_index("ix_item_measurement_units_active_priority", "item_measurement_units", ["is_active", "priority", "id"])
    if not inspector.has_table("item_measurement_unit_aliases"):
        op.create_table("item_measurement_unit_aliases",
            sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
            sa.Column("uom_id", sa.BigInteger(), sa.ForeignKey("item_measurement_units.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("value", sa.String(600), nullable=False),
            sa.Column("lookup_key", sa.String(600), nullable=False),
            sa.Column("case_sensitive", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.UniqueConstraint("uom_id", "value", "case_sensitive", name="uq_item_measurement_unit_alias_value"),
        )
        op.create_index("ix_item_measurement_unit_aliases_uom_id", "item_measurement_unit_aliases", ["uom_id"])
        op.create_index("ix_item_measurement_unit_alias_key", "item_measurement_unit_aliases", ["lookup_key", "uom_id"])
        op.create_index("ix_item_measurement_unit_alias_exact", "item_measurement_unit_aliases", ["value", "uom_id"])
    columns = {column["name"]: column for column in inspector.get_columns("items")}
    if "uom_id" not in columns:
        op.add_column("items", sa.Column("uom_id", sa.BigInteger()))
        op.create_foreign_key("fk_items_uom_id", "items", "item_measurement_units", ["uom_id"], ["id"], ondelete="RESTRICT")
        op.create_index("ix_items_uom_id", "items", ["uom_id"])
    if "uom_legacy_value" not in columns:
        op.add_column("items", sa.Column("uom_legacy_value", sa.Text()))
    if "uom_correction_required" not in columns:
        op.add_column("items", sa.Column("uom_correction_required", sa.Boolean(), nullable=False, server_default=sa.false()))
    for name in ("nupco_code", "item_type", "item_type_id"):
        if name in columns and not columns[name]["nullable"]:
            op.alter_column("items", name, existing_type=columns[name]["type"], nullable=True)
    return columns


def _seed(connection, catalog):
    metadata = sa.MetaData()
    units = sa.Table("item_measurement_units", metadata, autoload_with=connection)
    aliases = sa.Table("item_measurement_unit_aliases", metadata, autoload_with=connection)
    now = datetime.now(timezone.utc)
    payload = []
    for row in catalog["units"]:
        payload.append({"code": row["code"], "name": row["name"], "symbol": row.get("symbol") or None,
                        "display_label": row.get("display_label") or row["name"], "kind": "STANDARD",
                        "source_standard": row["source_standard"], "source_revision": str(row["source_revision"]),
                        "source_code": row.get("source_code") or row["code"], "priority": int(row.get("priority", 1000)),
                        "is_active": True, "created_at": now, "updated_at": now})
    for start in range(0, len(payload), 250):
        # Stable IDs survive reruns. This migration owns these reviewed standard
        # records only; user-created Custom Units are never overwritten.
        connection.execute(insert(units).values(payload[start:start + 250]).on_conflict_do_nothing(index_elements=[units.c.code]))
    by_code = {row["code"]: row for row in connection.execute(sa.select(units)).mappings()}
    alias_payload = []
    alias_seen = set()
    for source in catalog["units"]:
        unit = by_code[source["code"]]
        if unit["kind"] != "STANDARD" or unit["source_standard"] != source["source_standard"]:
            raise RuntimeError("A standard catalog code conflicts with an existing nonstandard unit record.")
        # Display labels may be international symbols. Exact case is retained;
        # verified insensitive aliases are supplied explicitly by the catalog.
        entries = [(source["code"], False), (source["name"], False)]
        if source.get("symbol"): entries.append((source["symbol"], True))
        if source.get("display_label"): entries.append((source["display_label"], True))
        for alias in source.get("aliases", []):
            entries.append((alias["value"], bool(alias.get("case_sensitive"))) if isinstance(alias, dict) else (alias, False))
        for value, sensitive in entries:
            value = _clean(value)
            if not value: continue
            if len(value) > 600 or len(_key(value)) > 600:
                raise RuntimeError("A catalog alias exceeds its validated database size.")
            identity = (unit["id"], value, sensitive)
            if identity in alias_seen: continue
            alias_seen.add(identity)
            alias_payload.append({"uom_id": unit["id"], "value": value, "lookup_key": _key(value), "case_sensitive": sensitive})
    for start in range(0, len(alias_payload), 500):
        connection.execute(insert(aliases).values(alias_payload[start:start + 500]).on_conflict_do_nothing(constraint="uq_item_measurement_unit_alias_value"))
    return units, aliases


def _legacy(connection, columns, units, aliases, catalog):
    # The shipped 0291 schema has no item UOM column. Preserve NULL and flag it;
    # never infer PCS from old quantities or copy a supplier's assumed unit.
    candidates = [name for name in ("unit_of_measurement", "uom", "unit", "unit_of_measure")
                  if name in columns and isinstance(columns[name]["type"], (sa.String, sa.Text))]
    if not candidates:
        connection.execute(sa.text("UPDATE items SET uom_correction_required = true WHERE uom_id IS NULL AND uom_correction_required = false"))
        return
    rows = {row["id"]: row for row in connection.execute(sa.select(units)).mappings()}
    by_code = {row["code"]: row for row in rows.values() if row["kind"] == "STANDARD"}
    exact, folded = {}, {}
    for alias in connection.execute(sa.select(aliases)).mappings():
        target = exact if alias["case_sensitive"] else folded
        key = alias["value"] if alias["case_sensitive"] else alias["lookup_key"]
        target.setdefault(key, set()).add(alias["uom_id"])
    items = sa.Table("items", sa.MetaData(), autoload_with=connection)
    audit = sa.Table("audit_events", sa.MetaData(), autoload_with=connection)
    cache = {}
    retired = set()
    for row in catalog.get("excluded_source_entries", []):
        if row.get("reason") in {"withdrawn", "deprecated"}:
            retired.update(_key(row.get(field)) for field in ("code", "name") if row.get(field))
            if row.get("source") == "UNECE_REC21" and row.get("code"):
                retired.add(_key("X" + row["code"]))
    last = 0
    while True:
        batch = list(connection.execute(sa.select(items.c.id, items.c.item_ref, items.c.uom_legacy_value,
                     items.c.uom_correction_required, *[items.c[name] for name in candidates])
                     .where(items.c.id > last, items.c.uom_id.is_(None)).order_by(items.c.id).limit(500)).mappings())
        if not batch: break
        updates, audit_rows = [], []
        for item in batch:
            last = item["id"]
            raw_values = list(dict.fromkeys(str(item[name]).strip() for name in candidates if item[name] is not None and str(item[name]).strip()))
            raw = raw_values[0] if len(raw_values) == 1 else ("; ".join(f"{name}={item[name]}" for name in candidates if item[name]) or None)
            unit_id, review = None, True
            if len(raw_values) == 1:
                normalized = _clean(raw)
                if normalized not in cache:
                    matches = exact.get(normalized, set()) | folded.get(_key(normalized), set())
                    qualified = re.fullmatch(r"(.+?)\s*\[([A-Za-z0-9]{1,16})\]", normalized)
                    qualified_unit = by_code.get(qualified[2].upper()) if qualified else None
                    invalid_qualified = False
                    if qualified_unit is not None:
                        if _key(qualified[1]) == _key(qualified_unit["name"]):
                            matches = {qualified_unit["id"]}
                        else:
                            matches = set()
                            invalid_qualified = True
                    if len(matches) == 1:
                        candidate = next(iter(matches))
                        cache[normalized] = (candidate, not rows[candidate]["is_active"])
                    elif len(matches) > 1:
                        cache[normalized] = (None, True)
                    elif not invalid_qualified and _key(normalized) not in retired and len(normalized) <= 120 and any(char.isalnum() for char in normalized) and not any(unicodedata.category(char).startswith("C") for char in normalized):
                        now = datetime.now(timezone.utc)
                        unit_id = connection.scalar(insert(units).values(
                            code="CUS-" + uuid4().hex.upper(), name=normalized, display_label=f"{normalized} — Custom",
                            kind="CUSTOM", custom_identity_key=_key(normalized), priority=500, is_active=True,
                            created_at=now, updated_at=now,
                        ).on_conflict_do_nothing(index_elements=[units.c.custom_identity_key]).returning(units.c.id))
                        if unit_id is None:
                            unit_id = connection.scalar(sa.select(units.c.id).where(units.c.custom_identity_key == _key(normalized)))
                        connection.execute(insert(aliases).values(uom_id=unit_id, value=normalized, lookup_key=_key(normalized), case_sensitive=False)
                                           .on_conflict_do_nothing(constraint="uq_item_measurement_unit_alias_value"))
                        cache[normalized] = (unit_id, False)
                    else:
                        cache[normalized] = (None, True)
                unit_id, review = cache[normalized]
            if unit_id is None and item["uom_legacy_value"] == raw and item["uom_correction_required"] == review:
                continue
            updates.append({"record_id": item["id"], "new_unit_id": unit_id, "legacy": raw, "review": review})
            if raw:
                audit_rows.append({"module": "items", "action": "item_uom_migrated", "entity_type": "item",
                                   "entity_id": item["id"], "reference": item["item_ref"], "created_at": datetime.now(timezone.utc),
                                   "summary": "Existing Item measurement-unit text was preserved and resolved where unambiguous.",
                                   "metadata": {"migration": revision, "previous_unit": raw, "new_uom_id": unit_id, "requires_correction": review}})
        if updates:
            connection.execute(sa.text("UPDATE items SET uom_id=:new_unit_id, uom_legacy_value=:legacy, uom_correction_required=:review WHERE id=:record_id AND uom_id IS NULL"), updates)
        if audit_rows: connection.execute(audit.insert(), audit_rows)


def upgrade():
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        raise RuntimeError("Life Item units require the centralized Life PostgreSQL database.")
    workspace = connection.scalar(sa.text("SELECT workspace FROM apex_database_identity WHERE id=1"))
    if workspace != "life":
        raise RuntimeError("Refusing to install Sierra Life Item units in another workspace database.")
    catalog = _catalog()
    op.execute("SET LOCAL lock_timeout = '5s'")
    columns = _schema(connection)
    units, aliases = _seed(connection, catalog)
    _legacy(connection, columns, units, aliases, catalog)


def downgrade():
    raise RuntimeError("Life Item unit identities and historical assignments are retained. Use a compatible application rollback without deleting referenced master data.")
