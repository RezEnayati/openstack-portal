import os
import sqlite3
from datetime import datetime
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
import openstack
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET", "dev-secret")

DB_PATH = "audit.db"
MAX_INSTANCES = int(os.getenv("MAX_INSTANCES_PER_USER", "3"))


# ---------- DB ----------
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            username TEXT NOT NULL,
            action TEXT NOT NULL,
            params TEXT,
            instance_id TEXT,
            result TEXT
        )
    """)
    conn.commit()
    conn.close()


def log_action(username, action, params=None, instance_id=None, result="ok"):
    conn = db()
    conn.execute(
        "INSERT INTO audit (ts, username, action, params, instance_id, result) VALUES (?, ?, ?, ?, ?, ?)",
        (datetime.utcnow().isoformat(), username, action, str(params), instance_id, result),
    )
    conn.commit()
    conn.close()


# ---------- OpenStack client ----------
def os_conn():
    return openstack.connect(
        auth_url=os.getenv("OS_AUTH_URL"),
        project_name=os.getenv("OS_PROJECT_NAME"),
        username=os.getenv("OS_USERNAME"),
        password=os.getenv("OS_PASSWORD"),
        user_domain_name=os.getenv("OS_USER_DOMAIN_NAME"),
        project_domain_name=os.getenv("OS_PROJECT_DOMAIN_NAME"),
        region_name=os.getenv("OS_REGION_NAME"),
    )


# ---------- Auth (toy login, not real) ----------
def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if "user" not in session:
            return redirect(url_for("login"))
        return f(*a, **kw)
    return wrapper


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = request.form.get("username", "").strip()
        if not u:
            flash("Username required")
            return redirect(url_for("login"))
        session["user"] = u
        log_action(u, "login")
        return redirect(url_for("index"))
    return render_template("login.html")


@app.route("/logout")
def logout():
    if "user" in session:
        log_action(session["user"], "logout")
        session.pop("user")
    return redirect(url_for("login"))


# ---------- Pages ----------
@app.route("/")
@login_required
def index():
    try:
        conn = os_conn()
        images = [(i.id, i.name) for i in conn.image.images() if i.status == "active"]
        flavors = [(f.id, f.name, f.vcpus, f.ram) for f in conn.compute.flavors()]
        networks = [(n.id, n.name) for n in conn.network.networks()]
        instances = list(conn.compute.servers())
        cloud_ok = True
        err = None
    except Exception as e:
        images, flavors, networks, instances = [], [], [], []
        cloud_ok = False
        err = str(e)
    return render_template(
        "index.html",
        user=session["user"],
        images=images,
        flavors=flavors,
        networks=networks,
        instances=instances,
        cloud_ok=cloud_ok,
        err=err,
        max_instances=MAX_INSTANCES,
    )


@app.route("/launch", methods=["POST"])
@login_required
def launch():
    user = session["user"]
    name = request.form.get("name", "").strip()
    image_id = request.form.get("image_id")
    flavor_id = request.form.get("flavor_id")
    network_id = request.form.get("network_id")

    # Validate
    if not name or not name.replace("-", "").replace("_", "").isalnum():
        flash("Invalid name. Use letters, numbers, hyphens, underscores.")
        return redirect(url_for("index"))
    if not all([image_id, flavor_id, network_id]):
        flash("Image, flavor, and network are required.")
        return redirect(url_for("index"))

    # Soft quota
    conn_db = db()
    count = conn_db.execute(
        "SELECT COUNT(*) FROM audit WHERE username=? AND action='launch' AND result='ok'",
        (user,),
    ).fetchone()[0]
    conn_db.close()
    if count >= MAX_INSTANCES:
        log_action(user, "launch", {"name": name}, result="quota_exceeded")
        flash(f"Quota exceeded ({MAX_INSTANCES} instances).")
        return redirect(url_for("index"))

    params = {"name": name, "image_id": image_id, "flavor_id": flavor_id, "network_id": network_id}
    try:
        conn = os_conn()
        server = conn.compute.create_server(
            name=name,
            image_id=image_id,
            flavor_id=flavor_id,
            networks=[{"uuid": network_id}],
        )
        log_action(user, "launch", params, instance_id=server.id, result="ok")
        flash(f"Launching {name} ({server.id[:8]})...")
    except Exception as e:
        log_action(user, "launch", params, result=f"error: {e}")
        flash(f"Launch failed: {e}")
    return redirect(url_for("index"))


@app.route("/delete/<server_id>", methods=["POST"])
@login_required
def delete(server_id):
    user = session["user"]
    try:
        conn = os_conn()
        conn.compute.delete_server(server_id)
        log_action(user, "delete", instance_id=server_id, result="ok")
        flash("Instance deletion requested.")
    except Exception as e:
        log_action(user, "delete", instance_id=server_id, result=f"error: {e}")
        flash(f"Delete failed: {e}")
    return redirect(url_for("index"))


@app.route("/audit")
@login_required
def audit():
    conn = db()
    rows = conn.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 200").fetchall()
    conn.close()
    return render_template("audit.html", rows=rows, user=session["user"])


@app.route("/api/instances")
@login_required
def api_instances():
    try:
        conn = os_conn()
        data = [{"id": s.id, "name": s.name, "status": s.status, "addresses": s.addresses}
                for s in conn.compute.servers()]
        return jsonify(data)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5050, debug=True)