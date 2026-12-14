"""Sierra Life line calendars and work allocations. Times in the database are instants."""
from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index,
    Integer, String, UniqueConstraint,
)
from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.extensions import db


def _key():
    return db.Column(BigInteger, Identity(), primary_key=True)


def _ref(table):
    return db.Column(BigInteger, ForeignKey(table + ".id"), nullable=False, index=True)


def _time(**kwargs):
    return db.Column(DateTime(timezone=True), **kwargs)


class LineLimits(db.Model):
    __tablename__ = "flow_line_limits"
    __table_args__ = (
        UniqueConstraint("line_id"),
        CheckConstraint("changeover BETWEEN 0 AND 1440"),
        CheckConstraint("capacity > 0 AND min_qty > 0 AND max_qty > 0 AND min_qty <= max_qty"),
    )
    id = _key()
    line_id = _ref("flow_line")
    # Capacity is optional, in finished units per shift. It does not predict duration.
    capacity = db.Column(BigInteger)
    min_qty = db.Column(BigInteger)
    max_qty = db.Column(BigInteger)
    changeover = db.Column(Integer, nullable=False, default=0)
    version = db.Column(Integer, nullable=False, default=1)
    updated_at = _time(default=utcnow, onupdate=utcnow, nullable=False)


class Shift(db.Model):
    """Local recurring hours. A finish after midnight is stored as a duration."""
    __tablename__ = "flow_shift"
    __table_args__ = (
        CheckConstraint("weekday BETWEEN 0 AND 6 AND minute BETWEEN 0 AND 1439 AND duration BETWEEN 1 AND 1440"),
        Index("ix_flow_shift_live", "line_id", "active", "weekday"),
    )
    id = _key()
    line_id = _ref("flow_line")
    weekday = db.Column(Integer, nullable=False)
    minute = db.Column(Integer, nullable=False)
    duration = db.Column(Integer, nullable=False)
    label = db.Column(String(100), nullable=False)
    active = db.Column(Boolean, nullable=False, default=True)
    created_at = _time(default=utcnow, nullable=False)


class LineBlock(db.Model):
    __tablename__ = "flow_line_block"
    __table_args__ = (
        CheckConstraint("end_at > start_at"),
        CheckConstraint("kind IN ('HOLIDAY','MAINTENANCE','COMMITMENT','UNAVAILABLE','CHANGEOVER')"),
        Index("ix_flow_line_block_window", "line_id", "active", "start_at", "end_at"),
    )
    id = _key()
    line_id = _ref("flow_line")
    start_at = _time(nullable=False)
    end_at = _time(nullable=False)
    kind = db.Column(String(24), nullable=False)
    active = db.Column(Boolean, nullable=False, default=True)
    created_at = _time(default=utcnow, nullable=False)


class Slot(db.Model):
    __tablename__ = "flow_slot"
    __table_args__ = (
        CheckConstraint("end_at > start_at AND qty > 0 AND version > 0"),
        CheckConstraint("status IN ('PROPOSED','CONFIRMED','RUNNING','DONE','CANCELLED')"),
        Index("ix_flow_slot_window", "line_id", "status", "start_at", "end_at"),
        Index("ix_flow_slot_schedule", "start_at", "end_at"),
    )
    id = _key()
    line_id = _ref("flow_line")
    work_id = _ref("flow_work")
    qty = db.Column(BigInteger, nullable=False)
    start_at = _time(nullable=False)
    end_at = _time(nullable=False)
    started_at = _time()
    finished_at = _time()
    status = db.Column(String(16), nullable=False, default="PROPOSED")
    version = db.Column(Integer, nullable=False, default=1)
    created_at = _time(default=utcnow, nullable=False)
    updated_at = _time(default=utcnow, onupdate=utcnow, nullable=False)
    created_by = _ref("users")
    confirmed_by = db.Column(BigInteger, ForeignKey("users.id"))
    confirmed_at = _time()


class SlotPart(db.Model):
    """Includes the primary work. A run may share output between lines of the same PO."""
    __tablename__ = "flow_slot_part"
    __table_args__ = (UniqueConstraint("slot_id", "work_id"), CheckConstraint("qty > 0"))
    id = _key()
    slot_id = _ref("flow_slot")
    work_id = _ref("flow_work")
    bom_id = db.Column(BigInteger, ForeignKey("flow_bom.id"), nullable=True, index=True)
    qty = db.Column(BigInteger, nullable=False)
