from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func, select

from app.core.audit import add_audit_event
from app.core.models import User
from app.core.security import default_landing_endpoint, password_strength_error
from app.core.timezone import utcnow
from app.extensions import db
from app.modules.email_connections.models import EMAIL_PROVIDER_GOOGLE, EMAIL_PROVIDER_MICROSOFT
from app.modules.email_connections.services import configured_providers, get_connection_for_user, request_password_reset
from app.modules.auth.forms import ChangePasswordForm, ForgotPasswordForm, LoginForm

bp = Blueprint("auth", __name__)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        endpoint = "auth.change_password" if current_user.must_change_password else default_landing_endpoint(current_user)
        return redirect(url_for(endpoint))

    form = LoginForm()
    if form.validate_on_submit():
        username = form.username.data.strip()
        normalized = username.casefold()
        user = db.session.execute(
            select(User).where(func.lower(func.btrim(User.username)) == normalized)
        ).scalar_one_or_none()
        if user and user.is_active and user.check_password(form.password.data):
            user.last_login_at = utcnow()
            add_audit_event(module="auth", action="login", summary=f"User {user.username} signed in.", actor_id=user.id)
            db.session.commit()
            login_user(user, remember=False, fresh=True)
            session["auth_version"] = int(user.auth_version or 1)
            endpoint = "auth.change_password" if user.must_change_password else default_landing_endpoint(user)
            return redirect(url_for(endpoint))

        add_audit_event(module="auth", action="login_failed", summary="Invalid login attempt.")
        db.session.commit()
        flash("Invalid username or password.", "error")

    return render_template("auth/login.html", form=form)


def _email_callback_uris() -> dict[str, str]:
    return {
        EMAIL_PROVIDER_GOOGLE: url_for("email_connections.oauth_callback", provider="google", _external=True),
        EMAIL_PROVIDER_MICROSOFT: url_for("email_connections.oauth_callback", provider="microsoft", _external=True),
    }


@bp.get("/my-profile")
@login_required
def my_profile():
    # Self-service profile identity is always the authenticated User. This route
    # deliberately accepts no user_id/username/email authorization input.
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    connection = get_connection_for_user(current_user.id)
    providers = configured_providers(callback_uri_by_provider=_email_callback_uris())
    if current_user.is_admin:
        role_label = "Administrator"
        user_type = "ERP User"
    elif current_user.sales_profile is not None:
        role_label = current_user.sales_profile.role_label
        user_type = "Sales"
    else:
        role_label = "ERP User"
        user_type = "Staff"
    account_status = "Active" if current_user.is_active and current_user.access_status == "ACTIVE" else str(current_user.access_status or "Inactive").replace("_", " ").title()
    return render_template(
        "auth/my_profile.html",
        connection=connection,
        providers=providers,
        role_label=role_label,
        user_type=user_type,
        account_status=account_status,
    )


@bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if current_user.is_authenticated:
        endpoint = "auth.change_password" if current_user.must_change_password else default_landing_endpoint(current_user)
        return redirect(url_for(endpoint))
    form = ForgotPasswordForm()
    submitted = False
    if form.validate_on_submit():
        submitted = True
        try:
            request_password_reset(form.identifier.data)
        except Exception:
            db.session.rollback()
            # Public response stays deliberately neutral; no account existence or
            # internal database detail is exposed.
        flash("If this account is registered, the password-reset request will be available to the administrator.", "success")
        return redirect(url_for("auth.forgot_password", requested="1"))
    return render_template("auth/forgot_password.html", form=form, submitted=submitted or request.args.get("requested") == "1")


@bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    form = ChangePasswordForm()
    if form.validate_on_submit():
        error = password_strength_error(form.new_password.data)
        if error:
            flash(error, "error")
        else:
            current_user.set_password(form.new_password.data)
            current_user.must_change_password = False
            current_user.auth_version = int(current_user.auth_version or 1) + 1
            add_audit_event(
                module="auth",
                action="password_changed",
                summary=f"User {current_user.username} changed their password.",
                entity_type="user",
                entity_id=current_user.id,
            )
            db.session.commit()
            session["auth_version"] = int(current_user.auth_version)
            flash("Password changed successfully.", "success")
            return redirect(url_for(default_landing_endpoint(current_user)))
    return render_template("auth/change_password.html", form=form, forced=bool(current_user.must_change_password))


@bp.get("/no-access")
@login_required
def no_access():
    return render_template("errors/no_access.html"), 403


@bp.post("/logout")
def logout():
    if current_user.is_authenticated:
        user_id = current_user.id
        username = current_user.username
        add_audit_event(module="auth", action="logout", summary=f"User {username} signed out.", actor_id=user_id)
        db.session.commit()
    logout_user()
    session.pop("auth_version", None)
    return redirect(url_for("auth.login"))
