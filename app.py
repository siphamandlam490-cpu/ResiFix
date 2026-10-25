from datetime import timedelta
import json
import os
import sqlite3
import uuid

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    jsonify,
    send_from_directory
)

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from werkzeug.utils import secure_filename
from pywebpush import webpush, WebPushException
from py_vapid import Vapid
from cryptography.hazmat.primitives import serialization
import base64


app = Flask(__name__)

# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

app.secret_key = os.environ.get(
    "RESIFIX_SECRET_KEY",
    "local-development-key-change-before-deployment"
)

# Keep student/maintenance login cookies alive for 30 days even if mobile browser restarts
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_HTTPONLY"] = True

DATABASE = os.path.join(app.root_path, "campusfix.db")
UPLOAD_FOLDER = os.path.join(app.root_path, "static", "uploads")
IMAGE_FOLDER = os.path.join(app.root_path, "static", "images")
VAPID_FILE = os.path.join(app.root_path, "vapid_keys.json")

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(IMAGE_FOLDER, exist_ok=True)


# --------------------------------------------------
# VAPID KEYS FOR WEB PUSH (AUTO-GENERATED ONCE)
# --------------------------------------------------

def load_or_create_vapid_keys():
    """Loads VAPID keys from environment or local JSON, or generates them automatically."""
    env_pub = os.environ.get("VAPID_PUBLIC_KEY")
    env_priv = os.environ.get("VAPID_PRIVATE_KEY")
    if env_pub and env_priv:
        return env_pub, env_priv

    if os.path.exists(VAPID_FILE):
        with open(VAPID_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data["public_key"], data["private_key"]

    vapid = Vapid()
    vapid.generate_keys()

    raw_pub = vapid.public_key.public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint
    )
    public_key = base64.urlsafe_b64encode(raw_pub).rstrip(b"=").decode("utf-8")

    raw_priv = vapid.private_key.private_numbers().private_value.to_bytes(32, "big")
    private_key = base64.urlsafe_b64encode(raw_priv).rstrip(b"=").decode("utf-8")

    with open(VAPID_FILE, "w", encoding="utf-8") as f:
        json.dump({"public_key": public_key, "private_key": private_key}, f, indent=2)

    return public_key, private_key


VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY = load_or_create_vapid_keys()
VAPID_CLAIMS = {"sub": "mailto:maintenance@resifix.edu"}


# --------------------------------------------------
# DATABASE CONNECTION & AUTO-INITIALIZATION
# --------------------------------------------------

def get_db_connection():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db():
    connection = get_db_connection()
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('Student', 'Maintenance')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS reports (
            report_id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            building_number TEXT NOT NULL,
            room_number TEXT NOT NULL,
            category TEXT NOT NULL,
            urgency TEXT NOT NULL,
            description TEXT NOT NULL,
            image_url TEXT,
            status TEXT DEFAULT 'Pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (student_id) REFERENCES users (user_id)
        );

        CREATE TABLE IF NOT EXISTS notifications (
            notification_id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            report_id INTEGER,
            message TEXT NOT NULL,
            is_read INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (student_id) REFERENCES users (user_id),
            FOREIGN KEY (report_id) REFERENCES reports (report_id)
        );

        CREATE TABLE IF NOT EXISTS push_subscriptions (
            subscription_id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            endpoint TEXT NOT NULL UNIQUE,
            subscription_json TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (student_id) REFERENCES users (user_id)
        );
        """
    )
    connection.commit()
    connection.close()


init_db()


# --------------------------------------------------
# HELPER: SEND WEB PUSH TO STUDENT DEVICES
# --------------------------------------------------

def send_push_to_student(student_id, title, body):
    """
    Sends an encrypted Web Push notification to all subscribed devices for a student.
    Uses ttl=604800 (7 days) so if the student's phone is offline, the push service
    queues the message and delivers it as soon as they reconnect to the internet.
    """
    connection = get_db_connection()
    subs = connection.execute(
        "SELECT subscription_id, subscription_json FROM push_subscriptions WHERE student_id = ?",
        (student_id,)
    ).fetchall()

    payload = json.dumps({
        "title": title,
        "body": body,
        "icon": "/static/images/logo.jpg",
        "url": "/student"
    })

    for sub in subs:
        try:
            subscription_info = json.loads(sub["subscription_json"])
            webpush(
                subscription_info=subscription_info,
                data=payload,
                vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims=VAPID_CLAIMS.copy(),
                ttl=604800  # Queue for up to 7 days if phone is offline
            )
        except WebPushException as exc:
            # Remove expired or unsubscribed device endpoints (HTTP 404 or 410)
            if exc.response is not None and exc.response.status_code in (404, 410):
                connection.execute(
                    "DELETE FROM push_subscriptions WHERE subscription_id = ?",
                    (sub["subscription_id"],)
                )
                connection.commit()
        except Exception:
            pass

    connection.close()


# --------------------------------------------------
# SERVICE WORKER & PUSH SUBSCRIPTION ROUTES
# --------------------------------------------------

@app.route("/sw.js")
def service_worker():
    response = send_from_directory(os.path.join(app.root_path, "static"), "sw.js")
    response.headers["Content-Type"] = "application/javascript"
    response.headers["Service-Worker-Allowed"] = "/"
    return response


@app.route("/push/subscribe", methods=["POST"])
def push_subscribe():
    if "user_id" not in session or session.get("role") != "Student":
        return jsonify({"error": "Unauthorized"}), 401

    subscription_data = request.get_json(silent=True)
    if not subscription_data or "endpoint" not in subscription_data:
        return jsonify({"error": "Invalid subscription"}), 400

    endpoint = subscription_data["endpoint"]
    subscription_json = json.dumps(subscription_data)

    connection = get_db_connection()
    connection.execute(
        """
        INSERT INTO push_subscriptions (student_id, endpoint, subscription_json)
        VALUES (?, ?, ?)
        ON CONFLICT(endpoint) DO UPDATE SET
            student_id = excluded.student_id,
            subscription_json = excluded.subscription_json
        """,
        (session["user_id"], endpoint, subscription_json)
    )
    connection.commit()
    connection.close()

    return jsonify({"status": "subscribed"}), 201

@app.route("/push/unsubscribe", methods=["POST"])
def push_unsubscribe():
    if "user_id" not in session or session.get("role") != "Student":
        return jsonify({"error": "Unauthorized"}), 401

    subscription_data = request.get_json(silent=True)
    if not subscription_data or "endpoint" not in subscription_data:
        return jsonify({"error": "Invalid subscription"}), 400

    endpoint = subscription_data["endpoint"]

    connection = get_db_connection()
    connection.execute(
        "DELETE FROM push_subscriptions WHERE student_id = ? AND endpoint = ?",
        (session["user_id"], endpoint)
    )
    connection.commit()
    connection.close()

    return jsonify({"status": "unsubscribed"}), 200
# --------------------------------------------------
# CHECK IMAGE TYPE
# --------------------------------------------------

def allowed_file(filename):
    return (
        "." in filename
        and filename.rsplit(".", 1)[1].lower()
        in ALLOWED_EXTENSIONS
    )


# --------------------------------------------------
# HOME, REGISTER & LOGIN
# --------------------------------------------------

@app.route("/")
def home():
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        full_name = request.form["full_name"].strip()
        email = request.form["email"].strip().lower()
        password = request.form["password"]
        confirm_password = request.form["confirm_password"]
        role = request.form["role"]

        if not full_name or not email or not password:
            flash("Please complete all fields.")
            return redirect(url_for("register"))

        if password != confirm_password:
            flash("Passwords do not match.")
            return redirect(url_for("register"))

        if role not in ["Student", "Maintenance"]:
            flash("Invalid account role.")
            return redirect(url_for("register"))

        password_hash = generate_password_hash(password)
        connection = get_db_connection()

        try:
            connection.execute(
                """
                INSERT INTO users (full_name, email, password_hash, role)
                VALUES (?, ?, ?, ?)
                """,
                (full_name, email, password_hash, role)
            )
            connection.commit()
        except sqlite3.IntegrityError:
            connection.close()
            flash("An account with this email already exists.")
            return redirect(url_for("register"))

        connection.close()
        flash("Registration successful! You can now login.")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        password = request.form["password"]

        connection = get_db_connection()
        user = connection.execute(
            "SELECT * FROM users WHERE email = ?",
            (email,)
        ).fetchone()
        connection.close()

        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session.permanent = True
            session["user_id"] = user["user_id"]
            session["full_name"] = user["full_name"]
            session["email"] = user["email"]
            session["role"] = user["role"]

            if user["role"] == "Student":
                return redirect(url_for("student_dashboard"))
            elif user["role"] == "Maintenance":
                return redirect(url_for("maintenance_dashboard"))

        flash("Incorrect email or password.")

    return render_template("login.html")


# --------------------------------------------------
# STUDENT DASHBOARD
# --------------------------------------------------

@app.route("/student", methods=["GET", "POST"])
def student_dashboard():
    if "user_id" not in session:
        flash("Please login first.")
        return redirect(url_for("login"))

    if session.get("role") != "Student":
        flash("You are not authorised to access that page.")
        return redirect(url_for("maintenance_dashboard"))

    if request.method == "POST":
        building_number = request.form["building_number"].strip()
        room_number = request.form["room_number"].strip()
        category = request.form["category"]
        urgency = request.form["urgency"]
        description = request.form["description"].strip()

        if (
            not building_number
            or not room_number
            or not category
            or not urgency
            or not description
        ):
            flash("Please complete all report fields.")
            return redirect(url_for("student_dashboard"))

        image_url = None
        image = request.files.get("camera_image")

        if not image or not image.filename:
            image = request.files.get("gallery_image")

        if not image or not image.filename:
            image = request.files.get("image")

        if image and image.filename:
            image.stream.seek(0, os.SEEK_END)
            image_size = image.stream.tell()
            image.stream.seek(0)

            if image_size > 10 * 1024 * 1024:
                flash("The photo must be 10 MB or smaller.")
                return redirect(url_for("student_dashboard"))

            if not allowed_file(image.filename):
                flash("Only PNG, JPG, JPEG and WEBP images are allowed.")
                return redirect(url_for("student_dashboard"))

            original_filename = secure_filename(image.filename)
            extension = original_filename.rsplit(".", 1)[1].lower()
            unique_filename = f"{uuid.uuid4().hex}.{extension}"

            image.save(
                os.path.join(app.config["UPLOAD_FOLDER"], unique_filename)
            )
            image_url = unique_filename

        connection = get_db_connection()
        connection.execute(
            """
            INSERT INTO reports (
                student_id,
                building_number,
                room_number,
                category,
                urgency,
                description,
                image_url
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session["user_id"],
                building_number,
                room_number,
                category,
                urgency,
                description,
                image_url
            )
        )
        connection.commit()
        connection.close()

        flash("Maintenance report submitted successfully!")
        return redirect(url_for("student_dashboard"))

    connection = get_db_connection()

    reports = connection.execute(
        "SELECT * FROM reports WHERE student_id = ? ORDER BY created_at DESC",
        (session["user_id"],)
    ).fetchall()

    notifications = connection.execute(
        "SELECT * FROM notifications WHERE student_id = ? ORDER BY created_at DESC",
        (session["user_id"],)
    ).fetchall()

    unread_row = connection.execute(
        "SELECT COUNT(*) AS total FROM notifications WHERE student_id = ? AND is_read = 0",
        (session["user_id"],)
    ).fetchone()
    unread_count = unread_row["total"] if unread_row else 0

    student_counts = connection.execute(
        """
        SELECT
            COUNT(*) AS total,
            COALESCE(SUM(CASE WHEN status = 'Pending' THEN 1 ELSE 0 END), 0) AS pending,
            COALESCE(SUM(CASE WHEN status = 'In Progress' THEN 1 ELSE 0 END), 0) AS in_progress,
            COALESCE(SUM(CASE WHEN status = 'Fixed' THEN 1 ELSE 0 END), 0) AS fixed
        FROM reports
        WHERE student_id = ?
        """,
        (session["user_id"],)
    ).fetchone()

    connection.close()

    return render_template(
        "student_dashboard.html",
        full_name=session.get("full_name", "Student"),
        reports=reports,
        notifications=notifications,
        unread_count=unread_count,
        student_counts=student_counts,
        vapid_public_key=VAPID_PUBLIC_KEY
    )


# --------------------------------------------------
# MAINTENANCE DASHBOARD & REPORT VIEW
# --------------------------------------------------

@app.route("/maintenance")
def maintenance_dashboard():
    if "user_id" not in session:
        flash("Please login first.")
        return redirect(url_for("login"))

    if session.get("role") != "Maintenance":
        flash("You are not authorised to access that page.")
        return redirect(url_for("student_dashboard"))

    status_filter = request.args.get("status", "").strip()
    urgency_filter = request.args.get("urgency", "").strip()
    building_filter = request.args.get("building", "").strip()
    category_filter = request.args.get("category", "").strip()

    connection = get_db_connection()

    counts = connection.execute(
        """
        SELECT
            COUNT(*) AS total,
            COALESCE(SUM(CASE WHEN status = 'Pending' THEN 1 ELSE 0 END), 0) AS pending,
            COALESCE(SUM(CASE WHEN status = 'In Progress' THEN 1 ELSE 0 END), 0) AS in_progress,
            COALESCE(SUM(CASE WHEN status = 'Fixed' THEN 1 ELSE 0 END), 0) AS fixed
        FROM reports
        """
    ).fetchone()

    query = """
        SELECT
            reports.*,
            users.full_name AS student_name,
            users.email AS student_email
        FROM reports
        JOIN users ON reports.student_id = users.user_id
        WHERE 1 = 1
    """
    parameters = []

    if status_filter:
        query += " AND reports.status = ?"
        parameters.append(status_filter)

    if urgency_filter:
        query += " AND reports.urgency = ?"
        parameters.append(urgency_filter)

    if building_filter:
        query += " AND reports.building_number LIKE ?"
        parameters.append(f"%{building_filter}%")

    if category_filter:
        query += " AND reports.category = ?"
        parameters.append(category_filter)

    query += " ORDER BY reports.created_at DESC"

    reports = connection.execute(query, parameters).fetchall()

    buildings = connection.execute(
        "SELECT DISTINCT building_number FROM reports ORDER BY building_number"
    ).fetchall()

    categories = connection.execute(
        "SELECT DISTINCT category FROM reports ORDER BY category"
    ).fetchall()

    connection.close()

    return render_template(
        "maintenance_dashboard.html",
        full_name=session.get("full_name", "Maintenance"),
        reports=reports,
        counts=counts,
        buildings=buildings,
        categories=categories,
        status_filter=status_filter,
        urgency_filter=urgency_filter,
        building_filter=building_filter,
        category_filter=category_filter
    )


@app.route("/maintenance/report/<int:report_id>")
def view_maintenance_report(report_id):
    if "user_id" not in session:
        flash("Please login first.")
        return redirect(url_for("login"))

    if session.get("role") != "Maintenance":
        flash("You are not authorised to access that page.")
        return redirect(url_for("student_dashboard"))

    connection = get_db_connection()

    report = connection.execute(
        """
        SELECT
            reports.*,
            users.full_name AS student_name,
            users.email AS student_email
        FROM reports
        JOIN users ON reports.student_id = users.user_id
        WHERE reports.report_id = ?
        """,
        (report_id,)
    ).fetchone()

    connection.close()

    if report is None:
        flash("Maintenance report not found.")
        return redirect(url_for("maintenance_dashboard"))

    return render_template(
        "maintenance_report_detail.html",
        full_name=session.get("full_name", "Maintenance"),
        report=report
    )


# --------------------------------------------------
# UPDATE REPORT STATUS + TRIGGER WEB PUSH
# --------------------------------------------------

@app.route("/maintenance/update/<int:report_id>", methods=["POST"])
def update_report_status(report_id):
    if "user_id" not in session:
        flash("Please login first.")
        return redirect(url_for("login"))

    if session.get("role") != "Maintenance":
        flash("You are not authorised to perform this action.")
        return redirect(url_for("student_dashboard"))

    new_status = request.form["status"]
    redirect_to = request.form.get("redirect_to", "dashboard")

    allowed_statuses = ["Pending", "In Progress", "Fixed"]

    if new_status not in allowed_statuses:
        flash("Invalid report status.")
        return redirect(url_for("maintenance_dashboard"))

    connection = get_db_connection()

    report = connection.execute(
        "SELECT * FROM reports WHERE report_id = ?",
        (report_id,)
    ).fetchone()

    if report is None:
        connection.close()
        flash("Report not found.")
        return redirect(url_for("maintenance_dashboard"))

    old_status = report["status"]

    if old_status == new_status:
        connection.close()
        flash(f"Report #{report_id} is already marked as {new_status}.")
        if redirect_to == "detail":
            return redirect(url_for("view_maintenance_report", report_id=report_id))
        return redirect(url_for("maintenance_dashboard"))

    connection.execute(
        """
        UPDATE reports
        SET status = ?, updated_at = CURRENT_TIMESTAMP
        WHERE report_id = ?
        """,
        (new_status, report_id)
    )

    if new_status == "Fixed":
        push_title = "✅ ResiFix: Issue Fixed!"
        notification_message = (
            f"Good news! Your {report['category']} issue #{report_id} "
            f"({report['building_number']}, Room {report['room_number']}) "
            f"has been fixed by the maintenance team."
        )
    else:
        push_title = f"🔧 ResiFix: Report #{report_id} {new_status}"
        notification_message = (
            f"Your {report['category']} report #{report_id} "
            f"({report['building_number']}, Room {report['room_number']}) "
            f"is now marked as {new_status}."
        )

    connection.execute(
        """
        INSERT INTO notifications (student_id, report_id, message)
        VALUES (?, ?, ?)
        """,
        (report["student_id"], report_id, notification_message)
    )

    connection.commit()
    connection.close()

    # Send background Web Push notification (queued for offline devices)
    send_push_to_student(
        student_id=report["student_id"],
        title=push_title,
        body=notification_message
    )

    flash(f"Report #{report_id} updated to {new_status} and push alert sent!")

    if redirect_to == "detail":
        return redirect(url_for("view_maintenance_report", report_id=report_id))

    return redirect(url_for("maintenance_dashboard"))


# --------------------------------------------------
# NOTIFICATIONS & REPORT DELETION
# --------------------------------------------------

@app.route("/notification/read/<int:notification_id>", methods=["POST"])
def mark_notification_read(notification_id):
    if "user_id" not in session or session.get("role") != "Student":
        return redirect(url_for("login"))

    connection = get_db_connection()
    connection.execute(
        "UPDATE notifications SET is_read = 1 WHERE notification_id = ? AND student_id = ?",
        (notification_id, session["user_id"])
    )
    connection.commit()
    connection.close()
    return redirect(url_for("student_dashboard"))


@app.route("/notifications/read-all", methods=["POST"])
def mark_all_notifications_read():
    if "user_id" not in session or session.get("role") != "Student":
        return redirect(url_for("login"))

    connection = get_db_connection()
    connection.execute(
        "UPDATE notifications SET is_read = 1 WHERE student_id = ? AND is_read = 0",
        (session["user_id"],)
    )
    connection.commit()
    connection.close()
    flash("All notifications marked as read.")
    return redirect(url_for("student_dashboard"))


@app.route("/notification/delete/<int:notification_id>", methods=["POST"])
def delete_notification(notification_id):
    if "user_id" not in session or session.get("role") != "Student":
        return redirect(url_for("login"))

    connection = get_db_connection()
    connection.execute(
        "DELETE FROM notifications WHERE notification_id = ? AND student_id = ?",
        (notification_id, session["user_id"])
    )
    connection.commit()
    connection.close()
    flash("Notification deleted.")
    return redirect(url_for("student_dashboard"))


@app.route("/report/delete/<int:report_id>", methods=["POST"])
def delete_report(report_id):
    if "user_id" not in session or session.get("role") != "Student":
        return redirect(url_for("login"))

    connection = get_db_connection()
    report = connection.execute(
        "SELECT * FROM reports WHERE report_id = ? AND student_id = ?",
        (report_id, session["user_id"])
    ).fetchone()

    if report is None:
        connection.close()
        flash("Report not found.")
        return redirect(url_for("student_dashboard"))

    if report["status"] != "Fixed":
        connection.close()
        flash("Only Fixed reports can be deleted.")
        return redirect(url_for("student_dashboard"))

    connection.execute("DELETE FROM notifications WHERE report_id = ?", (report_id,))
    connection.execute(
        "DELETE FROM reports WHERE report_id = ? AND student_id = ?",
        (report_id, session["user_id"])
    )
    connection.commit()
    connection.close()

    if report["image_url"]:
        image_path = os.path.join(app.config["UPLOAD_FOLDER"], report["image_url"])
        if os.path.exists(image_path):
            try:
                os.remove(image_path)
            except OSError:
                pass

    flash("Report deleted successfully.")
    return redirect(url_for("student_dashboard"))


@app.route("/maintenance/report/delete/<int:report_id>", methods=["POST"])
def maintenance_delete_report(report_id):
    if "user_id" not in session:
        return redirect(url_for("login"))
        
    if session.get("role") != "Maintenance":
        flash("You are not authorised to perform this action.")
        return redirect(url_for("student_dashboard"))

    connection = get_db_connection()
    report = connection.execute(
        "SELECT * FROM reports WHERE report_id = ?",
        (report_id,)
    ).fetchone()

    if report is None:
        connection.close()
        flash("Report not found.")
        return redirect(url_for("maintenance_dashboard"))

    if report["status"] != "Fixed":
        connection.close()
        flash("Only Fixed reports can be deleted.")
        return redirect(url_for("maintenance_dashboard"))

    # Delete associated notifications to prevent foreign key constraint errors
    connection.execute("DELETE FROM notifications WHERE report_id = ?", (report_id,))
    
    # Delete the report
    connection.execute("DELETE FROM reports WHERE report_id = ?", (report_id,))
    connection.commit()
    connection.close()

    # Clean up the physical image file from the server to save space
    if report["image_url"]:
        image_path = os.path.join(app.config["UPLOAD_FOLDER"], report["image_url"])
        if os.path.exists(image_path):
            try:
                os.remove(image_path)
            except OSError:
                pass

    flash(f"Report #{report_id} permanently deleted.")
    return redirect(url_for("maintenance_dashboard"))


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.")
    return redirect(url_for("login"))


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "5000")),
        debug=False
    )