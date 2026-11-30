"""Hospital search providers.

mock  fictional hospitals around a demo location (clearly labelled 演示, not real places)
amap  高德地图 Web 服务「周边搜索」(needs AMAP_KEY). Written against the public v3 API but NOT
      tested on this machine; the parent's browser supplies the location (navigator.geolocation).
The ranking step (rank()) is provider-independent: urgent cases only get hospitals with a 24 h
pediatric emergency; otherwise hospitals that list the recommended department come first.
"""
import math

import requests

from ..config import settings
from .base import Manifest, Plugin

DEMO_HOSPITALS = [
    {"id": "demo-1", "name": "示例市儿童医院（演示数据）", "level": "三级", "type": "儿童专科医院", "er_24h": True,
     "dlat": 0.012, "dlng": 0.018, "tel": "（演示）", "online_booking": True,
     "departments": ["儿科急诊", "新生儿科", "小儿呼吸科", "小儿消化科", "小儿外科", "小儿神经科", "小儿皮肤科",
                     "小儿耳鼻喉科", "小儿眼科", "小儿肾内科", "儿童保健科", "儿科（小儿内科）", "发热门诊"]},
    {"id": "demo-2", "name": "示例第一人民医院（演示数据）", "level": "三级", "type": "综合医院", "er_24h": True,
     "dlat": -0.006, "dlng": 0.004, "tel": "（演示）", "online_booking": True,
     "departments": ["儿科急诊", "儿科（小儿内科）", "小儿外科", "耳鼻喉科", "眼科", "皮肤科", "发热门诊"]},
    {"id": "demo-3", "name": "示例妇幼保健院（演示数据）", "level": "三级", "type": "妇幼保健院", "er_24h": True,
     "dlat": 0.021, "dlng": -0.010, "tel": "（演示）", "online_booking": True,
     "departments": ["儿科急诊", "新生儿科", "儿童保健科", "儿科（小儿内科）"]},
    {"id": "demo-4", "name": "示例街道社区卫生服务中心（演示数据）", "level": "一级", "type": "社区卫生服务中心",
     "er_24h": False, "dlat": 0.002, "dlng": -0.003, "tel": "（演示）", "online_booking": False,
     "departments": ["全科（含儿科常见病）", "儿童保健科", "预防接种门诊"]},
    {"id": "demo-5", "name": "示例区人民医院（演示数据）", "level": "二级", "type": "综合医院", "er_24h": True,
     "dlat": -0.025, "dlng": -0.020, "tel": "（演示）", "online_booking": True,
     "departments": ["儿科急诊", "儿科（小儿内科）", "外科", "皮肤科"]},
    {"id": "demo-6", "name": "示例中医医院（演示数据）", "level": "二级", "type": "中医医院", "er_24h": False,
     "dlat": 0.030, "dlng": 0.025, "tel": "（演示）", "online_booking": True,
     "departments": ["中医儿科", "儿科（小儿内科）"]},
]


def haversine_km(lat1, lng1, lat2, lng2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _has_dept(h, keywords):
    if h.get("departments") is None:
        return None                                   # unknown (real map data has no department list)
    return any(any(k in d for k in keywords) for d in h["departments"])


GENERAL_PEDS = ["儿科", "小儿内科"]


def rank(hospitals, keywords, level):
    """Urgent: nearest hospitals with a 24 h pediatric emergency. Otherwise: the recommended
    department first, then general pediatrics, then unknown (map data), then the rest."""
    out = []
    for h in hospitals:
        if level == 1 and h.get("er_24h") is False:
            continue
        has = _has_dept(h, keywords)
        general = _has_dept(h, GENERAL_PEDS)
        tier = 0 if has else (1 if general else (2 if has is None else 3))
        out.append(dict(h, has_department=has, has_general_pediatrics=general, tier=tier))
    if level == 1:
        out.sort(key=lambda h: h["distance_km"])
    else:
        out.sort(key=lambda h: (h["tier"], h["distance_km"]))
    return out[:6]


class MockHospitals(Plugin):
    manifest = Manifest(kind="hospitals", provider="mock", title="附近医院（演示数据）", is_mock=True,
                        data_categories=["大致位置（仅在本机计算距离）"],
                        notes="医院均为虚构，用来演示排序逻辑；换成高德地图后会显示真实医院。")

    def search(self, lat, lng, keywords, level, radius_km=10):
        hs = []
        for h in DEMO_HOSPITALS:
            hlat, hlng = lat + h["dlat"], lng + h["dlng"]
            hs.append({k: v for k, v in h.items() if k not in ("dlat", "dlng")} |
                      {"lat": hlat, "lng": hlng, "distance_km": round(haversine_km(lat, lng, hlat, hlng), 1),
                       "address": "（演示地址）", "source": "mock"})
        return rank(hs, keywords, level)


class AmapHospitals(Plugin):
    manifest = Manifest(kind="hospitals", provider="amap", title="附近医院（高德地图）", is_mock=False,
                        data_categories=["精确位置（发送给高德地图用于周边搜索）"],
                        network_hosts=["restapi.amap.com"], tested_on_this_machine=False,
                        setup=["AMAP_KEY（高德开放平台 Web 服务 Key）"],
                        notes="地图数据没有科室和急诊信息，结果会提示“请电话确认是否有儿科急诊”。")

    URL = "https://restapi.amap.com/v3/place/around"

    def search(self, lat, lng, keywords, level, radius_km=10):
        params = {"key": settings.amap_key, "location": f"{lng:.6f},{lat:.6f}",
                  "keywords": "儿童医院|儿科|妇幼保健院|医院", "types": "090100|090101|090102|090200|090300",
                  "radius": int(radius_km * 1000), "sortrule": "distance", "offset": 20, "page": 1,
                  "extensions": "base"}
        r = requests.get(self.URL, params=params, timeout=15)
        r.raise_for_status()
        data = r.json()
        if str(data.get("status")) != "1":
            raise RuntimeError(f"高德返回错误：{data.get('info')}")
        hs = []
        for p in data.get("pois", []):
            plng, plat = (float(x) for x in p["location"].split(","))
            name = p.get("name", "")
            pediatric = any(k in name for k in ("儿童", "妇幼", "儿科"))
            hs.append({"id": "amap-" + p.get("id", name), "name": name, "level": "（地图未提供）",
                       "type": p.get("type", ""), "er_24h": None, "online_booking": None,
                       "departments": ["儿科（小儿内科）"] if pediatric else None,
                       "lat": plat, "lng": plng, "address": p.get("address") or "",
                       "tel": p.get("tel") or "", "distance_km": round(float(p.get("distance") or 0) / 1000, 1),
                       "source": "amap", "note": "请先电话确认儿科门诊和急诊开放时间"})
        return rank(hs, keywords, level)


def build():
    if settings.hospital_provider == "amap" and settings.amap_key:
        return AmapHospitals()
    return MockHospitals()
