"""Outlook.com mail authorization from the command line.

  python -m app.mailauth status
  python -m app.mailauth login          # shows a code; open https://microsoft.com/devicelogin and sign in
  python -m app.mailauth test --to someone@example.com
  python -m app.mailauth logout         # delete the locally stored token
"""
import argparse
import sys
import time

from . import storage
from .plugins import loader, ms_oauth
from .plugins import base


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    storage.init_db()
    ap = argparse.ArgumentParser(prog="python -m app.mailauth")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("login")
    t = sub.add_parser("test")
    t.add_argument("--to", help="recipient; default: the e-mail saved in the web page settings")
    t.add_argument("--self", action="store_true", help="send to the sender address itself (SMTP_FROM)")
    sub.add_parser("logout")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(ms_oauth.status())
    elif a.cmd == "login":
        st = ms_oauth.start_device_flow()
        print(f"请在浏览器打开 {st['verification_uri']} ，输入代码：{st['user_code']}")
        print("然后用发信邮箱登录并同意授权。等待中…（最长 15 分钟）")
        while ms_oauth.status()["status"] == "pending":
            time.sleep(3)
        print(ms_oauth.status()["message"])
    elif a.cmd == "test":
        loader.reload()
        from .config import settings
        to = settings.smtp_from if a.self else (a.to or storage.get_setting("user_email"))
        if not to:
            print("没有收件人：加 --to，或先在网页“设置”里填写接收邮箱")
            return 2
        res = base.get("email").send(to, "PediaMind 测试邮件", "这是一封测试邮件：邮件发送已经配置成功。")
        storage.audit("家长", "email.test", to, res, confirmed=True)
        print(res)
    elif a.cmd == "logout":
        ms_oauth.revoke_local()
        print("已删除本机保存的 Outlook 授权")
    return 0


if __name__ == "__main__":
    sys.exit(main())
