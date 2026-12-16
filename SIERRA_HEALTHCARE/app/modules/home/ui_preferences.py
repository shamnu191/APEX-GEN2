"""Small per-user display choices in the existing PostgreSQL preference owner."""
import re
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.modules.home.models import UserDashboardLayout


def read_preferences(user):
    # Shared presentation settings live on the same owner as the Analytics
    # layout. Ordinary pages never need its private widget ordering.
    public_settings = UserDashboardLayout.ui_preferences.op("-")("_widget_order")
    value=db.session.execute(select(public_settings).where(UserDashboardLayout.user_id==user.id)).scalar_one_or_none()
    return value or {}


def save_preference(user,key,value):
    if not re.fullmatch(r'(filters\.[a-z_]+\.[a-z_]+|workspace_tabs|item_analysis_expanded|attention|customer_factory_language)',key):raise ValueError('Unknown display preference.')
    if key.startswith('filters.'):
        if not isinstance(value,list) or len(value)>40 or any(not isinstance(v,str) or not re.fullmatch(r'[a-z_]{1,60}',v) for v in value):raise ValueError('Invalid filter selection.')
        value=list(dict.fromkeys(value))
    elif key=='workspace_tabs':
        from apex_runtime.workspace_tabs import validate
        from SIERRA_HEALTHCARE.app.core.quick_modules import catalog
        value=validate(value,catalog(user)[0])
    elif key=='item_analysis_expanded':
        if not isinstance(value,bool):raise ValueError('Invalid summary preference.')
    elif key=='customer_factory_language':
        if value not in ('en','ar'):
            raise ValueError('Choose English or Arabic.')
    elif key=='attention':
        from SIERRA_HEALTHCARE.app.modules.home.attention import allowed_categories
        allowed={r['key'] for r in allowed_categories(user)}
        if value is not None:
            if not isinstance(value,dict) or not isinstance(value.get('categories'),list) or value.get('limit') not in (5,10,15,20):raise ValueError('Invalid attention settings.')
            if len(value['categories'])>30 or any(not isinstance(k,str) or k not in allowed for k in value['categories']):raise ValueError('Choose only authorized categories.')
            value={'categories':list(dict.fromkeys(value['categories'])),'limit':value['limit']}
    # Serialize with Home layout writes even when this user has no layout yet.
    db.session.execute(select(User.id).where(User.id==user.id).with_for_update())
    layout=db.session.execute(select(UserDashboardLayout).where(UserDashboardLayout.user_id==user.id).with_for_update()).scalar_one_or_none()
    if layout is None:layout=UserDashboardLayout(user_id=user.id);db.session.add(layout)
    prefs=dict(layout.ui_preferences or {})
    if value is None:prefs.pop(key,None)
    else:prefs[key]=value
    layout.ui_preferences=prefs
    db.session.flush()
    return prefs
