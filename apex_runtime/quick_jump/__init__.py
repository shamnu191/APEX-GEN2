"""Stateless, actor-bound Quick Jump. No client record IDs or cached result sets."""
from functools import wraps
from itsdangerous import URLSafeSerializer, BadData
from flask import abort,current_app,g,jsonify,redirect,render_template,request,url_for,make_response
from flask_login import current_user,login_required
from sqlalchemy import text
from .targets import targets, DETAIL_FIELDS
from .query import Query


def actor():
    if (not current_user.is_authenticated or not current_user.is_active
            or getattr(current_user,'must_change_password',False)):
        abort(403)
    return current_user._get_current_object()


def signer():
    return URLSafeSerializer(current_app.secret_key,salt='apex-reference-filter-v1')


def lookup():
    w=current_app.extensions['apex_jump_workspace']
    user=actor()
    if request.content_length and request.content_length>2048:
        abort(400)
    data=request.get_json(silent=True)
    if (not isinstance(data,dict) or data.get('user')!=str(user.id) or data.get('workspace')!=w):
        abort(403)
    value=data.get('value')
    if not isinstance(value,str) or not 0<len(value.strip())<=120 or not value.strip().isprintable():
        abort(400)
    value=value.strip()
    query=Query(w,user,value)
    query.probe()
    rows=[]
    for ep,key,count,direct in query.summary():
        d=query.targets[key]
        token=signer().dumps([w,str(user.id),ep,value,bool(direct and count==1)])
        rows.append(dict(key=key,name=d.name,count=count,icon=d.icon,color=d.color,
                         direct=direct,url=url_for(ep,quick_jump=token)))
    rows.sort(key=lambda row:(not row['direct'],row['name'],row['key']))
    response=jsonify(user=str(user.id),workspace=w,rows=rows)
    response.headers['Cache-Control']='private, no-store'
    return response


def resolve(ep):
    w=current_app.extensions['apex_jump_workspace']
    user=actor()
    try:
        token=request.args.get('quick_jump','')
        if len(token)>1400:
            abort(404)
        owner,uid,dest,value,single=signer().loads(token)
    except (BadData,ValueError,TypeError):
        abort(404)
    if (owner,uid,dest)!=(w,str(user.id),ep):
        abort(404)
    query=Query(w,user,value)
    if not query.scope.allowed(ep):
        abort(403)
    query.probe()
    return query,token,value,single


def scoped_filter(ep,stmt,model):
    if 'quick_jump' not in request.args:
        return stmt
    if not hasattr(g,'apex_jump_query'):
        g.apex_jump_query=resolve(ep)
    query,_,value,_=g.apex_jump_query
    if not hasattr(g,'apex_jump_filter'):
        match=query.records(ep)
        g.apex_jump_filter=(model.id.in_(text(match+' SELECT id FROM matches').bindparams(**query.params))
                            if match else False)
        g.apex_jump_value=value
    return stmt.where(g.apex_jump_filter)


def asn_filter(stmt,model):
    return scoped_filter('asn_booking.index',stmt,model)


def transfer_filter(stmt,model):
    return scoped_filter('transfer_out.list_transfers',stmt,model)


def register(ep,original):
    query,token,value,single=g.apex_jump_query=resolve(ep)
    if ep in ('asn_booking.index','transfer_out.list_transfers') and not single:
        return original()
    page=max(1,min(request.args.get('page',1,type=int) or 1,1000000000))
    choice=request.args.get('jump_record','')
    chosen=None
    if choice:
        key,_,value_id=choice.partition('.')
        if not value_id.isascii() or not value_id.isdigit() or len(value_id)>19 or not (0<int(value_id)<2**63):
            abort(404)
        chosen=(key,int(value_id))
        page=1
    data,total=query.page(ep,page,chosen)
    if chosen and not data:
        abort(404)
    if page>1 and not data:
        return redirect(url_for(ep,quick_jump=token))
    rows=[]
    for result in data:
        group=query.targets[result.kind]
        ref=result.ref
        link=group.link(result.id,ref)
        inline=(result.kind in DETAIL_FIELDS and group.action=='?q')
        if (single and total==1 and result.direct) or chosen:
            if not inline:
                return redirect(link)
            return render_template('components/quick_results.html',jump_title=group.name,
                reset_url=url_for(ep),jump_value=value,detail=ref,record_link=link,
                fields=[(name.replace('_',' ').capitalize(),result.attributes[name])
                        for name in DETAIL_FIELDS[result.kind].split() if result.attributes.get(name) is not None])
        if inline:
            link=url_for(ep,quick_jump=token,jump_record=result.kind+'.'+str(result.id))
        rows.append(dict(id=str(result.id),kind=result.kind,reference=ref,
                         state=result.state or '',link=link,direct=result.direct))
    dest=next(d for d in query.targets.values() if d.endpoint==ep)
    return render_template('components/quick_results.html',rows=rows,total=total,
        jump_value=value,jump_title=dest.name,reset_url=url_for(ep),page=page,
        prev_url=url_for(ep,quick_jump=token,page=page-1) if page>1 else None,
        next_url=url_for(ep,quick_jump=token,page=page+1) if page*10<total else None)


def install(app,workspace):
    if 'apex_jump_workspace' in app.extensions:
        return
    app.extensions['apex_jump_workspace']=workspace
    app.add_url_rule('/quick-jump','quick_jump',login_required(lookup),methods=['POST'])
    def dispatch(ep,original):
        @wraps(original)
        def handler(*args,**kwargs):
            if request.method!='GET' or 'quick_jump' not in request.args:
                return original(*args,**kwargs)
            response=make_response(register(ep,original))
            response.headers['Cache-Control']='private, no-store'
            return response
        return handler
    for ep in {d.endpoint for d in targets(workspace).values()}:
        app.view_functions[ep]=dispatch(ep,app.view_functions[ep])
