"""Microsoft OAuth 2.0 for sending mail from a personal Outlook.com / Hotmail account.

Why: since 16 Sep 2024 Outlook.com accepts SMTP only with OAuth2 (passwords and app passwords are
rejected with 5.7.139). Microsoft Learn, "Authenticate an IMAP, POP or SMTP connection using OAuth":
  scope        https://outlook.office.com/SMTP.Send  (+ offline_access for a refresh token)
  SASL         base64("user=" + email + "\\x01auth=Bearer " + token + "\\x01\\x01"), AUTH XOAUTH2
  server       smtp-mail.outlook.com:587 with STARTTLS
Flow used here: OAuth2 device authorization grant. The program shows a short code; the account
owner opens https://microsoft.com/devicelogin, signs in and approves. Their password never passes
through this program. Tokens are cached in app_data/ms_oauth_token.json (git-ignored).

Needs an app registration (client id) in a Microsoft Entra tenant: account type "personal
Microsoft accounts", "Allow public client flows" = Yes. See docs/邮件配置指南.md.
"""
import json
import threading
import time

import requests

from ..config import settings

SCOPE = "https://outlook.office.com/SMTP.Send offline_access"
SMTP_HOST, SMTP_PORT = "smtp-mail.outlook.com", 587
_STATE = {"status": "idle", "message": "", "user_code": None, "verification_uri": None}
_LOCK = threading.Lock()


def _token_file():
    return settings.data_dir / "ms_oauth_token.json"


def _authority():
    return f"https://login.microsoftonline.com/{settings.ms_tenant or 'consumers'}/oauth2/v2.0"


def configured() -> bool:
    return bool(settings.ms_client_id)


def load_token():
    p = _token_file()
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def _save(tok: dict):
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 120
    _token_file().write_text(json.dumps({k: tok[k] for k in ("access_token", "refresh_token", "expires_at", "scope")
                                         if k in tok}, ensure_ascii=False), encoding="utf-8")


def status() -> dict:
    tok = load_token()
    out = dict(_STATE)
    out["configured"] = configured()
    out["authorized"] = bool(tok and tok.get("refresh_token"))
    out["sender"] = settings.smtp_from
    if out["authorized"] and out["status"] in ("idle", "error"):
        out["status"] = "authorized"
    return out


def start_device_flow() -> dict:
    """Step 1: get a user code. Polling runs in a background thread until approved or expired."""
    if not configured():
        raise RuntimeError("还没有配置 MS_CLIENT_ID（见 docs/邮件配置指南.md）")
    r = requests.post(_authority() + "/devicecode", data={"client_id": settings.ms_client_id, "scope": SCOPE},
                      timeout=20)
    data = r.json()
    if not r.ok:
        raise RuntimeError(f"微软返回错误：{data.get('error')} {data.get('error_description', '')[:200]}")
    with _LOCK:
        _STATE.update(status="pending", user_code=data["user_code"], verification_uri=data["verification_uri"],
                      message=data.get("message", ""))
    threading.Thread(target=_poll, args=(data["device_code"], int(data.get("interval", 5)),
                                         int(data.get("expires_in", 900))), daemon=True).start()
    return status()


def _poll(device_code, interval, expires_in):
    deadline = time.time() + expires_in
    while time.time() < deadline:
        time.sleep(interval)
        r = requests.post(_authority() + "/token", data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": settings.ms_client_id, "device_code": device_code}, timeout=20)
        data = r.json()
        if r.ok and "access_token" in data:
            _save(data)
            with _LOCK:
                _STATE.update(status="authorized", user_code=None, message="授权成功，可以发信了。")
            return
        err = data.get("error")
        if err == "authorization_pending":
            continue
        if err == "slow_down":
            interval += 5
            continue
        with _LOCK:
            _STATE.update(status="error", user_code=None,
                          message={"authorization_declined": "你拒绝了授权。", "expired_token": "代码已过期，请重新开始。"}
                          .get(err, f"授权失败：{err} {data.get('error_description', '')[:160]}"))
        return
    with _LOCK:
        _STATE.update(status="error", user_code=None, message="代码已过期，请重新开始。")


def access_token() -> str:
    tok = load_token()
    if not tok or not tok.get("refresh_token"):
        raise RuntimeError("还没有完成 Outlook 授权：在“设置”页点“授权 Outlook 发信”，或运行 python -m app.mailauth login")
    if tok.get("access_token") and tok.get("expires_at", 0) > time.time():
        return tok["access_token"]
    r = requests.post(_authority() + "/token", data={"grant_type": "refresh_token", "client_id": settings.ms_client_id,
                                                     "refresh_token": tok["refresh_token"], "scope": SCOPE}, timeout=20)
    data = r.json()
    if not r.ok or "access_token" not in data:
        raise RuntimeError(f"刷新授权失败，请重新授权：{data.get('error')}")
    if "refresh_token" not in data:
        data["refresh_token"] = tok["refresh_token"]
    _save(data)
    return data["access_token"]


def xoauth2_string(user: str, token: str) -> str:
    """Raw SASL XOAUTH2 string (smtplib base64-encodes it)."""
    return f"user={user}\x01auth=Bearer {token}\x01\x01"


def revoke_local():
    p = _token_file()
    if p.is_file():
        p.unlink()
    with _LOCK:
        _STATE.update(status="idle", user_code=None, message="已删除本机保存的授权。")
