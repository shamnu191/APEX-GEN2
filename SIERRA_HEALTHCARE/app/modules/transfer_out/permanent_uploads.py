from apex_runtime.documents.registry import Field, Module


def sheet(user, pk):
    from .verification import owner
    return owner(user, pk)


def reserve(user, pk):
    from .verification import owner
    return owner(user, pk, lock=True)


DOCUMENTS = (
    Module('transfer_verification', 'Transfer Out', 'transfer_verifications', sheet,
           (Field('signed', 'Signed Transfer Out Verification'),),
           action='Confirm Transfer Out', blueprints=('customer_delivery',),
           resolve_for_reservation=reserve),
)
