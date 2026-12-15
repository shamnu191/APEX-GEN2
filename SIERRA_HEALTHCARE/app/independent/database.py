"""One application owns one PostgreSQL engine. Remote access is HTTP only."""
from contextlib import contextmanager
from flask import current_app, g, has_request_context
from flask_sqlalchemy.session import Session as FlaskSession
from sqlalchemy import text
from sqlalchemy.orm import Session
from uuid import UUID


def target():
    from SIERRA_HEALTHCARE.app.federation import WORKSPACE
    return WORKSPACE


class IsolatedSession(FlaskSession):
    def get_bind(self, mapper=None, clause=None, bind=None, **kwargs):
        name = self.info.setdefault('business_database', target())
        if name != target(): raise RuntimeError('An application cannot switch business databases.')
        return super().get_bind(mapper=mapper, clause=clause, bind=bind, **kwargs)


def engine(name):
    if name != target():
        raise RuntimeError('Remote database access is disabled. Use the authenticated integration API.')
    from SIERRA_HEALTHCARE.app.extensions import db
    return db.engine


def new_session(name): return Session(engine(name), expire_on_commit=False)


def identity_session():
    if target() != 'healthcare': raise RuntimeError('Sierra Life has no direct Healthcare identity database access.')
    if not has_request_context(): raise RuntimeError('Identity session is request-scoped.')
    if not hasattr(g, 'identity_session'): g.identity_session = new_session(target())
    return g.identity_session


@contextmanager
def business_context(name):
    if name != target(): raise RuntimeError('This command belongs to the other independent application.')
    from SIERRA_HEALTHCARE.app.extensions import db
    db.session.remove()
    try: yield
    finally: db.session.remove()


def database_identity(conn, expected):
    if expected != target(): raise RuntimeError('Wrong application database target.')
    row=conn.execute(text('SELECT workspace, instance_id::text FROM apex_database_identity WHERE id=1')).one_or_none()
    if not row or row.workspace != expected: raise RuntimeError('Database identity does not match this application.')
    UUID(row.instance_id)
    return row.instance_id


def local_status():
    with engine(target()).connect() as conn:
        return {'workspace':target(),'instance':database_identity(conn,target()),
                'database':conn.scalar(text('select current_database()'))}


def verify_pair():
    from SIERRA_HEALTHCARE.app.federation.transport import remote_call
    here=local_status(); there=remote_call('status',{})
    if here['instance']==there['instance'] or here['workspace']==there['workspace']:
        raise RuntimeError('Applications must own distinct database identities.')
    from .models import IntercompanyPeer
    with new_session(target()) as s:
        peer=s.get(IntercompanyPeer,there['workspace'])
        if not peer or peer.instance_id!=there['instance'] or there.get('peers',{}).get(here['workspace'])!=here['instance']:
            raise RuntimeError('Database pairing is incomplete or differs. Use the reviewed intercompany pairing tool.')
    return {here['workspace']:here,there['workspace']:there}


def init_databases(app):
    # A wrongly configured URL fails before any mapped User or business query.
    from sqlalchemy import event
    from SIERRA_HEALTHCARE.app.extensions import db
    with app.app_context():
        own_engine=db.engine
    @event.listens_for(own_engine,'connect')
    def check_owner(connection,_record):
        with connection.cursor() as cursor:
            cursor.execute("select to_regclass('public.apex_database_identity')")
            if cursor.fetchone()[0]:
                cursor.execute('select workspace, instance_id::text, current_database() from public.apex_database_identity where id=1')
                row=cursor.fetchone()
                check=app.extensions.get('apex_schema_check')
                if not row or row[0]!=target() or (check and
                        ((check.instance and row[1]!=check.instance) or row[2]!=check.database)):
                    if check:
                        check.invalidate()
                    connection.rollback()
                    raise RuntimeError('The configured database belongs to the other application. No application operation was run.')
        connection.rollback()
    @app.before_request
    def require_runtime_identity():
        from flask import request
        if request.endpoint in {'static','versioned_static'}:return
        # Combined requests have already passed this engine's pinned
        # instance, database name, workspace and migration check.
        if not g.get('apex_verified_identity'):
            with own_engine.connect() as connection:
                database_identity(connection,target())
        g.database_owner_verified=True
    # No second engine or second database credentials exist in either runtime.
    @app.teardown_request
    def close_identity_session(_error):
        session=g.pop('identity_session',None)
        if session: session.close()
