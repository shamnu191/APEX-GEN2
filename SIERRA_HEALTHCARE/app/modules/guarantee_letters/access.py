"""Independent GL authorization; a GL grant never grants ASN authority."""
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
from SIERRA_HEALTHCARE.app.core.security import module_permissions


def require(user, action='view'):
    authorize(user, 'warehouse_gl', action in ('create','link'))
    if getattr(user,'access_status','ACTIVE') != 'ACTIVE':
        raise PermissionError('An active Healthcare account is required.')
    if action == 'print':authorize(user,'gl_print')
    if action == 'void':authorize(user,'gl_void',True)
    if action == 'link':
        from SIERRA_HEALTHCARE.app.modules.asn_booking.access import require_action
        require_action(user,'create'); require_action(user,'allocate')


def rights(user):
    from SIERRA_HEALTHCARE.app.modules.asn_booking.access import require_action
    result={key:False for key in ('create','print','void','link','approve')}
    for key in result:
        try:
            if key=='approve':require_action(user,'status')
            else:require(user,key)
            result[key]=True
        except PermissionError:pass
    return result
