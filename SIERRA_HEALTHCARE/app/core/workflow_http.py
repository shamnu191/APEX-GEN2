from flask import request,jsonify
from flask_login import current_user
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from SIERRA_HEALTHCARE.app.extensions import db
from .workflow_actions import HealthcareWorkflowAction

def install_errors(bp):
    def invalid(error):
        db.session.rollback()
        data=request.get_json(silent=True) or {};key=data.get('request_key') if isinstance(data,dict) else None
        prior=db.session.scalar(select(HealthcareWorkflowAction.id).where(HealthcareWorkflowAction.actor_id==current_user.id,HealthcareWorkflowAction.request_key==str(key))) if current_user.is_authenticated and key else None
        return jsonify(ok=False,message=str(error),not_applied=prior is None),403 if isinstance(error,PermissionError) else 400
    bp.register_error_handler(ValueError,invalid);bp.register_error_handler(PermissionError,invalid)
    @bp.errorhandler(SQLAlchemyError)
    def conflict(error):
        db.session.rollback()
        return jsonify(ok=False,message='The transaction could not be confirmed. Retry the same request to resolve its result.',not_applied=False),409

def body():
    value=request.get_json(silent=True)
    if not isinstance(value,dict):raise ValueError('A JSON object is required.')
    return value

def commit_result(result):
    db.session.commit();return jsonify(ok=True,result=result)
