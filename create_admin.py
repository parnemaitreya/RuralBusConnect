
import sqlite3
import getpass
import os

from werkzeug.security import generate_password_hash

DATABASE = os.path.join(
    os.path.dirname(__file__),
    "ruralbus.db"
)


def create_admin():
    print("\nRuralBusConnect - Admin Account Setup")
    print("--------------------------------------")

    username = input("Choose admin username: ").strip()

    if not username:
        print("Username cannot be empty.")
        return

    password = getpass.getpass("Choose admin password: ")
    confirm_password = getpass.getpass("Confirm admin password: ")

    if len(password) < 12:
        print("Password must contain at least 12 characters.")
        return

    if password != confirm_password:
        print("Passwords do not match.")
        return

    password_hash = generate_password_hash(password)

    connection = sqlite3.connect(DATABASE)

    connection.execute("""
        CREATE TABLE IF NOT EXISTS admins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL
        )
    """)

    try:
        connection.execute("""
            INSERT INTO admins (username, password_hash)
            VALUES (?, ?)
        """, (username, password_hash))

        connection.commit()
        print("\nAdmin account created successfully!")

    except sqlite3.IntegrityError:
        print("\nThis username already exists.")

    finally:
        connection.close()


if __name__ == "__main__":
    create_admin()

