from __future__ import annotations
from sqlalchemy import BigInteger, Boolean, Identity, ForeignKey, Integer, String, DateTime, UniqueConstraint, CheckConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class TableLayout(db.Model):
    __tablename__='table_layouts'
    __table_args__=(UniqueConstraint('table_key',name='uq_table_layouts_key'),CheckConstraint('version >= 1',name='ck_table_layouts_version'),)
    id: Mapped[int]=mapped_column(BigInteger,Identity(),primary_key=True)
    table_key: Mapped[str]=mapped_column(String(190),nullable=False)
    configured_by_user_id: Mapped[int | None]=mapped_column(BigInteger,ForeignKey('users.id',ondelete='SET NULL'),nullable=True)
    version: Mapped[int]=mapped_column(Integer,nullable=False,default=1)
    created_at: Mapped[object]=mapped_column(DateTime(timezone=True),nullable=False,default=utcnow)
    updated_at: Mapped[object]=mapped_column(DateTime(timezone=True),nullable=False,default=utcnow,onupdate=utcnow)
    columns: Mapped[list['TableLayoutColumn']]=relationship(back_populates='layout',cascade='all, delete-orphan',lazy='selectin')


class TableLayoutColumn(db.Model):
    __tablename__='table_layout_columns'
    __table_args__=(UniqueConstraint('table_layout_id','column_key',name='uq_table_layout_columns_key'),
        CheckConstraint('width IS NULL OR (width >= 48 AND width <= 900)',name='ck_table_layout_columns_width'),
        CheckConstraint("body_alignment IS NULL OR body_alignment IN ('left','center','right')",name='ck_table_layout_columns_body'),
        CheckConstraint("header_alignment IS NULL OR header_alignment IN ('left','center','right')",name='ck_table_layout_columns_header'))
    id: Mapped[int]=mapped_column(BigInteger,Identity(),primary_key=True)
    table_layout_id: Mapped[int]=mapped_column(BigInteger,ForeignKey('table_layouts.id',ondelete='CASCADE'),nullable=False)
    column_key: Mapped[str]=mapped_column(String(120),nullable=False)
    width: Mapped[int | None]=mapped_column(Integer,nullable=True)
    body_alignment: Mapped[str | None]=mapped_column(String(6),nullable=True)
    header_alignment: Mapped[str | None]=mapped_column(String(6),nullable=True)
    updated_at: Mapped[object]=mapped_column(DateTime(timezone=True),nullable=False,default=utcnow,onupdate=utcnow)
    layout: Mapped[TableLayout]=relationship(back_populates='columns')


class UserTableLayout(db.Model):
    """A personal presentation override; never an operational table copy."""
    __tablename__ = 'user_table_layouts'
    __table_args__ = (
        UniqueConstraint('user_id', 'table_key', name='uq_user_table_layouts_user_key'),
        CheckConstraint('version >= 1', name='ck_user_table_layouts_version'),
        CheckConstraint("borders IS NULL OR borders IN ('none','horizontal','grid')", name='ck_user_table_layouts_borders'),
        CheckConstraint("density IS NULL OR density IN ('compact','normal')", name='ck_user_table_layouts_density'),
        CheckConstraint("formatting IS NULL OR jsonb_typeof(formatting) = 'object'", name='ck_user_table_layouts_formatting'),
        Index('ix_user_table_layouts_table_key', 'table_key'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    table_key: Mapped[str] = mapped_column(String(190), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    borders: Mapped[str | None] = mapped_column(String(12), nullable=True)
    density: Mapped[str | None] = mapped_column(String(7), nullable=True)
    wrap_text: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    formatting: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    columns: Mapped[list['UserTableLayoutColumn']] = relationship(
        back_populates='layout', cascade='all, delete-orphan', lazy='selectin')


class UserTableLayoutColumn(db.Model):
    __tablename__ = 'user_table_layout_columns'
    __table_args__ = (
        UniqueConstraint('user_table_layout_id', 'column_key', name='uq_user_table_layout_columns_key'),
        CheckConstraint('width IS NULL OR (width >= 48 AND width <= 900)', name='ck_user_table_layout_columns_width'),
        CheckConstraint('position IS NULL OR (position >= 0 AND position <= 199)', name='ck_user_table_layout_columns_position'),
        CheckConstraint("body_alignment IS NULL OR body_alignment IN ('left','center','right')", name='ck_user_table_layout_columns_body'),
        CheckConstraint("header_alignment IS NULL OR header_alignment IN ('left','center','right')", name='ck_user_table_layout_columns_header'),
        CheckConstraint("formatting IS NULL OR jsonb_typeof(formatting) = 'object'", name='ck_user_table_layout_columns_formatting'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_table_layout_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey('user_table_layouts.id', ondelete='CASCADE'), nullable=False)
    column_key: Mapped[str] = mapped_column(String(120), nullable=False)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    body_alignment: Mapped[str | None] = mapped_column(String(6), nullable=True)
    header_alignment: Mapped[str | None] = mapped_column(String(6), nullable=True)
    visible: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    formatting: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    layout: Mapped[UserTableLayout] = relationship(back_populates='columns')
