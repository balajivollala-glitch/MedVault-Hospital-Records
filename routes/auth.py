"""Session authentication, CSRF and role-based access control."""

from __future__ import annotations

import secrets
import time
from collections import defaultdict, deque
from functools import wraps
from typing import Any, Callable

from flask import Blueprint, current_app, g, jsonify, redirect, render_template, request, session, url_for

from database.healthcare_db import ROLE_MODULES, ROLE_PERMISSIONS, has_permission

auth_bp = Blueprint("auth", __name__)
_login_attempts: dict[str, deque[float]] = defaultdict(deque)


def healthcare_repo():
    return current_app.extensions["healthcare_repository"]


def current_user() -> dict[str, Any] | None:
    if "current_user" not in g:
        user_id = session.get("user_id")
        g.current_user = healthcare_repo().get_user(user_id) if user_id else None
        if g.current_user and not g.current_user.get("is_active"):
            g.current_user = None
    return g.current_user


def csrf_token() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def validate_csrf() -> bool:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return True
    supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    expected = session.get("csrf_token", "")
    return bool(expected and supplied and secrets.compare_digest(str(supplied), str(expected)))


def login_required(view: Callable) -> Callable:
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            if request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required."}), 401
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def permission_required(permission: str) -> Callable:
    def decorator(view: Callable) -> Callable:
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if not has_permission(current_user(), permission):
                if request.path.startswith("/api/"):
                    return jsonify({"error": "You do not have permission to perform this action."}), 403
                return render_template("forbidden.html"), 403
            return view(*args, **kwargs)
        return wrapped
    return decorator


def role_required(*roles: str) -> Callable:
    """Block a whole module server-side: e.g. only doctors may open the
    Doctor module, even if another role guesses the URL."""
    def decorator(view: Callable) -> Callable:
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if (current_user() or {}).get("role") not in roles:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "You do not have permission to perform this action."}), 403
                return render_template("forbidden.html"), 403
            return view(*args, **kwargs)
        return wrapped
    return decorator


def module_name(user: dict[str, Any] | None) -> str:
    return ROLE_MODULES.get(str((user or {}).get("role", "")), "Hospital Module")


def user_permissions(user: dict[str, Any] | None) -> list[str]:
    return sorted(ROLE_PERMISSIONS.get(str((user or {}).get("role", "")), set()))


def dashboard_url_for(user: dict[str, Any] | None) -> str:
    """Each module lands on its own panel after login."""
    role = (user or {}).get("role")
    if role == "doctor":
        return url_for("web.doctor_dashboard")
    if role == "patient":
        return url_for("web.patient_dashboard")
    if role == "admin":
        return url_for("web.admin_dashboard")
    return url_for("web.overview")


def landing_url_for(user: dict[str, Any] | None) -> str:
    """First page shown after login. Patients see Hospital Home first,
    then open their Patient Dashboard from the menu; staff land on
    their own module panel."""
    if (user or {}).get("role") == "patient":
        return url_for("web.home_page")
    return dashboard_url_for(user)


def can_access_patient(patient_id: str) -> bool:
    user = current_user()
    if not user:
        return False
    if user.get("role") == "patient":
        return bool(patient_id and user.get("patient_id") == patient_id)
    return has_permission(user, "patients:view")


def audit(action: str, **kwargs: Any) -> None:
    try:
        healthcare_repo().audit(user=current_user(), action=action, ip_address=request.remote_addr or "", **kwargs)
    except Exception:
        current_app.logger.exception("Failed to write audit log for %s", action)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(landing_url_for(current_user()))
    error = ""
    if request.method == "POST":
        if not validate_csrf():
            error = "Your session expired. Please try again."
        else:
            identity = request.form.get("username", "").strip().lower()
            password = request.form.get("password", "")
            key = f"{request.remote_addr}:{identity}"
            now = time.time()
            attempts = _login_attempts[key]
            while attempts and attempts[0] < now - 900:
                attempts.popleft()
            if len(attempts) >= 8:
                error = "Too many failed attempts. Please wait 15 minutes."
            else:
                user = healthcare_repo().authenticate(identity, password)
                if user:
                    session.clear()
                    session["user_id"] = user["user_id"]
                    session.permanent = True
                    csrf_token()
                    g.current_user = user
                    audit("auth.login", entity_type="user", entity_id=user["user_id"])
                    next_url = request.args.get("next", "")
                    if not next_url.startswith("/") or next_url.startswith("//") or next_url in {"/dashboard", "/login"}:
                        next_url = landing_url_for(user)
                    return redirect(next_url)
                attempts.append(now)
                error = "Invalid username/email or password."
    return render_template("login.html", error=error)


@auth_bp.post("/logout")
@login_required
def logout():
    if not validate_csrf():
        return jsonify({"error": "Invalid CSRF token."}), 400
    audit("auth.logout", entity_type="user", entity_id=str((current_user() or {}).get("user_id", "")))
    session.clear()
    return redirect(url_for("auth.login"))
