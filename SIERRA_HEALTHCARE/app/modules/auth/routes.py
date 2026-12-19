from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func, select
from sqlalchemy.orm import lazyload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User, UserQuickModule
from SIERRA_HEALTHCARE.app.core.navigation import (
    NAVIGATION_MODES, NAV_MODE_SIDEBAR, authorized_quick_destinations, launcher_modules,
    normalize_navigation_mode, normalize_sidebar_structure, SIDEBAR_STRUCTURES, quick_destination_groups, canonical_quick_destination_key,
)
from SIERRA_HEALTHCARE.app.core.preferences import APPEARANCE_THEMES, APPEARANCE_LIGHT, normalize_appearance_theme
from SIERRA_HEALTHCARE.app.core.security import default_landing_endpoint, password_strength_error
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace, workspace_url_for
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.email_connections.models import EMAIL_PROVIDER_GOOGLE, EMAIL_PROVIDER_MICROSOFT
from SIERRA_HEALTHCARE.app.modules.email_connections.services import configured_providers, get_connection_for_user, request_password_reset
from SIERRA_HEALTHCARE.app.modules.notifications.preferences import configurable_categories_for_user, preferences_for_page, save_user_preferences
from SIERRA_HEALTHCARE.app.modules.auth.forms import ChangePasswordForm, ForgotPasswordForm, LoginForm
from SIERRA_HEALTHCARE.app.modules.auth.identity import resolve_login_identifier
from SIERRA_HEALTHCARE.app.modules.auth.session_flow import (
    close_browser_password_session, discard_browser_authentication,
    install_auth_screen_handlers, password_changed_response,
)

bp = Blueprint("auth", __name__)
install_auth_screen_handlers(bp, login_form_factory=LoginForm)


def _workspace_choices(user):
    """Read current central grants and the acknowledged Life revision."""
    from SIERRA_HEALTHCARE.app.core.workspaces import access_state
    access = access_state(user)
    return tuple(key for key in ("healthcare", "life") if access["active"] and access[key])


def _selected_home(target):
    # Only called with a live entitlement. Life still authenticates its actor
    # through the one-time SSO exchange and checks its local permission revision.
    session["workspace_choice_pending"] = False
    session["active_workspace"] = target
    return url_for("workspaces.life_home" if target == "life" else "home.dashboard")


def authenticated_landing_url(user):
    if user.must_change_password:
        return url_for("auth.change_password")
    choices = _workspace_choices(user)
    if len(choices) == 1:
        return _selected_home(choices[0])
    if not choices:
        return url_for("workspaces.no_access")
    preferred = session.get("active_workspace")
    if session.get("workspace_choice_pending") or preferred not in choices:
        return url_for("auth.choose_workspace")
    return url_for("workspaces.life_home" if preferred == "life" else "home.dashboard")


@bp.route("/login", methods=["GET", "POST"])
def login():
    # An explicit credential submission always authenticates those credentials.
    # A previous browser/reset session may never bypass this check.
    if request.method == "POST":
        discard_browser_authentication()
    elif current_user.is_authenticated and not current_user.must_change_password:
        return redirect(authenticated_landing_url(current_user))
    form = LoginForm()
    if form.validate_on_submit():
        from SIERRA_HEALTHCARE.app.federation.sessions import (
            account_entitled, bind_central_credential, issue_credential, lock_identity)
        user = resolve_login_identifier(form.username.data)
        if user:
            # Password verification and issuance share the current account lock.
            # An Admin password/access change cannot race a stale credential in.
            user = lock_identity(db.session, user.id)
        if user and user.is_active and user.access_status == "ACTIVE" and user.check_password(form.password.data):
            if not account_entitled(user):
                db.session.rollback()
                flash("Your account has no authorized ERP workspace. Ask your Administrator to review your profile access.", "error")
                return render_template("auth/login.html", form=form), 403
            token = issue_credential(db.session, user)
            user.last_login_at = utcnow()
            add_audit_event(module="auth", action="login", summary=f"User {user.username} signed in.", actor_id=user.id)
            db.session.commit()
            session.clear()
            login_user(user, remember=False, fresh=True)
            bind_central_credential(user, token)
            session["workspace_choice_pending"] = True
            response = redirect(authenticated_landing_url(user))
            # A new explicit login starts a clean browser workspace context.
            # The shared identity is still established by the existing SSO flow.
            response.delete_cookie("apex_life_session", path="/life")
            response.delete_cookie("apex_life_remember", path="/life")
            response.headers["Clear-Site-Data"] = '"storage"'
            return response
        add_audit_event(module="auth", action="login_failed", summary="Invalid login attempt.")
        db.session.commit()
        flash("Incorrect username or password.", "error")
    return render_template("auth/login.html", form=form)


@bp.post("/password-reset/back-to-login")
def back_to_login():
    # No login requirement: expired/revoked recovery sessions must also exit.
    try:
        return close_browser_password_session()
    except Exception:
        db.session.rollback()
        return render_template("auth/reset_unavailable.html", reset_message=(
            "Your reset session could not be closed. Try Back to Login again."
        )), 503


@bp.get("/choose-workspace")
@login_required
def choose_workspace():
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    from SIERRA_HEALTHCARE.app.core.workspaces import invalidate_access_state
    invalidate_access_state(current_user.id)
    choices = _workspace_choices(current_user)
    if len(choices) == 1:
        return redirect(_selected_home(choices[0]))
    if not choices:
        return render_template("errors/workspace_access.html"), 403
    return render_template("auth/choose_workspace.html", workspace_choices=choices,
                           auto_workspace=None)


@bp.post("/choose-workspace/enter")
@login_required
def enter_workspace():
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    from SIERRA_HEALTHCARE.app.core.workspaces import invalidate_access_state, workspace_entitled
    target = request.form.get("workspace")
    invalidate_access_state(current_user.id)
    if target not in {"healthcare", "life"} or not workspace_entitled(current_user, target):
        abort(403)
    return redirect(_selected_home(target))


def _email_callback_uris() -> dict[str, str]:
    return {
        EMAIL_PROVIDER_GOOGLE: url_for("email_connections.oauth_callback", provider="google", _external=True),
        EMAIL_PROVIDER_MICROSOFT: url_for("email_connections.oauth_callback", provider="microsoft", _external=True),
    }


@bp.post("/my-profile/launcher")
@login_required
def update_launcher_customization():
    """Self-service setting; does not accept any supplied user or workspace ID."""
    from flask import abort
    from SIERRA_HEALTHCARE.app.core.launcher_preferences import (
        DEFAULT_DESIGN, DEFAULT_POSITION, settings as launcher_settings,
        write_settings,
    )
    from SIERRA_HEALTHCARE.app.core.presentation_preferences import PreferenceConflict
    if current_user.must_change_password:
        abort(403)
    action = str(request.form.get("action") or "save")
    if action not in ("save", "restore"):
        abort(400)
    existing = launcher_settings(current_user)
    raw_version = str(request.form.get("expected_version", ""))
    if not raw_version.isdecimal() or int(raw_version) != existing["version"]:
        flash("Your launcher preferences changed. Reload My Profile before saving.", "error")
        return redirect(workspace_url_for("auth.my_profile") + "#moduleLauncherCustomization"), 409
    position = DEFAULT_POSITION if action == "restore" else str(request.form.get("launcher_position") or "").upper()
    design = DEFAULT_DESIGN if action == "restore" else str(request.form.get("launcher_design") or "").upper()
    try:
        write_settings(current_user, position, design, int(raw_version))
        db.session.commit()
    except (PreferenceConflict, ValueError) as exc:
        db.session.rollback()
        flash(str(exc), "error")
        return redirect(workspace_url_for("auth.my_profile") + "#moduleLauncherCustomization"), 409 if isinstance(exc, PreferenceConflict) else 400
    except Exception:
        db.session.rollback()
        flash("Launcher settings could not be saved. Your previous settings were kept.", "error")
        return redirect(workspace_url_for("auth.my_profile") + "#moduleLauncherCustomization"), 503
    flash("Module Launcher restored to Center + Modern." if action == "restore" else "Module Launcher preferences saved.", "success")
    return redirect(workspace_url_for("auth.my_profile") + "#moduleLauncherCustomization")


@bp.get("/my-profile")
@login_required
def my_profile():
    if current_user.must_change_password:
        return redirect(workspace_url_for("auth.change_password"))
    return render_template("auth/my_profile.html", **_profile_context())


@bp.post('/my-profile/delivery-request-alert')
@login_required
def update_delivery_request_alert():
    from flask import jsonify
    from SIERRA_HEALTHCARE.app.core.presentation_preferences import PreferenceConflict
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.attention import save_alert_settings
    payload = request.get_json(silent=True) if request.is_json else request.form
    try:
        if payload is None or not {'minutes', 'expected_version'} <= set(payload) or set(payload) - {'minutes', 'expected_version', 'csrf_token'}:
            raise ValueError('Only your own Delivery Request alert interval may be changed here.')
        raw = payload.get('minutes')
        if request.is_json:
            minutes = raw
            version = payload.get('expected_version')
        else:
            if raw == 'never':
                minutes = None
            elif isinstance(raw, str) and raw.isascii() and raw.isdecimal():
                minutes = int(raw)
            else:
                raise ValueError('Choose a valid Delivery Request alert interval.')
            raw_version = str(payload.get('expected_version', ''))
            if not raw_version.isascii() or not raw_version.isdecimal():
                raise ValueError('Reload My Profile before saving this setting.')
            version = int(raw_version)
        stored = save_alert_settings(current_user, minutes=minutes, expected_version=version)
        db.session.commit()
    except (PermissionError, ValueError) as exc:
        db.session.rollback()
        status = 403 if isinstance(exc, PermissionError) else 409 if isinstance(exc, PreferenceConflict) else 400
        if request.is_json:
            return jsonify(ok=False, error=str(exc)), status
        flash(str(exc), 'error')
        return render_template('auth/my_profile.html', **_profile_context()), status
    if request.is_json:
        return jsonify(ok=True, minutes=stored['minutes'], version=stored['version'])
    flash('Delivery Request Alert Interval saved.', 'success')
    return redirect(workspace_url_for('auth.my_profile') + '#deliveryRequestAlertPreferences')


def _profile_context(*, appearance_theme=None, navigation_mode=None, sidebar_structure=None):
    # Self-service profile identity is always the authenticated User. No user ID
    # from request data participates in preference lookup or mutation.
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
        user_type = "Factory Account" if current_user.is_factory_account and not current_user.staff_access else "Staff"
    account_status = "Active" if current_user.is_active and current_user.access_status == "ACTIVE" else str(current_user.access_status or "Inactive").replace("_", " ").title()

    authorized_rows = list(authorized_quick_destinations(current_user))
    authorized_keys = {row["key"] for row in authorized_rows}
    if current_user.quick_modules:
        selected_count = len({canonical_quick_destination_key(row.module_key) for row in current_user.quick_modules if canonical_quick_destination_key(row.module_key) in authorized_keys})
    else:
        selected_count = min(5, len(launcher_modules(current_user)))
    quick_limit = max(1, min(int(getattr(current_user, "quick_module_limit", 5) or 5), max(1, len(authorized_rows))))

    from SIERRA_HEALTHCARE.app.modules.delivery_requests.attention import alert_settings
    return {
        "delivery_alert_preference": alert_settings(current_user) if current_workspace() == 'healthcare' else None,
        "connection": connection,
        "providers": providers,
        "role_label": role_label,
        "user_type": user_type,
        "account_status": account_status,
        "quick_module_selected_count": selected_count,
        "quick_module_display_count": quick_limit,
        "appearance_preference": normalize_appearance_theme(appearance_theme if appearance_theme is not None else getattr(current_user, "appearance_theme", APPEARANCE_LIGHT)),
        "profile_navigation_mode": normalize_navigation_mode(navigation_mode if navigation_mode is not None else getattr(current_user, "navigation_mode", NAV_MODE_SIDEBAR)),
        "profile_sidebar_structure": normalize_sidebar_structure(sidebar_structure if sidebar_structure is not None else getattr(current_user, "sidebar_structure_mode", "MAIN_ONLY")),
    }


def _quick_modules_context(*, selected_order=None, requested_limit=None):
    groups = list(quick_destination_groups(current_user))
    authorized_rows = [destination for group in groups for destination in group["destinations"]]
    authorized = {row["key"]: row for row in authorized_rows}
    saved = [
        canonical_quick_destination_key(row.module_key)
        for row in sorted(current_user.quick_modules, key=lambda row: (int(row.position), int(row.id or 0)))
        if canonical_quick_destination_key(row.module_key) in authorized
    ]
    if selected_order is None:
        if saved:
            selected_order = saved
        else:
            selected_order = [row["key"] for row in launcher_modules(current_user)[: min(5, len(authorized_rows))]]
    seen_selected: set[str] = set()
    selected_order = [key for key in selected_order if key in authorized and not (key in seen_selected or seen_selected.add(key))]
    # The legacy selector accepts main and page IDs. Show one choice for
    # a single destination and keep the existing ID if it was already pinned.
    for group in groups:
        if group["single"]:
            options = group["destinations"]
            group["destinations"] = [row for row in options if row["key"] in selected_order] or options[:1]
    max_authorized = max(1, len(authorized_rows))
    limit = int(requested_limit if requested_limit is not None else (getattr(current_user, "quick_module_limit", 5) or 5))
    limit = max(1, min(limit, max_authorized))
    return {
        "quick_destination_groups": groups,
        "quick_destination_by_key": authorized,
        "selected_quick_keys": set(selected_order),
        "selected_quick_order": selected_order,
        "quick_module_limit": limit,
        "quick_module_authorized_count": len(authorized_rows),
        "quick_module_presets": tuple(value for value in (5, 10, 15, 20) if value <= max_authorized),
    }


def _preference_validation_error(message: str, *, requested_theme: str, requested_navigation: str, requested_structure: str | None = None):
    flash(message, "error")
    return render_template(
        "auth/my_profile.html",
        **_profile_context(appearance_theme=requested_theme, navigation_mode=requested_navigation, sidebar_structure=requested_structure),
    ), 400


@bp.post("/my-profile/preferences")
@login_required
def update_preferences():
    if current_user.must_change_password:
        return redirect(workspace_url_for("auth.change_password"))

    requested_theme = str(request.form.get("appearance_theme", "") or "").strip().upper()
    requested_navigation = str(request.form.get("navigation_mode", "") or "").strip().upper()
    requested_structure = str(request.form.get("sidebar_structure_mode", "") or "").strip().upper()

    if requested_theme not in APPEARANCE_THEMES:
        return _preference_validation_error("Choose Light or Dark appearance.", requested_theme=requested_theme, requested_navigation=requested_navigation)
    if requested_navigation not in NAVIGATION_MODES:
        return _preference_validation_error("Choose Sidebar or Module Launcher.", requested_theme=requested_theme, requested_navigation=requested_navigation)

    if requested_structure not in SIDEBAR_STRUCTURES:
        return _preference_validation_error("Choose Main Modules Only or Expandable Modules.", requested_theme=requested_theme, requested_navigation=requested_navigation, requested_structure=requested_structure)

    old_structure = normalize_sidebar_structure(getattr(current_user, "sidebar_structure_mode", "MAIN_ONLY"))
    old_theme = normalize_appearance_theme(getattr(current_user, "appearance_theme", APPEARANCE_LIGHT))
    old_navigation = normalize_navigation_mode(getattr(current_user, "navigation_mode", NAV_MODE_SIDEBAR))
    try:
        current_user.appearance_theme = requested_theme
        current_user.navigation_mode = requested_navigation
        current_user.sidebar_structure_mode = requested_structure
        add_audit_event(
            module="auth",
            action="profile_preferences_changed",
            summary=f"User {current_user.username} updated their appearance/navigation preferences.",
            actor_id=current_user.id,
            entity_type="user",
            entity_id=current_user.id,
            metadata={
                "old_theme": old_theme, "new_theme": requested_theme,
                "old_navigation": old_navigation, "new_navigation": requested_navigation,
                "old_sidebar_structure": old_structure, "new_sidebar_structure": requested_structure,
            },
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        return _preference_validation_error("Unable to save preferences. Your previous settings were kept.", requested_theme=requested_theme, requested_navigation=requested_navigation)

    flash("Preferences saved.", "success")
    return redirect(workspace_url_for("auth.my_profile"))


@bp.post("/my-profile/navigation")
@login_required
def update_navigation_preference():
    if current_user.must_change_password:
        return redirect(workspace_url_for("auth.change_password"))
    requested = str(request.form.get("navigation_mode", "") or "").strip().upper()
    if requested not in NAVIGATION_MODES:
        flash("Choose Sidebar or Module Launcher.", "error")
        return redirect(workspace_url_for("auth.my_profile"))
    old_value = normalize_navigation_mode(getattr(current_user, "navigation_mode", NAV_MODE_SIDEBAR))
    if requested == old_value:
        flash("Navigation preference is already up to date.", "success")
        return redirect(workspace_url_for("auth.my_profile"))
    try:
        current_user.navigation_mode = requested
        add_audit_event(
            module="auth",
            action="navigation_preference_changed",
            summary=f"User {current_user.username} changed their navigation preference.",
            actor_id=current_user.id,
            entity_type="user",
            entity_id=current_user.id,
            metadata={"old_value": old_value, "new_value": requested},
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash("Unable to save navigation preference. Your current navigation was kept.", "error")
        return redirect(workspace_url_for("auth.my_profile"))
    flash("Navigation preference saved.", "success")
    return redirect(workspace_url_for("auth.my_profile"))


@bp.get("/my-profile/notifications")
@login_required
def notification_preferences_page():
    if current_user.must_change_password:
        return redirect(workspace_url_for("auth.change_password"))
    return render_template(
        "auth/notification_preferences.html",
        notification_preferences=preferences_for_page(current_user),
    )


@bp.post("/my-profile/notifications")
@login_required
def update_notification_preferences():
    if current_user.must_change_password:
        return redirect(workspace_url_for("auth.change_password"))

    displayed = tuple(configurable_categories_for_user(current_user))
    allowed = {row["key"] for row in displayed}
    submitted = [str(value or "").strip().upper() for value in request.form.getlist("module_key") if str(value or "").strip()]
    if set(submitted) != allowed or len(submitted) != len(set(submitted)):
        flash("Notification modules changed or are no longer authorized. Refresh and try again.", "error")
        return render_template(
            "auth/notification_preferences.html",
            notification_preferences=preferences_for_page(current_user),
        ), 400

    values = {
        key: (
            request.form.get(f"system_{key}") == "1",
            request.form.get(f"email_{key}") == "1",
        )
        for key in allowed
    }
    try:
        save_user_preferences(user=current_user, values=values)
        add_audit_event(
            module="auth", action="notification_preferences_changed",
            summary=f"User {current_user.username} updated notification channel preferences.",
            actor_id=int(current_user.id), entity_type="user", entity_id=int(current_user.id),
            metadata={
                "configured_modules": len(values),
                "system_disabled": sorted(key for key, value in values.items() if not value[0]),
                "email_disabled": sorted(key for key, value in values.items() if not value[1]),
            },
        )
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "error")
        return render_template(
            "auth/notification_preferences.html",
            notification_preferences=preferences_for_page(current_user),
        ), 400
    except Exception:
        db.session.rollback()
        flash("Unable to save notification preferences. Your previous settings were kept.", "error")
        return render_template(
            "auth/notification_preferences.html",
            notification_preferences=preferences_for_page(current_user),
        ), 500

    flash("Notification preferences saved.", "success")
    return redirect(workspace_url_for("auth.notification_preferences_page"))


def _quick_modules_json(payload, status=200):
    from flask import jsonify
    response = jsonify(payload)
    response.status_code = status
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _quick_modules_api(action=None):
    from flask import current_app
    from sqlalchemy.exc import SQLAlchemyError
    from SIERRA_HEALTHCARE.app.core.quick_modules import (
        QuickModulesError, conditional_state, save_position, save_shortcuts, state, validate_payload,
    )
    requested_owner = request.headers.get("X-APEX-Quick-Modules-User")
    if requested_owner is not None and requested_owner != str(current_user.id):
        # This is a stale-page guard, never an owner selector. An old tab must
        # not submit its pending intent after a different account signs in.
        return _quick_modules_json({"ok": False, "code": "owner_changed",
            "message": "Your signed-in account changed. Reload this page before using Quick Modules."}, 409)
    if current_user.must_change_password:
        return _quick_modules_json({"ok": False, "message": "Change your password before using Quick Modules."}, 403)
    try:
        if action is None and request.args.get("check") == "1":
            return _quick_modules_json({"ok": True, "state": conditional_state(current_user, request.args)})
        if action == "shortcuts":
            payload = validate_payload(request.get_json(silent=True), ("keys", "version"))
            save_shortcuts(current_user, payload["keys"], payload["version"])
        elif action == "position":
            payload = validate_payload(request.get_json(silent=True), ("side", "vertical_position", "version"))
            save_position(current_user, payload["side"], payload["vertical_position"], payload["version"])
        saved_state = state(current_user)
        if action:
            db.session.commit()
        return _quick_modules_json({"ok": True, "state": saved_state})
    except QuickModulesError as exc:
        db.session.rollback()
        response = {"ok": False, "message": str(exc)}
        if exc.status_code in (403, 409):
            response["state"] = state(current_user)
        return _quick_modules_json(response, exc.status_code)
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Quick Modules preferences could not be %s for user_id=%s", "saved" if action else "loaded", current_user.id)
        return _quick_modules_json({"ok": False, "message": "Quick Modules could not be saved. Try again." if action else "Quick Modules could not be loaded. Try again."}, 503)


@bp.post("/my-profile/quick-modules-state/home-pin")
@login_required
def home_pins():
    from sqlalchemy.exc import SQLAlchemyError
    from SIERRA_HEALTHCARE.app.core.quick_modules import QuickModulesError, set_home_pin, validate_payload
    if current_user.must_change_password or request.headers.get("X-APEX-Quick-Modules-User") != str(current_user.id):
        return _quick_modules_json({"ok": False, "message": "Account changed. Reopen Home."}, 409)
    try:
        payload = validate_payload(request.get_json(silent=True), ("key", "pinned"))
        pins = set_home_pin(current_user, payload["key"], payload["pinned"])
        db.session.commit()
        return _quick_modules_json({"ok": True, "pins": pins})
    except QuickModulesError as error:
        db.session.rollback()
        return _quick_modules_json({"ok": False, "message": str(error)}, error.status_code)
    except SQLAlchemyError:
        db.session.rollback()
        return _quick_modules_json({"ok": False, "message": "Could not save this pin. Please try again."}, 503)


@bp.get("/my-profile/quick-modules-state")
@login_required
def quick_modules_state():
    return _quick_modules_api()


@bp.post("/my-profile/quick-modules-state/shortcuts")
@login_required
def save_quick_module_shortcuts():
    return _quick_modules_api("shortcuts")


@bp.post("/my-profile/quick-modules-state/position")
@login_required
def save_quick_module_position():
    return _quick_modules_api("position")


@bp.get("/my-profile/quick-modules")
@login_required
def quick_modules_page():
    if current_user.must_change_password:
        return redirect(workspace_url_for("auth.change_password"))
    return render_template("auth/quick_modules.html", **_quick_modules_context())


@bp.post("/my-profile/quick-modules")
@login_required
def update_quick_modules():
    if current_user.must_change_password:
        return redirect(workspace_url_for("auth.change_password"))
    requested = [canonical_quick_destination_key(str(value or "").strip()) for value in request.form.getlist("quick_module_key") if str(value or "").strip()]
    try:
        requested_limit = int(str(request.form.get("quick_module_limit", "") or "").strip())
    except (TypeError, ValueError):
        requested_limit = 0

    authorized_rows = list(authorized_quick_destinations(current_user))
    authorized = {row["key"] for row in authorized_rows}
    max_authorized = len(authorized_rows)
    context = lambda: _quick_modules_context(selected_order=requested, requested_limit=max(1, requested_limit or 1))
    if max_authorized < 1:
        flash("No authorized Quick Module destinations are available for your account.", "error")
        return render_template("auth/quick_modules.html", **context()), 400
    if requested_limit < 1 or requested_limit > max_authorized:
        flash(f"Choose a Quick Module count between 1 and {max_authorized}.", "error")
        return render_template("auth/quick_modules.html", **context()), 400
    if not requested:
        flash("Choose at least one quick module.", "error")
        return render_template("auth/quick_modules.html", **context()), 400
    if len(requested) > requested_limit:
        flash(f"Reduce your selected Quick Modules to {requested_limit} before saving.", "error")
        return render_template("auth/quick_modules.html", **context()), 400
    if len(set(requested)) != len(requested):
        flash("Quick modules contain a duplicate selection.", "error")
        return render_template("auth/quick_modules.html", **context()), 400
    if any(key not in authorized for key in requested):
        flash("One or more selected quick modules are no longer authorized for your account.", "error")
        return render_template("auth/quick_modules.html", **context()), 403

    old_keys = [row.module_key for row in sorted(current_user.quick_modules, key=lambda row: (int(row.position), int(row.id or 0)))]
    old_limit = int(getattr(current_user, "quick_module_limit", 5) or 5)
    from SIERRA_HEALTHCARE.app.core.navigation import module_workspace_keys
    other_keys = [key for key in old_keys if current_workspace() not in module_workspace_keys(key)]
    combined_keys = requested + [key for key in other_keys if key not in requested]
    if len(combined_keys) > 500:
        flash("The combined workspace Quick Module selection is too large.", "error")
        return render_template("auth/quick_modules.html", **context()), 400
    try:
        current_user.quick_module_limit = requested_limit
        current_user.quick_modules.clear()
        db.session.flush()
        for position, module_key in enumerate(combined_keys, start=1):
            current_user.quick_modules.append(UserQuickModule(module_key=module_key, position=position))
        add_audit_event(
            module="auth",
            action="quick_modules_changed",
            summary=f"User {current_user.username} updated their quick Module Launcher preferences.",
            actor_id=current_user.id,
            entity_type="user",
            entity_id=current_user.id,
            metadata={"workspace": current_workspace(), "old_keys": old_keys, "new_keys": combined_keys,
                      "other_workspace_keys_preserved": other_keys, "old_limit": old_limit, "new_limit": requested_limit},
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash("Unable to save quick modules. Your current launcher was kept.", "error")
        return render_template("auth/quick_modules.html", **context()), 400
    flash("Quick modules saved.", "success")
    return redirect(workspace_url_for("auth.quick_modules_page"))



@bp.get("/modules/<module_key>")
@login_required
def module_hub(module_key):
    if not current_user.is_active:
        from flask import abort
        abort(403)
    if current_user.must_change_password:
        return redirect(workspace_url_for("auth.change_password"))
    from SIERRA_HEALTHCARE.app.core.navigation import authorized_navigation
    modules = {row["key"]: row for row in authorized_navigation(current_user, request.endpoint)}
    module = modules.get(module_key)
    if module_key == "invoices" and not module:
        # Legacy URL for the page now under Operations, subject to current access.
        invoice = next((link for row in modules.values() for link in row["links"]
                        if link["endpoint"] == "invoices.list_invoices"), None)
        if invoice:
            return redirect(invoice["url"])
    if not module:
        from flask import abort
        abort(403)
    if module["single"]:
        # Keep existing bookmarks and saved main-module shortcuts usable.
        # Authorization is resolved above and remains enforced by the viewer.
        return redirect(module["landing_url"])
    return render_template("auth/module_hub.html", module=module)


@bp.get("/modules")
@login_required
def modules_page():
    if current_user.must_change_password:
        return redirect(workspace_url_for("auth.change_password"))
    return render_template("auth/modules.html")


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
        return redirect(workspace_url_for("auth.forgot_password", requested="1"))
    return render_template("auth/forgot_password.html", form=form, submitted=submitted or request.args.get("requested") == "1")


def _own_password_form(*, forced=False):
    """One self-service change path for every active role; no client user ID."""
    from flask import abort
    from SIERRA_HEALTHCARE.app.core.security import verify_current_password
    if not current_user.is_active or current_user.access_status != "ACTIVE":
        abort(403)
    form = ChangePasswordForm()
    password_saved = None
    if form.validate_on_submit():
        try:
            user = db.session.execute(
                select(User).where(User.id == current_user.id).options(lazyload('*'))
                .with_for_update().execution_options(populate_existing=True)
            ).scalar_one_or_none()
            if not user or not user.is_active or user.access_status != "ACTIVE":
                db.session.rollback()
                abort(403)
            from SIERRA_HEALTHCARE.app.federation.models import FederationLoginSession
            from SIERRA_HEALTHCARE.app.federation.sessions import credential_valid, token_digest
            digest = token_digest(session.get("central_session_token"))
            credential = db.session.get(FederationLoginSession, digest) if digest else None
            if (int(session.get("auth_version", 0)) != int(user.auth_version or 1)
                    or not credential_valid(credential, user)):
                db.session.rollback()
                discard_browser_authentication()
                flash("Your account session changed. Sign in again.", "error")
                return redirect(workspace_url_for("auth.login"))
            if not verify_current_password(user, form.current_password.data):
                form.current_password.errors.append("Current password is incorrect.")
            elif verify_current_password(user, form.new_password.data):
                form.new_password.errors.append("Choose a different new password.")
            else:
                policy_error = password_strength_error(form.new_password.data)
                if policy_error:
                    form.new_password.errors.append(policy_error)
                else:
                    user.set_password(form.new_password.data)
                    user.must_change_password = False
                    from SIERRA_HEALTHCARE.app.federation.sessions import revoke_user_credentials, issue_credential
                    revoke_user_credentials(db.session, user)
                    token = issue_credential(db.session, user)
                    add_audit_event(module="auth", action="password_changed",
                        summary="User changed their own password.", actor_id=user.id,
                        entity_type="user", entity_id=user.id)
                    db.session.commit()
                    password_saved = (user, token)
            if password_saved is None:
                db.session.rollback()
        except Exception as exc:
            db.session.rollback()
            # Preserve explicit access denials; never expose DB statements or passwords.
            from werkzeug.exceptions import HTTPException
            if isinstance(exc, HTTPException):
                raise
            flash("Unable to confirm the password change. Sign in again or contact your administrator.", "error")
    if password_saved is not None:
        # Post-commit navigation cannot report that a saved password rolled back.
        try:
            return password_changed_response(*password_saved, forced=forced)
        except Exception:
            discard_browser_authentication()
            flash("Your password was saved. Sign in with your new password to continue.", "success")
            from SIERRA_HEALTHCARE.app.federation.sessions import clear_cookie_response
            return clear_cookie_response(redirect(url_for("auth.login")))
    template = "auth/change_password.html" if forced else "auth/admin_self_password.html"
    return render_template(template, form=form, forced=forced)


@bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    return _own_password_form(forced=bool(current_user.must_change_password))


@bp.route("/my-profile/change-password", methods=["GET", "POST"])
@login_required
def self_password():
    if current_user.must_change_password:
        return redirect(workspace_url_for("auth.change_password"))
    return _own_password_form()


@bp.route("/my-profile/admin/change-password", methods=["GET", "POST"])
@login_required
def admin_self_password():
    # Preserve the old Admin URL and access boundary, with the shared form/service.
    from flask import abort
    if not current_user.is_admin:
        abort(403)
    return self_password()


@bp.get("/no-access")
@login_required
def no_access():
    return render_template("errors/no_access.html"), 403


@bp.post("/logout")
def logout():
    from SIERRA_HEALTHCARE.app.federation.sessions import clear_cookie_response, lock_identity, revoke_user_credentials
    if current_user.is_authenticated:
        user = lock_identity(db.session, current_user.id)
        if user:
            revoke_user_credentials(db.session, user)
            add_audit_event(module="auth", action="logout", summary=f"User {user.username} signed out of all ERP sessions.", actor_id=user.id)
            db.session.commit()
    logout_user()
    session.clear()
    return clear_cookie_response(redirect(url_for("auth.login")))


@bp.post("/profile/sidebar-preference")
@login_required
def sidebar_preference():
    from flask import jsonify
    from SIERRA_HEALTHCARE.app.core.sidebar_preferences import save_sidebar_preference
    payload = request.get_json(silent=True) or {}
    try:
        result = save_sidebar_preference(current_user._get_current_object(), payload.get("version"), payload.get("collapsed"))
        return jsonify(ok=True, **result)
    except ValueError as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 400
    except Exception:
        db.session.rollback()
        return jsonify(ok=False, message="Sidebar preference could not be saved."), 503


@bp.get("/my-profile/side-cards")
@login_required
def side_card_customization():
    if current_user.must_change_password:
        return redirect(workspace_url_for("auth.change_password"))
    from SIERRA_HEALTHCARE.app.core.side_cards import authorized_catalog, configuration
    configurations = [configuration(current_user,spec) for spec in authorized_catalog(current_user).values()]
    return render_template("auth/side_cards.html",card_configurations=configurations)


@bp.post("/my-profile/side-cards/<path:key>")
@login_required
def save_side_card_customization(key):
    from flask import jsonify, abort
    from SIERRA_HEALTHCARE.app.core.side_cards import save_configuration
    from SIERRA_HEALTHCARE.app.core.presentation_preferences import PreferenceConflict
    if current_user.must_change_password:
        abort(403)
    try:
        config = save_configuration(current_user,key,request.get_json(silent=True))
        db.session.commit()
        return jsonify(ok=True,configuration=config)
    except ValueError as exc:
        db.session.rollback()
        return jsonify(ok=False,message=str(exc)),409 if isinstance(exc,PreferenceConflict) else 400


@bp.post("/my-profile/appearance")
@login_required
def quick_appearance():
    """Only the appearance preference. Never re-submit other open form values."""
    if current_user.must_change_password:
        abort(403)
    data = request.get_json()
    if not isinstance(data, dict) or data.get("theme") not in ("LIGHT", "DARK"):
        abort(400)
    theme = data["theme"]
    old = normalize_appearance_theme(current_user.appearance_theme)
    if old != theme:
        current_user.appearance_theme = theme
        add_audit_event(module="auth", action="profile_preferences_changed",
            summary="Updated appearance from Quick Modules.", actor_id=current_user.id,
            entity_type="user", entity_id=current_user.id,
            metadata={"old_theme": old, "new_theme": theme})
        db.session.commit()
    return {"theme": theme}
