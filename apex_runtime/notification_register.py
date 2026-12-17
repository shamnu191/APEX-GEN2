"""Render the normal notification center or the same authorized page without the shell."""
from flask import current_app, render_template, request
from jinja2 import TemplateError
from werkzeug.routing import BuildError


def render_register(**data):
    if request.args.get('plain') != '1':
        try:
            return render_template('notifications/list.html', **data)
        except (TemplateError, BuildError) as exc:
            # Data has already passed the normal feed grants and filters. Never
            # catch authentication, authorization, database or HTTP failures here.
            current_app.logger.warning('notifications.list_notifications shell unavailable (%s)',
                                       type(exc).__name__, exc_info=True)
    return current_app.jinja_env.get_template('notifications/plain.html').render(**data)

