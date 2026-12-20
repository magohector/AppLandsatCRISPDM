"""Autenticación con correo y contraseña (JWT en cookie HttpOnly), cierre de sesión y cambio de contraseña."""
from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for

from ..auth_jwt import (admin_required, authenticate, clear_auth_cookie, hash_password, issue_token,
                        purge_expired, revoke_token, safe_next, set_auth_cookie, validate_new_password,
                        verify_password)
from ..extensions import db

bp = Blueprint("auth", __name__, url_prefix="/auth")


@bp.get("/login")
def login():
    if g.get("user"):
        return redirect(url_for("projects.index"))
    return render_template("auth/login.html", next=safe_next(request.args.get("next")), error=None, email="")


@bp.post("/login")
def login_post():
    email = (request.form.get("email") or "").strip().lower()
    user, status, msg = authenticate(email, request.form.get("password") or "")
    if user is None:
        return render_template("auth/login.html", next=safe_next(request.form.get("next")), error=msg,
                               email=email), status
    token, _claims = issue_token(user)
    session.clear()  # rota el CSRF anónimo; no guarda identidad
    resp = redirect(safe_next(request.form.get("next")))
    set_auth_cookie(resp, token)
    return resp


@bp.post("/logout")
def logout():
    if g.get("claims"):
        revoke_token(g.claims)
    purge_expired()
    session.clear()
    resp = redirect(url_for("auth.login"))
    clear_auth_cookie(resp)
    return resp


@bp.route("/password", methods=["GET", "POST"])
@admin_required
def password():
    error = None
    if request.method == "POST":
        cur, new, rep = (request.form.get(k) or "" for k in ("current", "new", "repeat"))
        if not verify_password(cur, g.user.password_hash):
            error = "La contraseña actual no es correcta"
        elif new != rep:
            error = "La confirmación no coincide"
        else:
            error = validate_new_password(new)
        if error is None:
            revoke_token(g.claims)
            g.user.password_hash = hash_password(new)
            g.user.token_version += 1
            db.session.commit()
            token, _claims = issue_token(g.user)
            flash("Contraseña actualizada. Se cerraron las demás sesiones.", "success")
            resp = redirect(url_for("auth.password"))
            set_auth_cookie(resp, token)
            return resp
    return render_template("auth/password.html", error=error), (400 if error else 200)
