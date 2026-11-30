"""FastAPI app: JSON API + the single-page dashboard (app/web).

Run:  python -m app            (from the pediamind folder; opens http://127.0.0.1:8765)

Every /api route except the few in PUBLIC_API needs a logged-in account (session cookie). The
AuthMiddleware below looks the account up and makes it current, so storage reads and writes that
family's own database (see accounts.py).
"""
from contextlib import asynccontextmanager
from datetime import date
from typing import Optional

import requests
from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from . import __version__, accounts, jobs, storage
from .agents import consult, diet, family, insurance, journal, navigator, records
from .config import APP_DIR, settings
from .knowledge.symptom_form import FORM, FREE_TEXT_PROMPT
from .llm import LLMNotConfigured
from .plugins import base, loader
from . import clock

WEB = APP_DIR / "web"


COOKIE = "pm_session"
PUBLIC_API = {"/api/health", "/api/auth/config", "/api/auth/me", "/api/auth/login", "/api/auth/register",
              "/api/auth/logout"}
SECURITY_HEADERS = [(b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"same-origin")]


@asynccontextmanager
async def lifespan(_app):
    accounts.init()
    loader.reload()
    if settings.scheduler_enabled:
        jobs.start_background()
    yield


def _same_origin(request: Request) -> bool:
    """Browsers send Origin on cross-site POSTs; reject those (CSRF). Non-browser clients send none."""
    origin = request.headers.get("origin")
    if origin:
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
        return origin.split("://", 1)[-1].rstrip("/") == host
    return request.headers.get("sec-fetch-site", "same-origin") in ("same-origin", "none")


class AuthMiddleware:
    """Pure ASGI middleware: login check for /api, the current account for the request, security headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        path = scope["path"]

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                extra = [(b"cache-control", b"no-cache")] if path == "/" or path.startswith("/static/") else []
                # the page and its scripts are revalidated (ETag) on every visit, so an update reaches everyone at once
                message["headers"] = list(message.get("headers", [])) + SECURITY_HEADERS + extra
            await send(message)

        if not path.startswith("/api/"):
            return await self.app(scope, receive, send_with_headers)
        request = Request(scope)
        if request.method not in ("GET", "HEAD", "OPTIONS") and not _same_origin(request):
            return await JSONResponse({"error": "跨站请求被拒绝"}, 403)(scope, receive, send_with_headers)
        if path in PUBLIC_API:
            return await self.app(scope, receive, send_with_headers)
        acct = await run_in_threadpool(accounts.from_token, request.cookies.get(COOKIE))
        if acct is None:
            resp = JSONResponse({"error": "请先登录", "login_required": True}, 401)
            return await resp(scope, receive, send_with_headers)
        token = accounts.activate(acct)
        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            accounts.deactivate(token)


_docs = {"docs_url": None, "redoc_url": None, "openapi_url": None} if settings.public_site else {}
app = FastAPI(title="PediaMind 儿童健康助手", version=__version__, lifespan=lifespan, **_docs)
app.add_middleware(AuthMiddleware)
app.mount("/static", StaticFiles(directory=WEB), name="static")


def _admin():
    a = accounts.current()
    if not a or not a.is_admin:
        raise HTTPException(403, "只有管理员可以操作")
    return a


@app.exception_handler(KeyError)
async def _not_found(_req: Request, exc: KeyError):
    return JSONResponse(status_code=404, content={"error": str(exc).strip("'\"")})


@app.exception_handler(LLMNotConfigured)
async def _no_llm(_req: Request, exc: LLMNotConfigured):
    return JSONResponse(status_code=400, content={"error": f"模型服务未配置：{exc}"})


@app.exception_handler(accounts.AuthError)
async def _auth_error(_req: Request, exc: accounts.AuthError):
    return JSONResponse(status_code=exc.status, content={"error": str(exc)})


@app.exception_handler(requests.RequestException)
async def _upstream(_req: Request, exc: requests.RequestException):
    return JSONResponse(status_code=502, content={"error": f"外部服务调用失败：{type(exc).__name__}"})


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


# ------------------------------------------------------------------ system
@app.get("/api/health")
def health():
    return {"ok": True, "version": __version__, "llm_ready": settings.llm_ready(), "vlm_ready": settings.vlm_ready(),
            "today": clock.today().isoformat()}


# ------------------------------------------------------------------ accounts (login, sign up, settings)
PRIVACY_NOTE = ("本网站是复旦大学课程项目的演示系统。你填写的家庭成员、症状、病历照片和每日记录保存在本网站服务器上"
                "你自己账号的独立数据库里，其他账号看不到，也不会出售或用于广告。"
                "使用大模型分析症状或识别病历照片时，相应的文字或图片会发送给模型服务商（见“设置 → 插件与数据去向”）。"
                "孩子的健康信息属于敏感个人信息：请只填写必要内容，可以用昵称代替真实姓名。"
                "你可以随时在“设置”里清空数据或注销账号，注销后数据立即删除。诊断由 PediaMind 根据问诊作出，就诊时请交给医生核对；紧急情况请拨打 120。")


class LoginIn(BaseModel):
    username: str
    password: str


class RegisterIn(BaseModel):
    username: str
    password: str
    invite_code: str = ""
    demo: bool = True
    consent: bool = False


class PasswordIn(BaseModel):
    old_password: str
    new_password: str


class DeleteAccountIn(BaseModel):
    password: str


def _client(request: Request):
    return (request.client.host if request.client else ""), request.headers.get("user-agent", "")


def _set_cookie(request: Request, response: Response, token: str) -> None:
    secure = settings.cookie_secure == "true" or (settings.cookie_secure == "auto" and request.url.scheme == "https")
    response.set_cookie(COOKIE, token, max_age=settings.session_days * 86400, httponly=True, samesite="lax",
                        secure=secure, path="/")


@app.get("/api/auth/config")
def auth_config():
    return {"signup": accounts.signup_info(), "privacy": PRIVACY_NOTE}


@app.get("/api/auth/me")
def auth_me(request: Request):
    a = accounts.from_token(request.cookies.get(COOKIE))
    if not a:
        return {"account": None}
    return {"account": a.public()}


@app.post("/api/auth/login")
def auth_login(body: LoginIn, request: Request, response: Response):
    ip, ua = _client(request)
    acct, token = accounts.login(body.username, body.password, ip, ua)
    _set_cookie(request, response, token)
    return {"account": acct.public()}


@app.post("/api/auth/register")
def auth_register(body: RegisterIn, request: Request, response: Response):
    if not body.consent:
        raise HTTPException(400, "请先阅读并同意隐私说明")
    ip, ua = _client(request)
    acct, adopted, token = accounts.register(body.username, body.password, body.invite_code, body.demo, ip, ua)
    _set_cookie(request, response, token)
    return {"account": acct.public(), "adopted_local_data": adopted}


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response):
    accounts.logout(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@app.post("/api/account/password")
def account_password(body: PasswordIn, request: Request):
    accounts.change_password(accounts.current(), body.old_password, body.new_password, request.cookies.get(COOKIE))
    storage.audit(accounts.current().username, "account.password", "", {}, confirmed=True)
    return {"ok": True}


@app.post("/api/account/delete")
def account_delete(body: DeleteAccountIn, response: Response):
    accounts.delete_account(accounts.current(), body.password)
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@app.get("/api/admin/accounts")
def admin_accounts():
    _admin()
    return {"accounts": accounts.list_accounts(), "signup": accounts.signup_info()}


@app.get("/api/providers")
def providers():
    llm_status = {"kind": "llm", "provider": settings.llm_provider if settings.llm_ready() else "mock",
                  "title": "文本大模型（问诊抽取与润色，可选）", "is_mock": not settings.llm_ready(),
                  "data_categories": ["家长输入的症状描述"] if settings.llm_ready() else [],
                  "network_hosts": [settings.llm_base_url] if settings.llm_ready() else [],
                  "requires_user_confirmation": False, "tested_on_this_machine": True,   # mock always; Kimi tested 2026-11-16
                  "setup": ["LLM_PROVIDER=openai_compatible", "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"],
                  "notes": "不配置时完全使用规则，分诊结论始终以规则为准。"}
    local = bool(settings.local_llm_base_url)
    local_status = {"kind": "local_llm", "provider": "imcs21_qlora" if local else "off",
                    "title": "本地儿科模型（Qwen3-4B 在 IMCS-21 上微调，写第二份病历草稿）", "is_mock": not local,
                    "data_categories": ["家长输入的症状描述", "问答记录"] if local else [],
                    "network_hosts": [settings.local_llm_base_url + "（本机）"] if local else [],
                    "requires_user_confirmation": False, "tested_on_this_machine": True,
                    "setup": ["training/serve_local_model.cmd", "LOCAL_LLM_BASE_URL=http://127.0.0.1:8001/v1"],
                    "notes": "数据不出本机。模型只能补充症状，不能删除危险信号；它的诊断用于复核诊断模型，建议一项不显示。"}
    return {"providers": [llm_status, local_status] + base.all_manifests()}


class SettingsIn(BaseModel):
    user_email: Optional[str] = None


@app.get("/api/settings")
def get_settings():
    return {"user_email": storage.get_setting("user_email") or "", "scheduler_enabled": settings.scheduler_enabled}


@app.post("/api/settings")
def save_settings(body: SettingsIn):
    if body.user_email is not None:
        storage.set_setting("user_email", body.user_email.strip())
    return get_settings()


class ResetIn(BaseModel):
    seed_demo: bool = True


@app.post("/api/reset")
def reset(body: ResetIn):
    storage.reset_all(body.seed_demo)
    return {"ok": True}


@app.get("/api/audit")
def audit(limit: int = 30):
    return {"items": storage.rows("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))}


# ------------------------------------------------------------------ e-mail setup (Outlook OAuth2 + test mail)
class TestMailIn(BaseModel):
    to: Optional[str] = None


@app.get("/api/mail/status")
def mail_status():
    from .plugins import ms_oauth
    out = {"provider": base.get("email").manifest.to_dict(), "email_provider_setting": settings.email_provider}
    if accounts.current() and accounts.current().is_admin:      # the operator's sender account
        out["outlook"] = ms_oauth.status()
    return out


@app.post("/api/mail/oauth/start")
def mail_oauth_start():
    _admin()
    from .plugins import ms_oauth
    try:
        return ms_oauth.start_device_flow()
    except RuntimeError as e:
        raise HTTPException(400, str(e))


@app.post("/api/mail/oauth/logout")
def mail_oauth_logout():
    _admin()
    from .plugins import ms_oauth
    ms_oauth.revoke_local()
    return ms_oauth.status()


@app.post("/api/mail/test")
def mail_test(body: TestMailIn):
    to = (body.to or storage.get_setting("user_email") or "").strip()
    if not to:
        raise HTTPException(400, "请先填写接收邮箱")
    try:
        res = base.get("email").send(to, "PediaMind 测试邮件", "这是一封测试邮件：PediaMind 的邮件发送已经配置成功。")
    except Exception as e:                       # SMTP / OAuth errors are shown to the user verbatim
        raise HTTPException(400, f"发送失败：{type(e).__name__}: {str(e)[:200]}")
    storage.audit(accounts.current().username, "email.test", to, res, confirmed=True)
    return res


# ------------------------------------------------------------------ family graph
class MemberIn(BaseModel):
    name: str
    relation: str
    sex: Optional[str] = None
    birth_date: Optional[str] = None
    is_child: bool = False
    parent_ids: list = []
    spouse_id: Optional[int] = None


class ConditionIn(BaseModel):
    name: str
    category: str = "chronic"
    onset: Optional[str] = None
    status: str = "active"
    note: Optional[str] = None


@app.get("/api/members")
def list_members():
    return {"members": family.members()}


@app.post("/api/members")
def add_member(body: MemberIn):
    mid = family.add_member(body.name, body.relation, body.sex, body.birth_date, body.is_child,
                            body.parent_ids, body.spouse_id)
    return family.member(mid)


@app.get("/api/members/{mid}")
def get_member(mid: int):
    m = family.member(mid)
    if not m:
        raise KeyError("member not found")
    return m


@app.post("/api/members/{mid}/conditions")
def add_condition(mid: int, body: ConditionIn):
    family.add_condition(mid, body.name, body.category, body.onset, body.status, body.note)
    return family.member(mid)


@app.delete("/api/conditions/{cid}")
def delete_condition(cid: int):
    storage.execute("DELETE FROM conditions WHERE id=?", (cid,))
    return {"ok": True}


@app.get("/api/family/graph")
def family_graph():
    return family.graph()


@app.get("/api/family/history/{child_id}")
def family_history(child_id: int):
    return family.family_history(child_id)


# ------------------------------------------------------------------ dashboard
@app.get("/api/dashboard")
def dashboard(member_id: int):
    m = family.member(member_id)
    if not m:
        raise KeyError("member not found")
    last = consult.latest(member_id)
    hist = family.family_history(member_id)
    ins = insurance.advice(member_id)
    return {
        "member": {k: m[k] for k in ("id", "name", "sex", "age_label", "relation", "is_child")},
        "today_diet": diet.today(member_id) if m["is_child"] else None,
        "reminders": records.reminders(member_id)[:3],
        "latest_consult": {"created_at": last["created_at"], "level": last["triage"]["level"],
                           "title": last["triage"]["title"], "color": last["triage"]["color"],
                           "department": last["department"]["department"]} if last else None,
        "family": {"members": len(family.members()), "tell_doctor": hist["tell_doctor"][:3],
                   "allergies": [a["name"] for a in hist["allergies"]]},
        "insurance": ins["checklist"][:2],
        "journal_today": journal.today_summary(member_id),
        "quick_tags": journal.quick_tags(),
    }


# ------------------------------------------------------------------ daily journal (A6)
class JournalIn(BaseModel):
    member_id: int
    text: str = ""
    tags: list = []
    temp: Optional[float] = None
    entry_date: Optional[str] = None


@app.post("/api/journal")
def journal_add(body: JournalIn):
    if body.temp is not None and not 34 <= body.temp <= 43:
        raise HTTPException(400, "体温请填 34–43 之间的数字")
    try:
        return journal.add_entry(body.member_id, body.text, body.tags, body.temp, body.entry_date)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/journal")
def journal_list(member_id: int, days: int = 14):
    return journal.entries(member_id, days)


@app.delete("/api/journal/{entry_id}")
def journal_delete(entry_id: int):
    journal.delete_entry(entry_id)
    return {"ok": True}


# ------------------------------------------------------------------ consultation (A1 + A2)
class StartIn(BaseModel):
    member_id: Optional[int] = None
    form: dict = {}
    free_text: str = ""


class AnswerIn(BaseModel):
    qid: str
    option_id: Optional[str] = None
    text: str = ""


@app.get("/api/intake/schema")
def intake_schema():
    return {"sections": FORM, "free_text_prompt": FREE_TEXT_PROMPT}


@app.post("/api/consult/start")
def consult_start(body: StartIn):
    return consult.start(body.member_id, body.form, body.free_text)


@app.post("/api/consult/{cid}/answer")
def consult_answer(cid: int, body: AnswerIn):
    return consult.answer(cid, body.qid, body.option_id, body.text)


@app.post("/api/consult/{cid}/finish")
def consult_finish(cid: int):
    return consult.skip_to_result(cid)


@app.post("/api/consult/{cid}/estimate")
def consult_estimate(cid: int):
    """Probabilities for a diagnosis beyond the 10 common diseases (the result page is shown first)."""
    return consult.estimate(cid)


class RememberIn(BaseModel):
    key: str = "weight_kg"


@app.post("/api/consult/{cid}/remember")
def consult_remember(cid: int, body: RememberIn):
    """The parent confirmed: keep this consultation's weight in the child's file (agents/memory.py)."""
    try:
        return consult.remember(cid, body.key)
    except KeyError:
        raise HTTPException(404, "consult not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/consult/latest")
def consult_latest(member_id: Optional[int] = None):
    return {"result": consult.latest(member_id)}


# ------------------------------------------------------------------ care navigation (A3)
class HospitalsIn(BaseModel):
    lat: Optional[float] = None
    lng: Optional[float] = None
    department: str = "儿科（小儿内科）"
    level: int = 3


class SlotsIn(BaseModel):
    hospital_id: str
    department: str


class PrepareIn(BaseModel):
    hospital_id: str
    department: str
    slot_id: Optional[str] = None
    member_id: Optional[int] = None


class ConfirmIn(BaseModel):
    draft_id: str
    confirmed: bool


@app.post("/api/care/hospitals")
def care_hospitals(body: HospitalsIn):
    return navigator.hospitals(body.lat, body.lng, body.department, body.level)


@app.post("/api/care/slots")
def care_slots(body: SlotsIn):
    return navigator.slots(body.hospital_id, body.department)


@app.post("/api/care/registration/prepare")
def care_prepare(body: PrepareIn):
    return navigator.prepare(body.hospital_id, body.department, body.slot_id, body.member_id)


@app.post("/api/care/registration/confirm")
def care_confirm(body: ConfirmIn):
    return navigator.confirm(body.draft_id, body.confirmed)


# ------------------------------------------------------------------ records + reminders (A4)
class RecordIn(BaseModel):
    member_id: int
    fields: dict
    follow_ups: list = []
    image_path: Optional[str] = None
    provider: str = "manual"


class StatusIn(BaseModel):
    status: str


@app.post("/api/records/ocr")
async def records_ocr(member_id: int = Form(...), file: Optional[UploadFile] = File(None), demo: bool = Form(False)):
    if file is None and not demo:
        raise HTTPException(400, "请上传病历照片，或使用演示病历")
    data = await file.read() if file is not None else b"demo"
    if len(data) > 15 * 1024 * 1024:
        raise HTTPException(413, "图片太大（超过 15 MB）")
    name = file.filename if file is not None else "demo.jpg"
    mime = file.content_type if file is not None else "image/jpeg"
    return await run_in_threadpool(records.ocr, member_id, data, name or "photo.jpg", mime or "image/jpeg")


@app.post("/api/records")
def records_save(body: RecordIn):
    return records.save(body.member_id, body.fields, body.follow_ups, body.image_path, body.provider)


@app.get("/api/records")
def records_list(member_id: Optional[int] = None):
    return {"records": records.list_records(member_id)}


@app.get("/api/reminders")
def reminders_list(member_id: Optional[int] = None):
    return {"reminders": records.reminders(member_id)}


@app.post("/api/reminders/{rid}/status")
def reminder_status(rid: int, body: StatusIn):
    if body.status not in ("pending", "done", "dismissed"):
        raise HTTPException(400, "status must be pending, done or dismissed")
    records.set_reminder_status(rid, body.status)
    return {"ok": True}


@app.get("/api/reminders.ics")
def reminders_ics(member_id: Optional[int] = None):
    return PlainTextResponse(records.reminders_ics(member_id), media_type="text/calendar",
                             headers={"Content-Disposition": "attachment; filename=pediamind-reminders.ics"})


# ------------------------------------------------------------------ diet (A5)
class EmailIn(BaseModel):
    member_id: int
    to: Optional[str] = None


@app.get("/api/diet/week")
def diet_week(member_id: int, regenerate: bool = False):
    return diet.get_plan(member_id, regenerate=regenerate)


@app.get("/api/diet/today")
def diet_today(member_id: int):
    return diet.today(member_id)


@app.post("/api/diet/email")
def diet_email(body: EmailIn):
    to = (body.to or storage.get_setting("user_email") or "").strip()
    if not to:
        raise HTTPException(400, "请先在“设置”里填写接收邮箱")
    return diet.email_plan(body.member_id, to)


# ------------------------------------------------------------------ insurance notes
@app.get("/api/insurance")
def insurance_notes(member_id: int):
    return insurance.advice(member_id)
