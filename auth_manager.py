import hashlib
import os
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "filebundler_users.db"


class AuthManager:
    """Lightweight local SQLite authentication with salted SHA-256 password hashing."""

    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    email TEXT UNIQUE NOT NULL,
                    salt TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.commit()

    def _hash_password(self, password: str, salt: str) -> str:
        return hashlib.sha256((salt + password).encode("utf-8")).hexdigest()

    def register_user(self, full_name: str, email: str, password: str) -> tuple[bool, str]:
        full_name = full_name.strip()
        email = email.strip().lower()

        if not full_name or not email or not password:
            return False, "All fields are required."
        if "@" not in email or "." not in email:
            return False, "Please enter a valid email address."
        if len(password) < 6:
            return False, "Password must be at least 6 characters long."

        salt = os.urandom(16).hex()
        pwd_hash = self._hash_password(password, salt)

        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    "INSERT INTO users (full_name, email, salt, password_hash) VALUES (?, ?, ?, ?)",
                    (full_name, email, salt, pwd_hash)
                )
                conn.commit()
            return True, "Account created successfully!"
        except sqlite3.IntegrityError:
            return False, "An account with this email already exists."
        except Exception as e:
            return False, f"Database error: {e}"

    def login_user(self, email: str, password: str) -> tuple[bool, str, dict | None]:
        email = email.strip().lower()
        if not email or not password:
            return False, "Please enter both email and password.", None

        try:
            with sqlite3.connect(self.db_path) as conn:
                row = conn.execute(
                    "SELECT id, full_name, email, salt, password_hash FROM users WHERE email = ?",
                    (email,)
                ).fetchone()

            if not row:
                return False, "No account found with that email.", None

            user_id, full_name, user_email, salt, stored_hash = row
            if self._hash_password(password, salt) == stored_hash:
                return True, "Login successful!", {
                    "id": user_id,
                    "full_name": full_name,
                    "email": user_email
                }
            return False, "Incorrect password.", None
        except Exception as e:
            return False, f"Database error: {e}", None