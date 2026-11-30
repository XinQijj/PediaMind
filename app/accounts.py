"""Accounts, login sessions and per-family data folders (PediaMind as a website).

Each account is one family and has its own folder data_dir/accounts/<id>/ with its own SQLite database,
uploaded record photos and mail outbox. A family can therefore never read another family's data, even
if some query forgets a filter. Login data is kept apart in data_dir/auth.sqlite3:
  * passwords: scrypt (stdlib hashlib) with a random salt, never stored in clear;
  * sessions: random 256-bit tokens in an HttpOnly cookie; only their SHA-256 is stored;
  * the only limit: 8 wrong passwords for one user name lock that name for 15 minutes (password guessing).

Requests run with the logged-in account in a context variable (set by the middleware in main.py);
storage.db() and the upload/outbox paths read it. Outside a request (CLI, scheduled jobs) code calls
use(account); with no account set, the legacy single-user folder data_dir/ is used.

Admin command line (run on the server; passwords are typed, never passed as arguments):
  python -m app.accounts list
  python -m app.accounts create NAME [--admin] [--no-demo]
  python -m app.accounts passwd NAME
  python -m app.accounts promote NAME | demote NAME | disable NAME | enable NAME
"""
import contextvars
import getpass
import hashlib
import hmac
import re
import secrets
import shutil
import sqlite3
import sys
import threading
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .config import settings
from . import clock

_current: contextvars.ContextVar = contextvars.ContextVar("pediamind_account", default=None)
_LOCK = threading.Lock()
_READY = set()                    # workspaces whose schema was checked in this process
_INIT = False

USERNAME_RE = re.compile(r"^[\w.@\-]{2,32}$")           # \w also covers Chinese characters
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 5}                  # OWASP minimum set; ~0.1 s, 16 MB

AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  pw_hash TEXT NOT NULL,
  is_admin INTEGER NOT NULL DEFAULT 0,
  disabled INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  last_login_at TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  user_agent TEXT
);
"""


class AuthError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Account:
    id: int
    username: str
    is_admin: bool = False

    @property
    def folder(self) -> Path:
        return settings.data_dir / "accounts" / str(self.id)

    def public(self) -> dict:
        return {"id": self.id, "username": self.username, "is_admin": self.is_admin}


def _now() -> str:
    return clock.now().strftime("%Y-%m-%d %H:%M:%S")


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ------------------------------------------------------------------ auth database
@contextmanager
def _db():
    _ensure_init()
    con = sqlite3.connect(settings.data_dir / "auth.sqlite3", timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def _ensure_init() -> None:
    global _INIT
    if _INIT:
        return
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(settings.data_dir / "auth.sqlite3", timeout=30)
    try:
        con.executescript(AUTH_SCHEMA)
        con.execute("DELETE FROM sessions WHERE expires_at < ?", (_now(),))
        con.commit()
    finally:
        con.close()
    _INIT = True


def init() -> None:
    _ensure_init()


# ------------------------------------------------------------------ current account + its folders
def current():
    return _current.get()


def folder() -> Path:
    a = _current.get()
    return a.folder if a else settings.data_dir


def db_path() -> Path:
    return folder() / "pediamind.sqlite3"


def upload_dir() -> Path:
    d = folder() / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def outbox_dir() -> Path:
    d = folder() / "outbox"
    d.mkdir(parents=True, exist_ok=True)
    return d


def activate(account: Account):
    """Make `account` current for this request/task; returns a token for deactivate()."""
    token = _current.set(account)
    ensure_workspace()
    return token


def deactivate(token) -> None:
    _current.reset(token)


@contextmanager
def use(account):
    token = _current.set(account)
    try:
        if account is not None:
            ensure_workspace()
        yield account
    finally:
        _current.reset(token)


def ensure_workspace() -> None:
    """Create the current account's folder and tables (once per process)."""
    f = folder()
    if f in _READY:
        return
    f.mkdir(parents=True, exist_ok=True)
    from . import storage                                  # late import: storage imports this module
    storage.init_db(seed_demo=False)
    _READY.add(f)


# ------------------------------------------------------------------ passwords
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, maxmem=64 * 1024 * 1024, dklen=32, **SCRYPT)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${salt.hex()}${h.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, h = stored.split("$")
        if algo != "scrypt":
            return False
        calc = hashlib.scrypt((password or "").encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                              maxmem=64 * 1024 * 1024, dklen=len(h) // 2)
        return hmac.compare_digest(calc.hex(), h)
    except (ValueError, TypeError):
        return False


_DUMMY = []


def _dummy_hash() -> str:                                  # equal timing for unknown user names
    if not _DUMMY:
        _DUMMY.append(hash_password(secrets.token_hex(8)))
    return _DUMMY[0]


def _validate(username: str, password: str) -> str:
    username = (username or "").strip()
    if not USERNAME_RE.match(username):
        raise AuthError("用户名 2–32 个字符，可以用中文、字母、数字和 . _ - @")
    if not 8 <= len(password or "") <= 128:
        raise AuthError("密码至少 8 位")
    return username


# ------------------------------------------------------------------ simple in-memory rate limits
_EVENTS = defaultdict(deque)


def _count(key: str, window: int) -> int:
    q, now = _EVENTS[key], time.time()
    while q and now - q[0] > window:
        q.popleft()
    return len(q)


def _hit(key: str) -> None:
    _EVENTS[key].append(time.time())


# ------------------------------------------------------------------ sign up / log in / sessions
def _new_session(account_id: int, user_agent: str = "") -> str:
    token = secrets.token_urlsafe(32)
    expires = (clock.now() + timedelta(days=settings.session_days)).strftime("%Y-%m-%d %H:%M:%S")
    with _db() as con:
        con.execute("INSERT INTO sessions(token_hash, account_id, created_at, expires_at, user_agent) VALUES(?,?,?,?,?)",
                    (_sha(token), account_id, _now(), expires, (user_agent or "")[:200]))
        con.execute("UPDATE accounts SET last_login_at=? WHERE id=?", (_now(), account_id))
    return token


def signup_info() -> dict:
    with _db() as con:
        n = con.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    mode = settings.signup_mode if settings.signup_mode in ("invite", "open", "closed") else "invite"
    if mode == "invite" and not settings.invite_code:
        mode = "closed"
    return {"mode": mode, "has_accounts": n > 0,
            "legacy_data": n == 0 and (settings.data_dir / "pediamind.sqlite3").is_file()}


def create_account(username: str, password: str, is_admin: bool = None, demo: bool = True):
    """Create an account and its workspace. The first account becomes admin and adopts local data."""
    username = _validate(username, password)
    pw_hash = hash_password(password)
    with _LOCK:
        with _db() as con:
            n = con.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
            if con.execute("SELECT 1 FROM accounts WHERE username=?", (username,)).fetchone():
                raise AuthError("这个用户名已被注册", 409)
            first = n == 0
            admin = first if is_admin is None else bool(is_admin)
            cur = con.execute("INSERT INTO accounts(username, pw_hash, is_admin, created_at) VALUES(?,?,?,?)",
                              (username, pw_hash, int(admin), _now()))
            acct = Account(cur.lastrowid, username, admin)
        adopted = _adopt_legacy(acct) if first else False
    from . import storage
    with use(acct):
        if demo and not adopted:
            storage.init_db(seed_demo=True)
        storage.audit(username, "account.create", username, {"admin": admin, "adopted_local_data": adopted},
                      confirmed=True)
    return acct, adopted


def register(username: str, password: str, invite_code: str = "", demo: bool = True, ip: str = "",
             user_agent: str = ""):
    info = signup_info()
    if info["mode"] == "closed":
        raise AuthError("本站暂不开放注册，请联系管理员开通账号", 403)
    if info["mode"] == "invite" and not hmac.compare_digest((invite_code or "").strip().encode(),
                                                            settings.invite_code.encode()):
        raise AuthError("邀请码不对", 403)
    acct, adopted = create_account(username, password, None, demo)
    return acct, adopted, _new_session(acct.id, user_agent)


def login(username: str, password: str, ip: str = "", user_agent: str = ""):
    name = (username or "").strip()
    ukey = f"fail:u:{name.lower()}"
    if _count(ukey, 900) >= 8:
        raise AuthError("这个用户名连续输错密码太多次，请 15 分钟后再试", 429)
    with _db() as con:
        r = con.execute("SELECT * FROM accounts WHERE username=?", (name,)).fetchone()
    ok = check_password(password, r["pw_hash"] if r else _dummy_hash()) and r is not None and not r["disabled"]
    if not ok:
        _hit(ukey)
        raise AuthError("用户名或密码不对", 401)
    _EVENTS.pop(ukey, None)
    acct = Account(r["id"], r["username"], bool(r["is_admin"]))
    return acct, _new_session(acct.id, user_agent)


def from_token(token: str):
    if not token:
        return None
    with _db() as con:
        r = con.execute("SELECT a.id, a.username, a.is_admin, a.disabled, s.expires_at FROM sessions s "
                        "JOIN accounts a ON a.id = s.account_id WHERE s.token_hash=?", (_sha(token),)).fetchone()
    if not r or r["disabled"] or r["expires_at"] < _now():
        return None
    return Account(r["id"], r["username"], bool(r["is_admin"]))


def logout(token: str) -> None:
    if token:
        with _db() as con:
            con.execute("DELETE FROM sessions WHERE token_hash=?", (_sha(token),))


def _verify(account: Account, password: str) -> None:
    with _db() as con:
        r = con.execute("SELECT pw_hash FROM accounts WHERE id=?", (account.id,)).fetchone()
    if not r or not check_password(password, r["pw_hash"]):
        raise AuthError("当前密码不对", 403)


def change_password(account: Account, old: str, new: str, keep_token: str = "") -> None:
    _verify(account, old)
    _validate(account.username, new)
    with _db() as con:
        con.execute("UPDATE accounts SET pw_hash=? WHERE id=?", (hash_password(new), account.id))
        con.execute("DELETE FROM sessions WHERE account_id=? AND token_hash<>?", (account.id, _sha(keep_token or "")))


def delete_account(account: Account, password: str) -> None:
    """Delete the account, its sessions and the whole family folder."""
    _verify(account, password)
    with _LOCK, _db() as con:
        con.execute("DELETE FROM sessions WHERE account_id=?", (account.id,))
        con.execute("DELETE FROM accounts WHERE id=?", (account.id,))
    _READY.discard(account.folder)
    shutil.rmtree(account.folder, ignore_errors=True)


def all_accounts() -> list:
    with _db() as con:
        return [Account(r["id"], r["username"], bool(r["is_admin"]))
                for r in con.execute("SELECT id, username, is_admin FROM accounts WHERE disabled=0 ORDER BY id")]


def list_accounts() -> list:
    with _db() as con:
        rs = con.execute("SELECT id, username, is_admin, disabled, created_at, last_login_at FROM accounts ORDER BY id")
        return [dict(r) for r in rs]


# ------------------------------------------------------------------ the first account adopts single-user data
def _adopt_legacy(acct: Account) -> bool:
    legacy = settings.data_dir / "pediamind.sqlite3"
    if not legacy.is_file():
        return False
    dest = acct.folder
    dest.mkdir(parents=True, exist_ok=True)
    shutil.move(str(legacy), str(dest / "pediamind.sqlite3"))
    for sub in ("uploads", "outbox"):
        src = settings.data_dir / sub
        if src.is_dir():
            (dest / sub).mkdir(exist_ok=True)
            for f in src.iterdir():
                shutil.move(str(f), str(dest / sub / f.name))
            try:
                src.rmdir()
            except OSError:
                pass
    con = sqlite3.connect(dest / "pediamind.sqlite3")
    try:
        con.execute("UPDATE records SET image_path = replace(image_path, ?, ?) WHERE image_path IS NOT NULL",
                    (str(settings.data_dir / "uploads"), str(dest / "uploads")))
        con.commit()
    except sqlite3.OperationalError:
        pass
    finally:
        con.close()
    return True


def find(username: str):
    with _db() as con:
        r = con.execute("SELECT id, username, is_admin FROM accounts WHERE username=?", ((username or "").strip(),)).fetchone()
    return Account(r["id"], r["username"], bool(r["is_admin"])) if r else None


# ------------------------------------------------------------------ admin CLI
def _ask_password() -> str:
    pw = getpass.getpass("新密码（至少 8 位）：")
    if pw != getpass.getpass("再输一次：") or len(pw) < 8:
        sys.exit("两次输入不一致，或少于 8 位")
    return pw


def _cli(argv) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not argv or argv[0] not in ("list", "create", "passwd", "promote", "demote", "disable", "enable"):
        print(__doc__)
        return 1
    cmd, rest = argv[0], argv[1:]
    if cmd == "list":
        for a in list_accounts():
            print(f"{a['id']:>4}  {a['username']:<20} {'admin' if a['is_admin'] else '     '} "
                  f"{'disabled' if a['disabled'] else '        '} created {a['created_at']}  last login {a['last_login_at'] or '-'}")
        return 0
    if not rest:
        sys.exit("请给出用户名")
    name = rest[0]
    if cmd == "create":
        acct, adopted = create_account(name, _ask_password(), is_admin=("--admin" in rest) or None,
                                       demo="--no-demo" not in rest)
        print(f"已创建账号 {acct.username}（id {acct.id}{'，管理员' if acct.is_admin else ''}{'，已接管本机原有数据' if adopted else ''}）")
        return 0
    acct = find(name)
    if not acct:
        sys.exit(f"没有账号 {name}")
    with _db() as con:
        if cmd == "passwd":
            con.execute("UPDATE accounts SET pw_hash=? WHERE id=?", (hash_password(_ask_password()), acct.id))
            con.execute("DELETE FROM sessions WHERE account_id=?", (acct.id,))
        elif cmd in ("promote", "demote"):
            con.execute("UPDATE accounts SET is_admin=? WHERE id=?", (int(cmd == "promote"), acct.id))
        else:
            con.execute("UPDATE accounts SET disabled=? WHERE id=?", (int(cmd == "disable"), acct.id))
            if cmd == "disable":
                con.execute("DELETE FROM sessions WHERE account_id=?", (acct.id,))
    print("完成")
    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
