"""Versioned authenticated HTTP boundary; HTTPS required beyond loopback."""
import hashlib
import hmac
import ipaddress
import json
import secrets
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from flask import current_app, request
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from datetime import timedelta
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.independent.database import new_session, target
from .models import FederationNonce

class RemoteError(RuntimeError):
    def __init__(self,message,status=503):
        super().__init__(message);self.status=status

def key():
    value=current_app.config.get('FEDERATION_SERVICE_KEY','')
    if len(value)<32: raise RemoteError('Configure the authenticated application integration key.')
    return value.encode()

def validate_origin(value):
    u=urlsplit(value)
    if u.username or u.password or u.query or u.fragment or u.path not in ('','/'):
        raise RemoteError('Integration origin must contain only scheme, host and port.')
    loopback=u.hostname=='localhost'
    try: loopback=loopback or ipaddress.ip_address(u.hostname or '').is_loopback
    except ValueError: pass
    if u.scheme!='https' and not (u.scheme=='http' and loopback):
        raise RemoteError('Integration requires HTTPS except on local loopback.')
    return value.rstrip('/')

def origin(workspace):
    if current_app.config.get('APEX_COMBINED'):
        return '/life' if workspace == 'life' else ''
    return validate_origin(current_app.config['HEALTHCARE_BASE_URL' if workspace=='healthcare' else 'LIFE_BASE_URL'])

def mac(data): return hmac.new(key(),data,hashlib.sha256).hexdigest()
def encoded(value): return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
def request_mac(sender,stamp,nonce,path,body):
    return mac(b'apex-federation-v1\n'+f'{sender}\n{stamp}\n{nonce}\n{path}\n'.encode()+body)
def response_mac(nonce,body): return mac(b'apex-federation-response-v1\n'+nonce.encode()+b'\n'+body)

def remote_call(operation,payload):
    if not operation or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789_/-' for c in operation):
        raise ValueError('Invalid integration operation.')
    peer='life' if target()=='healthcare' else 'healthcare'
    path='/_integration/v1/'+operation;body=encoded(payload)
    if len(body)>26*1024*1024: raise RemoteError('Integration request exceeds the size limit.',413)
    nonce=secrets.token_hex(24);stamp=str(int(time.time()))
    headers={'Content-Type':'application/json','X-APEX-Source':target(),'X-APEX-Time':stamp,
             'X-APEX-Nonce':nonce,'X-APEX-Signature':request_mac(target(),stamp,nonce,path,body)}
    try:
        try:
            transport=current_app.extensions.get('apex_transport')
            if transport is not None:
                response=transport.send(target(),path,body,headers)
            else:
                response=urlopen(Request(origin(peer)+path,data=body,headers=headers,method='POST'),timeout=15)
        except HTTPError as exc: response=exc
        with response:
            raw=response.get_data() if hasattr(response,'get_data') else response.read(27*1024*1024)
            if len(raw)>26*1024*1024: raise RemoteError('Integration response exceeds the size limit.')
            if not hmac.compare_digest(response.headers.get('X-APEX-Response',''),response_mac(nonce,raw)):
                raise RemoteError('The other application could not provide an authenticated response.')
            data=json.loads(raw)
            if (response.status_code if hasattr(response,'status_code') else response.status)>=400: raise RemoteError(data.get('error','The other application rejected this operation.'),(response.status_code if hasattr(response,'status_code') else response.status))
            return data
    except (URLError,TimeoutError,ConnectionError,OSError,json.JSONDecodeError) as exc:
        raise RemoteError('The other application is unavailable. Retry after its connection is restored.') from exc

def authenticate_request():
    peer='life' if target()=='healthcare' else 'healthcare'
    nonce=request.headers.get('X-APEX-Nonce','');stamp=request.headers.get('X-APEX-Time','')
    try: timely=abs(time.time()-int(stamp))<=120
    except ValueError: timely=False
    if (request.headers.get('X-APEX-Source')!=peer or not timely or len(nonce)!=48
            or any(c not in '0123456789abcdef' for c in nonce)):
        raise RemoteError('Invalid integration authentication.',401)
    raw=request.get_data(cache=True)
    if len(raw)>26*1024*1024: raise RemoteError('Integration request exceeds the size limit.',413)
    expected=request_mac(peer,stamp,nonce,request.path,raw)
    if not hmac.compare_digest(expected,request.headers.get('X-APEX-Signature','')):
        raise RemoteError('Invalid integration signature.',401)
    try:
        with new_session(target()) as s:
            expired=select(FederationNonce.nonce).where(FederationNonce.created_at<utcnow()-timedelta(minutes=5)).limit(1000)
            s.execute(delete(FederationNonce).where(FederationNonce.nonce.in_(expired)))
            s.add(FederationNonce(nonce=nonce));s.commit()
    except IntegrityError as exc: raise RemoteError('Integration request already used.',409) from exc
    payload=request.get_json(silent=True)
    if not isinstance(payload,dict): raise RemoteError('Expected a JSON object.',400)
    return nonce,payload
