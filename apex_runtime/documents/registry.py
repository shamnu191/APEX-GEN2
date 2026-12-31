"""The upload component and the settings register use the same declarations."""
from dataclasses import dataclass, asdict, field as data_field
from functools import lru_cache
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from datetime import datetime,timezone
import json
import re

from flask import current_app
from sqlalchemy import text
from .graph import Problem, required
from ..application import PACKAGES, ROOT
from ..release import BUILD

FORMATS={'pdf':'application/pdf','png':'image/png','jpg':'image/jpeg','jpeg':'image/jpeg'}
ACTIONS=('view','upload','preview','download')
DEFAULT=dict(formats=list(FORMATS),limit=8,naming='reference_type',required=False,
             access=dict(view='view',preview='view',download='view',upload='edit'))


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    options: tuple=()
    generic: bool=False
    catalog: object=None

    def __post_init__(self):
        if sum(map(bool,(self.options,self.generic,self.catalog)))>1:
            raise ValueError('An attachment field has one option source.')


@dataclass(frozen=True)
class Module:
    key: str
    label: str
    table: str
    resolve: object
    fields: tuple
    action: str='Confirm documents'
    blueprints: tuple=()
    resolve_for_reservation: object=None


@dataclass(frozen=True)
class Owner:
    ref: str
    edit: bool
    created: object=None
    upload: bool=True
    # Shared records can narrow ordinary removal independently of upload status.
    remove_fields: frozenset[str] | None = data_field(default=None, kw_only=True)

    def permits_removal(self, field, choice):
        return self.permits_type(field, choice) and (
            self.edit if self.remove_fields is None else field in self.remove_fields)

    def permits_type(self,field,choice):
        return True

    def applies_at_confirmation(self,field,choice):
        return self.permits_type(field,choice)

    def permits_upload(self,field,choice):
        return True

    def filename_rule(self,field,choice):
        """An optional record-specific rule, evaluated only when reserving a new file."""
        return None


def valid(key):
    if not isinstance(key,str) or not re.fullmatch(r'[a-z][a-z0-9_.-]{0,79}',key):
        raise ValueError('Invalid permanent upload key.')
    return key


@lru_cache(maxsize=2)
def discover(workspace):
    spec={}
    package=PACKAGES[workspace]
    root=ROOT.joinpath(*package.split('.'))/'modules'
    for path in sorted(root.glob('*/permanent_uploads.py')):
        mod=import_module(package+'.modules.'+path.parent.name+'.permanent_uploads')
        for group in mod.DOCUMENTS:
            if valid(group.key) in spec or not group.fields or not callable(group.resolve):
                raise ValueError('Duplicate or unbound upload group.')
            if not re.fullmatch('[a-z_]+',group.table):
                raise ValueError('Invalid record binding.')
            spec[group.key]=group
    if not spec:
        raise ValueError('Missing permanent document declarations.')
    manifest(workspace,None,spec)
    return spec


def component_hosts(workspace):
    # Convention: the blueprint and its module package have the same name.
    # Extra hosts can render the same picker, never grant a record permission.
    hosts={'documents'}
    for module in discover(workspace).values():
        hosts.add(module.resolve.__module__.split('.')[-2])
        hosts.update(module.blueprints)
    return frozenset(hosts)


def manifest(workspace,c,spec=None):
    groups=[]
    for module in (spec if spec is not None else discover(workspace)).values():
        fields=[]
        for field in module.fields:
            choices=list(field.options or (() if field.generic or field.catalog else (('file',field.label),)))
            if field.catalog and c is not None:
                # Catalogs must enumerate only authorized document choices in this database.
                choices=[('catalog.'+str(identity(pk)),label) for pk,label in field.catalog(c)]
            if len({valid(k) for k,v in choices if v})!=len(choices) or not field.label:
                raise ValueError('Missing or duplicate document option.')
            fields.append([valid(field.key),field.label,field.generic,choices])
        if len({f[0] for f in fields})!=len(fields):
            raise ValueError('Duplicate permanent field.')
        groups.append([module.key,module.label,module.table,fields])
    return groups


def identity(value):
    required(str(value).isdigit() and len(str(value))<=19 and 0<int(value)<2**63,
             'Invalid permanent identity.',400)
    return int(value)


def db():
    return current_app.extensions['sqlalchemy'].session


def rows(c,sql,**values):
    return [dict(r) for r in c.execute(text(sql),values).mappings()]


def one(c,sql,**values):
    result=rows(c,sql,**values)
    return result[0] if result else None


def enc(value):
    return json.dumps(value,default=str,sort_keys=True,ensure_ascii=False)


def audit(c,actor,op,entity,pk,before=None,after=None):
    c.execute(text("""INSERT INTO apex_doc_events(happened,actor_id,operation,entity,entity_id,file_id,prior,result)
        VALUES(now(),:actor,:op,:entity,:pk,:file,CAST(:old AS json),CAST(:new AS json))"""),
        dict(actor=actor,op=op,entity=entity,pk=pk,file=pk if entity=='file' else None,
             old=enc(before),new=enc(after)))


def reconcile(c,workspace,*,revision=None,spec=None):
    """Run inside PRE_DEPLOY, or the transaction changing a dynamic code catalog.
    Older deployments can never mark declarations from a newer release retired.
    """
    release=int(revision or BUILD)
    c.execute(text("SELECT pg_advisory_xact_lock(hashtext('apex-document-manifest'))"))
    groups=manifest(workspace,c,spec)
    fingerprint=sha256(enc(groups).encode()).hexdigest()
    state=one(c,'SELECT * FROM apex_doc_state WHERE workspace=:w FOR UPDATE',w=workspace)
    if state and (state['revision']>release or
                  (state['revision']==release and state['manifest']==fingerprint)):
        return 0
    previous={};seen=set();count=0
    for kind in ('modules','fields','types'):
        for row in rows(c,'SELECT * FROM apex_doc_'+kind):
            key=(kind,row.get('field_id',row.get('module_id')),row['code'])
            previous[key]=row

    def upsert(bucket,link,code,**meta):
        nonlocal count
        kind=bucket
        key=(kind,link,code)
        seen.add(key)
        old=previous.get(key)
        if old and kind=='types' and old['custom']:
            raise ValueError('Reserved administrator type key.')
        meta['registered']=True
        table='apex_doc_'+kind
        if old:
            if kind=='modules' and old['kind']!=meta['kind']:
                raise ValueError('An existing document group cannot change record ownership.')
            if kind=='fields' and old['generic']!=meta['generic']:
                raise ValueError('A generic attachment cannot become a program field.')
            if all(old[k]==v for k,v in meta.items()):
                return old['id']
            attrs=', '.join(f'{k}=:{k}' for k in meta)
            if kind!='fields':
                attrs+=', version=version+1'
            new=one(c,f'UPDATE {table} SET {attrs} WHERE id=:pk RETURNING *',pk=old['id'],**meta)
        else:
            meta['code']=code
            if kind=='fields':
                meta['module_id']=link
            else:
                meta['version']=1
            if kind=='types':
                meta.update(field_id=link,custom=False,enabled=True,sort_key=len(seen)*10,policy=enc(DEFAULT))
            attrs=', '.join(meta)
            vals=', '.join('CAST(:policy AS json)' if k=='policy' else ':'+k for k in meta)
            new=one(c,f'INSERT INTO {table} ({attrs}) VALUES ({vals}) RETURNING *',**meta)
        count+=1
        audit(c,None,'registry',kind,new['id'],old,new)
        return new['id']

    for key,label,table,fields in groups:
        mid=upsert('modules',None,key,title=label,kind=table)
        # Reuse the approved Healthcare inventory damage destination on first
        # installation only. Each action subsequently has independent settings.
        shelf = workspace == 'healthcare' and key == 'shelf'
        if shelf and ('modules',None,key) not in previous:
            c.execute(text("""UPDATE apex_doc_modules m SET
                base_id=o.base_id,base_path=o.base_path,drive=o.drive
                FROM apex_doc_modules o WHERE m.id=:mid AND o.code='physical'"""),dict(mid=mid))
        for k,title,generic,choices in fields:
            fid=upsert('fields',mid,k,title=title,generic=generic)
            for choice,caption in choices:
                new_issue = key=='physical' and k=='issue_damage' and ('types',fid,choice) not in previous
                tid=upsert('types',fid,choice,title=caption)
                if shelf and ('types',fid,choice) not in previous:
                    seed=one(c,"""SELECT t.* FROM apex_doc_modules m
                        JOIN apex_doc_fields f ON f.module_id=m.id JOIN apex_doc_types t ON t.field_id=f.id
                        WHERE m.code='physical' AND f.code='issue_damage' AND t.code='file'""") or {}
                    initial=dict(seed.get('policy') or DEFAULT,required=True,naming='reference_type')
                    actual=one(c,"""UPDATE apex_doc_types SET required_since=now(),policy=CAST(:policy AS json),
                        folder=:folder,path=:path,drive=:drive WHERE id=:tid RETURNING *""",
                        tid=tid,policy=enc(initial),folder=seed.get('folder'),path=seed.get('path'),drive=seed.get('drive'))
                    audit(c,None,'initial_policy','types',tid,after=actual)
                if new_issue:
                    c.execute(text("""UPDATE apex_doc_types n SET
                        enabled=o.enabled,folder=o.folder,path=o.path,drive=o.drive,
                        policy=o.policy,required_since=o.required_since
                        FROM apex_doc_types o JOIN apex_doc_fields f ON o.field_id=f.id
                        WHERE f.module_id=:mid AND f.code='damage' AND o.code='file' AND n.id=:tid"""),
                        dict(mid=mid,tid=tid))
    for key,row in previous.items():
        kind=key[0]
        if key not in seen and row['registered'] and not row.get('custom'):
            new=one(c,f'UPDATE apex_doc_{kind} SET registered=false WHERE id=:id RETURNING *',id=row['id'])
            audit(c,None,'retire',kind,row['id'],row,new)
            count+=1
    c.execute(text("""INSERT INTO apex_doc_state(workspace,revision,manifest,approved)
          VALUES(:w,:rev,:fp,false) ON CONFLICT(workspace) DO UPDATE SET revision=:rev,manifest=:fp"""),
          dict(w=workspace,rev=release,fp=fingerprint))
    return count


def deploy(workspace, *, verify_only=False):
    from sqlalchemy import create_engine
    from ..configuration import database_url
    engine=create_engine(database_url(workspace),connect_args={'connect_timeout':6})
    try:
        with engine.begin() as c:
            c.execute(text("SET LOCAL lock_timeout='4s'"))
            changes=0 if verify_only else reconcile(c,workspace)
            diagnostics(workspace,c)
            return changes
    finally:
        engine.dispose()


def diagnostics(workspace,c=None):
    spec=discover(workspace)
    actual=manifest(workspace,c)
    if c is not None:
        state=one(c,'SELECT * FROM apex_doc_state WHERE workspace=:w',w=workspace)
        if not state or (state['revision']<=int(BUILD) and
                state['manifest']!=sha256(enc(actual).encode()).hexdigest()):
            raise ValueError('Document registry is out of date. Run the normal PRE_DEPLOY job.')
        if state['revision']==int(BUILD):
            # Verify the real registration rows, including empty generic fields.
            # Never scan attached files or require a Microsoft connection.
            expected={(m,ml,kind,f,fl,g,k,title) for m,ml,kind,fields in actual
                      for f,fl,g,choices in fields for k,title in choices or [(None,None)]}
            found=set(c.execute(text("""SELECT m.code,m.title,m.kind,f.code,f.title,f.generic,t.code,t.title
                FROM apex_doc_modules m JOIN apex_doc_fields f ON f.module_id=m.id AND f.registered
                LEFT JOIN apex_doc_types t ON t.field_id=f.id AND t.registered AND NOT t.custom
                WHERE m.registered""")).tuples())
            if found!=expected:
                raise ValueError('Document field registry drift. Review registration before cutover.')
    return {k:[f.key for f in v.fields] for k,v in spec.items()}


def applicable(row,created):
    since=row.get('required_since')
    if not (row.get('enabled') and row.get('policy', {}).get('required') and
            row.get('effective', True) and since and created):
        return False
    if created.tzinfo is None:
        created=created.replace(tzinfo=timezone.utc)
    return created>=since

