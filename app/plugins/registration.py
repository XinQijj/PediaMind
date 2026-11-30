"""Registration (挂号) providers — always two-phase: prepare a draft, then the parent confirms.

mock      generates demo slots and a demo booking number; nothing leaves this computer.
deeplink  looks up the hospital's OFFICIAL booking entry (公众号 / 小程序 / 官网 / 区域预约平台) from a
          JSON file you maintain (REGISTRATION_LINKS_FILE) and hands the parent over to it; the
          parent logs in, does real-name verification and pays there.

Deliberately NOT implemented: logging into hospital or 114-style platforms with the parent's
account, solving captchas, retry loops that grab tickets (抢号), or storing ID-card numbers.
Those break the platforms' terms and anti-scalping rules. A fully automatic booking needs an
official partner API from the hospital; the OfficialAPI class below only shows where it plugs in.
(Same boundary as qybaihe/qg-skill: generate the official order entry, never submit or pay.)
"""
import json
import random
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from .. import accounts, storage
from ..config import ROOT, settings
from .base import Manifest, Plugin
from .. import clock

_DRAFTS = {}                    # (account id, draft id) -> draft: a family can only confirm its own drafts


def _key(draft_id):
    a = accounts.current()
    return (a.id if a else 0, draft_id)


class MockRegistration(Plugin):
    manifest = Manifest(kind="registration", provider="mock", title="挂号（演示）", is_mock=True,
                        data_categories=["孩子昵称、年龄", "医院、科室、时段"], requires_user_confirmation=True,
                        notes="演示用：号源和挂号单号都是假的，不会真的挂号。")

    def slots(self, hospital, department, days=7):
        rnd = random.Random(f"{hospital.get('id')}-{department}")
        out = []
        now = clock.now()
        for d in range(days):
            day = clock.today() + timedelta(days=d)
            for t in ("08:00-09:00", "09:00-10:00", "10:00-11:00", "14:00-15:00", "15:00-16:00"):
                left = rnd.choice([0, 0, 1, 2, 5, 8])
                if d == 0 and int(t[:2]) <= now.hour:
                    continue                          # today's slots that already started
                if left:
                    out.append({"slot_id": f"{day.isoformat()}|{t}", "date": day.isoformat(), "time": t,
                                "doctor_level": rnd.choice(["普通号", "普通号", "副主任医师", "主任医师"]),
                                "left": left, "fee": "以医院为准"})
        return out[:20]

    def prepare(self, hospital, department, slot, member):
        draft_id = uuid.uuid4().hex[:12]
        draft = {"draft_id": draft_id, "provider": "mock", "hospital": hospital.get("name"), "department": department,
                 "slot": slot, "patient": {"name": member.get("name"), "age": member.get("age_label")},
                 "needs": "确认后生成演示挂号单（不会真的挂号）"}
        _DRAFTS[_key(draft_id)] = draft
        storage.audit("A3-导航", "registration.prepare", hospital.get("name", ""), draft)
        return draft

    def confirm(self, draft_id, confirmed: bool):
        draft = _DRAFTS.get(_key(draft_id))
        if not draft:
            raise KeyError("挂号草稿不存在或已过期，请重新选择号源")
        if not confirmed:
            storage.audit("家长", "registration.cancel", draft["hospital"], draft, confirmed=False)
            return {"status": "cancelled"}
        ticket = "DEMO-" + uuid.uuid4().hex[:6].upper()
        storage.audit("家长", "registration.confirm", draft["hospital"], dict(draft, ticket=ticket), confirmed=True)
        _DRAFTS.pop(_key(draft_id), None)
        return {"status": "booked_demo", "ticket": ticket, "draft": draft,
                "message": "演示挂号成功（假数据）。真实挂号请在医院官方渠道完成。"}


class DeepLinkRegistration(Plugin):
    manifest = Manifest(kind="registration", provider="deeplink", title="挂号（跳转医院官方渠道）", is_mock=False,
                        data_categories=["医院、科室"], requires_user_confirmation=True,
                        tested_on_this_machine=False,
                        setup=["REGISTRATION_LINKS_FILE：医院名 -> 官方预约链接或小程序名称（JSON，见 registration_links.example.json）"],
                        notes="只生成官方入口，不代填身份信息、不代付款；实名认证和支付由家长在官方渠道完成。")

    def __init__(self):
        p = Path(settings.registration_links_file) if settings.registration_links_file else None
        if p and not p.is_absolute():
            p = ROOT / p
        self.links = json.loads(p.read_text(encoding="utf-8")) if p and p.is_file() else {}

    def slots(self, hospital, department, days=7):
        return []                                     # official channels show their own slots

    def prepare(self, hospital, department, slot, member):
        entry = self.links.get(hospital.get("name")) or {}
        draft = {"draft_id": uuid.uuid4().hex[:12], "provider": "deeplink", "hospital": hospital.get("name"),
                 "department": department, "official_entry": entry or None,
                 "steps": ["打开下面的医院官方预约入口（公众号、小程序或官网）",
                           f"选择科室：{department}，按页面提示选择日期和号源",
                           "在官方页面完成实名认证、就诊人信息和支付"],
                 "missing_entry": not entry}
        storage.audit("A3-导航", "registration.deeplink", hospital.get("name", ""), draft)
        return draft

    def confirm(self, draft_id, confirmed: bool):
        return {"status": "handoff", "message": "请在医院官方渠道完成挂号，本系统不代为提交。"}


class OfficialAPIRegistration(Plugin):
    """Placeholder for a hospital that grants an official partner API (contract + credentials)."""
    manifest = Manifest(kind="registration", provider="official_api", title="挂号（医院官方接口，未接入）",
                        is_mock=False, requires_user_confirmation=True, tested_on_this_machine=False,
                        setup=["医院或区域平台提供的合作接口文档、测试账号与签名密钥"])

    def slots(self, hospital, department, days=7):
        raise NotImplementedError("需要医院官方合作接口")

    prepare = confirm = slots


def build():
    if settings.registration_provider == "deeplink":
        return DeepLinkRegistration()
    return MockRegistration()
