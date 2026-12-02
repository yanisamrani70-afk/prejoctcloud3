import hmac
import os
from functools import wraps
from datetime import datetime

import psycopg
from psycopg.rows import dict_row
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash
)
from werkzeug.security import check_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key-before-production")


def get_db():
    """Connect to PostgreSQL using Render's DATABASE_URL or Docker settings."""
    database_url = os.environ.get("DATABASE_URL")

    if database_url:
        # Some providers still supply the legacy postgres:// scheme.
        if database_url.startswith("postgres://"):
            database_url = database_url.replace("postgres://", "postgresql://", 1)
        return psycopg.connect(database_url, row_factory=dict_row, connect_timeout=10)

    return psycopg.connect(
        host=os.environ.get("DB_HOST", "localhost"),
        port=os.environ.get("DB_PORT", "5432"),
        dbname=os.environ.get("POSTGRES_DB", "universityCloud"),
        user=os.environ.get("POSTGRES_USER", "postgres"),
        password=os.environ.get("POSTGRES_PASSWORD", "postgres"),
        row_factory=dict_row,
        connect_timeout=10,
    )


def init_db():
    """Create the same schema used by the Render database if it is not present."""
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS departments (
                    id_department SERIAL PRIMARY KEY,
                    name VARCHAR(100) NOT NULL UNIQUE,
                    description TEXT
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS announcements (
                    id_announcement SERIAL PRIMARY KEY,
                    title VARCHAR(200) NOT NULL,
                    content TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    department_id INTEGER REFERENCES departments(id_department)
                        ON DELETE SET NULL
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS admin (
                    id_admin SERIAL PRIMARY KEY,
                    username VARCHAR(50) NOT NULL UNIQUE,
                    password_hash VARCHAR(255) NOT NULL
                )
            """)

            departments = [
                ("Computer Science", "Department of Computer Science and Software Engineering"),
                ("Artificial Intelligence", "Department of Artificial Intelligence and Machine Learning"),
                ("Mathematics", "Department of Mathematics and Statistics"),
                ("Electronics", "Department of Electronics and Telecommunications"),
            ]
            cur.executemany(
                "INSERT INTO departments (name, description) VALUES (%s, %s) ON CONFLICT (name) DO NOTHING",
                departments,
            )
            # The supplied SQL seed uses username=admin and password_hash=admin.
            # Keep an existing admin account unchanged; create this test account only if absent.
            cur.execute(
                "INSERT INTO admin (username, password_hash) VALUES (%s, %s) ON CONFLICT (username) DO NOTHING",
                ("admin", "admin"),
            )


def login_required(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            flash("Please log in first.", "warning")
            return redirect(url_for("login"))
        return function(*args, **kwargs)
    return wrapper


def fetch_announcements(cur, limit=None):
    sql = """
        SELECT a.id_announcement AS id,
               a.id_announcement,
               a.title,
               a.content,
               a.created_at,
               a.department_id,
               d.name AS category
        FROM announcements AS a
        LEFT JOIN departments AS d ON d.id_department = a.department_id
        ORDER BY a.created_at DESC NULLS LAST, a.id_announcement DESC
    """
    if limit is not None:
        cur.execute(sql + " LIMIT %s", (limit,))
    else:
        cur.execute(sql)
    return cur.fetchall()


@app.route("/")
def index():
    with get_db() as conn:
        with conn.cursor() as cur:
            announcements = fetch_announcements(cur, 3)
    return render_template("index.html", announcements=announcements)


@app.route("/departments")
def departments():
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM departments ORDER BY id_department")
            departments = cur.fetchall()
    return render_template("departments.html", departments=departments)


@app.route("/announcements")
def announcements():
    with get_db() as conn:
        with conn.cursor() as cur:
            announcements = fetch_announcements(cur)
    return render_template("announcements.html", announcements=announcements)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT password_hash FROM admin WHERE username = %s",
                    (username,),
                )
                admin_user = cur.fetchone()

        valid_password = False
        if admin_user:
            stored_password = admin_user["password_hash"]
            # Supports the exact initial SQL seed (plain 'admin') and secure hashes.
            try:
                valid_password = check_password_hash(stored_password, password)
            except (ValueError, TypeError):
                valid_password = False
            if not valid_password:
                valid_password = hmac.compare_digest(str(stored_password), password)

        if admin_user and valid_password:
            session["admin"] = True
            session["admin_username"] = username
            flash("Welcome, Administrator!", "success")
            return redirect(url_for("admin"))

        flash("Invalid username or password.", "danger")

    return render_template("login.html")


@app.route("/admin")
@login_required
def admin():
    with get_db() as conn:
        with conn.cursor() as cur:
            announcements = fetch_announcements(cur)
            cur.execute("SELECT * FROM departments ORDER BY name")
            departments = cur.fetchall()
    return render_template(
        "admin.html", announcements=announcements, departments=departments
    )


@app.route("/add_announcement", methods=["POST"])
@login_required
def add_announcement():
    title = request.form.get("title", "").strip()
    content = request.form.get("content", "").strip()
    department_id = request.form.get("department_id") or None
    department_id = int(department_id) if department_id else None

    if not title or not content:
        flash("Title and content are required.", "danger")
        return redirect(url_for("admin"))

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO announcements (title, content, department_id)
                   VALUES (%s, %s, %s)""",
                (title, content, department_id),
            )

    flash("Announcement added successfully!", "success")
    return redirect(url_for("admin"))


@app.route("/edit_announcement/<int:id>", methods=["GET", "POST"])
@login_required
def edit_announcement(id):
    with get_db() as conn:
        with conn.cursor() as cur:
            if request.method == "POST":
                title = request.form.get("title", "").strip()
                content = request.form.get("content", "").strip()
                department_id = request.form.get("department_id") or None
                department_id = int(department_id) if department_id else None
                if not title or not content:
                    flash("Title and content are required.", "danger")
                    return redirect(url_for("admin"))
                cur.execute(
                    """UPDATE announcements
                       SET title = %s, content = %s, department_id = %s
                       WHERE id_announcement = %s""",
                    (title, content, department_id, id),
                )
                if cur.rowcount == 0:
                    flash("Announcement not found.", "danger")
                else:
                    flash("Announcement updated successfully!", "success")
                return redirect(url_for("admin"))

            cur.execute(
                """SELECT a.id_announcement AS id, a.*, d.name AS category
                   FROM announcements a
                   LEFT JOIN departments d ON d.id_department = a.department_id
                   WHERE a.id_announcement = %s""",
                (id,),
            )
            announcement = cur.fetchone()
            cur.execute("SELECT * FROM departments ORDER BY name")
            departments = cur.fetchall()

    if announcement is None:
        flash("Announcement not found.", "danger")
        return redirect(url_for("admin"))
    return render_template(
        "edit_announcement.html", announcement=announcement, departments=departments
    )


@app.route("/delete_announcement/<int:id>", methods=["POST"])
@login_required
def delete_announcement(id):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM announcements WHERE id_announcement = %s", (id,)
            )
    flash("Announcement deleted successfully!", "success")
    return redirect(url_for("admin"))


@app.route("/logout")
@login_required
def logout():
    session.clear()
    flash("You have logged out.", "info")
    return redirect(url_for("index"))


# Render uses gunicorn, while this block is useful for local development.
if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False)
