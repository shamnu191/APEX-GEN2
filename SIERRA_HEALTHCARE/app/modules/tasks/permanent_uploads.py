"""Task membership is local to the signed-in workspace."""
from apex_runtime.documents.registry import Field, Module
from apex_runtime.documents.task_files import resolve_task
from .services import can_team_edit, can_team_view


def task(user, pk, *, lock=False):
    return resolve_task(user, pk, can_team_view, can_team_edit, lock=lock)


def locked_task(user, pk):
    return task(user, pk, lock=True)


DOCUMENTS = (Module('tasks', 'Tasks', 'task_attachments', task,
                    (Field('attachments', 'Task attachment'),),
                    action='Optional task attachments', resolve_for_reservation=locked_task),)
