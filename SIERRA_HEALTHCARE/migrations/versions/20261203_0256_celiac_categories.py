"""Consolidated Celiac denominations and immutable Bread/Meals request inputs.

Existing Item/box rows, Sales PO Type relationships and request quantities are
retained. Category is deliberately unknown until an authorized user chooses it.
"""
revision = '20261203_0256_celiac_categories'
down_revision = '20261202_0255_notice_state'
branch_labels = None
depends_on = None

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


def upgrade():
    op.add_column('po_types', sa.Column('workflow_key', sa.String(32), nullable=True))
    op.add_column('po_types', sa.Column('canonical_type_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key('fk_po_types_canonical_type', 'po_types', 'po_types',
                          ['canonical_type_id'], ['id'], ondelete='RESTRICT')
    op.create_index('uq_po_types_workflow_key', 'po_types', ['workflow_key'], unique=True)
    op.create_index('ix_po_types_canonical_type', 'po_types', ['canonical_type_id'])
    op.create_check_constraint('ck_po_types_workflow_key', 'po_types',
                               "workflow_key IS NULL OR workflow_key = 'CELIAC_TENDER'")
    op.create_check_constraint('ck_po_types_canonical_binding', 'po_types',
                               'canonical_type_id IS NULL OR (canonical_type_id <> id AND workflow_key IS NULL)')
    # Bind exact, established Celiac names once. All operational foreign keys
    # remain unchanged; later master renames cannot move historical ownership.
    # Neither other Tender families nor invoice-family aliases are considered.
    op.execute("""
        DO $$ DECLARE canonical_id bigint;
        BEGIN
          SELECT id INTO canonical_id FROM po_types
            WHERE lower(btrim(name)) IN ('celiac tender','celiac po','celiac')
            ORDER BY CASE lower(btrim(name)) WHEN 'celiac tender' THEN 0
                         WHEN 'celiac' THEN 1 ELSE 2 END, id LIMIT 1;
          IF canonical_id IS NOT NULL THEN
            UPDATE po_types SET workflow_key='CELIAC_TENDER' WHERE id=canonical_id;
            UPDATE po_types SET canonical_type_id=canonical_id
              WHERE id<>canonical_id AND lower(btrim(name)) IN ('celiac tender','celiac po','celiac');
            UPDATE po_types SET name='Celiac Tender' WHERE id=canonical_id
              AND lower(btrim(name))<>'celiac tender';
          END IF;
        END $$;
    """)

    op.add_column('celiac_item_denominations', sa.Column('denomination_ref', sa.String(40), nullable=True))
    op.execute("""
        WITH numbered AS (SELECT id, row_number() OVER (ORDER BY id) AS n FROM celiac_item_denominations)
        UPDATE celiac_item_denominations d SET denomination_ref='CDL-'||lpad(n.n::text,greatest(6,length(n.n::text)),'0')
          FROM numbered n WHERE n.id=d.id;
    """)
    op.alter_column('celiac_item_denominations', 'denomination_ref', nullable=False)
    op.create_index('ix_celiac_item_denominations_denomination_ref', 'celiac_item_denominations',
                    ['denomination_ref'], unique=True)
    op.create_table('celiac_item_configurations',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('configuration_ref', sa.String(40), nullable=False),
        sa.Column('item_id', sa.BigInteger(), sa.ForeignKey('items.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('category', sa.String(16), nullable=True),
        sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('created_by_user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('updated_by_user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('item_id', name='uq_celiac_configuration_item'),
        sa.CheckConstraint("category IS NULL OR category IN ('BREAD','MEALS')", name='ck_celiac_configuration_category'),
        sa.CheckConstraint('version > 0', name='ck_celiac_configuration_version'))
    op.create_index('ix_celiac_item_configurations_configuration_ref', 'celiac_item_configurations',
                    ['configuration_ref'], unique=True)
    op.create_table('celiac_denomination_revisions',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('revision_ref', sa.String(40), nullable=False),
        sa.Column('configuration_id', sa.BigInteger(), sa.ForeignKey('celiac_item_configurations.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('previous_values', postgresql.JSONB(), nullable=False),
        sa.Column('current_values', postgresql.JSONB(), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('configuration_id', 'version', name='uq_celiac_revision_configuration_version'),
        sa.CheckConstraint('version > 0', name='ck_celiac_revision_version'))
    op.create_index('ix_celiac_denomination_revisions_revision_ref', 'celiac_denomination_revisions',
                    ['revision_ref'], unique=True)
    # Preserve both historical box records and their actors/timestamps; no
    # category, missing denomination or old request count is inferred.
    op.execute("""
        INSERT INTO celiac_item_configurations
          (configuration_ref,item_id,category,version,created_by_user_id,updated_by_user_id,created_at,updated_at)
        SELECT 'CDN-'||lpad((row_number() OVER (ORDER BY groups.item_id))::text,greatest(6,length((row_number() OVER (ORDER BY groups.item_id))::text)),'0'),
          groups.item_id,NULL,1,first_row.created_by_user_id,last_row.updated_by_user_id,
          groups.created_at,groups.updated_at
        FROM (SELECT item_id,min(created_at) AS created_at,max(updated_at) AS updated_at
              FROM celiac_item_denominations GROUP BY item_id) groups
        CROSS JOIN LATERAL (SELECT created_by_user_id FROM celiac_item_denominations d
          WHERE d.item_id=groups.item_id ORDER BY created_at,id LIMIT 1) first_row
        CROSS JOIN LATERAL (SELECT updated_by_user_id FROM celiac_item_denominations d
          WHERE d.item_id=groups.item_id ORDER BY updated_at DESC,id DESC LIMIT 1) last_row
        ORDER BY groups.item_id;
        INSERT INTO celiac_denomination_revisions
          (revision_ref,configuration_id,version,previous_values,current_values,actor_id,created_at)
        SELECT 'CDR-'||lpad((row_number() OVER (ORDER BY c.id))::text,greatest(6,length((row_number() OVER (ORDER BY c.id))::text)),'0'),c.id,1,'{}'::jsonb,
          jsonb_build_object('item_id',c.item_id::text,'configuration_id',c.id::text,
            'configuration_ref',c.configuration_ref,'category',NULL,'version',1,
            'boxes',(SELECT jsonb_object_agg(b.box_type,jsonb_build_object(
              'denomination_id',d.id::text,'denomination_ref',d.denomination_ref,
              'denomination',d.denomination::text,'is_required',coalesce(d.is_required,true),
              'version',coalesce(d.version,0),'unit_of_measure','PCS'))
              FROM (VALUES ('SMALL_BOX'),('BIG_BOX')) b(box_type)
              LEFT JOIN celiac_item_denominations d ON d.item_id=c.item_id AND d.box_type=b.box_type)),
          NULL,CURRENT_TIMESTAMP
        FROM celiac_item_configurations c ORDER BY c.id;
    """)
    for prefix, table in (
        ('CDL', 'celiac_item_denominations'), ('CDN', 'celiac_item_configurations'),
        ('CDR', 'celiac_denomination_revisions'),
    ):
        # Table names and prefixes are fixed migration constants. Counter ranges
        # use row counts, not potentially very large existing BIGINT identities.
        op.execute(sa.text(f"""
            INSERT INTO reference_counters(prefix,business_date,last_value,updated_at)
              SELECT '{prefix}',DATE '1970-01-01',count(*)::integer,CURRENT_TIMESTAMP FROM {table}
            ON CONFLICT(prefix,business_date) DO UPDATE SET
              last_value=greatest(reference_counters.last_value,EXCLUDED.last_value),updated_at=CURRENT_TIMESTAMP;
        """))

    op.add_column('delivery_requests', sa.Column('number_of_breads', sa.BigInteger(), nullable=True))
    op.add_column('delivery_requests', sa.Column('celiac_calculation_snapshot', postgresql.JSONB(), nullable=True))
    op.drop_constraint('ck_delivery_requests_celiac_fields', 'delivery_requests', type_='check')
    op.create_check_constraint('ck_delivery_requests_celiac_fields', 'delivery_requests',
        "request_type <> 'CELIAC' OR (celiac_area_id IS NOT NULL AND hospital_name IS NOT NULL "
        "AND length(btrim(hospital_name)) > 0 AND number_of_meals IS NOT NULL AND number_of_meals >= 0 "
        "AND (number_of_breads IS NULL OR number_of_breads >= 0) "
        "AND (number_of_meals > 0 OR COALESCE(number_of_breads,0) > 0) "
        "AND replacement_allowed IS NOT NULL AND celiac_submission_key IS NOT NULL "
        "AND ((replacement_allowed AND request_mode = 'REPLACEMENT_ALLOWED') "
        "OR (NOT replacement_allowed AND request_mode = 'ORIGINAL_ONLY')))")
    op.create_check_constraint('ck_drq_celiac_snapshot', 'delivery_requests',
        "celiac_calculation_snapshot IS NULL OR (request_type = 'CELIAC' AND number_of_breads IS NOT NULL "
        "AND jsonb_typeof(celiac_calculation_snapshot) = 'object')")
    for name, kind in (('celiac_item_category', sa.String(8)),
                       ('celiac_number_of_breads', sa.BigInteger()), ('celiac_number_of_meals', sa.BigInteger())):
        op.add_column('delivery_request_lines', sa.Column(name, kind, nullable=True))
    op.create_check_constraint('ck_drql_celiac_category', 'delivery_request_lines',
        "celiac_item_category IS NULL OR celiac_item_category IN ('BREAD','MEALS')")
    op.create_check_constraint('ck_drql_celiac_breads', 'delivery_request_lines',
        'celiac_number_of_breads IS NULL OR celiac_number_of_breads >= 0')
    op.create_check_constraint('ck_drql_celiac_meals', 'delivery_request_lines',
        'celiac_number_of_meals IS NULL OR celiac_number_of_meals >= 0')


def downgrade():
    raise RuntimeError('Celiac category, applied request quantities and denomination history must be retained; destructive downgrade is not supported.')
