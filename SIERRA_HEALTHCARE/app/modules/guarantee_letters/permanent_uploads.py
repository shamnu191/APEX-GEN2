from flask import abort
from sqlalchemy import select
from apex_runtime.documents.registry import Field, Module, Owner
from ...core.security import module_permissions
from ...extensions import db


def letter(user, pk):
    from .access import require, rights
    from .queries import get_letter
    require(user)
    obj = get_letter(user, pk, details=False)
    return Owner(obj.reference, rights(user)['create'], obj.created_at, obj.document_status == 'Issued')


DOCUMENTS = (Module('letters', 'Generated GL', 'healthcare_guarantee_letters', letter, (
    Field('letter', 'Guarantee Letter'), Field('attachments', 'Attachments', generic=True))),)
