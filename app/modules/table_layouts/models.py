from __future__ import annotations
from sqlalchemy import BigInteger, Identity, ForeignKey, Integer, String, DateTime, UniqueConstraint, CheckConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.extensions import db
from app.core.timezone import utcnow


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
