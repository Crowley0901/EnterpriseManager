"""Password verification and opaque, revocable, database-backed sessions."""
import hashlib
import hmac
import secrets
import time

ITERATIONS = 600_000
SESSION_SECONDS = 8 * 60 * 60

def hash_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt}${digest.hex()}"

def verify_password(password, encoded):
    try:
        scheme, count, salt, expected = encoded.split("$")
        if scheme != "pbkdf2_sha256" or int(count) != ITERATIONS:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(count))
        return hmac.compare_digest(actual.hex(), expected)
    except (ValueError, TypeError):
        return False

def digest_token(token):
    return hashlib.sha256(token.encode()).hexdigest()

def issue_session(conn, user_id):
    token = secrets.token_urlsafe(32)
    current = int(time.time())
    conn.execute("DELETE FROM sessions WHERE expires_at<=?", (current,))
    conn.execute("INSERT INTO sessions VALUES(?,?,?)", (digest_token(token), user_id, current + SESSION_SECONDS))
    return token

def current_user(conn, token):
    if not token:
        return None
    row = conn.execute("""SELECT u.id,u.username,u.role,u.branch_id FROM sessions s
        JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>? AND u.active=1""",
        (digest_token(token), int(time.time()))).fetchone()
    return dict(row) if row else None
