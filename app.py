
import os
import sqlite3
from functools import wraps
from datetime import timedelta

from flask import (
    Flask, render_template, request, jsonify,
    redirect, url_for, session, flash, abort
)
from werkzeug.security import check_password_hash, generate_password_hash
from dotenv import load_dotenv
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address


# ---------------- APPLICATION CONFIGURATION ----------------

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE = os.path.join(BASE_DIR, "ruralbus.db")

load_dotenv(os.path.join(BASE_DIR, ".env"))

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY")

if not app.secret_key:
    raise RuntimeError("SECRET_KEY is missing. Check your .env file.")

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = (
    os.getenv("COOKIE_SECURE", "false").lower() == "true"
)
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=8)

csrf = CSRFProtect(app)

# Login and registration rate limiting
limiter = Limiter(
    key_func=get_remote_address,
    app=app,
    default_limits=[],
    storage_uri=os.getenv(
        "RATELIMIT_STORAGE_URI", "memory://"
    ),
    headers_enabled=True
)


# ---------------- DATABASE CONNECTION ----------------

def get_database():
    connection = sqlite3.connect(DATABASE, timeout=5.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


# ---------------- DATABASE SETUP ----------------

def create_database():
    connection = get_database()

    # Allow concurrent database readers and a writer.
    journal_mode = connection.execute(
        "PRAGMA journal_mode = WAL"
    ).fetchone()[0]

    if journal_mode.lower() != "wal":
        connection.close()
        raise RuntimeError("Unable to enable SQLite WAL mode.")


    connection.execute("""
        CREATE TABLE IF NOT EXISTS route_stops (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            route_id INTEGER NOT NULL,
            village_id INTEGER NOT NULL,
            stop_order INTEGER NOT NULL CHECK(stop_order > 0),
            offset_minutes INTEGER NOT NULL DEFAULT 0
                CHECK(offset_minutes >= 0),
            FOREIGN KEY (route_id)
                REFERENCES routes(id) ON DELETE CASCADE,
            FOREIGN KEY (village_id)
                REFERENCES villages(id) ON DELETE RESTRICT,
            UNIQUE(route_id, stop_order),
            UNIQUE(route_id, village_id)
        )
    """)


    connection.execute("""
        CREATE TABLE IF NOT EXISTS trip_stops (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trip_id INTEGER NOT NULL,
            village_id INTEGER NOT NULL,
            village_name TEXT NOT NULL,
            stop_order INTEGER NOT NULL CHECK(stop_order > 0),
            offset_minutes INTEGER NOT NULL CHECK(offset_minutes > 0),
            actual_arrival TEXT,
            actual_departure TEXT,
            status TEXT NOT NULL DEFAULT 'Pending'
                CHECK(status IN ('Pending', 'Arrived', 'Departed')),
            FOREIGN KEY (trip_id)
                REFERENCES trips(id) ON DELETE CASCADE,
            UNIQUE(trip_id, stop_order),
            UNIQUE(trip_id, village_id)
        )
    """)

    # Existing tables are preserved.
    connection.execute("""
        CREATE TABLE IF NOT EXISTS villages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            mandal TEXT NOT NULL,
            district TEXT NOT NULL
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS routes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            starting_village TEXT NOT NULL,
            destination_village TEXT NOT NULL,
            status TEXT DEFAULT 'Planned',
            UNIQUE(starting_village, destination_village)
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS admins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('passenger', 'driver')),
            UNIQUE(username, role)
        )
    """)

    # New tables. No buses or schedules are automatically inserted.
    connection.execute("""
        CREATE TABLE IF NOT EXISTS buses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bus_number TEXT UNIQUE NOT NULL,
            capacity INTEGER NOT NULL,
            status TEXT DEFAULT 'Active'
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bus_id INTEGER NOT NULL,
            route_id INTEGER NOT NULL,
            driver_id INTEGER NOT NULL,
            status TEXT DEFAULT 'Active',
            UNIQUE(bus_id, route_id),
            FOREIGN KEY(bus_id) REFERENCES buses(id),
            FOREIGN KEY(route_id) REFERENCES routes(id),
            FOREIGN KEY(driver_id) REFERENCES accounts(id)
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assignment_id INTEGER NOT NULL,
            departure_time TEXT NOT NULL,
            arrival_time TEXT NOT NULL,
            operating_days TEXT NOT NULL,
            status TEXT DEFAULT 'Active',
            FOREIGN KEY(assignment_id)
                REFERENCES assignments(id) ON DELETE CASCADE
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS admin_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_username TEXT NOT NULL,
            action TEXT NOT NULL,
            details TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Additional operational database tables

    connection.execute("""
        CREATE TABLE IF NOT EXISTS trips (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
        
                    schedule_id INTEGER NOT NULL,
                    assignment_id INTEGER NOT NULL,
                    bus_id INTEGER NOT NULL,
                    driver_id INTEGER NOT NULL,
                    route_id INTEGER NOT NULL,
        
                    trip_date TEXT NOT NULL,
        
                    planned_departure TEXT NOT NULL,
                    planned_arrival TEXT NOT NULL,
        
                    actual_departure TEXT,
                    actual_arrival TEXT,
        
                    status TEXT NOT NULL DEFAULT 'Scheduled'
                        CHECK (
                            status IN (
                                'Scheduled',
                                'In Transit',
                                'Completed',
                                'Cancelled',
                                'Interrupted'
                            )
                        ),
        
                    remarks TEXT DEFAULT '',
        
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
        
                    UNIQUE(schedule_id, trip_date),
        
                    FOREIGN KEY(schedule_id)
                        REFERENCES schedules(id) ON DELETE RESTRICT,
        
                    FOREIGN KEY(assignment_id)
                        REFERENCES assignments(id) ON DELETE RESTRICT,
        
                    FOREIGN KEY(bus_id)
                        REFERENCES buses(id) ON DELETE RESTRICT,
        
                    FOREIGN KEY(driver_id)
                        REFERENCES accounts(id) ON DELETE RESTRICT,
        
                    FOREIGN KEY(route_id)
                        REFERENCES routes(id) ON DELETE RESTRICT
                )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS bus_complaints (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    driver_id INTEGER NOT NULL,
                    bus_id INTEGER NOT NULL,
                    category TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'Medium'
                        CHECK(priority IN (
                            'Low', 'Medium', 'High', 'Critical'
                        )),
                    description TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'Pending'
                        CHECK(status IN (
                            'Pending',
                            'Under Review',
                            'Under Repair',
                            'Resolved',
                            'Rejected'
                        )),
                    admin_remarks TEXT DEFAULT '',
                    reported_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    resolved_at TEXT,
                    reviewed_by TEXT,
        
                    FOREIGN KEY(driver_id)
                        REFERENCES accounts(id) ON DELETE RESTRICT,
        
                    FOREIGN KEY(bus_id)
                        REFERENCES buses(id) ON DELETE RESTRICT
                )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS driver_attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            driver_id INTEGER NOT NULL,
            attendance_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Not Marked'
                CHECK (status IN (
                    'Not Marked',
                    'Present',
                    'Absent',
                    'On Leave',
                    'Half Day',
                    'Weekly Off'
                )),
            login_time TEXT,
            logout_time TEXT,
            duty_start TEXT,
            duty_end TEXT,
            remarks TEXT DEFAULT '',
            marked_by TEXT,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(driver_id, attendance_date),
            FOREIGN KEY(driver_id) REFERENCES accounts(id)
                ON DELETE RESTRICT
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS driver_leave_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            driver_id INTEGER NOT NULL,
            from_date TEXT NOT NULL,
            to_date TEXT NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Pending'
                CHECK (status IN (
                    'Pending',
                    'Approved',
                    'Rejected'
                )),
            admin_remarks TEXT DEFAULT '',
            requested_at TEXT DEFAULT CURRENT_TIMESTAMP,
            reviewed_by TEXT,
            reviewed_at TEXT,
            CHECK (to_date >= from_date),
            FOREIGN KEY(driver_id) REFERENCES accounts(id)
                ON DELETE RESTRICT
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS passenger_favourites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            passenger_id INTEGER NOT NULL,
            route_id INTEGER NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(passenger_id, route_id),
            FOREIGN KEY(passenger_id)
                REFERENCES accounts(id) ON DELETE CASCADE,
            FOREIGN KEY(route_id)
                REFERENCES routes(id) ON DELETE CASCADE
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS passenger_travel_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            passenger_id INTEGER NOT NULL,
            trip_id INTEGER NOT NULL,
            recorded_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(passenger_id, trip_id),
            FOREIGN KEY(passenger_id)
                REFERENCES accounts(id) ON DELETE CASCADE,
            FOREIGN KEY(trip_id)
                REFERENCES trips(id) ON DELETE RESTRICT
        )
    """)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS bus_locations (
            trip_id INTEGER PRIMARY KEY,
            latitude REAL NOT NULL
                CHECK(latitude BETWEEN -90 AND 90),
            longitude REAL NOT NULL
                CHECK(longitude BETWEEN -180 AND 180),
            accuracy REAL NOT NULL
                CHECK(accuracy >= 0),
            speed REAL,
            heading REAL,
            sharing INTEGER NOT NULL DEFAULT 1
                CHECK(sharing IN (0, 1)),
            updated_at TEXT NOT NULL,
            FOREIGN KEY(trip_id)
                REFERENCES trips(id) ON DELETE CASCADE
        )
    """)


    # Database-level safety protections.
    connection.execute("CREATE TRIGGER IF NOT EXISTS prevent_approved_leave_attendance_insert\n        BEFORE INSERT ON driver_attendance\n        WHEN EXISTS (\n            SELECT 1 FROM driver_leave_requests\n            WHERE driver_id = NEW.driver_id\n              AND status = 'Approved'\n              AND NEW.attendance_date BETWEEN from_date AND to_date\n        )\n        AND (\n            NEW.status NOT IN ('On Leave', 'Not Marked')\n            OR NEW.duty_start IS NOT NULL\n            OR NEW.duty_end IS NOT NULL\n        )\n        BEGIN\n            SELECT RAISE(\n                ABORT,\n                'Driver has approved leave for this date.'\n            );\n        END")

    connection.execute("CREATE TRIGGER IF NOT EXISTS prevent_approved_leave_attendance_update\n        BEFORE UPDATE ON driver_attendance\n        WHEN EXISTS (\n            SELECT 1 FROM driver_leave_requests\n            WHERE driver_id = NEW.driver_id\n              AND status = 'Approved'\n              AND NEW.attendance_date BETWEEN from_date AND to_date\n        )\n        AND (\n            NEW.status != 'On Leave'\n            OR NEW.duty_start IS NOT NULL\n            OR NEW.duty_end IS NOT NULL\n        )\n        BEGIN\n            SELECT RAISE(\n                ABORT,\n                'Cannot change attendance or duty during approved leave.'\n            );\n        END")

    connection.execute("CREATE TRIGGER IF NOT EXISTS prevent_duty_end_during_trip\n\n        BEFORE UPDATE OF duty_end\n        ON driver_attendance\n\n        WHEN NEW.duty_end IS NOT NULL\n          AND NEW.duty_end IS NOT OLD.duty_end\n          AND EXISTS (\n              SELECT 1 FROM trips\n              WHERE driver_id = NEW.driver_id\n                AND status = 'In Transit'\n          )\n\n        BEGIN\n            SELECT RAISE(\n                ABORT,\n                'Complete or interrupt the ongoing trip before ending duty.'\n            );\n        END")

    connection.execute("CREATE TRIGGER IF NOT EXISTS prevent_unsafe_assignment_insert\n        BEFORE INSERT ON assignments\n        WHEN NEW.status = 'Active'\n        AND EXISTS (\n            SELECT 1 FROM bus_complaints\n            WHERE bus_id = NEW.bus_id\n            AND (\n                (\n                    priority = 'Critical'\n                    AND status != 'Resolved'\n                )\n                OR status = 'Under Repair'\n            )\n        )\n        BEGIN\n            SELECT RAISE(\n                ABORT,\n                'Bus is not cleared for service.'\n            );\n        END")

    connection.execute("CREATE TRIGGER IF NOT EXISTS prevent_unsafe_assignment_update\n        BEFORE UPDATE ON assignments\n        WHEN NEW.status = 'Active'\n        AND EXISTS (\n            SELECT 1 FROM bus_complaints\n            WHERE bus_id = NEW.bus_id\n            AND (\n                (\n                    priority = 'Critical'\n                    AND status != 'Resolved'\n                )\n                OR status = 'Under Repair'\n            )\n        )\n        BEGIN\n            SELECT RAISE(\n                ABORT,\n                'Bus is not cleared for service.'\n            );\n        END")

    connection.execute("CREATE TRIGGER IF NOT EXISTS prevent_unsafe_bus_activation\n        BEFORE UPDATE OF status ON buses\n        WHEN NEW.status = 'Active'\n        AND EXISTS (\n            SELECT 1 FROM bus_complaints\n            WHERE bus_id = NEW.id\n            AND (\n                (\n                    priority = 'Critical'\n                    AND status != 'Resolved'\n                )\n                OR status = 'Under Repair'\n            )\n        )\n        BEGIN\n            SELECT RAISE(\n                ABORT,\n                'Bus has unresolved safety or repair complaints.'\n            );\n        END")

    connection.execute("\n        CREATE TRIGGER IF NOT EXISTS validate_bus_capacity_insert\n        BEFORE INSERT ON buses\n        WHEN NEW.capacity IS NULL\n          OR typeof(NEW.capacity) != 'integer'\n          OR NEW.capacity <= 0\n        BEGIN\n            SELECT RAISE(ABORT, 'Bus capacity must be a positive integer.');\n        END\n    ")

    connection.execute("\n        CREATE TRIGGER IF NOT EXISTS validate_bus_capacity_update\n        BEFORE UPDATE OF capacity ON buses\n        WHEN NEW.capacity IS NULL\n          OR typeof(NEW.capacity) != 'integer'\n          OR NEW.capacity <= 0\n        BEGIN\n            SELECT RAISE(ABORT, 'Bus capacity must be a positive integer.');\n        END\n    ")


    # Database query optimization and journey safety.
    connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_ongoing_trip_per_bus\n        ON trips(bus_id)\n        WHERE status = 'In Transit'\n    ")

    connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_ongoing_trip_per_driver\n        ON trips(driver_id)\n        WHERE status = 'In Transit'\n    ")

    connection.execute('CREATE INDEX IF NOT EXISTS idx_assignments_driver ON assignments (driver_id)')

    connection.execute('CREATE INDEX IF NOT EXISTS idx_assignments_route ON assignments (route_id)')

    connection.execute('CREATE INDEX IF NOT EXISTS idx_complaints_bus_safety ON bus_complaints (bus_id, status, priority)')

    connection.execute('CREATE INDEX IF NOT EXISTS idx_complaints_driver ON bus_complaints (driver_id)')

    connection.execute('CREATE INDEX IF NOT EXISTS idx_leave_driver_dates ON driver_leave_requests (driver_id, status, from_date, to_date)')

    connection.execute('CREATE INDEX IF NOT EXISTS idx_schedules_assignment ON schedules (assignment_id, status)')

    connection.execute('CREATE INDEX IF NOT EXISTS idx_trips_driver_date ON trips (driver_id, trip_date, planned_departure)')

    connection.execute('CREATE INDEX IF NOT EXISTS idx_trips_date_status ON trips (trip_date, status)')

    connection.execute('CREATE INDEX IF NOT EXISTS idx_trips_route_status ON trips (route_id, status)')

    connection.commit()
    connection.close()

    # IMPORTANT:
    # Existing villages and routes are not re-created or overwritten.
    # The admin creates all new records through the dashboard.


# ---------------- ADMIN ACTIVITY LOG ----------------

def log_admin(connection, action, details):
    connection.execute("""
        INSERT INTO admin_logs (admin_username, action, details)
        VALUES (?, ?, ?)
    """, (session.get("username", "Admin"), action, details))


# ---------------- LOGIN PROTECTION ----------------

def login_required(required_role):
    def decorator(function):
        @wraps(function)
        def wrapper(*args, **kwargs):
            if "user_id" not in session:
                flash("Please log in to continue.", "error")
                return redirect(url_for("login", role=required_role))

            if session.get("role") != required_role:
                abort(403)

            # Verify that the authenticated account still exists.
            connection = get_database()

            try:
                if required_role == "admin":
                    account = connection.execute("""
                        SELECT id, username
                        FROM admins
                        WHERE id = ?
                    """, (session["user_id"],)).fetchone()
                else:
                    account = connection.execute("""
                        SELECT id, username
                        FROM accounts
                        WHERE id = ? AND role = ?
                    """, (
                        session["user_id"],
                        required_role
                    )).fetchone()
            finally:
                connection.close()

            if (
                not account
                or account["username"] != session.get("username")
            ):
                session.clear()
                flash(
                    "Your session is no longer valid. Please log in again.",
                    "error"
                )
                return redirect(url_for("login", role=required_role))

            return function(*args, **kwargs)
        return wrapper
    return decorator


# ---------------- HOMEPAGE ----------------

@app.route("/")
def home():
    return render_template("index.html")


# ---------------- LOGIN ----------------

@app.route("/login")
def login_choices():
    return render_template("login_choices.html")


@app.route("/login/<role>", methods=["GET", "POST"])
@limiter.limit("5 per minute; 20 per hour", methods=["POST"])
def login(role):
    if role not in ("passenger", "admin", "driver"):
        abort(404)

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or not password:
            flash("Enter your username and password.", "error")
            return render_template("login.html", role=role)

        connection = get_database()

        if role == "admin":
            account = connection.execute("""
                SELECT id, username, password_hash
                FROM admins WHERE username = ?
            """, (username,)).fetchone()
        else:
            account = connection.execute("""
                SELECT id, username, password_hash
                FROM accounts
                WHERE username = ? AND role = ?
            """, (username, role)).fetchone()

        connection.close()

        if account and check_password_hash(
            account["password_hash"], password
        ):
            session.clear()
            session.permanent = True
            session["user_id"] = account["id"]
            session["username"] = account["username"]
            session["role"] = role

            if role == "admin":
                return redirect(url_for("admin_dashboard"))
            if role == "driver":
                record_driver_login(account["id"])
                return redirect(url_for("driver_dashboard"))
            return redirect(url_for("passenger_dashboard"))

        flash("Invalid username or password.", "error")

    return render_template("login.html", role=role)


# ---------------- PASSENGER REGISTRATION ----------------

@app.route("/register/passenger", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def passenger_register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if len(username) < 3:
            flash("Username must contain at least 3 characters.", "error")
        elif len(password) < 12:
            flash("Password must contain at least 12 characters.", "error")
        elif password != confirm_password:
            flash("Passwords do not match.", "error")
        else:
            connection = get_database()
            try:
                connection.execute("""
                    INSERT INTO accounts (username, password_hash, role)
                    VALUES (?, ?, 'passenger')
                """, (username, generate_password_hash(password)))
                connection.commit()
                flash("Registration successful. Please log in.", "success")
                return redirect(url_for("login", role="passenger"))
            except sqlite3.IntegrityError:
                flash("This username already exists.", "error")
            finally:
                connection.close()

    return render_template("passenger_register.html")


# ---------------- ADMIN DASHBOARD ----------------

@app.route("/admin/dashboard")
@login_required("admin")
def admin_dashboard():
    connection = get_database()

    villages = connection.execute("""
        SELECT * FROM villages ORDER BY name
    """).fetchall()

    routes = connection.execute("""
        SELECT * FROM routes ORDER BY id DESC
    """).fetchall()

    buses = connection.execute("""
        SELECT * FROM buses ORDER BY id DESC
    """).fetchall()

    drivers = connection.execute("""
        SELECT id, username FROM accounts
        WHERE role = 'driver' ORDER BY username
    """).fetchall()

    passengers = connection.execute("""
        SELECT id, username FROM accounts
        WHERE role = 'passenger' ORDER BY username
    """).fetchall()

    logs = connection.execute("""
        SELECT * FROM admin_logs ORDER BY id DESC LIMIT 100
    """).fetchall()

    assignments = connection.execute("""
        SELECT
            assignments.*,
            buses.bus_number,
            accounts.username AS driver_name,
            routes.starting_village,
            routes.destination_village
        FROM assignments
        JOIN buses ON assignments.bus_id = buses.id
        JOIN accounts ON assignments.driver_id = accounts.id
        JOIN routes ON assignments.route_id = routes.id
        ORDER BY assignments.id DESC
    """).fetchall()

    # DRIVER ATTENDANCE DATA
    from datetime import date

    attendance_date = request.args.get(
        "attendance_date", date.today().isoformat()
    )

    try:
        attendance_date = date.fromisoformat(
            attendance_date
        ).isoformat()
    except ValueError:
        attendance_date = date.today().isoformat()

    attendance_statuses = [
        "Not Marked",
        "Present",
        "Absent",
        "On Leave",
        "Half Day",
        "Weekly Off"
    ]

    attendance_rows = connection.execute("""
        SELECT
            accounts.id AS driver_id,
            accounts.username,
            COALESCE(driver_attendance.status, 'Not Marked') AS status,
            COALESCE(driver_attendance.remarks, '') AS remarks,
            driver_attendance.login_time,
            driver_attendance.duty_start,
            driver_attendance.duty_end
        FROM accounts
        LEFT JOIN driver_attendance
            ON accounts.id = driver_attendance.driver_id
            AND driver_attendance.attendance_date = ?
        WHERE accounts.role = 'driver'
        ORDER BY accounts.username
    """, (attendance_date,)).fetchall()

    attendance_counts = {
        status: 0 for status in attendance_statuses
    }

    for row in attendance_rows:
        attendance_counts[row["status"]] += 1


    complaints = connection.execute("""
        SELECT
            bus_complaints.*,
            accounts.username AS driver_name,
            buses.bus_number,
            buses.status AS bus_status
        FROM bus_complaints
        LEFT JOIN accounts
            ON accounts.id = bus_complaints.driver_id
        LEFT JOIN buses
            ON buses.id = bus_complaints.bus_id
        ORDER BY
            CASE bus_complaints.status
                WHEN 'Resolved' THEN 1
                WHEN 'Rejected' THEN 1
                ELSE 0
            END,
            CASE bus_complaints.priority
                WHEN 'Critical' THEN 0
                WHEN 'High' THEN 1
                WHEN 'Medium' THEN 2
                ELSE 3
            END,
            bus_complaints.id DESC
    """).fetchall()

    complaint_counts = {
        "total": len(complaints),
        "pending": sum(
            c["status"] == "Pending" for c in complaints
        ),
        "under_review": sum(
            c["status"] == "Under Review" for c in complaints
        ),
        "under_repair": sum(
            c["status"] == "Under Repair" for c in complaints
        ),
        "resolved": sum(
            c["status"] == "Resolved" for c in complaints
        ),
        "rejected": sum(
            c["status"] == "Rejected" for c in complaints
        ),
        "critical": sum(
            c["priority"] == "Critical"
            and c["status"] != "Resolved"
            for c in complaints
        )
    }


    leave_requests = connection.execute("""
        SELECT
            driver_leave_requests.*,
            accounts.username AS driver_name
        FROM driver_leave_requests
        JOIN accounts
        ON driver_leave_requests.driver_id = accounts.id
        WHERE accounts.role = 'driver'
        ORDER BY
            CASE driver_leave_requests.status
                WHEN 'Pending' THEN 0
                ELSE 1
            END,
            driver_leave_requests.id DESC
    """).fetchall()

    leave_counts = {
        "total": len(leave_requests),
        "pending": sum(
            row["status"] == "Pending"
            for row in leave_requests
        ),
        "approved": sum(
            row["status"] == "Approved"
            for row in leave_requests
        ),
        "rejected": sum(
            row["status"] == "Rejected"
            for row in leave_requests
        )
    }


    schedules = connection.execute("""
        SELECT
            schedules.*,
            buses.bus_number,
            buses.status AS bus_status,
            accounts.username AS driver_name,
            routes.starting_village,
            routes.destination_village,
            routes.status AS route_status,
            assignments.status AS assignment_status
        FROM schedules
        JOIN assignments
            ON assignments.id = schedules.assignment_id
        JOIN buses
            ON buses.id = assignments.bus_id
        JOIN accounts
            ON accounts.id = assignments.driver_id
        JOIN routes
            ON routes.id = assignments.route_id
        ORDER BY schedules.departure_time, schedules.id
    """).fetchall()

    schedule_assignments = connection.execute("""
        SELECT
            assignments.id,
            assignments.status AS assignment_status,
            buses.bus_number,
            buses.status AS bus_status,
            accounts.username AS driver_name,
            routes.starting_village,
            routes.destination_village,
            routes.status AS route_status
        FROM assignments
        JOIN buses ON buses.id = assignments.bus_id
        JOIN accounts ON accounts.id = assignments.driver_id
        JOIN routes ON routes.id = assignments.route_id
        WHERE accounts.role = 'driver'
        ORDER BY buses.bus_number
    """).fetchall()

    schedule_counts = {
        "total": len(schedules),
        "active": sum(
            row["status"] == "Active"
            for row in schedules
        ),
        "inactive": sum(
            row["status"] == "Inactive"
            for row in schedules
        ),
        "cancelled": sum(
            row["status"] == "Cancelled"
            for row in schedules
        )
    }

    operating_days = [
        "Monday", "Tuesday", "Wednesday",
        "Thursday", "Friday", "Saturday", "Sunday"
    ]


    # ---------------- ADMIN TRIP MONITORING ----------------

    from datetime import date

    current_trip_date = driver_current_time().date().isoformat()

    selected_trip_date = request.args.get(
        "trip_date", current_trip_date
    )

    try:
        selected_trip_date = date.fromisoformat(
            selected_trip_date
        ).isoformat()
    except ValueError:
        selected_trip_date = current_trip_date

    admin_trips = connection.execute("""
        SELECT
            trips.*,
            buses.bus_number,
            buses.status AS bus_status,
            accounts.username AS driver_name,
            routes.starting_village,
            routes.destination_village
        FROM trips
        JOIN buses ON buses.id = trips.bus_id
        JOIN accounts ON accounts.id = trips.driver_id
        JOIN routes ON routes.id = trips.route_id
        WHERE trips.trip_date = ?
        ORDER BY
            CASE trips.status
                WHEN 'In Transit' THEN 0
                WHEN 'Interrupted' THEN 1
                WHEN 'Scheduled' THEN 2
                ELSE 3
            END,
            trips.planned_departure
    """, (selected_trip_date,)).fetchall()

    admin_ongoing_trips = connection.execute("""
        SELECT
            trips.*,
            buses.bus_number,
            buses.status AS bus_status,
            accounts.username AS driver_name,
            routes.starting_village,
            routes.destination_village
        FROM trips
        JOIN buses ON buses.id = trips.bus_id
        JOIN accounts ON accounts.id = trips.driver_id
        JOIN routes ON routes.id = trips.route_id
        WHERE trips.status = 'In Transit'
        ORDER BY trips.actual_departure
    """).fetchall()

    admin_trip_counts = {
        "total": len(admin_trips),
        "scheduled": sum(
            row["status"] == "Scheduled"
            for row in admin_trips
        ),
        "ongoing": sum(
            row["status"] == "In Transit"
            for row in admin_trips
        ),
        "completed": sum(
            row["status"] == "Completed"
            for row in admin_trips
        ),
        "interrupted": sum(
            row["status"] == "Interrupted"
            for row in admin_trips
        ),
        "cancelled": sum(
            row["status"] == "Cancelled"
            for row in admin_trips
        )
    }


    # ---------------- UNSTARTED JOURNEY MONITORING ----------------

    monitoring_now = driver_current_time()
    monitoring_today = monitoring_now.date().isoformat()

    selected_day = date.fromisoformat(
        selected_trip_date
    ).strftime("%A")

    planned_journeys = connection.execute("""
        SELECT
            schedules.*,
            buses.bus_number,
            buses.status AS bus_status,
            accounts.username AS driver_name,
            assignments.status AS assignment_status,
            routes.starting_village,
            routes.destination_village,
            routes.status AS route_status,

            EXISTS (
                SELECT 1
                FROM driver_leave_requests
                WHERE driver_id = assignments.driver_id
                  AND status = 'Approved'
                  AND ? BETWEEN from_date AND to_date
            ) AS on_leave,

            EXISTS (
                SELECT 1
                FROM bus_complaints
                WHERE bus_id = buses.id
                  AND (
                      (priority = 'Critical'
                       AND status != 'Resolved')
                      OR status = 'Under Repair'
                  )
            ) AS unsafe_bus

        FROM schedules

        JOIN assignments
            ON assignments.id = schedules.assignment_id

        JOIN buses
            ON buses.id = assignments.bus_id

        JOIN accounts
            ON accounts.id = assignments.driver_id

        JOIN routes
            ON routes.id = assignments.route_id

        WHERE schedules.status = 'Active'

          AND accounts.role = 'driver'

          AND NOT EXISTS (
              SELECT 1
              FROM trips
              WHERE trips.schedule_id = schedules.id
                AND trips.trip_date = ?
          )

        ORDER BY schedules.departure_time

    """, (
        selected_trip_date,
        selected_trip_date
    )).fetchall()

    unstarted_journeys = []

    journey_counts = {
        "upcoming": 0,
        "awaiting": 0,
        "missed": 0,
        "unavailable": 0
    }

    for row in planned_journeys:

        item = dict(row)

        if selected_day not in item["operating_days"].split(","):
            continue

        if selected_trip_date < monitoring_today:

            # Current bus conditions cannot establish
            # historical service availability.

            item["journey_status"] = "No Trip Recorded"
            item["status_group"] = "missed"

        elif item["unsafe_bus"]:

            item["journey_status"] = "Safety Restriction"
            item["status_group"] = "unavailable"

        elif item["bus_status"] != "Active":

            item["journey_status"] = "Bus Unavailable"
            item["status_group"] = "unavailable"

        elif item["assignment_status"] != "Active":

            item["journey_status"] = "Assignment Inactive"
            item["status_group"] = "unavailable"

        elif item["route_status"] != "Active":

            item["journey_status"] = "Route Inactive"
            item["status_group"] = "unavailable"

        elif item["on_leave"]:

            item["journey_status"] = "Driver On Leave"
            item["status_group"] = "unavailable"

        elif selected_trip_date > monitoring_today:

            item["journey_status"] = "Upcoming"
            item["status_group"] = "upcoming"

        elif monitoring_now.strftime("%H:%M") < item["departure_time"]:

            item["journey_status"] = "Upcoming"
            item["status_group"] = "upcoming"

        elif monitoring_now.strftime("%H:%M") >= item["arrival_time"]:

            item["journey_status"] = "Missed Departure"
            item["status_group"] = "missed"

        else:

            item["journey_status"] = "Awaiting Departure"
            item["status_group"] = "awaiting"

        journey_counts[item["status_group"]] += 1

        unstarted_journeys.append(item)

    stats = {
        "villages": len(villages),
        "routes": len(routes),
        "buses": len(buses),
        "drivers": len(drivers),
        "passengers": len(passengers)
    }

    route_stops = connection.execute("""
        SELECT
            route_stops.*,
            villages.name AS village_name,
            routes.starting_village,
            routes.destination_village
        FROM route_stops
        JOIN villages ON villages.id = route_stops.village_id
        JOIN routes ON routes.id = route_stops.route_id
        ORDER BY route_stops.route_id, route_stops.stop_order
    """).fetchall()

    connection.close()

    return render_template(
        "admin_dashboard.html",
        route_stops=route_stops,
        villages=villages,
        routes=routes,
        buses=buses,
        drivers=drivers,
        passengers=passengers,
        logs=logs,
        assignments=assignments,
        attendance_date=attendance_date,
        attendance_rows=attendance_rows,
        attendance_counts=attendance_counts,
        attendance_statuses=attendance_statuses,
        complaints=complaints,
        complaint_counts=complaint_counts,
        leave_requests=leave_requests,
        leave_counts=leave_counts,
        schedules=schedules,
        schedule_assignments=schedule_assignments,
        schedule_counts=schedule_counts,
        operating_days=operating_days,
        admin_trips=admin_trips,
        admin_ongoing_trips=admin_ongoing_trips,
        admin_trip_counts=admin_trip_counts,
        selected_trip_date=selected_trip_date,
        current_trip_date=current_trip_date,
        unstarted_journeys=unstarted_journeys,
        journey_counts=journey_counts,
        stats=stats
    )


# ---------------- ADMIN MANAGEMENT ----------------


def protect_active_route(connection, route_id):

    active_trip = connection.execute("""
        SELECT id
        FROM trips
        WHERE route_id = ?
          AND status = 'In Transit'
        LIMIT 1
    """, (route_id,)).fetchone()

    if active_trip:
        raise ValueError(
            "This route has an ongoing journey. "
            "Wait until the journey finishes before modifying it."
        )


def ensure_bus_safety(connection, bus_id):

    if not connection.in_transaction:
        connection.execute("BEGIN IMMEDIATE")

    unresolved = connection.execute("""
        SELECT id FROM bus_complaints
        WHERE bus_id = ?
          AND (
              (priority = 'Critical' AND status != 'Resolved')
              OR status = 'Under Repair'
          )
        LIMIT 1
    """, (bus_id,)).fetchone()

    if unresolved:
        raise ValueError(
            "Cannot activate this bus. "
            "Resolve all critical complaints and "
            "complete safety inspections first."
        )


@app.route("/admin/manage", methods=["POST"])
@login_required("admin")
def admin_manage():
    action = request.form.get("action", "").strip()
    connection = get_database()

    try:
        # ADD VILLAGE
        if action == "add_village":
            name = request.form.get("name", "").strip()
            mandal = request.form.get("mandal", "").strip()
            district = request.form.get("district", "").strip()

            if not name or not mandal or not district:
                raise ValueError("Fill in all village details.")

            connection.execute("""
                INSERT INTO villages (name, mandal, district)
                VALUES (?, ?, ?)
            """, (name, mandal, district))

            log_admin(connection, "ADD VILLAGE", name)

        # EDIT VILLAGE
        elif action == "edit_village":
            village_id = request.form.get("village_id", type=int)
            name = request.form.get("name", "").strip()
            mandal = request.form.get("mandal", "").strip()
            district = request.form.get("district", "").strip()

            if not village_id or not name or not mandal or not district:
                raise ValueError("Invalid village details.")

            old = connection.execute("""
                SELECT name FROM villages WHERE id = ?
            """, (village_id,)).fetchone()

            if not old:
                raise ValueError("Village not found.")

            old_name = old["name"]

            connection.execute("""
                UPDATE villages
                SET name = ?, mandal = ?, district = ?
                WHERE id = ?
            """, (name, mandal, district, village_id))

            # Keep route references consistent when a village is renamed.
            connection.execute("""
                UPDATE routes SET starting_village = ?
                WHERE starting_village = ?
            """, (name, old_name))

            connection.execute("""
                UPDATE routes SET destination_village = ?
                WHERE destination_village = ?
            """, (name, old_name))

            log_admin(connection, "EDIT VILLAGE", old_name + " -> " + name)

        # DELETE VILLAGE
        elif action == "delete_village":
            village_id = request.form.get("village_id", type=int)

            village = connection.execute("""
                SELECT name FROM villages WHERE id = ?
            """, (village_id,)).fetchone()

            if not village:
                raise ValueError("Village not found.")

            used = connection.execute("""
                SELECT id FROM routes
                WHERE starting_village = ?
                   OR destination_village = ?
            """, (village["name"], village["name"])).fetchone()

            if used:
                raise ValueError(
                    "This village is used in a route. Delete or change that route first."
                )

            stop_used = connection.execute(
                "SELECT id FROM route_stops WHERE village_id = ?",
                (village_id,)
            ).fetchone()

            if stop_used:
                raise ValueError("Remove this village from route stops first.")

            connection.execute("""
                DELETE FROM villages WHERE id = ?
            """, (village_id,))

            log_admin(connection, "DELETE VILLAGE", village["name"])

        # ADD ROUTE
        elif action in ("add_route_stop", "edit_route_stop"):
            route_id = request.form.get("route_id", type=int)
            village_id = request.form.get("village_id", type=int)
            stop_order = request.form.get("stop_order", type=int)
            offset = request.form.get("offset_minutes", type=int)
            stop_id = request.form.get("stop_id", type=int)

            if not route_id or not village_id:
                raise ValueError("Select a route and village.")

            if stop_order is None or stop_order < 1:
                raise ValueError("Enter a valid stop position.")

            if offset is None or offset <= 0:
                raise ValueError("Enter valid minutes after departure.")

            route = connection.execute(
                "SELECT * FROM routes WHERE id = ?",
                (route_id,)
            ).fetchone()

            village = connection.execute(
                "SELECT * FROM villages WHERE id = ?",
                (village_id,)
            ).fetchone()

            if not route or not village:
                raise ValueError("Route or village not found.")

            if village["name"] in (
                route["starting_village"],
                route["destination_village"]
            ):
                raise ValueError("Select an intermediate village.")

            protect_active_route(connection, route_id)

            if action == "edit_route_stop":
                existing = connection.execute(
                    "SELECT id FROM route_stops WHERE id = ? AND route_id = ?",
                    (stop_id, route_id)
                ).fetchone()

                if not existing:
                    raise ValueError("Stop not found.")
            else:
                stop_id = 0

            duplicate = connection.execute("""
                SELECT id FROM route_stops
                WHERE route_id = ? AND id != ?
                AND (village_id = ? OR stop_order = ?)
            """, (
                route_id, stop_id, village_id, stop_order
            )).fetchone()

            if duplicate:
                raise ValueError("Village or stop position already exists.")

            invalid_time = connection.execute("""
                SELECT id FROM route_stops
                WHERE route_id = ? AND id != ?
                AND (
                    (stop_order < ? AND offset_minutes >= ?)
                    OR
                    (stop_order > ? AND offset_minutes <= ?)
                )
            """, (
                route_id, stop_id,
                stop_order, offset,
                stop_order, offset
            )).fetchone()

            if invalid_time:
                raise ValueError("Stop timings must follow travel order.")

            if action == "add_route_stop":
                connection.execute("""
                    INSERT INTO route_stops
                    (route_id, village_id, stop_order, offset_minutes)
                    VALUES (?, ?, ?, ?)
                """, (
                    route_id, village_id, stop_order, offset
                ))

                log_admin(connection, "ADD ROUTE STOP", village["name"])

            else:
                connection.execute("""
                    UPDATE route_stops
                    SET village_id = ?, stop_order = ?,
                        offset_minutes = ?
                    WHERE id = ? AND route_id = ?
                """, (
                    village_id, stop_order, offset,
                    stop_id, route_id
                ))

                log_admin(connection, "EDIT ROUTE STOP", village["name"])

        elif action == "delete_route_stop":
            stop_id = request.form.get("stop_id", type=int)

            selected_stop = connection.execute("""
                SELECT route_id FROM route_stops
                WHERE id = ?
            """, (stop_id,)).fetchone()

            if not selected_stop:
                raise ValueError("Stop not found.")

            protect_active_route(
                connection,
                selected_stop["route_id"]
            )

            result = connection.execute(
                "DELETE FROM route_stops WHERE id = ?",
                (stop_id,)
            )

            if result.rowcount != 1:
                raise ValueError("Stop not found.")

            log_admin(connection, "DELETE ROUTE STOP", str(stop_id))

        elif action == "add_route":
            start = request.form.get("starting_village", "").strip()
            destination = request.form.get("destination_village", "").strip()

            if not start or not destination or start == destination:
                raise ValueError("Select two different villages.")

            existing = connection.execute("""
                SELECT id FROM villages WHERE name IN (?, ?)
            """, (start, destination)).fetchall()

            if len(existing) != 2:
                raise ValueError("Select valid existing villages.")

            connection.execute("""
                INSERT INTO routes
                (starting_village, destination_village, status)
                VALUES (?, ?, 'Planned')
            """, (start, destination))

            log_admin(connection, "ADD ROUTE", start + " -> " + destination)

        # EDIT ROUTE
        elif action == "edit_route":
            route_id = request.form.get("route_id", type=int)

            protect_active_route(connection, route_id)
            start = request.form.get("starting_village", "").strip()
            destination = request.form.get("destination_village", "").strip()
            status = request.form.get("status", "Planned").strip()

            if not route_id or not start or not destination or start == destination:
                raise ValueError("Invalid route details.")

            if status not in ("Planned", "Active", "Inactive"):
                raise ValueError("Invalid route status.")

            existing = connection.execute("""
                SELECT id FROM villages WHERE name IN (?, ?)
            """, (start, destination)).fetchall()

            if len(existing) != 2:
                raise ValueError("Select valid existing villages.")

            endpoint_conflict = connection.execute("""
                SELECT route_stops.id
                FROM route_stops
                JOIN villages ON villages.id = route_stops.village_id
                WHERE route_stops.route_id = ?
                AND villages.name IN (?, ?)
            """, (route_id, start, destination)).fetchone()

            if endpoint_conflict:
                raise ValueError("An endpoint cannot also be an intermediate stop.")

            connection.execute("""
                UPDATE routes
                SET starting_village = ?,
                    destination_village = ?,
                    status = ?
                WHERE id = ?
            """, (start, destination, status, route_id))

            log_admin(
                connection, "EDIT ROUTE",
                start + " -> " + destination
            )

        # DELETE ROUTE
        elif action == "delete_route":
            route_id = request.form.get("route_id", type=int)

            protect_active_route(connection, route_id)

            route = connection.execute("""
                SELECT * FROM routes WHERE id = ?
            """, (route_id,)).fetchone()

            if not route:
                raise ValueError("Route not found.")

            assigned = connection.execute("""
                SELECT id FROM assignments WHERE route_id = ?
            """, (route_id,)).fetchone()

            if assigned:
                raise ValueError(
                    "This route has a bus assignment. Remove the assignment first."
                )

            stop_used = connection.execute(
                "SELECT id FROM route_stops WHERE route_id = ?",
                (route_id,)
            ).fetchone()

            if stop_used:
                raise ValueError("Remove intermediate stops first.")

            connection.execute("""
                DELETE FROM routes WHERE id = ?
            """, (route_id,))

            log_admin(
                connection, "DELETE ROUTE",
                route["starting_village"] + " -> " +
                route["destination_village"]
            )

        # ADD BUS
        elif action == "add_bus":
            bus_number = request.form.get("bus_number", "").strip().upper()
            capacity = request.form.get("capacity", type=int)
            status = request.form.get("status", "Active")

            if not bus_number or capacity is None or capacity <= 0:
                raise ValueError("Enter a valid bus number and capacity.")

            if status not in ("Active", "Inactive", "Maintenance"):
                raise ValueError("Invalid bus status.")

            connection.execute("""
                INSERT INTO buses (bus_number, capacity, status)
                VALUES (?, ?, ?)
            """, (bus_number, capacity, status))

            log_admin(connection, "ADD BUS", bus_number)

        # EDIT BUS
        elif action == "edit_bus":
            bus_id = request.form.get("bus_id", type=int)
            bus_number = request.form.get("bus_number", "").strip().upper()
            capacity = request.form.get("capacity", type=int)
            status = request.form.get("status", "Active")

            if not bus_id or not bus_number or capacity is None or capacity <= 0:
                raise ValueError("Invalid bus details.")

            if status not in ("Active", "Inactive", "Maintenance"):
                raise ValueError("Invalid bus status.")

            bus = connection.execute(
                "SELECT id FROM buses WHERE id = ?", (bus_id,)
            ).fetchone()

            if not bus:
                raise ValueError("Bus not found.")

            if status == "Active":
                ensure_bus_safety(connection, bus_id)

            connection.execute("""
                UPDATE buses
                SET bus_number = ?, capacity = ?, status = ?
                WHERE id = ?
            """, (bus_number, capacity, status, bus_id))

            if status != "Active":
                connection.execute("""
                    UPDATE assignments
                    SET status = 'Inactive'
                    WHERE bus_id = ? AND status = 'Active'
                """, (bus_id,))

            log_admin(connection, "EDIT BUS", bus_number)

        # UPDATE BUS STATUS
        elif action == "update_bus_status":
            bus_id = request.form.get("bus_id", type=int)
            status = request.form.get("status", "")

            if status not in ("Active", "Inactive", "Maintenance"):
                raise ValueError("Invalid bus status.")

            bus = connection.execute("""
                SELECT * FROM buses WHERE id = ?
            """, (bus_id,)).fetchone()

            if not bus:
                raise ValueError("Bus not found.")

            # Prevent unsafe bus reactivation.
            if status == "Active":
                ensure_bus_safety(connection, bus_id)

            connection.execute("""
                UPDATE buses SET status = ? WHERE id = ?
            """, (status, bus_id))

            if status != "Active":
                connection.execute("""
                    UPDATE assignments
                    SET status = 'Inactive'
                    WHERE bus_id = ? AND status = 'Active'
                """, (bus_id,))

            log_admin(
                connection,
                "UPDATE BUS STATUS",
                bus["bus_number"] + ": " +
                bus["status"] + " -> " + status
            )

        # DELETE BUS
        elif action == "delete_bus":
            bus_id = request.form.get("bus_id", type=int)

            bus = connection.execute("""
                SELECT * FROM buses WHERE id = ?
            """, (bus_id,)).fetchone()

            if not bus:
                raise ValueError("Bus not found.")

            assigned = connection.execute("""
                SELECT id FROM assignments WHERE bus_id = ?
            """, (bus_id,)).fetchone()

            if assigned:
                raise ValueError("Remove the bus assignment before deleting this bus.")

            connection.execute(
                "DELETE FROM buses WHERE id = ?", (bus_id,)
            )

            log_admin(connection, "DELETE BUS", bus["bus_number"])

        # ADD DRIVER
        elif action == "add_driver":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")

            if len(username) < 3:
                raise ValueError("Username must contain at least 3 characters.")

            if len(password) < 12:
                raise ValueError("Password must contain at least 12 characters.")

            connection.execute("""
                INSERT INTO accounts (username, password_hash, role)
                VALUES (?, ?, 'driver')
            """, (username, generate_password_hash(password)))

            log_admin(connection, "ADD DRIVER", username)

        # EDIT DRIVER
        elif action == "edit_driver":
            driver_id = request.form.get("driver_id", type=int)
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")

            if not driver_id or len(username) < 3:
                raise ValueError("Invalid driver details.")

            driver = connection.execute("""
                SELECT id, username FROM accounts
                WHERE id = ? AND role = 'driver'
            """, (driver_id,)).fetchone()

            if not driver:
                raise ValueError("Driver not found.")

            if password:
                if len(password) < 12:
                    raise ValueError("Password must contain at least 12 characters.")

                connection.execute("""
                    UPDATE accounts
                    SET username = ?, password_hash = ?
                    WHERE id = ? AND role = 'driver'
                """, (username, generate_password_hash(password), driver_id))
            else:
                connection.execute("""
                    UPDATE accounts SET username = ?
                    WHERE id = ? AND role = 'driver'
                """, (username, driver_id))

            log_admin(connection, "EDIT DRIVER", username)

        # DELETE DRIVER
        elif action == "delete_driver":
            driver_id = request.form.get("driver_id", type=int)

            driver = connection.execute("""
                SELECT id, username FROM accounts
                WHERE id = ? AND role = 'driver'
            """, (driver_id,)).fetchone()

            if not driver:
                raise ValueError("Driver not found.")

            assigned = connection.execute("""
                SELECT id FROM assignments WHERE driver_id = ?
            """, (driver_id,)).fetchone()

            if assigned:
                raise ValueError("Remove driver assignments before deleting this account.")

            connection.execute("""
                DELETE FROM accounts
                WHERE id = ? AND role = 'driver'
            """, (driver_id,))

            log_admin(connection, "DELETE DRIVER", driver["username"])

        # ADD OR EDIT ASSIGNMENT
        elif action in ("add_assignment", "edit_assignment"):
            assignment_id = request.form.get("assignment_id", type=int)
            bus_id = request.form.get("bus_id", type=int)
            driver_id = request.form.get("driver_id", type=int)
            route_id = request.form.get("route_id", type=int)
            status = request.form.get("status", "Active")

            if not bus_id or not driver_id or not route_id:
                raise ValueError("Select a bus, driver and route.")

            if status not in ("Active", "Inactive"):
                raise ValueError("Invalid assignment status.")

            bus = connection.execute("""
                SELECT * FROM buses WHERE id = ?
            """, (bus_id,)).fetchone()

            driver = connection.execute("""
                SELECT id, username FROM accounts
                WHERE id = ? AND role = 'driver'
            """, (driver_id,)).fetchone()

            route = connection.execute("""
                SELECT * FROM routes WHERE id = ?
            """, (route_id,)).fetchone()

            if not bus or not driver or not route:
                raise ValueError("Invalid bus, driver or route.")

            if status == "Active":
                ensure_bus_safety(connection, bus_id)

                bus = connection.execute("""
                    SELECT * FROM buses WHERE id = ?
                """, (bus_id,)).fetchone()

                if not bus or bus["status"] != "Active":
                    raise ValueError("Selected bus is not available.")

                if route["status"] != "Active":
                    raise ValueError("Selected route is not active.")

            if action == "add_assignment":
                connection.execute("""
                    INSERT INTO assignments
                    (bus_id, route_id, driver_id, status)
                    VALUES (?, ?, ?, ?)
                """, (bus_id, route_id, driver_id, status))

                log_admin(
                    connection,
                    "ADD ASSIGNMENT",
                    bus["bus_number"] + " - " + driver["username"]
                )

            else:
                existing = connection.execute("""
                    SELECT id FROM assignments WHERE id = ?
                """, (assignment_id,)).fetchone()

                if not existing:
                    raise ValueError("Assignment not found.")

                connection.execute("""
                    UPDATE assignments
                    SET bus_id = ?, route_id = ?,
                        driver_id = ?, status = ?
                    WHERE id = ?
                """, (
                    bus_id, route_id, driver_id,
                    status, assignment_id
                ))

                log_admin(
                    connection,
                    "EDIT ASSIGNMENT",
                    bus["bus_number"] + " - " + driver["username"]
                )

        # DELETE ASSIGNMENT
        elif action == "delete_assignment":
            assignment_id = request.form.get(
                "assignment_id", type=int
            )

            assignment = connection.execute("""
                SELECT id FROM assignments WHERE id = ?
            """, (assignment_id,)).fetchone()

            if not assignment:
                raise ValueError("Assignment not found.")

            scheduled = connection.execute("""
                SELECT id FROM schedules
                WHERE assignment_id = ?
            """, (assignment_id,)).fetchone()

            if scheduled:
                raise ValueError(
                    "Remove the associated schedules first."
                )

            connection.execute("""
                DELETE FROM assignments WHERE id = ?
            """, (assignment_id,))

            log_admin(
                connection,
                "DELETE ASSIGNMENT",
                "Assignment ID: " + str(assignment_id)
            )

        # DRIVER ATTENDANCE MANAGEMENT
        elif action == "mark_attendance":
            from datetime import date

            driver_id = request.form.get("driver_id", type=int)
            attendance_date = request.form.get("attendance_date", "")
            status = request.form.get("status", "")
            remarks = request.form.get("remarks", "").strip()

            allowed_statuses = (
                "Not Marked",
                "Present",
                "Absent",
                "On Leave",
                "Half Day",
                "Weekly Off"
            )

            if status not in allowed_statuses:
                raise ValueError("Invalid attendance status.")

            try:
                attendance_date = date.fromisoformat(
                    attendance_date
                ).isoformat()
            except ValueError:
                raise ValueError("Invalid attendance date.")

            if len(remarks) > 500:
                raise ValueError("Remarks cannot exceed 500 characters.")

            driver = connection.execute("""
                SELECT id, username FROM accounts
                WHERE id = ? AND role = 'driver'
            """, (driver_id,)).fetchone()

            if not driver:
                raise ValueError("Driver not found.")

            previous = connection.execute("""
                SELECT status FROM driver_attendance
                WHERE driver_id = ? AND attendance_date = ?
            """, (driver_id, attendance_date)).fetchone()

            connection.execute("""
                INSERT INTO driver_attendance (
                    driver_id,
                    attendance_date,
                    status,
                    remarks,
                    marked_by
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(driver_id, attendance_date)
                DO UPDATE SET
                    status = excluded.status,
                    remarks = excluded.remarks,
                    marked_by = excluded.marked_by,
                    updated_at = CURRENT_TIMESTAMP
            """, (
                driver_id,
                attendance_date,
                status,
                remarks,
                session.get("username", "Admin")
            ))

            old_status = previous["status"] if previous else "Not Marked"

            log_admin(
                connection,
                "MARK DRIVER ATTENDANCE",
                driver["username"] + " | " +
                attendance_date + " | " +
                old_status + " -> " + status
            )


        # UPDATE BUS COMPLAINT
        elif action == "update_complaint":

            complaint_id = request.form.get(
                "complaint_id", type=int
            )

            status = request.form.get("status", "").strip()
            remarks = request.form.get("admin_remarks", "").strip()

            if status not in (
                "Pending",
                "Under Review",
                "Under Repair",
                "Resolved",
                "Rejected"
            ):
                raise ValueError("Invalid complaint status.")

            if not 5 <= len(remarks) <= 2000:
                raise ValueError(
                    "Enter admin remarks (5 to 2000 characters)."
                )

            connection.execute("BEGIN IMMEDIATE")

            complaint = connection.execute("""
                SELECT * FROM bus_complaints WHERE id = ?
            """, (complaint_id,)).fetchone()

            if not complaint:
                raise ValueError("Complaint not found.")

            if complaint["status"] in ("Resolved", "Rejected"):
                raise ValueError("This complaint is already closed.")

            if complaint["status"] == "Under Repair":
                if status not in ("Under Repair", "Resolved"):
                    raise ValueError(
                        "A bus under repair cannot return to an earlier complaint status."
                    )

            if complaint["priority"] == "Critical" and status == "Rejected":
                raise ValueError(
                    "Critical complaints cannot be rejected. Safety clearance is required."
                )

            if status == "Resolved":
                requires_clearance = (
                    complaint["priority"] == "Critical"
                    or complaint["status"] == "Under Repair"
                )

                if requires_clearance:
                    if request.form.get("safety_confirmed") != "yes":
                        raise ValueError(
                            "Confirm completed repairs and safety inspection before resolving."
                        )

            connection.execute("""
                UPDATE bus_complaints
                SET status = ?,
                    admin_remarks = ?,
                    reviewed_by = ?,
                    updated_at = CURRENT_TIMESTAMP,
                    resolved_at = CASE
                        WHEN ? = 'Resolved'
                        THEN CURRENT_TIMESTAMP
                        ELSE NULL
                    END
                WHERE id = ?
            """, (
                status,
                remarks,
                session.get("username"),
                status,
                complaint_id
            ))

            if status == "Under Repair":

                connection.execute("""
                    UPDATE buses
                    SET status = 'Maintenance'
                    WHERE id = ?
                """, (complaint["bus_id"],))

                connection.execute("""
                    UPDATE assignments
                    SET status = 'Inactive'
                    WHERE bus_id = ?
                """, (complaint["bus_id"],))

            log_admin(
                connection,
                "UPDATE COMPLAINT",
                f"Complaint #{complaint_id}: "
                f"{complaint['status']} -> {status}"
            )


        # REVIEW DRIVER LEAVE REQUEST
        elif action == "review_leave":
            from datetime import date, timedelta

            leave_id = request.form.get("leave_id", type=int)
            status = request.form.get("status", "").strip()
            remarks = request.form.get("admin_remarks", "").strip()

            if status not in ("Approved", "Rejected"):
                raise ValueError("Invalid leave decision.")

            if not 5 <= len(remarks) <= 1000:
                raise ValueError(
                    "Enter admin remarks between 5 and 1000 characters."
                )

            connection.execute("BEGIN IMMEDIATE")

            leave = connection.execute("""
                SELECT driver_leave_requests.*
                FROM driver_leave_requests
                JOIN accounts
                ON accounts.id = driver_leave_requests.driver_id
                WHERE driver_leave_requests.id = ?
                  AND accounts.role = 'driver'
            """, (leave_id,)).fetchone()

            if not leave:
                raise ValueError("Leave request not found.")

            if leave["status"] != "Pending":
                raise ValueError(
                    "This leave request has already been reviewed."
                )

            if status == "Approved":

                start_date = date.fromisoformat(leave["from_date"])
                end_date = date.fromisoformat(leave["to_date"])

                if start_date < driver_current_time().date():
                    raise ValueError(
                        "Cannot approve a leave request starting in the past."
                    )

                overlapping = connection.execute("""
                    SELECT id FROM driver_leave_requests
                    WHERE driver_id = ?
                      AND id != ?
                      AND status = 'Approved'
                      AND from_date <= ?
                      AND to_date >= ?
                """, (
                    leave["driver_id"],
                    leave_id,
                    leave["to_date"],
                    leave["from_date"]
                )).fetchone()

                if overlapping:
                    raise ValueError(
                        "These dates overlap an approved leave request."
                    )

                conflict = connection.execute("""
                    SELECT id FROM driver_attendance
                    WHERE driver_id = ?
                      AND attendance_date BETWEEN ? AND ?
                      AND (
                          duty_start IS NOT NULL
                          OR duty_end IS NOT NULL
                          OR status NOT IN ('Not Marked', 'On Leave')
                      )
                """, (
                    leave["driver_id"],
                    leave["from_date"],
                    leave["to_date"]
                )).fetchone()

                if conflict:
                    raise ValueError(
                        "Leave conflicts with existing attendance or duty records."
                    )

                current_date = start_date

                while current_date <= end_date:

                    connection.execute("""
                        INSERT INTO driver_attendance (
                            driver_id,
                            attendance_date,
                            status,
                            remarks,
                            marked_by,
                            updated_at
                        )
                        VALUES (?, ?, 'On Leave', ?, ?, CURRENT_TIMESTAMP)

                        ON CONFLICT(driver_id, attendance_date)
                        DO UPDATE SET
                            status = 'On Leave',
                            remarks = excluded.remarks,
                            marked_by = excluded.marked_by,
                            updated_at = CURRENT_TIMESTAMP
                    """, (
                        leave["driver_id"],
                        current_date.isoformat(),
                        f"Approved leave #{leave_id}: {remarks}",
                        session.get("username")
                    ))

                    current_date += timedelta(days=1)

            connection.execute("""
                UPDATE driver_leave_requests
                SET status = ?,
                    admin_remarks = ?,
                    reviewed_by = ?,
                    reviewed_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (
                status,
                remarks,
                session.get("username"),
                leave_id
            ))

            log_admin(
                connection,
                "REVIEW LEAVE",
                f"Leave request #{leave_id}: {status}"
            )


        # ADD OR EDIT BUS SCHEDULE
        elif action in ("add_schedule", "edit_schedule"):
            from datetime import datetime

            schedule_id = request.form.get("schedule_id", type=int)
            assignment_id = request.form.get("assignment_id", type=int)

            departure = request.form.get("departure_time", "").strip()
            arrival = request.form.get("arrival_time", "").strip()
            status = request.form.get("status", "Active").strip()

            valid_days = [
                "Monday", "Tuesday", "Wednesday",
                "Thursday", "Friday", "Saturday", "Sunday"
            ]

            selected_days = request.form.getlist("operating_days")

            if not selected_days:
                raise ValueError("Select at least one operating day.")

            if any(day not in valid_days for day in selected_days):
                raise ValueError("Invalid operating day.")

            days = [
                day for day in valid_days
                if day in selected_days
            ]

            operating_days = ",".join(days)

            if status not in ("Active", "Inactive", "Cancelled"):
                raise ValueError("Invalid schedule status.")

            try:
                departure = datetime.strptime(
                    departure, "%H:%M"
                ).strftime("%H:%M")

                arrival = datetime.strptime(
                    arrival, "%H:%M"
                ).strftime("%H:%M")

            except ValueError:
                raise ValueError("Enter valid departure and arrival times.")

            if arrival <= departure:
                raise ValueError(
                    "Arrival time must be later than departure time."
                )

            connection.execute("BEGIN IMMEDIATE")

            assignment = connection.execute("""
                SELECT
                    assignments.*,
                    buses.status AS bus_status,
                    routes.status AS route_status
                FROM assignments
                JOIN buses ON buses.id = assignments.bus_id
                JOIN routes ON routes.id = assignments.route_id
                JOIN accounts ON accounts.id = assignments.driver_id
                WHERE assignments.id = ?
                  AND accounts.role = 'driver'
            """, (assignment_id,)).fetchone()

            if not assignment:
                raise ValueError("Invalid bus and driver assignment.")

            if action == "edit_schedule":
                existing = connection.execute("""
                    SELECT id FROM schedules WHERE id = ?
                """, (schedule_id,)).fetchone()

                if not existing:
                    raise ValueError("Schedule not found.")

            if status == "Active":

                if assignment["status"] != "Active":
                    raise ValueError("The assignment is inactive.")

                if assignment["bus_status"] != "Active":
                    raise ValueError("The bus is not available for service.")

                if assignment["route_status"] != "Active":
                    raise ValueError("The route is inactive.")

                unsafe = connection.execute("""
                    SELECT id FROM bus_complaints
                    WHERE bus_id = ?
                      AND (
                          (priority = 'Critical' AND status != 'Resolved')
                          OR status = 'Under Repair'
                      )
                """, (assignment["bus_id"],)).fetchone()

                if unsafe:
                    raise ValueError(
                        "The bus has unresolved safety or repair complaints."
                    )

                conflicts = connection.execute("""
                    SELECT
                        schedules.*,
                        assignments.bus_id,
                        assignments.driver_id
                    FROM schedules
                    JOIN assignments
                    ON assignments.id = schedules.assignment_id
                    WHERE schedules.status = 'Active'
                      AND (
                          assignments.bus_id = ?
                          OR assignments.driver_id = ?
                      )
                      AND schedules.id != ?
                """, (
                    assignment["bus_id"],
                    assignment["driver_id"],
                    schedule_id if action == "edit_schedule" else -1
                )).fetchall()

                for existing in conflicts:

                    existing_days = set(
                        existing["operating_days"].split(",")
                    )

                    common_days = set(days) & existing_days

                    overlapping_time = (
                        departure < existing["arrival_time"]
                        and arrival > existing["departure_time"]
                    )

                    if common_days and overlapping_time:
                        raise ValueError(
                            f"Schedule conflict with schedule #{existing['id']}. "
                            "The bus or driver is already scheduled."
                        )

            if action == "add_schedule":

                cursor = connection.execute("""
                    INSERT INTO schedules (
                        assignment_id,
                        departure_time,
                        arrival_time,
                        operating_days,
                        status
                    )
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    assignment_id,
                    departure,
                    arrival,
                    operating_days,
                    status
                ))

                log_admin(
                    connection,
                    "ADD SCHEDULE",
                    f"Created schedule #{cursor.lastrowid}"
                )

            else:

                connection.execute("""
                    UPDATE schedules
                    SET assignment_id = ?,
                        departure_time = ?,
                        arrival_time = ?,
                        operating_days = ?,
                        status = ?
                    WHERE id = ?
                """, (
                    assignment_id,
                    departure,
                    arrival,
                    operating_days,
                    status,
                    schedule_id
                ))

                log_admin(
                    connection,
                    "EDIT SCHEDULE",
                    f"Updated schedule #{schedule_id}"
                )

        # CANCEL BUS SCHEDULE
        elif action == "cancel_schedule":

            schedule_id = request.form.get("schedule_id", type=int)

            connection.execute("BEGIN IMMEDIATE")

            schedule = connection.execute("""
                SELECT id FROM schedules WHERE id = ?
            """, (schedule_id,)).fetchone()

            if not schedule:
                raise ValueError("Schedule not found.")

            connection.execute("""
                UPDATE schedules
                SET status = 'Cancelled'
                WHERE id = ?
            """, (schedule_id,))

            log_admin(
                connection,
                "CANCEL SCHEDULE",
                f"Cancelled schedule #{schedule_id}"
            )


        elif action == "cancel_daily_trip":

            from datetime import date

            schedule_id = request.form.get(
                "schedule_id", type=int
            )

            trip_date = request.form.get(
                "trip_date", ""
            ).strip()

            reason = request.form.get(
                "reason", ""
            ).strip()

            try:
                selected_date = date.fromisoformat(trip_date)
            except ValueError:
                raise ValueError("Invalid trip date.")

            today = driver_current_time().date()

            if selected_date < today:
                raise ValueError(
                    "Past journeys cannot be cancelled."
                )

            if not 5 <= len(reason) <= 1000:
                raise ValueError(
                    "Enter a cancellation reason between "
                    "5 and 1000 characters."
                )

            connection.execute("BEGIN IMMEDIATE")

            schedule = connection.execute("""
                SELECT
                    schedules.*,
                    assignments.bus_id,
                    assignments.driver_id,
                    assignments.route_id
                FROM schedules
                JOIN assignments
                    ON assignments.id = schedules.assignment_id
                JOIN accounts
                    ON accounts.id = assignments.driver_id
                JOIN buses
                    ON buses.id = assignments.bus_id
                JOIN routes
                    ON routes.id = assignments.route_id
                WHERE schedules.id = ?
                  AND accounts.role = 'driver'
            """, (schedule_id,)).fetchone()

            if not schedule:
                raise ValueError("Schedule not found.")

            if schedule["status"] != "Active":
                raise ValueError(
                    "This recurring schedule is not active."
                )

            if selected_date.strftime("%A") not in (
                schedule["operating_days"].split(",")
            ):
                raise ValueError(
                    "No journey is scheduled for this date."
                )

            trip_date = selected_date.isoformat()

            existing = connection.execute("""
                SELECT *
                FROM trips
                WHERE schedule_id = ?
                  AND trip_date = ?
            """, (schedule_id, trip_date)).fetchone()

            if existing:

                if existing["status"] != "Scheduled":
                    raise ValueError(
                        "This journey cannot be cancelled. "
                        "It has already been processed."
                    )

                connection.execute("""
                    UPDATE trips
                    SET status = 'Cancelled',
                        remarks = ?,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (reason, existing["id"]))

                trip_id = existing["id"]

            else:

                cursor = connection.execute("""
                    INSERT INTO trips (
                        schedule_id,
                        assignment_id,
                        bus_id,
                        driver_id,
                        route_id,
                        trip_date,
                        planned_departure,
                        planned_arrival,
                        status,
                        remarks
                    )
                    VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?,
                        'Cancelled', ?
                    )
                """, (
                    schedule_id,
                    schedule["assignment_id"],
                    schedule["bus_id"],
                    schedule["driver_id"],
                    schedule["route_id"],
                    trip_date,
                    schedule["departure_time"],
                    schedule["arrival_time"],
                    reason
                ))

                trip_id = cursor.lastrowid

            log_admin(
                connection,
                "CANCEL DAILY TRIP",
                f"Trip #{trip_id}, schedule #{schedule_id}, "
                f"date {trip_date}: {reason}"
            )


        elif action == "restore_daily_trip":

            from datetime import date

            trip_id = request.form.get("trip_id", type=int)

            reason = request.form.get(
                "reason", ""
            ).strip()

            if not 5 <= len(reason) <= 1000:
                raise ValueError(
                    "Enter a valid restoration reason."
                )

            connection.execute("BEGIN IMMEDIATE")

            trip = connection.execute("""
                SELECT * FROM trips
                WHERE id = ?
            """, (trip_id,)).fetchone()

            if not trip or trip["status"] != "Cancelled":
                raise ValueError(
                    "Cancelled journey not found."
                )

            now = driver_current_time()
            today = now.date().isoformat()

            if trip["trip_date"] < today:
                raise ValueError(
                    "Past journeys cannot be restored."
                )

            schedule = connection.execute("""
                SELECT
                    schedules.*,
                    assignments.bus_id,
                    assignments.driver_id,
                    assignments.route_id,
                    assignments.status AS assignment_status,
                    buses.status AS bus_status,
                    routes.status AS route_status
                FROM schedules
                JOIN assignments
                    ON assignments.id = schedules.assignment_id
                JOIN buses
                    ON buses.id = assignments.bus_id
                JOIN routes
                    ON routes.id = assignments.route_id
                JOIN accounts
                    ON accounts.id = assignments.driver_id
                WHERE schedules.id = ?
                  AND accounts.role = 'driver'
            """, (trip["schedule_id"],)).fetchone()

            if not schedule:
                raise ValueError("Schedule not found.")

            if (
                schedule["status"] != "Active"
                or schedule["assignment_status"] != "Active"
                or schedule["bus_status"] != "Active"
                or schedule["route_status"] != "Active"
            ):
                raise ValueError(
                    "Bus, route, assignment or schedule is unavailable."
                )

            if date.fromisoformat(
                trip["trip_date"]
            ).strftime("%A") not in (
                schedule["operating_days"].split(",")
            ):
                raise ValueError(
                    "Service is not scheduled for this date."
                )

            if (
                trip["trip_date"] == today
                and now.strftime("%H:%M") >= schedule["departure_time"]
            ):
                raise ValueError(
                    "Scheduled departure time has already arrived."
                )

            unsafe = connection.execute("""
                SELECT id FROM bus_complaints
                WHERE bus_id = ?
                  AND (
                      (priority = 'Critical'
                       AND status != 'Resolved')
                      OR status = 'Under Repair'
                  )
            """, (schedule["bus_id"],)).fetchone()

            if unsafe:
                raise ValueError(
                    "Bus has unresolved safety complaints."
                )

            leave = connection.execute("""
                SELECT id FROM driver_leave_requests
                WHERE driver_id = ?
                  AND status = 'Approved'
                  AND ? BETWEEN from_date AND to_date
            """, (
                schedule["driver_id"],
                trip["trip_date"]
            )).fetchone()

            if leave:
                raise ValueError(
                    "Driver has approved leave on this date."
                )

            attendance = connection.execute("""
                SELECT status FROM driver_attendance
                WHERE driver_id = ?
                  AND attendance_date = ?
            """, (
                schedule["driver_id"],
                trip["trip_date"]
            )).fetchone()

            if attendance and attendance["status"] in (
                "Absent", "On Leave", "Weekly Off"
            ):
                raise ValueError(
                    "Driver is unavailable on this date."
                )

            connection.execute("""
                UPDATE trips
                SET status = 'Scheduled',
                    assignment_id = ?,
                    bus_id = ?,
                    driver_id = ?,
                    route_id = ?,
                    planned_departure = ?,
                    planned_arrival = ?,
                    remarks = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (
                schedule["assignment_id"],
                schedule["bus_id"],
                schedule["driver_id"],
                schedule["route_id"],
                schedule["departure_time"],
                schedule["arrival_time"],
                "Restored: " + reason,
                trip_id
            ))

            log_admin(
                connection,
                "RESTORE DAILY TRIP",
                f"Trip #{trip_id}: {reason}. "
                f"Previous cancellation: {trip['remarks']}"
            )

        else:
            raise ValueError("Unknown management action.")

        connection.commit()
        flash("Changes saved successfully.", "success")

    except ValueError as error:
        connection.rollback()
        flash(str(error), "error")

    except sqlite3.IntegrityError as error:
        connection.rollback()

        message = str(error)

        if "Bus has unresolved safety or repair complaints" in message:
            flash(
                "Cannot activate this bus. Resolve its safety and repair complaints first.",
                "error"
            )

        elif "Bus is not cleared for service" in message:
            flash(
                "Cannot activate this assignment. The bus has unresolved safety or repair complaints.",
                "error"
            )

        elif "UNIQUE constraint failed" in message:
            flash(
                "A record with these details already exists.",
                "error"
            )

        else:
            flash(
                "This operation violates a database restriction. No changes were saved.",
                "error"
            )

    except sqlite3.Error:
        connection.rollback()
        app.logger.exception("Database error in admin management")
        flash("A database error occurred. No changes were saved.", "error")

    finally:
        connection.close()

    return redirect(url_for("admin_dashboard"))



# ---------------- DRIVER DUTY MANAGEMENT ----------------

def driver_current_time():
    from datetime import datetime, timezone, timedelta

    return datetime.now(
        timezone(timedelta(hours=5, minutes=30))
    )


def record_driver_login(driver_id):
    now = driver_current_time()
    connection = get_database()

    try:
        connection.execute("""
            INSERT INTO driver_attendance (
                driver_id, attendance_date, login_time
            )
            VALUES (?, ?, ?)
            ON CONFLICT(driver_id, attendance_date)
            DO UPDATE SET
                login_time = COALESCE(
                    driver_attendance.login_time,
                    excluded.login_time
                ),
                logout_time = NULL
        """, (
            driver_id,
            now.date().isoformat(),
            now.isoformat(timespec="seconds")
        ))

        connection.commit()

    finally:
        connection.close()


def record_driver_logout(driver_id):
    now = driver_current_time()
    connection = get_database()

    try:
        connection.execute("""
            UPDATE driver_attendance
            SET logout_time = ?
            WHERE driver_id = ?
              AND attendance_date = ?
        """, (
            now.isoformat(timespec="seconds"),
            driver_id,
            now.date().isoformat()
        ))

        connection.commit()

    finally:
        connection.close()


@app.route("/driver/duty", methods=["POST"])
@login_required("driver")
def driver_duty():

    driver_id = session.get("user_id")
    action = request.form.get("action")
    now = driver_current_time()
    today = now.date().isoformat()
    timestamp = now.isoformat(timespec="seconds")

    connection = get_database()

    try:
        connection.execute("BEGIN IMMEDIATE")

        driver = connection.execute("""
            SELECT id FROM accounts
            WHERE id = ? AND role = 'driver'
        """, (driver_id,)).fetchone()

        if not driver:
            raise ValueError("Driver account not found.")

        attendance = connection.execute("""
            SELECT * FROM driver_attendance
            WHERE driver_id = ?
              AND attendance_date = ?
        """, (driver_id, today)).fetchone()

        if action == "start_duty":

            if not attendance:
                raise ValueError("Please log in again.")

            if attendance["status"] not in (
                "Present", "Half Day"
            ):
                raise ValueError(
                    "Admin must mark your attendance first."
                )

            if attendance["duty_start"]:
                raise ValueError(
                    "Duty has already been started today."
                )

            previous = connection.execute("""
                SELECT id FROM driver_attendance
                WHERE driver_id = ?
                  AND duty_start IS NOT NULL
                  AND duty_end IS NULL
            """, (driver_id,)).fetchone()

            if previous:
                raise ValueError(
                    "Complete your previous duty first."
                )

            connection.execute("""
                UPDATE driver_attendance
                SET duty_start = ?
                WHERE driver_id = ?
                  AND attendance_date = ?
            """, (timestamp, driver_id, today))

            message = "Duty started successfully."

        elif action == "end_duty":

            # Prevent ending duty during an ongoing journey.
            ongoing_trip = connection.execute("""
                SELECT id FROM trips
                WHERE driver_id = ?
                  AND status = 'In Transit'
                LIMIT 1
            """, (driver_id,)).fetchone()

            if ongoing_trip:
                raise ValueError(
                    "Cannot end duty during an ongoing journey. "
                    "Complete or interrupt the journey first."
                )

            active_duty = connection.execute("""
                SELECT id FROM driver_attendance
                WHERE driver_id = ?
                  AND duty_start IS NOT NULL
                  AND duty_end IS NULL
                ORDER BY attendance_date DESC
                LIMIT 1
            """, (driver_id,)).fetchone()

            if not active_duty:
                raise ValueError("No active duty found.")

            connection.execute("""
                UPDATE driver_attendance
                SET duty_end = ?
                WHERE id = ?
            """, (timestamp, active_duty["id"]))

            message = "Duty completed successfully."

        else:
            raise ValueError("Invalid duty action.")

        connection.commit()
        flash(message, "success")

    except (ValueError, sqlite3.Error) as error:
        connection.rollback()
        flash(str(error), "error")

    finally:
        connection.close()

    return redirect(url_for("driver_dashboard"))


@app.template_filter("working_hours")
def working_hours(start, end=None):
    from datetime import datetime

    if not start:
        return "00h 00m"

    try:
        start_time = datetime.fromisoformat(start)

        end_time = (
            datetime.fromisoformat(end)
            if end else driver_current_time()
        )

        minutes = max(
            0,
            int((end_time - start_time).total_seconds() / 60)
        )

        return f"{minutes // 60:02d}h {minutes % 60:02d}m"

    except (ValueError, TypeError):
        return "Not available"


# ---------------- DRIVER AND PASSENGER DASHBOARDS ----------------


# ---------------- DRIVER BUS COMPLAINTS ----------------

@app.route("/driver/complaint", methods=["POST"])
@login_required("driver")
def driver_complaint():

    driver_id = session.get("user_id")
    category = request.form.get("category", "").strip()
    priority = request.form.get("priority", "").strip()
    description = request.form.get("description", "").strip()

    categories = (
        "Engine Problem",
        "Brake Problem",
        "Steering Problem",
        "Tyre Problem",
        "Electrical Problem",
        "Battery Problem",
        "Fuel Problem",
        "Accident or Damage",
        "Other"
    )

    connection = get_database()

    try:
        connection.execute("BEGIN IMMEDIATE")

        bus_id = int(request.form.get("bus_id", ""))

        if category not in categories:
            raise ValueError("Select a valid problem category.")

        if priority not in ("Low", "Medium", "High", "Critical"):
            raise ValueError("Select a valid priority.")

        if not 10 <= len(description) <= 2000:
            raise ValueError(
                "Description must contain 10 to 2000 characters."
            )

        assignment = connection.execute("""
            SELECT buses.id, buses.bus_number
            FROM assignments
            JOIN buses ON buses.id = assignments.bus_id
            JOIN accounts ON accounts.id = assignments.driver_id
            WHERE assignments.driver_id = ?
              AND assignments.bus_id = ?
              AND accounts.role = 'driver'
        """, (driver_id, bus_id)).fetchone()

        if not assignment:
            raise ValueError("This bus is not assigned to you.")

        if category in ("Brake Problem", "Steering Problem"):
            priority = "Critical"

        connection.execute("""
            INSERT INTO bus_complaints (
                driver_id, bus_id, category,
                priority, description
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            driver_id, bus_id, category,
            priority, description
        ))

        if priority == "Critical":

            connection.execute("""
                UPDATE buses
                SET status = 'Maintenance'
                WHERE id = ?
            """, (bus_id,))

            connection.execute("""
                UPDATE assignments
                SET status = 'Inactive'
                WHERE bus_id = ?
            """, (bus_id,))

        connection.commit()

        if priority == "Critical":
            flash(
                "Critical complaint submitted. "
                "Do not operate this bus until cleared.",
                "error"
            )
        else:
            flash("Complaint submitted successfully.", "success")

    except ValueError as error:
        connection.rollback()
        flash(str(error), "error")

    except sqlite3.Error:
        connection.rollback()
        flash("Unable to save complaint.", "error")

    finally:
        connection.close()

    return redirect(url_for("driver_dashboard"))



# ---------------- DRIVER LEAVE APPLICATION ----------------

@app.route("/driver/leave", methods=["POST"])
@login_required("driver")
def driver_leave():
    from datetime import date

    driver_id = session.get("user_id")
    from_date = request.form.get("from_date", "").strip()
    to_date = request.form.get("to_date", "").strip()
    reason = request.form.get("reason", "").strip()

    connection = get_database()

    try:
        start_date = date.fromisoformat(from_date)
        end_date = date.fromisoformat(to_date)
        today = driver_current_time().date()

        if start_date < today:
            raise ValueError(
                "Leave cannot be requested for past dates."
            )

        if end_date < start_date:
            raise ValueError(
                "End date cannot be earlier than start date."
            )

        if (end_date - start_date).days + 1 > 30:
            raise ValueError(
                "A leave request cannot exceed 30 days."
            )

        if not 5 <= len(reason) <= 1000:
            raise ValueError(
                "Enter a leave reason between 5 and 1000 characters."
            )

        connection.execute("BEGIN IMMEDIATE")

        driver = connection.execute("""
            SELECT id FROM accounts
            WHERE id = ? AND role = 'driver'
        """, (driver_id,)).fetchone()

        if not driver:
            raise ValueError("Driver account not found.")

        overlapping = connection.execute("""
            SELECT id FROM driver_leave_requests
            WHERE driver_id = ?
              AND status IN ('Pending', 'Approved')
              AND from_date <= ?
              AND to_date >= ?
        """, (
            driver_id,
            end_date.isoformat(),
            start_date.isoformat()
        )).fetchone()

        if overlapping:
            raise ValueError(
                "A pending or approved leave request already overlaps these dates."
            )

        duty_conflict = connection.execute("""
            SELECT id FROM driver_attendance
            WHERE driver_id = ?
              AND attendance_date BETWEEN ? AND ?
              AND duty_start IS NOT NULL
        """, (
            driver_id,
            start_date.isoformat(),
            end_date.isoformat()
        )).fetchone()

        if duty_conflict:
            raise ValueError(
                "Leave dates conflict with recorded duty."
            )

        connection.execute("""
            INSERT INTO driver_leave_requests (
                driver_id,
                from_date,
                to_date,
                reason,
                status
            )
            VALUES (?, ?, ?, ?, 'Pending')
        """, (
            driver_id,
            start_date.isoformat(),
            end_date.isoformat(),
            reason
        ))

        connection.commit()

        flash(
            "Leave request submitted successfully. Waiting for admin approval.",
            "success"
        )

    except ValueError as error:
        connection.rollback()
        flash(str(error), "error")

    except sqlite3.Error:
        connection.rollback()
        app.logger.exception("Driver leave application failed")
        flash(
            "Unable to submit leave request. Please try again.",
            "error"
        )

    finally:
        connection.close()

    return redirect(url_for("driver_dashboard"))



# ---------------- DRIVER TRIP MANAGEMENT ----------------


# ---------------- TRIP PERFORMANCE CALCULATIONS ----------------

@app.template_filter("trip_delay")
def trip_delay(trip_date, planned_time, actual_time):

    from datetime import datetime, timezone, timedelta

    if not actual_time:
        return "Not recorded"

    try:

        ist = timezone(timedelta(hours=5, minutes=30))

        planned = datetime.fromisoformat(
            f"{trip_date}T{planned_time}"
        ).replace(tzinfo=ist)

        actual = datetime.fromisoformat(actual_time)

        if actual.tzinfo is None:
            actual = actual.replace(tzinfo=ist)

        seconds = (actual - planned).total_seconds()
        minutes = int(abs(seconds) // 60)

        if minutes == 0:
            return "On Time"

        if seconds > 0:
            return f"{minutes} min late"

        return f"{minutes} min early"

    except (ValueError, TypeError):
        return "Unavailable"


@app.template_filter("trip_duration")
def trip_duration(start_time, end_time=None):

    from datetime import datetime, timezone, timedelta

    if not start_time:
        return "Not started"

    try:

        ist = timezone(timedelta(hours=5, minutes=30))

        start = datetime.fromisoformat(start_time)

        if start.tzinfo is None:
            start = start.replace(tzinfo=ist)

        if end_time:
            end = datetime.fromisoformat(end_time)

            if end.tzinfo is None:
                end = end.replace(tzinfo=ist)

        else:
            end = driver_current_time()

        seconds = (end - start).total_seconds()

        if seconds < 0:
            return "Invalid duration"

        minutes = int(seconds // 60)
        hours, remaining = divmod(minutes, 60)

        return f"{hours}h {remaining:02d}m"

    except (ValueError, TypeError):
        return "Unavailable"


@app.template_filter("planned_duration")
def planned_duration(departure, arrival):

    from datetime import datetime

    try:

        start = datetime.strptime(departure, "%H:%M")
        end = datetime.strptime(arrival, "%H:%M")

        seconds = (end - start).total_seconds()

        if seconds <= 0:
            return "Invalid schedule"

        minutes = int(seconds // 60)
        hours, remaining = divmod(minutes, 60)

        return f"{hours}h {remaining:02d}m"

    except (ValueError, TypeError):
        return "Unavailable"


@app.route("/driver/trip", methods=["POST"])
@login_required("driver")
def driver_trip():

    driver_id = session.get("user_id")
    action = request.form.get("action", "").strip()

    connection = get_database()

    try:

        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")

        now = driver_current_time()
        today = now.date().isoformat()
        timestamp = now.isoformat(timespec="seconds")

        driver = connection.execute("""
            SELECT id FROM accounts
            WHERE id = ? AND role = 'driver'
        """, (driver_id,)).fetchone()

        if not driver:
            raise ValueError("Driver account not found.")

        # START TRIP

        if action == "start_trip":

            schedule_id = request.form.get(
                "schedule_id", type=int
            )

            schedule = connection.execute("""
                SELECT
                    schedules.*,
                    assignments.bus_id,
                    assignments.driver_id,
                    assignments.route_id,
                    assignments.status AS assignment_status,
                    buses.status AS bus_status,
                    routes.status AS route_status
                FROM schedules
                JOIN assignments
                    ON assignments.id = schedules.assignment_id
                JOIN buses
                    ON buses.id = assignments.bus_id
                JOIN routes
                    ON routes.id = assignments.route_id
                WHERE schedules.id = ?
                  AND assignments.driver_id = ?
            """, (schedule_id, driver_id)).fetchone()

            if not schedule:
                raise ValueError("Schedule not assigned to you.")

            if (
                schedule["status"] != "Active"
                or schedule["assignment_status"] != "Active"
                or schedule["bus_status"] != "Active"
                or schedule["route_status"] != "Active"
            ):
                raise ValueError(
                    "This bus service is currently unavailable."
                )

            if now.strftime("%A") not in (
                schedule["operating_days"].split(",")
            ):
                raise ValueError(
                    "This trip is not scheduled for today."
                )

            unsafe = connection.execute("""
                SELECT id FROM bus_complaints
                WHERE bus_id = ?
                  AND (
                      (priority = 'Critical' AND status != 'Resolved')
                      OR status = 'Under Repair'
                  )
            """, (schedule["bus_id"],)).fetchone()

            if unsafe:
                raise ValueError(
                    "Bus has unresolved safety or repair complaints."
                )

            leave = connection.execute("""
                SELECT id FROM driver_leave_requests
                WHERE driver_id = ?
                  AND status = 'Approved'
                  AND ? BETWEEN from_date AND to_date
            """, (driver_id, today)).fetchone()

            if leave:
                raise ValueError(
                    "You have approved leave today."
                )

            attendance = connection.execute("""
                SELECT * FROM driver_attendance
                WHERE driver_id = ?
                  AND attendance_date = ?
            """, (driver_id, today)).fetchone()

            if not attendance or attendance["status"] not in (
                "Present", "Half Day"
            ):
                raise ValueError(
                    "Your attendance must be verified first."
                )

            if (
                not attendance["duty_start"]
                or attendance["duty_end"]
            ):
                raise ValueError("Start your duty first.")


            # TRIP DEPARTURE TIME PROTECTION

            if now.strftime("%H:%M") < schedule["departure_time"]:
                raise ValueError(
                    "You cannot start before the scheduled departure time."
                )

            ongoing = connection.execute("""
                SELECT id FROM trips
                WHERE status = 'In Transit'
                  AND (bus_id = ? OR driver_id = ?)
            """, (
                schedule["bus_id"], driver_id
            )).fetchone()

            if ongoing:
                raise ValueError(
                    "The bus or driver already has an ongoing trip."
                )

            existing = connection.execute("""
                SELECT * FROM trips
                WHERE schedule_id = ?
                  AND trip_date = ?
            """, (schedule_id, today)).fetchone()

            if existing:

                if existing["status"] != "Scheduled":
                    raise ValueError(
                        "This daily trip has already been processed."
                    )

                connection.execute("""
                    UPDATE trips
                    SET status = 'In Transit',
                        actual_departure = ?,
                        assignment_id = ?,
                        bus_id = ?,
                        driver_id = ?,
                        route_id = ?,
                        planned_departure = ?,
                        planned_arrival = ?,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (
                    timestamp,
                    schedule["assignment_id"],
                    schedule["bus_id"],
                    driver_id,
                    schedule["route_id"],
                    schedule["departure_time"],
                    schedule["arrival_time"],
                    existing["id"]
                ))

            else:

                connection.execute("""
                    INSERT INTO trips (
                        schedule_id,
                        assignment_id,
                        bus_id,
                        driver_id,
                        route_id,
                        trip_date,
                        planned_departure,
                        planned_arrival,
                        actual_departure,
                        status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'In Transit')
                """, (
                    schedule_id,
                    schedule["assignment_id"],
                    schedule["bus_id"],
                    driver_id,
                    schedule["route_id"],
                    today,
                    schedule["departure_time"],
                    schedule["arrival_time"],
                    timestamp
                ))

            started_trip = connection.execute("""
                SELECT id FROM trips
                WHERE schedule_id = ?
                  AND trip_date = ?
                  AND driver_id = ?
                  AND status = 'In Transit'
            """, (schedule_id, today, driver_id)).fetchone()

            if not started_trip:
                raise ValueError("Unable to initialize trip stops.")

            route_stops = connection.execute("""
                SELECT
                    route_stops.village_id,
                    villages.name,
                    route_stops.stop_order,
                    route_stops.offset_minutes
                FROM route_stops
                JOIN villages
                    ON villages.id = route_stops.village_id
                WHERE route_stops.route_id = ?
                ORDER BY route_stops.stop_order
            """, (schedule["route_id"],)).fetchall()

            from datetime import datetime

            planned_start = datetime.fromisoformat(
                f'{today}T{schedule["departure_time"]}'
            )

            planned_end = datetime.fromisoformat(
                f'{today}T{schedule["arrival_time"]}'
            )

            duration = int(
                (planned_end - planned_start).total_seconds() / 60
            )

            previous_offset = 0

            for stop in route_stops:

                offset = stop["offset_minutes"]

                if offset <= previous_offset or offset >= duration:
                    raise ValueError(
                        "Invalid route stop timings. Contact admin."
                    )

                previous_offset = offset

            connection.execute("""
                DELETE FROM trip_stops
                WHERE trip_id = ?
            """, (started_trip["id"],))

            for stop in route_stops:

                connection.execute("""
                    INSERT INTO trip_stops (
                        trip_id,
                        village_id,
                        village_name,
                        stop_order,
                        offset_minutes,
                        status
                    )
                    VALUES (?, ?, ?, ?, ?, 'Pending')
                """, (
                    started_trip["id"],
                    stop["village_id"],
                    stop["name"],
                    stop["stop_order"],
                    stop["offset_minutes"]
                ))

            message = (
                f"Trip started successfully. "
                f"{len(route_stops)} intermediate stops loaded."
            )

        # INTERMEDIATE STOP TRACKING

        elif action in ("arrive_stop", "depart_stop"):

            trip_id = request.form.get("trip_id", type=int)
            stop_id = request.form.get("stop_id", type=int)

            trip = connection.execute("""
                SELECT id FROM trips
                WHERE id = ?
                  AND driver_id = ?
                  AND status = 'In Transit'
            """, (trip_id, driver_id)).fetchone()

            if not trip:
                raise ValueError("No matching ongoing trip found.")

            next_stop = connection.execute("""
                SELECT *
                FROM trip_stops
                WHERE trip_id = ?
                  AND status != 'Departed'
                ORDER BY stop_order
                LIMIT 1
            """, (trip_id,)).fetchone()

            if not next_stop:
                raise ValueError("All intermediate stops are completed.")

            if next_stop["id"] != stop_id:
                raise ValueError(
                    "Stops must be recorded in the correct order."
                )

            if action == "arrive_stop":

                if next_stop["status"] != "Pending":
                    raise ValueError("Arrival has already been recorded.")

                connection.execute("""
                    UPDATE trip_stops
                    SET status = 'Arrived',
                        actual_arrival = ?
                    WHERE id = ? AND trip_id = ?
                """, (timestamp, stop_id, trip_id))

                message = (
                    f'Arrival recorded at {next_stop["village_name"]}.'
                )

            else:

                if next_stop["status"] != "Arrived":
                    raise ValueError("Record arrival before departure.")

                connection.execute("""
                    UPDATE trip_stops
                    SET status = 'Departed',
                        actual_departure = ?
                    WHERE id = ? AND trip_id = ?
                """, (timestamp, stop_id, trip_id))

                message = (
                    f'Departure recorded from {next_stop["village_name"]}.'
                )

            connection.execute("""
                UPDATE trips
                SET updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (trip_id,))

        # COMPLETE OR INTERRUPT TRIP

        elif action in ("complete_trip", "interrupt_trip"):

            trip_id = request.form.get("trip_id", type=int)

            remarks = request.form.get(
                "remarks", ""
            ).strip()

            if len(remarks) > 1000:
                raise ValueError(
                    "Remarks cannot exceed 1000 characters."
                )

            if action == "interrupt_trip" and len(remarks) < 5:
                raise ValueError(
                    "Enter a reason for interrupting the trip."
                )

            trip = connection.execute("""
                SELECT * FROM trips
                WHERE id = ?
                  AND driver_id = ?
                  AND status = 'In Transit'
            """, (trip_id, driver_id)).fetchone()

            if not trip:
                raise ValueError("No matching ongoing trip found.")

            if action == "complete_trip":

                unfinished = connection.execute("""
                    SELECT village_name
                    FROM trip_stops
                    WHERE trip_id = ?
                      AND status != 'Departed'
                    ORDER BY stop_order
                    LIMIT 1
                """, (trip_id,)).fetchone()

                if unfinished:
                    raise ValueError(
                        "Complete intermediate stop tracking first: "
                        + unfinished["village_name"]
                    )

                status = "Completed"
                arrival = timestamp
                message = "Trip completed successfully."
            else:
                status = "Interrupted"
                arrival = None

                # HOLD INTERRUPTED BUS FOR SAFETY REVIEW

                connection.execute("""
                    INSERT INTO bus_complaints (
                        driver_id,
                        bus_id,
                        category,
                        priority,
                        description,
                        status
                    )
                    VALUES (?, ?, 'Other', 'Critical', ?, 'Pending')
                """, (
                    driver_id,
                    trip["bus_id"],
                    f"Trip #{trip_id} interrupted: {remarks}"
                ))

                connection.execute("""
                    UPDATE buses
                    SET status = 'Maintenance'
                    WHERE id = ?
                """, (trip["bus_id"],))

                connection.execute("""
                    UPDATE assignments
                    SET status = 'Inactive'
                    WHERE bus_id = ?
                """, (trip["bus_id"],))

                message = (
                    "Trip interrupted. Bus placed under "
                    "safety hold pending admin review."
                )


            connection.execute("""
                UPDATE trips
                SET status = ?,
                    actual_arrival = ?,
                    remarks = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (
                status,
                arrival,
                remarks,
                trip_id
            ))

            # Disable GPS sharing when a journey ends.
            connection.execute("""
                UPDATE bus_locations
                SET sharing = 0
                WHERE trip_id = ?
            """, (trip_id,))

        else:
            raise ValueError("Invalid trip action.")

        connection.commit()
        flash(message, "success")

    except ValueError as error:

        connection.rollback()
        flash(str(error), "error")

    except sqlite3.IntegrityError:

        connection.rollback()
        flash(
            "Trip conflict or invalid database reference.",
            "error"
        )

    except sqlite3.Error:

        connection.rollback()
        app.logger.exception("Trip management failed")
        flash("Unable to process trip.", "error")

    finally:

        connection.close()

    return redirect(url_for("driver_dashboard"))


@app.route("/driver/dashboard")
@login_required("driver")
def driver_dashboard():
    from datetime import date

    driver_id = session.get("user_id")
    today = date.today().isoformat()

    connection = get_database()

    try:
        driver = connection.execute("""
            SELECT id, username FROM accounts
            WHERE id = ? AND role = 'driver'
        """, (driver_id,)).fetchone()

        if not driver:
            session.clear()
            return redirect(url_for("home"))

        assignments = connection.execute("""
            SELECT
                assignments.id,
                assignments.status AS assignment_status,
                buses.bus_number,
                buses.capacity,
                buses.status AS bus_status,
                routes.starting_village,
                routes.destination_village,
                routes.status AS route_status
            FROM assignments
            JOIN buses ON assignments.bus_id = buses.id
            JOIN routes ON assignments.route_id = routes.id
            WHERE assignments.driver_id = ?
            ORDER BY assignments.id DESC
        """, (driver_id,)).fetchall()

        attendance = connection.execute("""
            SELECT * FROM driver_attendance
            WHERE driver_id = ? AND attendance_date = ?
        """, (driver_id, today)).fetchone()

        attendance_history = connection.execute("""
            SELECT * FROM driver_attendance
            WHERE driver_id = ?
            ORDER BY attendance_date DESC
            LIMIT 30
        """, (driver_id,)).fetchall()


        complaint_buses = connection.execute("""
            SELECT DISTINCT buses.id, buses.bus_number
            FROM assignments
            JOIN buses ON buses.id = assignments.bus_id
            WHERE assignments.driver_id = ?
            ORDER BY buses.bus_number
        """, (driver_id,)).fetchall()

        complaints = connection.execute("""
            SELECT bus_complaints.*, buses.bus_number
            FROM bus_complaints
            JOIN buses ON buses.id = bus_complaints.bus_id
            WHERE bus_complaints.driver_id = ?
            ORDER BY bus_complaints.id DESC
        """, (driver_id,)).fetchall()


        leave_requests = connection.execute("""
            SELECT *
            FROM driver_leave_requests
            WHERE driver_id = ?
            ORDER BY id DESC
        """, (driver_id,)).fetchall()


        driver_schedules = connection.execute("""
            SELECT
                schedules.*,
                buses.bus_number,
                buses.status AS bus_status,
                routes.starting_village,
                routes.destination_village,
                routes.status AS route_status,
                assignments.status AS assignment_status,

                EXISTS (
                    SELECT 1
                    FROM driver_leave_requests
                    WHERE driver_id = ?
                      AND status = 'Approved'
                      AND ? BETWEEN from_date AND to_date
                ) AS on_leave,

                EXISTS (
                    SELECT 1
                    FROM bus_complaints
                    WHERE bus_id = buses.id
                      AND (
                          (priority = 'Critical' AND status != 'Resolved')
                          OR status = 'Under Repair'
                      )
                ) AS unsafe_bus

            FROM schedules

            JOIN assignments
                ON assignments.id = schedules.assignment_id

            JOIN buses
                ON buses.id = assignments.bus_id

            JOIN routes
                ON routes.id = assignments.route_id

            WHERE assignments.driver_id = ?

            ORDER BY schedules.departure_time, schedules.id

        """, (driver_id, today, driver_id)).fetchall()

        today_day = driver_current_time().strftime("%A")

        timetable = []

        for row in driver_schedules:

            item = dict(row)

            if item["status"] != "Active":
                availability = item["status"]

            elif item["bus_status"] != "Active":
                availability = "Bus Unavailable"

            elif item["unsafe_bus"]:
                availability = "Safety Restriction"

            elif item["assignment_status"] != "Active":
                availability = "Assignment Inactive"

            elif item["route_status"] != "Active":
                availability = "Route Inactive"

            elif today_day not in item["operating_days"].split(","):
                availability = "Not Scheduled Today"

            elif item["on_leave"]:
                availability = "Driver On Leave"

            elif attendance and attendance["status"] in (
                "Absent", "On Leave", "Weekly Off"
            ):
                availability = "Driver Unavailable"

            elif not attendance or attendance["status"] == "Not Marked":
                availability = "Attendance Pending"

            elif not attendance["duty_start"] or attendance["duty_end"]:
                availability = "Not On Duty"

            else:
                availability = "Available Today"

            item["availability"] = availability

            timetable.append(item)


        # DRIVER TRIP MANAGEMENT DATA

        today_trips = connection.execute("""
            SELECT
                trips.*,
                buses.bus_number,
                routes.starting_village,
                routes.destination_village
            FROM trips
            JOIN buses ON buses.id = trips.bus_id
            JOIN routes ON routes.id = trips.route_id
            WHERE trips.driver_id = ?
              AND trips.trip_date = ?
            ORDER BY trips.planned_departure
        """, (driver_id, today)).fetchall()

        ongoing_trips = connection.execute("""
            SELECT
                trips.*,
                buses.bus_number,
                routes.starting_village,
                routes.destination_village
            FROM trips
            JOIN buses ON buses.id = trips.bus_id
            JOIN routes ON routes.id = trips.route_id
            WHERE trips.driver_id = ?
              AND trips.status = 'In Transit'
            ORDER BY trips.id DESC
        """, (driver_id,)).fetchall()

        trip_history = connection.execute("""
            SELECT
                trips.*,
                buses.bus_number,
                routes.starting_village,
                routes.destination_village
            FROM trips
            JOIN buses ON buses.id = trips.bus_id
            JOIN routes ON routes.id = trips.route_id
            WHERE trips.driver_id = ?
              AND trips.status IN (
                  'Completed', 'Cancelled', 'Interrupted'
              )
            ORDER BY trips.trip_date DESC, trips.id DESC
            LIMIT 50
        """, (driver_id,)).fetchall()

        trip_lookup = {
            row["schedule_id"]: dict(row)
            for row in today_trips
        }

        for item in timetable:

            trip = trip_lookup.get(item["id"])

            item["trip"] = trip

            item["can_start"] = (
                item["availability"] == "Available Today"
                and not ongoing_trips
                and (
                    trip is None
                    or trip["status"] == "Scheduled"
                )
            )

        from datetime import datetime, timedelta

        trip_stop_details = {}

        for trip in ongoing_trips:

            stops = connection.execute("""
                SELECT *
                FROM trip_stops
                WHERE trip_id = ?
                ORDER BY stop_order
            """, (trip["id"],)).fetchall()

            stop_items = []
            next_found = False

            for row in stops:

                stop = dict(row)

                planned = datetime.fromisoformat(
                    f'{trip["trip_date"]}T{trip["planned_departure"]}'
                )

                stop["scheduled_time"] = (
                    planned + timedelta(
                        minutes=stop["offset_minutes"]
                    )
                ).strftime("%I:%M %p")

                stop["is_next"] = (
                    stop["status"] != "Departed"
                    and not next_found
                )

                if stop["is_next"]:
                    next_found = True

                stop_items.append(stop)

            completed = sum(
                stop["status"] == "Departed"
                for stop in stop_items
            )

            trip_stop_details[trip["id"]] = {
                "stops": stop_items,
                "completed": completed,
                "total": len(stop_items),
                "progress": (
                    round(completed * 100 / len(stop_items))
                    if stop_items else 0
                )
            }

        trip_counts = {
            "today": len(today_trips),
            "ongoing": len(ongoing_trips),
            "completed": sum(
                row["status"] == "Completed"
                for row in today_trips
            ),
            "interrupted": sum(
                row["status"] == "Interrupted"
                for row in today_trips
            )
        }

    finally:
        connection.close()

    return render_template(
        "driver_dashboard.html",
        driver=driver,
        assignments=assignments,
        attendance=attendance,
        attendance_history=attendance_history,
        complaint_buses=complaint_buses,
        complaints=complaints,
        leave_requests=leave_requests,
        timetable=timetable,
        today_day=today_day,
        today_trips=today_trips,
        ongoing_trips=ongoing_trips,
        trip_stop_details=trip_stop_details,
        trip_history=trip_history,
        trip_counts=trip_counts,
        today=today
    )


@app.route("/passenger/dashboard")
@login_required("passenger")
def passenger_dashboard():

    passenger_id = session.get("user_id")
    connection = get_database()

    try:

        passenger = connection.execute("""
            SELECT id, username
            FROM accounts
            WHERE id = ? AND role = 'passenger'
        """, (passenger_id,)).fetchone()

        if not passenger:
            session.clear()
            return redirect(url_for("home"))

        villages = connection.execute("""
            SELECT name FROM villages
            ORDER BY name
        """).fetchall()


        favourites = connection.execute("""
            SELECT
                passenger_favourites.id,
                routes.starting_village,
                routes.destination_village,
                routes.status
            FROM passenger_favourites
            JOIN routes
                ON routes.id = passenger_favourites.route_id
            WHERE passenger_favourites.passenger_id = ?
            ORDER BY passenger_favourites.id DESC
        """, (passenger_id,)).fetchall()

        travel_history = connection.execute("""
            SELECT
                passenger_travel_history.id,
                trips.trip_date,
                trips.planned_departure,
                trips.planned_arrival,
                trips.actual_departure,
                trips.actual_arrival,
                buses.bus_number,
                routes.starting_village,
                routes.destination_village
            FROM passenger_travel_history
            JOIN trips
                ON trips.id = passenger_travel_history.trip_id
            JOIN buses
                ON buses.id = trips.bus_id
            JOIN routes
                ON routes.id = trips.route_id
            WHERE passenger_travel_history.passenger_id = ?
            ORDER BY trips.trip_date DESC, trips.id DESC
        """, (passenger_id,)).fetchall()

    finally:
        connection.close()

    return render_template(
        "passenger_dashboard.html",
        passenger=passenger,
        villages=villages,
        favourites=favourites,
        travel_history=travel_history,
        today=driver_current_time().date().isoformat()
    )


# ---------------- LOGOUT ----------------

@app.route("/logout", methods=["POST"])
def logout():
    if session.get("role") == "driver":
        record_driver_logout(session.get("user_id"))

    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("home"))


# ---------------- VILLAGE AUTOCOMPLETE ----------------

@app.route("/api/villages")
def get_villages():
    query = request.args.get("q", "").strip()

    if not query:
        return jsonify([])

    connection = get_database()
    villages = connection.execute("""
        SELECT name FROM villages
        WHERE LOWER(name) LIKE LOWER(?)
        ORDER BY name LIMIT 50
    """, (query + "%",)).fetchall()
    connection.close()

    return jsonify([v["name"] for v in villages])


# ---------------- PUBLIC ROUTE SEARCH ----------------

@app.route("/api/search")
def search_buses():
    starting = request.args.get("from", "").strip()
    destination = request.args.get("to", "").strip()

    if not starting or not destination:
        return jsonify({"error": "Please enter both villages."}), 400

    if starting.lower() == destination.lower():
        return jsonify({"error": "Select two different villages."}), 400

    connection = get_database()

    try:
        routes = connection.execute("""
            WITH route_points AS (
                SELECT
                    id AS route_id,
                    starting_village AS village_name,
                    0 AS point_order
                FROM routes

                UNION ALL

                SELECT
                    route_stops.route_id,
                    villages.name,
                    route_stops.stop_order
                FROM route_stops
                JOIN villages
                    ON villages.id = route_stops.village_id

                UNION ALL

                SELECT
                    routes.id,
                    routes.destination_village,
                    COALESCE(
                        (
                            SELECT MAX(stop_order)
                            FROM route_stops
                            WHERE route_id = routes.id
                        ), 0
                    ) + 1
                FROM routes
            )

            SELECT DISTINCT
                routes.id AS route_id,
                boarding.village_name AS starting_village,
                dropping.village_name AS destination_village,
                routes.starting_village AS route_origin,
                routes.destination_village AS route_destination,
                routes.status
            FROM routes

            JOIN route_points AS boarding
                ON boarding.route_id = routes.id

            JOIN route_points AS dropping
                ON dropping.route_id = routes.id

            WHERE LOWER(boarding.village_name) = LOWER(?)
              AND LOWER(dropping.village_name) = LOWER(?)
              AND boarding.point_order < dropping.point_order

            ORDER BY routes.id
        """, (starting, destination)).fetchall()

        return jsonify([dict(route) for route in routes])

    finally:
        connection.close()




def passenger_delay_minutes(travel_date, planned_time, actual_time):

    from datetime import datetime

    if not actual_time:
        return None

    try:

        timezone = driver_current_time().tzinfo

        planned = datetime.fromisoformat(
            f"{travel_date}T{planned_time}"
        ).replace(tzinfo=timezone)

        actual = datetime.fromisoformat(actual_time)

        if actual.tzinfo is None:
            actual = actual.replace(tzinfo=timezone)

        difference = (
            actual - planned
        ).total_seconds()

        return int(difference / 60)

    except (ValueError, TypeError):
        return None


@app.route("/api/timetable")
def search_timetable():

    from datetime import date, datetime, timedelta

    starting = request.args.get("from", "").strip()
    destination = request.args.get("to", "").strip()

    now = driver_current_time()
    today = now.date()

    travel_date = request.args.get(
        "date", today.isoformat()
    )

    if not starting or not destination:
        return jsonify({
            "error": "Please enter both villages."
        }), 400

    if starting.lower() == destination.lower():
        return jsonify({
            "error": "Select two different villages."
        }), 400

    try:
        selected_date = date.fromisoformat(travel_date)
    except ValueError:
        return jsonify({
            "error": "Invalid travel date."
        }), 400

    if (
        selected_date < today
        or selected_date > today + timedelta(days=30)
    ):
        return jsonify({
            "error": "Select a date within the next 30 days."
        }), 400

    travel_date = selected_date.isoformat()
    selected_day = selected_date.strftime("%A")

    connection = get_database()

    try:

        schedules = connection.execute("""
            SELECT
                schedules.id AS schedule_id,
                schedules.departure_time,
                schedules.arrival_time,
                schedules.operating_days,
                schedules.status AS schedule_status,

                buses.bus_number,
                buses.capacity,
                buses.status AS bus_status,

                routes.id AS route_id,
                routes.starting_village,
                routes.destination_village,
                routes.status AS route_status,

                assignments.status AS assignment_status,

                trips.id AS trip_id,
                trips.status AS trip_status,
                trips.actual_departure,
                trips.actual_arrival,

                EXISTS (
                    SELECT 1
                    FROM driver_leave_requests
                    WHERE driver_id = assignments.driver_id
                      AND status = 'Approved'
                      AND ? BETWEEN from_date AND to_date
                ) AS driver_on_leave,

                EXISTS (
                    SELECT 1
                    FROM bus_complaints
                    WHERE bus_id = buses.id
                      AND (
                          (priority = 'Critical'
                           AND status != 'Resolved')
                          OR status = 'Under Repair'
                      )
                ) AS unsafe_bus,

                EXISTS (
                    SELECT 1
                    FROM driver_attendance
                    WHERE driver_id = assignments.driver_id
                      AND attendance_date = ?
                      AND status IN (
                          'Absent', 'On Leave', 'Weekly Off'
                      )
                ) AS driver_unavailable

            FROM schedules

            JOIN assignments
                ON assignments.id = schedules.assignment_id

            JOIN buses
                ON buses.id = assignments.bus_id

            JOIN routes
                ON routes.id = assignments.route_id

            JOIN accounts
                ON accounts.id = assignments.driver_id

            LEFT JOIN trips
                ON trips.schedule_id = schedules.id
               AND trips.trip_date = ?

            WHERE accounts.role = 'driver'
              AND (
                  LOWER(routes.starting_village) = LOWER(?)
                  OR EXISTS (
                      SELECT 1
                      FROM route_stops
                      JOIN villages
                          ON villages.id = route_stops.village_id
                      WHERE route_stops.route_id = routes.id
                        AND LOWER(villages.name) = LOWER(?)
                  )
              )
              AND (
                  LOWER(routes.destination_village) = LOWER(?)
                  OR EXISTS (
                      SELECT 1
                      FROM route_stops
                      JOIN villages
                          ON villages.id = route_stops.village_id
                      WHERE route_stops.route_id = routes.id
                        AND LOWER(villages.name) = LOWER(?)
                  )
              )

            ORDER BY schedules.departure_time

        """, (
            travel_date,
            travel_date,
            travel_date,
            starting,
            starting,
            destination,
            destination
        )).fetchall()

        results = []
        route_cache = {}

        for row in schedules:

            item = dict(row)

            if (
                selected_day not in
                item["operating_days"].split(",")
                and not item["trip_id"]
            ):
                continue

            route_id = item["route_id"]

            if route_id not in route_cache:
                route_cache[route_id] = connection.execute("""
                    SELECT
                        villages.name,
                        route_stops.offset_minutes
                    FROM route_stops
                    JOIN villages
                        ON villages.id = route_stops.village_id
                    WHERE route_stops.route_id = ?
                    ORDER BY route_stops.stop_order
                """, (route_id,)).fetchall()

            try:
                origin_time = datetime.fromisoformat(
                    f'{travel_date}T{item["departure_time"]}'
                )

                terminal_time = datetime.fromisoformat(
                    f'{travel_date}T{item["arrival_time"]}'
                )

            except (ValueError, TypeError):
                continue

            duration = int(
                (terminal_time - origin_time).total_seconds() / 60
            )

            if duration <= 0:
                continue

            points = [{
                "name": item["starting_village"],
                "offset": 0
            }]

            valid_stops = True
            previous_offset = 0

            for stop in route_cache[route_id]:

                offset = stop["offset_minutes"]

                if offset <= previous_offset or offset >= duration:
                    valid_stops = False
                    break

                points.append({
                    "name": stop["name"],
                    "offset": offset
                })

                previous_offset = offset

            if not valid_stops:
                # Preserve direct endpoint searches.
                points = points[:1]

            points.append({
                "name": item["destination_village"],
                "offset": duration
            })

            boarding_index = next(
                (
                    index for index, point in enumerate(points)
                    if point["name"].lower() == starting.lower()
                ),
                None
            )

            dropping_index = next(
                (
                    index for index, point in enumerate(points)
                    if point["name"].lower() == destination.lower()
                ),
                None
            )

            if (
                boarding_index is None
                or dropping_index is None
                or boarding_index >= dropping_index
            ):
                continue

            boarding = points[boarding_index]
            dropping = points[dropping_index]

            boarding_time = origin_time + timedelta(
                minutes=boarding["offset"]
            )

            dropping_time = origin_time + timedelta(
                minutes=dropping["offset"]
            )

            journey_duration = (
                dropping["offset"] - boarding["offset"]
            )

            boarding_at_origin = boarding_index == 0

            dropping_at_terminal = (
                dropping_index == len(points) - 1
            )

            trip_status = item["trip_status"]

            if trip_status == "Cancelled":
                status = "Cancelled"

            elif trip_status == "Completed":
                status = "Completed"

            elif trip_status == "Interrupted":
                status = "Service Interrupted"

            elif trip_status == "In Transit":

                if (
                    item["unsafe_bus"]
                    or item["bus_status"] != "Active"
                ):
                    status = "In Transit - Service Alert"
                else:
                    status = "In Transit"

            elif item["schedule_status"] == "Cancelled":
                status = "Cancelled"

            elif item["schedule_status"] != "Active":
                status = "Service Unavailable"

            elif item["unsafe_bus"]:
                status = "Service Unavailable"

            elif item["bus_status"] != "Active":
                status = "Bus Unavailable"

            elif item["assignment_status"] != "Active":
                status = "Service Unavailable"

            elif item["route_status"] != "Active":
                status = "Route Unavailable"

            elif (
                item["driver_on_leave"]
                or item["driver_unavailable"]
            ):
                status = "Service Unavailable"

            elif (
                selected_date == today
                and now.strftime("%H:%M")
                >= item["arrival_time"]
            ):
                status = "Departure Not Recorded"

            elif (
                selected_date == today
                and now.strftime("%H:%M")
                >= item["departure_time"]
            ):
                status = "Awaiting Departure"

            else:
                status = "Scheduled"

            recorded_stops = []

            if item["trip_id"]:
                recorded_stops = [
                    dict(row)
                    for row in connection.execute("""
                        SELECT
                            village_name,
                            stop_order,
                            offset_minutes,
                            status,
                            actual_arrival,
                            actual_departure
                        FROM trip_stops
                        WHERE trip_id = ?
                        ORDER BY stop_order
                    """, (item["trip_id"],)).fetchall()
                ]

            boarding_record = next(
                (
                    stop for stop in recorded_stops
                    if stop["village_name"].lower()
                    == boarding["name"].lower()
                    and stop["offset_minutes"] == boarding["offset"]
                ),
                None
            )

            dropping_record = next(
                (
                    stop for stop in recorded_stops
                    if stop["village_name"].lower()
                    == dropping["name"].lower()
                    and stop["offset_minutes"] == dropping["offset"]
                ),
                None
            )

            next_stop = next(
                (
                    stop for stop in recorded_stops
                    if stop["status"] != "Departed"
                ),
                None
            )

            boarding_status = status

            if status == "In Transit":

                if boarding_at_origin:
                    boarding_status = "Departed"

                elif not boarding_record:
                    boarding_status = "Stop update unavailable"

                elif boarding_record["status"] == "Departed":
                    boarding_status = "Departed"

                elif boarding_record["status"] == "Arrived":
                    boarding_status = "At Your Stop"

                elif boarding_record == next_stop:
                    boarding_status = "Your Village Is Next"

                else:
                    boarding_status = "Upcoming Stop"

            actual_boarding = (
                item["actual_departure"]
                if boarding_at_origin
                else (
                    boarding_record["actual_departure"]
                    if boarding_record else None
                )
            )

            actual_dropping = (
                item["actual_arrival"]
                if dropping_at_terminal
                else (
                    dropping_record["actual_arrival"]
                    if dropping_record else None
                )
            )

            results.append({
                "boarding_status": boarding_status,

                "boarding_actual_arrival": (
                    boarding_record["actual_arrival"]
                    if boarding_record else None
                ),

                "recorded_stops": recorded_stops,

                "next_stop": (
                    next_stop["village_name"]
                    if next_stop and trip_status == "In Transit"
                    else None
                ),

                "completed_stops": sum(
                    stop["status"] == "Departed"
                    for stop in recorded_stops
                ),

                "total_stops": len(recorded_stops),

                "stop_update_source": "Driver recorded",

                "schedule_id": item["schedule_id"],
                "trip_id": item["trip_id"],
                "bus_number": item["bus_number"],
                "capacity": item["capacity"],
                "route_id": route_id,
                "starting_village": boarding["name"],
                "destination_village": dropping["name"],

                "route_origin": item["starting_village"],
                "route_destination": item["destination_village"],

                "departure_time": boarding_time.strftime("%H:%M"),
                "arrival_time": dropping_time.strftime("%H:%M"),

                "route_departure_time": item["departure_time"],
                "route_arrival_time": item["arrival_time"],

                "journey_duration_minutes": journey_duration,

                "intermediate_journey": not (
                    boarding_at_origin and dropping_at_terminal
                ),

                "actual_departure": actual_boarding,
                "actual_arrival": actual_dropping,

                "route_stops": points,
                "stop_timings_valid": valid_stops,
                "travel_date": travel_date,
                "status": status,

                "departure_delay_minutes":
                    passenger_delay_minutes(
                        travel_date,
                        boarding_time.strftime("%H:%M"),
                        actual_boarding
                    ) if actual_boarding else None,

                "arrival_delay_minutes":
                    passenger_delay_minutes(
                        travel_date,
                        dropping_time.strftime("%H:%M"),
                        actual_dropping
                    ) if actual_dropping else None,

                "waiting_minutes": (
                    passenger_delay_minutes(
                        travel_date,
                        item["departure_time"],
                        now.isoformat()
                    )
                    if (
                        status == "Awaiting Departure"
                        and boarding_at_origin
                    )
                    else None
                ),

                "last_updated":
                    now.isoformat(timespec="seconds")
            })

        results.sort(
            key=lambda item: item["departure_time"]
        )

        return jsonify(results)

    finally:
        connection.close()



@app.route("/passenger/manage", methods=["POST"])
@login_required("passenger")
def passenger_manage():

    passenger_id = session.get("user_id")
    action = request.form.get("action", "")

    connection = get_database()

    try:

        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")

        passenger = connection.execute("""
            SELECT id FROM accounts
            WHERE id = ? AND role = 'passenger'
        """, (passenger_id,)).fetchone()

        if not passenger:
            raise ValueError("Passenger account not found.")

        if action == "save_favourite":

            schedule_id = request.form.get(
                "schedule_id", type=int
            )

            route = connection.execute("""
                SELECT routes.id
                FROM schedules
                JOIN assignments
                    ON assignments.id = schedules.assignment_id
                JOIN routes
                    ON routes.id = assignments.route_id
                WHERE schedules.id = ?
            """, (schedule_id,)).fetchone()

            if not route:
                raise ValueError("Route not found.")

            connection.execute("""
                INSERT OR IGNORE INTO passenger_favourites
                    (passenger_id, route_id)
                VALUES (?, ?)
            """, (passenger_id, route["id"]))

            message = "Favourite route saved."

        elif action == "remove_favourite":

            favourite_id = request.form.get(
                "favourite_id", type=int
            )

            connection.execute("""
                DELETE FROM passenger_favourites
                WHERE id = ? AND passenger_id = ?
            """, (favourite_id, passenger_id))

            message = "Favourite route removed."

        elif action == "record_journey":

            trip_id = request.form.get(
                "trip_id", type=int
            )

            trip = connection.execute("""
                SELECT id FROM trips
                WHERE id = ?
                  AND status = 'Completed'
                  AND actual_arrival IS NOT NULL
            """, (trip_id,)).fetchone()

            if not trip:
                raise ValueError(
                    "Only completed journeys can be recorded."
                )

            connection.execute("""
                INSERT OR IGNORE
                INTO passenger_travel_history
                    (passenger_id, trip_id)
                VALUES (?, ?)
            """, (passenger_id, trip_id))

            message = "Journey added to your travel history."

        elif action == "remove_journey":

            history_id = request.form.get(
                "history_id", type=int
            )

            connection.execute("""
                DELETE FROM passenger_travel_history
                WHERE id = ? AND passenger_id = ?
            """, (history_id, passenger_id))

            message = "Journey removed from your history."

        else:
            raise ValueError("Unknown passenger action.")

        connection.commit()
        flash(message, "success")

    except ValueError as error:

        connection.rollback()
        flash(str(error), "error")

    except sqlite3.Error:

        connection.rollback()
        flash("Unable to save your changes.", "error")

    finally:

        connection.close()

    return redirect(url_for("passenger_dashboard"))



@app.route("/api/passenger/notifications")
@login_required("passenger")
def passenger_notifications():

    from datetime import timedelta

    passenger_id = session.get("user_id")

    now = driver_current_time()
    today = now.date()
    end_date = today + timedelta(days=7)

    connection = get_database()

    try:

        passenger = connection.execute("""
            SELECT id FROM accounts
            WHERE id = ? AND role = 'passenger'
        """, (passenger_id,)).fetchone()

        if not passenger:
            return jsonify({
                "error": "Passenger account not found."
            }), 403

        favourites = connection.execute("""
            SELECT
                routes.starting_village,
                routes.destination_village
            FROM passenger_favourites
            JOIN routes
                ON routes.id = passenger_favourites.route_id
            WHERE passenger_favourites.passenger_id = ?
        """, (passenger_id,)).fetchall()

        notifications = []

        for route in favourites:

            for offset in range(8):

                selected_date = today + timedelta(days=offset)

                params = {
                    "from": route["starting_village"],
                    "to": route["destination_village"],
                    "date": selected_date.isoformat()
                }

                with app.test_request_context(
                    "/api/timetable",
                    query_string=params
                ):

                    response = search_timetable()
                    buses = response.get_json()

                if not isinstance(buses, list):
                    continue

                for bus in buses:

                    title = None
                    message = None
                    level = "info"

                    status = bus["status"]

                    if status == "Cancelled":

                        title = "Journey Cancelled"
                        message = "This scheduled journey has been cancelled."
                        level = "danger"

                    elif status in (
                        "Service Unavailable",
                        "Bus Unavailable",
                        "Route Unavailable"
                    ):

                        title = "Service Unavailable"
                        message = "This service is currently unavailable."
                        level = "warning"

                    elif status == "Service Interrupted":

                        title = "Journey Interrupted"
                        message = "This journey has been interrupted."
                        level = "danger"

                    elif status == "In Transit - Service Alert":

                        title = "Service Alert"
                        message = "An operational restriction has been reported."
                        level = "danger"

                    elif status == "Departure Not Recorded":

                        title = "Departure Not Recorded"
                        message = "The planned arrival time has passed without a recorded departure."
                        level = "warning"

                    elif (
                        status == "Awaiting Departure"
                        and (bus.get("waiting_minutes") or 0) >= 5
                    ):

                        title = "Departure Pending"

                        message = (
                            "Departure has not been recorded for "
                            + str(bus["waiting_minutes"])
                            + " minutes."
                        )

                        level = "warning"

                    elif (
                        bus.get("arrival_delay_minutes") or 0
                    ) >= 5:

                        title = "Delayed Arrival"

                        message = (
                            "The bus arrived "
                            + str(bus["arrival_delay_minutes"])
                            + " minutes late."
                        )

                        level = "warning"

                    elif (
                        bus.get("departure_delay_minutes") or 0
                    ) >= 5:

                        title = "Delayed Departure"

                        message = (
                            "The bus departed "
                            + str(bus["departure_delay_minutes"])
                            + " minutes late."
                        )

                        level = "warning"

                    elif (
                        status == "Scheduled"
                        and bus["trip_id"]
                    ):

                        restored = connection.execute("""
                            SELECT id FROM trips
                            WHERE id = ?
                              AND status = 'Scheduled'
                              AND remarks LIKE 'Restored:%'
                        """, (bus["trip_id"],)).fetchone()

                        if restored:

                            title = "Journey Restored"

                            message = (
                                "A previously cancelled journey "
                                "has been restored."
                            )

                            level = "success"

                    if title:

                        notifications.append({
                            "title": title,
                            "message": message,
                            "level": level,
                            "bus_number": bus["bus_number"],
                            "starting_village":
                                bus["starting_village"],
                            "destination_village":
                                bus["destination_village"],
                            "travel_date": bus["travel_date"],
                            "departure_time":
                                bus["departure_time"],
                            "status": status
                        })

        notifications.sort(
            key=lambda item: (
                item["travel_date"],
                item["departure_time"]
            )
        )

        response = jsonify({
            "notifications": notifications,
            "favourite_count": len(favourites),
            "last_updated": now.isoformat(
                timespec="seconds"
            )
        })

        response.headers["Cache-Control"] = "no-store"

        return response

    finally:

        connection.close()



@app.route("/api/driver/location", methods=["POST"])
@login_required("driver")
def update_driver_location():

    import math

    driver_id = session.get("user_id")
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "error": "Invalid location data."
        }), 400

    try:

        trip_id = int(data["trip_id"])

        latitude = float(data["latitude"])
        longitude = float(data["longitude"])
        accuracy = float(data["accuracy"])

        if not all(math.isfinite(value) for value in (
            latitude, longitude, accuracy
        )):
            raise ValueError()

        if not -90 <= latitude <= 90:
            raise ValueError()

        if not -180 <= longitude <= 180:
            raise ValueError()

        if not 0 <= accuracy <= 5000:
            raise ValueError()

        speed = data.get("speed")
        heading = data.get("heading")

        if speed is not None:

            speed = float(speed)

            if not math.isfinite(speed) or speed < 0:
                speed = None

        if heading is not None:

            heading = float(heading)

            if (
                not math.isfinite(heading)
                or not 0 <= heading < 360
            ):
                heading = None

    except (ValueError, TypeError, KeyError, OverflowError):

        return jsonify({
            "error": "Invalid GPS coordinates."
        }), 400

    connection = get_database()

    try:

        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")

        trip = connection.execute("""
            SELECT trips.id
            FROM trips
            JOIN accounts
                ON accounts.id = trips.driver_id
            WHERE trips.id = ?
              AND trips.driver_id = ?
              AND trips.status = 'In Transit'
              AND accounts.role = 'driver'
        """, (trip_id, driver_id)).fetchone()

        if not trip:

            connection.rollback()

            return jsonify({
                "error": "No authorised active journey."
            }), 403

        now = driver_current_time()

        previous = connection.execute("""
            SELECT updated_at, sharing
            FROM bus_locations
            WHERE trip_id = ?
        """, (trip_id,)).fetchone()

        if previous and previous["sharing"]:

            from datetime import datetime

            last_update = datetime.fromisoformat(
                previous["updated_at"]
            )

            if (now - last_update).total_seconds() < 5:

                connection.rollback()

                return jsonify({
                    "error": "Location updates are too frequent."
                }), 429

        connection.execute("""
            INSERT INTO bus_locations (
                trip_id,
                latitude,
                longitude,
                accuracy,
                speed,
                heading,
                sharing,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)

            ON CONFLICT(trip_id) DO UPDATE SET
                latitude = excluded.latitude,
                longitude = excluded.longitude,
                accuracy = excluded.accuracy,
                speed = excluded.speed,
                heading = excluded.heading,
                sharing = 1,
                updated_at = excluded.updated_at

        """, (
            trip_id,
            latitude,
            longitude,
            accuracy,
            speed,
            heading,
            now.isoformat(timespec="seconds")
        ))

        connection.commit()

        return jsonify({
            "success": True,
            "updated_at": now.isoformat(
                timespec="seconds"
            )
        })

    except sqlite3.Error:

        connection.rollback()

        return jsonify({
            "error": "Unable to save GPS location."
        }), 500

    finally:

        connection.close()


@app.route("/api/driver/location/stop", methods=["POST"])
@login_required("driver")
def stop_driver_location():

    data = request.get_json(silent=True) or {}

    try:
        trip_id = int(data.get("trip_id"))
    except (ValueError, TypeError, OverflowError):
        return jsonify({
            "error": "Invalid trip."
        }), 400

    connection = get_database()

    try:

        trip = connection.execute("""
            SELECT trips.id
            FROM trips
            JOIN accounts
                ON accounts.id = trips.driver_id
            WHERE trips.id = ?
              AND trips.driver_id = ?
              AND accounts.role = 'driver'
        """, (
            trip_id,
            session.get("user_id")
        )).fetchone()

        if not trip:

            return jsonify({
                "error": "Unauthorised journey."
            }), 403

        connection.execute("""
            UPDATE bus_locations
            SET sharing = 0
            WHERE trip_id = ?
        """, (trip_id,))

        connection.commit()

        return jsonify({"success": True})

    except sqlite3.Error:

        connection.rollback()

        return jsonify({
            "error": "Unable to stop location sharing."
        }), 500

    finally:

        connection.close()



@app.route("/api/tracking/<int:trip_id>")
def public_bus_location(trip_id):

    from datetime import datetime

    connection = get_database()

    try:

        trip = connection.execute("""
            SELECT
                trips.id,
                trips.status,
                buses.bus_number,
                routes.starting_village,
                routes.destination_village,
                bus_locations.latitude,
                bus_locations.longitude,
                bus_locations.accuracy,
                bus_locations.speed,
                bus_locations.heading,
                bus_locations.sharing,
                bus_locations.updated_at
            FROM trips

            JOIN buses
                ON buses.id = trips.bus_id

            JOIN routes
                ON routes.id = trips.route_id

            LEFT JOIN bus_locations
                ON bus_locations.trip_id = trips.id

            WHERE trips.id = ?
        """, (trip_id,)).fetchone()

        if not trip:

            return jsonify({
                "error": "Journey not found."
            }), 404

        result = {
            "trip_id": trip["id"],
            "bus_number": trip["bus_number"],
            "starting_village": trip["starting_village"],
            "destination_village": trip["destination_village"],
            "trip_status": trip["status"],
            "location_available": False
        }

        if trip["status"] != "In Transit":

            result["tracking_status"] = "Journey Not Active"

        elif not trip["updated_at"]:

            result["tracking_status"] = "Waiting for Location"

        elif not trip["sharing"]:

            result["tracking_status"] = "Tracking Unavailable"

        else:

            now = driver_current_time()

            last_update = datetime.fromisoformat(
                trip["updated_at"]
            )

            if last_update.tzinfo is None:
                last_update = last_update.replace(
                    tzinfo=now.tzinfo
                )

            age = max(
                0,
                int((now - last_update).total_seconds())
            )

            result["age_seconds"] = age

            if age > 60:

                result["tracking_status"] = "Location Outdated"

            else:

                result.update({
                    "tracking_status": "Live Location",
                    "location_available": True,
                    "latitude": trip["latitude"],
                    "longitude": trip["longitude"],
                    "accuracy": trip["accuracy"],
                    "heading": trip["heading"],
                    "speed_kmh": (
                        round(trip["speed"] * 3.6, 1)
                        if trip["speed"] is not None
                        else None
                    ),
                    "updated_at": trip["updated_at"]
                })

        response = jsonify(result)

        response.headers["Cache-Control"] = "no-store"

        return response

    finally:

        connection.close()



@app.route("/api/admin/live-fleet")
@login_required("admin")
def admin_live_fleet():

    from datetime import datetime

    now = driver_current_time()

    connection = get_database()

    try:

        admin = connection.execute("""
            SELECT id FROM admins WHERE id = ?
        """, (session.get("user_id"),)).fetchone()

        if not admin:
            return jsonify({
                "error": "Unauthorised account."
            }), 403

        rows = connection.execute("""
            SELECT
                trips.id AS trip_id,
                trips.trip_date,
                trips.planned_departure,
                trips.planned_arrival,
                trips.actual_departure,

                buses.bus_number,
                buses.status AS bus_status,

                accounts.username AS driver_name,

                routes.starting_village,
                routes.destination_village,

                bus_locations.latitude,
                bus_locations.longitude,
                bus_locations.accuracy,
                bus_locations.speed,
                bus_locations.heading,
                bus_locations.sharing,
                bus_locations.updated_at

            FROM trips

            JOIN buses
                ON buses.id = trips.bus_id

            JOIN accounts
                ON accounts.id = trips.driver_id

            JOIN routes
                ON routes.id = trips.route_id

            LEFT JOIN bus_locations
                ON bus_locations.trip_id = trips.id

            WHERE trips.status = 'In Transit'

            ORDER BY buses.bus_number

        """).fetchall()

        fleet = []

        counts = {
            "ongoing": len(rows),
            "live": 0,
            "outdated": 0,
            "unavailable": 0
        }

        for row in rows:

            item = dict(row)

            bus = {
                "trip_id": item["trip_id"],
                "bus_number": item["bus_number"],
                "driver_name": item["driver_name"],
                "starting_village": item["starting_village"],
                "destination_village": item["destination_village"],
                "bus_status": item["bus_status"],
                "trip_date": item["trip_date"],
                "planned_departure": item["planned_departure"],
                "planned_arrival": item["planned_arrival"],
                "actual_departure": item["actual_departure"],
                "location_available": False
            }

            if not item["updated_at"]:

                status = "Waiting for Location"
                counts["unavailable"] += 1

            elif not item["sharing"]:

                status = "Sharing Stopped"
                counts["unavailable"] += 1

            else:

                try:

                    last_update = datetime.fromisoformat(
                        item["updated_at"]
                    )

                    if last_update.tzinfo is None:

                        last_update = last_update.replace(
                            tzinfo=now.tzinfo
                        )

                    age = (
                        now - last_update
                    ).total_seconds()

                except (ValueError, TypeError):

                    age = 999999

                if age > 60 or age < 0:

                    status = "Location Outdated"
                    counts["outdated"] += 1

                else:

                    status = "Live Location"
                    counts["live"] += 1

                    bus.update({
                        "location_available": True,
                        "latitude": item["latitude"],
                        "longitude": item["longitude"],
                        "accuracy": item["accuracy"],
                        "heading": item["heading"],
                        "speed_kmh": (
                            round(item["speed"] * 3.6, 1)
                            if item["speed"] is not None
                            else None
                        ),
                        "updated_at": item["updated_at"],
                        "age_seconds": int(age)
                    })

            bus["tracking_status"] = status

            fleet.append(bus)

        response = jsonify({
            "fleet": fleet,
            "counts": counts,
            "last_updated": now.isoformat(
                timespec="seconds"
            )
        })

        response.headers["Cache-Control"] = "no-store"

        return response

    finally:

        connection.close()


# ---------------- START APPLICATION ----------------

# Initialize database when the application starts
create_database()

if __name__ == "__main__":
    print("RuralBusConnect database is ready!")
    app.run(debug=False)
