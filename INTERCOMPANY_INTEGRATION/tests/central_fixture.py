"""Test-only central identities for disposable loopback PostgreSQL; no business data copy."""
import json,sys,secrets,hashlib
from datetime import timedelta
from sqlalchemy.engine import make_url
from app import create_app
from app.extensions import db
from app.core.models import User
from app.core.timezone import utcnow
from app.federation.models import FederationLoginSession
app=create_app();url=make_url(app.config['SQLALCHEMY_DATABASE_URI'])
assert url.host in {'127.0.0.1','localhost'} and url.database.endswith('_test') and '0151' in url.database
values=json.loads(sys.stdin.read());result={}
with app.app_context():
 for role,username in values.items():
  user=User(username='central_'+username,password_hash='!synthetic-test-identity-no-password',is_admin=False,staff_access=False,is_factory_account=True,is_active=True,access_status='ACTIVE',auth_version=1,must_change_password=False)
  db.session.add(user);db.session.flush();token=secrets.token_urlsafe(48)
  db.session.add(FederationLoginSession(token_hash=hashlib.sha256(token.encode()).hexdigest(),user_id=user.id,auth_version=1,expires_at=utcnow()+timedelta(hours=2)))
  result[role]={'id':user.id,'token':token}
 db.session.commit()
print(json.dumps(result))
