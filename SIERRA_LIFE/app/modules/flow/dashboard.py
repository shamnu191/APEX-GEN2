"""Keep existing bookmarks pointed at the one customizable workspace Home."""
from flask import redirect, url_for

from . import bp


@bp.get("/")
def dashboard():
    return redirect(url_for("home.dashboard"))
