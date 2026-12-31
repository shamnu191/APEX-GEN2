"""Microsoft Graph, application credentials only. All wire data stays inside this adapter."""
import base64
import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import threading
import time
import uuid
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
from urllib.parse import quote, urlencode, urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization.pkcs12 import load_key_and_certificates

ROOTS = {'healthcare': 'Sierra-Healthcare', 'life': 'Sierra-Life'}
CHUNK = 320 * 1024 * 4
GRAPH = 'https://graph.microsoft.com/v1.0'
PREFIX = 'APEX_ONEDRIVE_'
GRANT = 'Files.SelectedOperations.Selected'
BOUNDARY_POLICY = '0369-apex-boundary-v2'
LIMIT = 32 * 1024 * 1024


class Problem(Exception):
    def __init__(self, message, status=409, *, remote=0):
        super().__init__(message)
        self.status, self.remote = status, remote


def required(ok, message='Access denied.', status=403):
    if not ok:
        raise Problem(message, status)


def value(key):
    return os.environ.get(PREFIX+key, '').strip()


def enabled():
    return value('ENABLED').lower() == 'true'


def identifier(raw):
    required(isinstance(raw, str) and re.fullmatch(r'[A-Za-z0-9!_~.-]{1,300}', raw)
             and raw not in ('.','..'), 'Invalid OneDrive identity.', 400)
    return raw


def b64(data):
    return base64.urlsafe_b64encode(data).decode('ascii').rstrip('=')


def encode(data):
    return b64(json.dumps(data, separators=(',', ':')).encode())


def short_wait(headers, attempt):
    try:
        after = headers.get('retry-after','1')
        wait = int(after) if after.isdigit() else int(parsedate_to_datetime(after).timestamp()-time.time()+1)
    except Exception:
        return False
    if attempt or wait > 3:
        return False
    time.sleep(max(0,wait))
    return True


def connect(url, *, capability=False):
    # Never follow a redirect with a bearer token or reuse a session URL as a Graph URL.
    parsed = urlsplit(url)
    host = parsed.hostname or ''
    good = (host.endswith(('.sharepoint.com','.sharepoint-df.com','.1drv.com',
                           '.onedrive.com','.sharepointonline.com')) if capability
            else host in ('graph.microsoft.com','login.microsoftonline.com'))
    required(good and parsed.scheme=='https' and parsed.port in (None,443)
             and not parsed.username and not parsed.password and not parsed.fragment,
             'Microsoft returned an unsupported transfer address.', 502)
    return http.client.HTTPSConnection(host, timeout=12, context=ssl.create_default_context()), (
        parsed.path + ('?'+parsed.query if parsed.query else ''))


def wire(method, url, headers, body=None, *, capability=False, sink=None):
    for attempt in range(2):
        conn = None
        try:
            conn, path = connect(url, capability=capability)
            conn.request(method, path, body=body, headers=headers)
            response=conn.getresponse()
            code=response.status
            hdr={k.lower():v for k,v in response.getheaders()}
            if code in (429,503) and method!='DELETE' and (method in ('GET','PUT') or code==429) and short_wait(hdr,attempt):
                continue
            if sink and code == 200:
                while True:
                    piece=response.read(65536)
                    if not piece:
                        break
                    sink(piece)
                return code, hdr, {}
            payload=response.read(2**20+1)
            required(len(payload)<=2**20, 'Microsoft response exceeded its limit.',502)
            try:
                decoded=json.loads(payload) if payload else {}
            except (TypeError,ValueError):
                decoded={}
            return code,hdr,decoded if isinstance(decoded,dict) else {}
        except Problem:
            raise
        except (OSError, ValueError, http.client.HTTPException, ssl.SSLError, socket.timeout):
            raise Problem('OneDrive did not confirm the operation. Retry or ask an administrator to review it.',503) from None
        finally:
            if conn:
                conn.close()


class Identity:
    def __init__(self):
        try:
            self.tenant=str(uuid.UUID(value('TENANT_ID')))
            self.client=str(uuid.UUID(value('CLIENT_ID')))
        except ValueError:
            raise Problem('Check the tenant and application IDs in the runtime settings.') from None
        self.drive=identifier(value('DRIVE_ID'))
        self.root=identifier(value('ROOT_FOLDER_ID'))
        self.url='https://login.microsoftonline.com/'+self.tenant+'/oauth2/v2.0/token'
        self.token_value=''
        self.until=0
        self.lock=threading.Lock()
        bundle=value('CERT_PFX_B64')
        password=os.environ.get(PREFIX+'CERT_PFX_PASSWORD','')
        pem=value('PRIVATE_KEY')
        self.secret=value('CLIENT_SECRET')
        mark=re.sub(r'[\s:\u200e\u200f]','',value('CERT_THUMBPRINT')).lower()
        required(sum(map(bool,(bundle or password,pem,self.secret)))==1 and bool(bundle)==bool(password),
                 'Configure exactly one complete OneDrive credential method.')
        self.method='PFX' if bundle else 'PEM' if pem else 'Test secret'
        self.expiry=None
        if self.secret:
            required(not mark and value('ALLOW_TEST_SECRET')=='true' and not enabled(),
                     'Test secrets require explicit test approval with uploads disabled.')
            stamp='test'
        else:
            try:
                if bundle:
                    key,cert,_=load_key_and_certificates(base64.b64decode(bundle,validate=True),password.encode())
                else:
                    # A combined PEM must include the leaf certificate to verify its validity.
                    data=pem.replace('\\n','\n').encode()
                    cert=x509.load_pem_x509_certificate(data)
                    key=serialization.load_pem_private_key(data,password=None)
                required(cert and isinstance(key,rsa.RSAPrivateKey) and key.key_size>=2048 and
                         key.public_key().public_numbers()==cert.public_key().public_numbers(),
                         'The signing key and certificate do not match.')
                stamp=cert.fingerprint(hashes.SHA256()).hex()
                required(mark in (cert.fingerprint(hashes.SHA1()).hex(),stamp),
                         'The runtime certificate thumbprint does not match.')
                self.key=key
                self.cert_hash=b64(bytes.fromhex(stamp))
                self.start=cert.not_valid_before_utc
                self.expiry=cert.not_valid_after_utc
                self.check_time()
            except Problem:
                raise
            except Exception:
                raise Problem('Cannot unlock the certificate. Check the bundle, password and private key.') from None
        self.fingerprint=hashlib.sha256(encode([self.tenant,self.client,self.drive,self.root,stamp,BOUNDARY_POLICY]).encode()).hexdigest()

    def check_time(self):
        if self.expiry:
            required(self.start <= datetime.now(timezone.utc) < self.expiry,
                     'The OneDrive certificate is expired or not yet valid.')
        else:
            required(not enabled() and value('ALLOW_TEST_SECRET')=='true','Test credentials are disabled.')

    def token(self, rejected=None):
        self.check_time()
        with self.lock:
            if self.token_value and self.token_value!=rejected and time.monotonic()<self.until:
                return self.token_value
            params=dict(client_id=self.client,scope='https://graph.microsoft.com/.default',grant_type='client_credentials')
            if self.secret:
                params['client_secret']=self.secret
            else:
                now=int(time.time())
                claims=dict(iss=self.client,sub=self.client,aud=self.url,nbf=now-10,iat=now,exp=now+300,jti=str(uuid.uuid4()))
                data=encode({'alg':'PS256','typ':'JWT','x5t#S256':self.cert_hash})+'.'+encode(claims)
                sig=self.key.sign(data.encode('ascii'),padding.PSS(mgf=padding.MGF1(hashes.SHA256()),salt_length=32),hashes.SHA256())
                params.update(client_assertion_type='urn:ietf:params:oauth:client-assertion-type:jwt-bearer',
                              client_assertion=data+'.'+b64(sig))
            code,_,v=wire('POST',self.url,{'Content-Type':'application/x-www-form-urlencoded'},urlencode(params))
            required(code==200 and v.get('access_token') and v.get('token_type','').lower()=='bearer',
                     'Entra refused application authentication. Check certificate registration, tenant and consent.',503)
            token=v['access_token']
            # A supplementary deny check only. Microsoft validates its own tokens,
            # and the mandatory live outside-folder check also applies to opaque tokens.
            if token.count('.')==2:
                try:
                    info=json.loads(base64.urlsafe_b64decode(token.split('.')[1]+'==='))
                except Exception:
                    info={}
                if 'roles' in info or 'scp' in info:
                    required(not info.get('scp') and set(info.get('roles',[]))=={GRANT},
                             'The application must have only the selected-file application permission.')
            self.until=time.monotonic()+max(0,min(3600,int(v.get('expires_in',0)))-180)
            self.token_value=token
            return token


@lru_cache(maxsize=1)
def identity():
    return Identity()


class _GraphItemNotFound(Problem):
    """Exact Graph error. Only explicit, corroborated absence checks may accept it."""


def failure(status, payload=None):
    if status in (404,410):
        error=payload.get('error') if isinstance(payload,dict) else None
        # Don't retain provider messages or infer an error code from text.
        exact=(status==404 and isinstance(error,dict) and error.get('code')=='itemNotFound'
               and not any(field in payload for field in ('id','value','folder','file','remoteItem')))
        kind=_GraphItemNotFound if exact else Problem
        return kind('OneDrive item unavailable. An administrator must review the original location.',409,remote=status)
    if status in (409,412):
        return Problem('The name is already in use or the file has changed. Nothing was overwritten.',409,remote=status)
    if status in (401,403):
        return Problem('OneDrive denied this action. Verify the selected folder grant and application identity.',403,remote=status)
    return Problem('OneDrive did not confirm this action. Retry later or review the pending document.',503,remote=status)


class TransferStopped(Problem):
    """The session closed without a final write."""


class Graph:
    def __init__(self,workspace):
        self.workspace=workspace
        self.auth=identity()
        self.auth.check_time()
        self.drive=self.auth.drive
        self.root=self.auth.root
        self.fingerprint=self.auth.fingerprint
        self.prefix=GRAPH+'/drives/'+self.drive+'/items/'
        self.cache={}
        self.deadline=time.monotonic()+100

    def remaining(self):
        required(time.monotonic()<self.deadline,
                 'OneDrive operation expired. Refresh before retrying.',503)

    def call(self,method,path,body=None,headers=None,*,content=None):
        self.remaining()
        url=self.prefix+path
        h={'Accept':'application/json', **(headers or {})}
        encoded=None
        if body is not None:
            h['Content-Type']='application/json'
            encoded=json.dumps(body).encode()
        token=self.auth.token()
        for n in range(2):
            code,meta,data=wire(method,url,{**h,'Authorization':'Bearer '+token},encoded,sink=content)
            if code!=401 or n or method=='DELETE':
                break
            token=self.auth.token(rejected=token)
        if content and code in (302,303):
            code,_,_=wire('GET',meta.get('location',''),{},capability=True,sink=content)
        if code not in (200,201,204):
            raise failure(code,data)
        return data,code

    def get(self,key):
        return self.call('GET',identifier(key))[0]

    def folder(self,key):
        if key not in self.cache:
            item=self.get(key)
            required(item.get('id')==key and isinstance(item.get('folder'),dict)
                     and not any(k in item for k in ('deleted','remoteItem','error','file'))
                     and item.get('parentReference',{}).get('driveId')==self.drive,
                     'Choose a real folder in the configured drive.')
            self.cache[key]=item
        return self.cache[key]

    def children(self,key,*,observed=None,strict=False):
        base=identifier(key)+'/children'
        url=base+'?$select=id,name,folder,parentReference,remoteItem&$top=200'
        for _ in range(250):
            page,status=self.call('GET',url)
            if strict:
                required(status==200 and 'error' not in page and '@odata.deltaLink' not in page
                         and ('@odata.nextLink' not in page or
                              (isinstance(page['@odata.nextLink'],str) and page['@odata.nextLink'])),
                         'Incomplete folder verification. Check access and retry.',409)
            required(isinstance(page.get('value'),list),'Cannot enumerate this folder.',502)
            if observed is not None:
                # Include the entire page already received, without fetching another.
                observed.update(o.get('id') for o in page['value'] if isinstance(o,dict))
            for obj in page['value']:
                if strict:
                    required(isinstance(obj,dict),'Invalid folder entry. Retry verification.',409)
                yield obj
            after=page.get('@odata.nextLink')
            if not after:
                return
            required(after.startswith(self.prefix+base+'?'),'Unexpected Microsoft folder pagination.',502)
            url=after[len(self.prefix):]
        raise Problem('Folder listing exceeded the supported size. Use smaller folders.')

    def parent_boundary(self,parent):
        """Negative probe only: IDs, never names, contents or folder controls.

        A selected-grant OneDrive can security-trim the parent collection
        instead of rejecting parent metadata. Verify the entire collection;
        reject any other ID or incomplete response, even on a later page.
        """
        base=identifier(parent)+'/children'
        query=base+'?$select=id&$top=200'
        seen=set()
        for n in range(250):
            required(query not in seen,'Repeated boundary page. Cannot verify isolation.',502)
            seen.add(query)
            try:
                page,_=self.call('GET',query)
            except Problem as e:
                if n==0 and e.remote==403:
                    return 'denied'
                raise Problem('Unable to verify the Apex folder boundary. Check the application grant.') from None
            required(isinstance(page,dict) and isinstance(page.get('value'),list),
                     'Unable to verify the Apex folder boundary.',502)
            for obj in page['value']:
                required(isinstance(obj,dict) and obj.get('id')==self.root,
                         'An item outside Apex is visible. Restrict application access before proceeding.')
            after=page.get('@odata.nextLink')
            if not after:
                return 'filtered'
            required(isinstance(after,str) and after.startswith(self.prefix+base+'?'),
                     'Unexpected boundary pagination. Cannot verify isolation.',502)
            query=after[len(self.prefix):]
        raise Problem('Unable to finish checking the Apex folder boundary.',502)

    def outside_denial(self,key,known,*,confirmed=False):
        # An administrator independently identifies an existing folder outside
        # Apex. The only request here is a read-only metadata-ID denial probe.
        # A successful response is never shown or used as a selectable folder.
        key=identifier(key)
        required(key.casefold() not in {v.casefold() for v in known if isinstance(v,str)},
                 'Choose an existing test folder outside Apex, separate from the drive, parent and workspace folders.',400)
        try:
            self.call('GET',key+'?$select=id')
        except Problem as e:
            if e.remote==403:
                return 403
            if e.remote==404 and isinstance(e,_GraphItemNotFound):
                if confirmed is True:
                    return 404
                raise Problem('OneDrive returned itemNotFound. Independently verify the exact folder ID outside Apex in this drive and confirm it for production. A 404 alone is inconclusive.') from None
            raise Problem('The outside-folder denial was inconclusive. Confirm the correct existing folder ID and application grant.') from None
        raise Problem('Access to the outside test folder was allowed. Restrict application access before proceeding.')

    def test(self, *, outside=None, require_outside=False, outside_confirmed=False):
        # All positive checks use this same application identity and drive.
        # The outside probe must be the final step of this explicit test.
        self.boundary_result=None
        root=self.folder(self.root)
        required(root.get('name')=='Apex' and isinstance(root.get('folder'),dict)
                 and 'deleted' not in root and 'error' not in root,
                 'Configured root must be the authorized Apex folder.')
        parent=identifier(root['parentReference'].get('id'))
        boundary=self.parent_boundary(parent)
        nodes=list(self.children(self.root))
        result={}
        known={self.drive,self.root,parent,'root'}
        for ws,name in ROOTS.items():
            found=[v for v in nodes if v.get('name')==name and 'folder' in v]
            required(len(found)==1,'The exact workspace folders must exist under Apex.')
            kid=self.folder(identifier(found[0]['id']))
            required(kid['parentReference'].get('id')==self.root and kid.get('name')==name
                     and isinstance(kid.get('folder'),dict) and 'deleted' not in kid and 'error' not in kid,
                     'Workspace folder mismatch.')
            next(self.children(kid['id'],observed=known),None)
            result[ws]=kid['id']
        required(len(set(result.values()))==len(ROOTS),'Workspace folder identities must differ.')
        required(not require_outside or outside,
                 'For production approval, enter the ID of a known existing folder outside Apex. Do not grant APEX access to it.',400)
        known.update(result.values())
        # Also reject any already visible immediate Apex children as canaries.
        known.update(v.get('id') for v in nodes if isinstance(v,dict))
        confirmed=(require_outside is True and outside_confirmed is True and self.auth.method!='Test secret')
        status=self.outside_denial(outside,known,confirmed=confirmed) if outside else None
        self.boundary_result={'parent_listing':boundary,'outside_denied':status in (403,404),
                              'outside_status':status,'outside_confirmed':bool(outside and confirmed)}
        return result[self.workspace]

    def anchor(self,key):
        root=self.folder(self.root)
        node=self.folder(key)
        required(root.get('name')=='Apex' and node.get('name')==ROOTS[self.workspace]
                 and node['parentReference'].get('id')==self.root,'Workspace root changed. Test the connection again.')
        self.top=key

    def path(self,key,base=None):
        # Every ancestor is checked by item identity. Path strings are display-only.
        parts=[]
        current=identifier(key)
        seen=set()
        while current!=self.top:
            required(current not in seen and len(seen)<48 and current!=self.root,'Destination is outside this workspace.')
            node=self.folder(current)
            parts.append(node['name'])
            seen.add(current)
            current=identifier(node['parentReference'].get('id'))
        required(not base or ((base==self.top or base in seen) and base!=key),'Select a child of this submodule folder.')
        return '/'.join(['Apex',ROOTS[self.workspace],*reversed(parts)])

    def folders(self,key):
        self.path(key)
        return sorted([dict(id=identifier(o['id']),name=o['name']) for o in self.children(key)
                       if 'folder' in o and not o.get('remoteItem') and o.get('parentReference',{}).get('id')==key],
                      key=lambda o:o['name'].casefold())

    def mkdir(self,parent,name):
        self.path(parent)
        required(isinstance(name,str) and name.strip()==name and 0<len(name)<=120 and
                 not name.endswith('.') and not re.search(r'[\\/:"*?<>|\x00-\x1f]',name),'Choose a valid folder name.',400)
        data,_=self.call('POST',parent+'/children',{'name':name,'folder':{},'@microsoft.graph.conflictBehavior':'fail'})
        child=identifier(data.get('id'))
        self.path(child,parent)
        created=self.folder(child)
        required(created['parentReference'].get('id')==parent and created.get('name')==name,
                 'The new folder could not be verified. Reopen the picker before retrying.')
        return child

    def named(self,folder,name):
        try:
            return self.call('GET',identifier(folder)+':/'+quote(name,safe=''))[0]
        except Problem as exc:
            if exc.remote!=404:
                raise
            return None

    def start(self,folder,name):
        obj,_=self.call('POST',identifier(folder)+':/'+quote(name,safe='')+':/createUploadSession',
                        {'item':{'@microsoft.graph.conflictBehavior':'fail','name':name}})
        required(obj.get('uploadUrl'),'Microsoft did not provide a transfer session.',503)
        return obj['uploadUrl']

    def transfer(self,url,stream,size,cancel=None):
        at=0
        while at<size:
            self.remaining()
            if cancel and cancel.is_set():
                # No final chunk sent. Release only on confirmed cancellation.
                if self.discard(url):
                    raise TransferStopped('Upload cancelled.',409)
                raise Problem('Cancellation unconfirmed. Ask an administrator to review this slot.')
            chunk=stream.read(min(size-at,CHUNK))
            required(chunk,'The upload ended before the declared file size.',400)
            end=at+len(chunk)
            code,_,data=wire('PUT',url,{'Content-Range':f'bytes {at}-{end-1}/{size}',
                                      'Content-Type':'application/octet-stream'},chunk,capability=True)
            if end==size:
                if code not in (201,200):
                    raise failure(code)
                return data
            if code!=202 or not data.get('nextExpectedRanges',[''])[0].startswith(str(end)+'-'):
                raise failure(code)
            at=end

    def discard(self,url):
        try:
            return wire('DELETE',url,{},capability=True)[0]==204
        except Problem:
            return False

    def rename(self,item,tag,name):
        return self.call('PATCH',identifier(item),{'name':name,'@microsoft.graph.conflictBehavior':'fail'},
                         {'If-Match':tag})[0]

    def content(self,item,sink):
        self.call('GET',identifier(item)+'/content',content=sink)

    def removal_item(self,item):
        """Only a precise missing-item response permits further absence checks."""
        try:
            obj,status=self.call('GET',identifier(item))
        except _GraphItemNotFound:
            return None
        required(status==200 and 'error' not in obj and obj.get('id'),
                 'OneDrive did not confirm the original document identity. Retry later.',503)
        required(obj['id']==item,'The OneDrive item ID differs from the original. Administrator review required.',409)
        return obj

    def confirm_absence(self,folder,item,names):
        """Read the original drive and folder again. Never infer success from DELETE alone."""
        self.cache.clear()
        self.anchor(self.top)
        self.path(folder)
        parent=self.folder(folder)
        message='Removal unconfirmed. Check the original OneDrive folder and retry. The attachment slot is still reserved.'
        if item:
            required(self.removal_item(item) is None,message,409)
        expected={name.casefold() for name in names}
        for name in names:
            try:
                self.call('GET',identifier(folder)+':/'+quote(name,safe=''))
            except _GraphItemNotFound:
                continue
            raise Problem('A file still occupies the original location. Review it before retrying. No replacement will be deleted.')
        # An ID or path can be security trimmed. Also require a successful, complete
        # enumeration of the original parent, including all continuation pages.
        seen=set()
        for child in self.children(folder,strict=True):
            ref=child.get('parentReference') or {}
            key=child.get('id')
            required(key and key not in seen and ref.get('driveId')==self.drive and ref.get('id')==folder
                     and isinstance(child.get('name'),str) and child['name']
                     and key!=item and child['name'].casefold() not in expected,message,409)
            seen.add(key)
        count=parent['folder'].get('childCount')
        required(count is None or count==len(seen),message,409)

    def remove(self,item,tag):
        required(isinstance(tag,str) and tag.strip() and not any(c in tag for c in '*\r\n'),'Missing original document version. Review the document.',409)
        data,code=self.call('DELETE',identifier(item),headers={'If-Match':tag})
        required(code==204 and not data,'OneDrive did not confirm removal. Review the document.')

