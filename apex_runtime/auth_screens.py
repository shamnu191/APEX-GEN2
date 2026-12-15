"""Presentation and cache controls shared by the existing authentication screens.

This module never reads an account or connects to either workspace database.
"""
from flask import current_app, flash, g, render_template, request, session
from flask_wtf.csrf import CSRFError

AUTH_SCREEN_ENDPOINTS = frozenset({
    'auth.login', 'auth.forgot_password', 'auth.change_password',
    'auth.self_password', 'auth.admin_self_password', 'auth.back_to_login',
})


def install_auth_screen_handlers(blueprint, *, login_form_factory):
    @blueprint.after_request
    def protect_password_screen(response):
        if request.endpoint in AUTH_SCREEN_ENDPOINTS:
            response.headers['Cache-Control'] = 'no-store, private'
            response.headers['Pragma'] = 'no-cache'
            # Flask-WTF requires a matching Referer on HTTPS form posts.
            # Send it only to this origin. Suppressing it altogether made a
            # fresh login or password form look expired behind the proxy.
            response.headers['Referrer-Policy'] = 'same-origin'
        return response

    @blueprint.errorhandler(CSRFError)
    def expired_password_form(error):
        if request.endpoint not in AUTH_SCREEN_ENDPOINTS:
            return error.get_response()
        # The rejected form performs no password change. Generate a fresh CSRF
        # token so Back to Login works even after an expired form submission.
        csrf_key = current_app.config.get('WTF_CSRF_FIELD_NAME', 'csrf_token')
        session.pop(csrf_key, None)
        g.pop(csrf_key, None)
        if request.endpoint == 'auth.login':
            flash('Your sign-in form expired. Enter your credentials again.', 'error')
            return render_template('auth/login.html', form=login_form_factory(formdata=None)), 400
        return render_template('auth/reset_unavailable.html', reset_message=(
            'This sign-in or password-reset form has expired or is no longer valid. '
            'No password changes were saved. Return to login and enter your current credentials.'
        )), 400
