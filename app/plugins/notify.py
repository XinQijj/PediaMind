"""E-mail and calendar output.

outbox         writes .eml files to app_data/outbox/ (default; open them with any mail client)
smtp           SMTP with an authorization code (QQ / 163 mail). NOT for Outlook.com: Microsoft
               rejects password / app-password SMTP for personal accounts since 16 Sep 2024
outlook_oauth  Outlook.com / Hotmail via OAuth2 (XOAUTH2 on smtp-mail.outlook.com:587), see ms_oauth.py
ics            builds iCalendar files for reminders (import into phone or computer calendars)
E-mails carry children's health information, so the UI asks before sending and every send is
written to the audit table.
"""
import smtplib
import ssl
import uuid
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from .. import accounts
from ..config import settings
from .base import Manifest, Plugin
from .. import clock


def _message(to, subject, text, html, attachments=()):
    msg = EmailMessage()
    msg["From"] = settings.smtp_from or "PediaMind <noreply@example.invalid>"
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid()
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    for name, data, mime in attachments:
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return msg


class OutboxEmail(Plugin):
    manifest = Manifest(kind="email", provider="outbox", title="邮件（写入本地发件箱）", is_mock=True,
                        data_categories=["膳食计划、复查提醒（不离开本机）"], requires_user_confirmation=True,
                        notes="邮件保存成 .eml 文件，放在 app_data/outbox/，双击即可用邮件客户端打开。")

    def send(self, to, subject, text, html=None, attachments=()):
        msg = _message(to, subject, text, html, attachments)
        name = clock.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6] + ".eml"
        path = accounts.outbox_dir() / name
        path.write_bytes(bytes(msg))
        return {"status": "saved_to_outbox", "path": str(path)}


class SMTPEmail(Plugin):
    manifest = Manifest(kind="email", provider="smtp", title="邮件（SMTP 发送）", is_mock=False,
                        data_categories=["膳食计划、复查提醒（发送到你填写的邮箱）"],
                        network_hosts=["SMTP_HOST"], requires_user_confirmation=True, tested_on_this_machine=True,   # 163 mailbox, 2026-11-16
                        setup=["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD（邮箱授权码）", "SMTP_FROM"])

    def send(self, to, subject, text, html=None, attachments=()):
        msg = _message(to, subject, text, html, attachments)
        if settings.smtp_ssl:
            with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=ssl.create_default_context(),
                                  timeout=30) as s:
                s.login(settings.smtp_user, settings.smtp_password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(settings.smtp_user, settings.smtp_password)
                s.send_message(msg)
        return {"status": "sent", "to": to}


class Calendar(Plugin):
    manifest = Manifest(kind="calendar", provider="ics", title="日历文件（.ics）", is_mock=False,
                        data_categories=["提醒标题和日期"], notes="生成标准 .ics 文件，可导入手机或电脑日历。")

    @staticmethod
    def ics(events, name="PediaMind"):
        """events: dicts with title, date (YYYY-MM-DD), optional description and alarm_days."""
        def esc(s):
            return (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
        stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:-//{name}//CN", "CALSCALE:GREGORIAN"]
        for e in events:
            d = datetime.strptime(e["date"], "%Y-%m-%d")
            lines += ["BEGIN:VEVENT", f"UID:{uuid.uuid4()}@pediamind", f"DTSTAMP:{stamp}",
                      f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{(d + timedelta(days=1)):%Y%m%d}",
                      f"SUMMARY:{esc(e['title'])}", f"DESCRIPTION:{esc(e.get('description', ''))}",
                      "BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{esc(e['title'])}",
                      f"TRIGGER:-P{int(e.get('alarm_days', 1))}D", "END:VALARM", "END:VEVENT"]
        lines.append("END:VCALENDAR")
        return "\r\n".join(lines) + "\r\n"


class OutlookOAuthEmail(Plugin):
    manifest = Manifest(kind="email", provider="outlook_oauth", title="邮件（Outlook.com，OAuth2 授权）", is_mock=False,
                        data_categories=["膳食计划、复查提醒（从你的 Outlook 邮箱发出）"],
                        network_hosts=["login.microsoftonline.com", "smtp-mail.outlook.com"],
                        requires_user_confirmation=True, tested_on_this_machine=False,
                        setup=["在 Microsoft Entra 注册应用，拿到 MS_CLIENT_ID", "SMTP_FROM=发信邮箱",
                               "在“设置”页点“授权 Outlook 发信”完成一次登录授权"],
                        notes="密码不经过本系统：授权在微软官方页面完成，本机只保存可撤销的令牌。")

    def send(self, to, subject, text, html=None, attachments=()):
        from . import ms_oauth
        token = ms_oauth.access_token()
        msg = _message(to, subject, text, html, attachments)
        with smtplib.SMTP(ms_oauth.SMTP_HOST, ms_oauth.SMTP_PORT, timeout=30) as s:
            s.ehlo()
            s.starttls(context=ssl.create_default_context())
            s.ehlo()
            s.auth("XOAUTH2", lambda challenge=None: ms_oauth.xoauth2_string(settings.smtp_from, token),
                   initial_response_ok=True)
            s.send_message(msg)
        return {"status": "sent", "to": to, "via": "outlook_oauth"}


def build_email():
    if settings.email_provider == "outlook_oauth" and settings.ms_client_id and settings.smtp_from:
        return OutlookOAuthEmail()
    if settings.email_provider == "smtp" and settings.smtp_host and settings.smtp_user and settings.smtp_password:
        return SMTPEmail()
    return OutboxEmail()                              # also used while the SMTP password is still empty
