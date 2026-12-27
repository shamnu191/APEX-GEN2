from apex_runtime.documents.registry import Field, Module, Owner
from ...independent.ownership import document_record_read
from ...extensions import db


def check(kind, pk):
    from .access import doc_target
    from werkzeug.exceptions import Forbidden, NotFound
    doc_target(kind, pk)
    try:
        doc_target(kind, pk, True)
        return True
    except (Forbidden, NotFound, PermissionError):
        return False


@document_record_read()
def order(user, pk):
    from .models import Work
    edit=check('work',pk)
    obj=db.session.get(Work,pk)
    # The detail page is shared with planning, production and dispatch. Use
    # the same exact order stage and assigned line as its edit control.
    from .common import can
    editable = can('confirmed' if obj.confirmed else 'orders', True, obj.line_id)
    return Owner(obj.item_line_reference, edit, obj.created_at,
                 remove_fields=frozenset(('evidence','attachments')) if editable else frozenset())


@document_record_read()
def requirement(user, pk):
    from .material_models import Requirement
    from .models import Work
    edit=check('requirement',pk)
    obj=db.session.get(Requirement,pk)
    work=db.session.get(Work,obj.work_id)
    return Owner(work.item_line_reference+'-'+str(obj.id), edit, work.created_at)


@document_record_read()
def shipment(user, pk):
    from .shipping_models import Load
    edit=check('load',pk)
    obj=db.session.get(Load,pk)
    return Owner(obj.dispatch.dispatch_ref if obj.dispatch_id else obj.ready.ready_ref, edit, obj.created_at)


def evidence():
    return (Field('evidence','Private document'), Field('attachments','Attachments',generic=True))


DOCUMENTS = (Module('work','Sales Orders','flow_work',order,evidence()),
             Module('requirement','Material Requirements','flow_requirement',requirement,evidence()),
             Module('load','Dispatches','flow_load',shipment,(*evidence(),Field('dispatch','Dispatch document')),'Record delivery'))
