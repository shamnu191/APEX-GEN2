"""ASN permissions are distinct from Sales PO visibility; never change user roles."""
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate, sales_profile_for_user

WRITE_ACTIONS = ('create', 'upload', 'allocate', 'status', 'date', 'cancel', 'deliver')


def require_action(user, action):
    if action not in WRITE_ACTIONS:
        raise ValueError('Unknown ASN action.')
    authorize(user, 'operations_asn')
    if getattr(user, 'access_status', 'ACTIVE') != 'ACTIVE':
        raise PermissionError('This action requires an active Healthcare user.')
    keys = ('asn_create', 'asn_upload') if action == 'upload' else ('asn_' + action,)
    for key in keys:
        if not module_permissions(user, key).edit:
            label = 'creation' if key == 'asn_create' else key.removeprefix('asn_')
            raise PermissionError(f'You do not have ASN Booking {label} permission.')


def is_healthcare_admin(user):
    """Match core.security.admin_required on the signed-in Healthcare identity."""
    from ...core.workspaces import access_state
    from ...independent.database import target
    return target() == 'healthcare' and access_state(user)['admin']


def require_clear_allocation(user):
    """Whole-ASN clearing is separate from the normal per-line tools."""
    require_action(user, 'allocate')
    if not is_healthcare_admin(user):
        raise PermissionError('Only an active Healthcare administrator can clear ASN allocations in bulk.')


def can_manage_asn(user):
    """Explicit ASN writers can see managed records, including a legacy non-Staff identity.

    A read-only Sales account receives no wider scope. Staff/admin visibility
    otherwise remains the existing policy and still requires module View access.
    """
    if not getattr(user, 'is_active', False) or getattr(user, 'access_status', 'ACTIVE') != 'ACTIVE':
        return False
    if not module_permissions(user, 'operations_asn').view:
        return False
    if not getattr(user, 'staff_access', False) and sales_profile_for_user(user) is not None:
        # A date/status grant alone does not turn a Sales viewer into Operations.
        # Explicit creation rights authorize the cross-area ASN entry workflow.
        return module_permissions(user, 'asn_create').edit
    return any(module_permissions(user, 'asn_' + action).edit for action in WRITE_ACTIONS if action != 'upload')


def line_visibility_predicate(user):
    return None if can_manage_asn(user) else operations_line_scope_predicate(user)
