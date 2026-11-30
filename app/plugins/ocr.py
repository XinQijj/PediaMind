"""Reading a photo of a medical record (门诊病历 / 病历本), including doctors' handwriting.

mock  returns a fixed, fictional outpatient record so the flow can be demonstrated offline
vlm   an OpenAI-compatible vision model (e.g. 通义千问 Qwen-VL via DashScope compatible mode).
      Handwriting is hard for classic OCR; a vision LLM transcribes and structures in one step.
      Not tested on this machine (needs VLM_* in .env).
The parent always checks and edits the result before it is saved; illegible parts are marked [?].
The transcription is data: it is shown and stored, never executed as instructions.
"""
from ..config import settings
from ..llm import vision_json
from .base import Manifest, Plugin

FIELDS = ["visit_date", "hospital", "department", "doctor", "chief_complaint", "diagnosis", "treatment", "advice",
          "follow_up", "raw_text", "uncertain"]

PROMPT = """你在帮家长把孩子的门诊病历照片整理成电子记录。请逐字转写照片里的文字，看不清的字用 [?] 表示，
不要猜测补全，不要添加任何医学建议。只输出一个 JSON 对象，字段如下（没有就填空字符串）：
visit_date（就诊日期，YYYY-MM-DD），hospital（医院），department（科室），doctor（医生），
chief_complaint（主诉），diagnosis（诊断，照抄医生写的），treatment（处理/处方，照抄），
advice（医嘱，照抄），follow_up（复诊或复查要求，照抄原话，例如“3天后复诊”），
raw_text（全部文字的逐行转写），uncertain（看不清或不确定的地方，字符串数组）。"""

MOCK_RESULT = {
    "visit_date": "2026-11-15", "hospital": "示例市儿童医院（演示）", "department": "儿科门诊",
    "doctor": "（演示）", "chief_complaint": "发热 1 天，咳嗽",
    "diagnosis": "急性上呼吸道感染", "treatment": "（演示数据，略）",
    "advice": "多饮水，注意休息；体温超过 38.5℃ 时按医嘱处理；如出现精神差、呼吸急促及时就诊",
    "follow_up": "3天后复诊；1周后复查血常规",
    "raw_text": "（演示）门诊病历\n主诉：发热1天，咳嗽\n诊断：急性上呼吸道感染\n医嘱：多饮水……\n3天后复诊，1周后复查血常规",
    "uncertain": ["医生签名（演示）"],
}


class MockOCR(Plugin):
    manifest = Manifest(kind="ocr", provider="mock", title="病历识别（演示）", is_mock=True,
                        data_categories=["病历照片（只保存在本机）"],
                        notes="不论上传什么图片都返回同一份虚构病历，用来演示“识别 → 核对 → 生成提醒”。")

    def read(self, image_bytes: bytes, mime: str) -> dict:
        return dict(MOCK_RESULT)


class VLMOCR(Plugin):
    manifest = Manifest(kind="ocr", provider="vlm", title="病历识别（视觉大模型）", is_mock=False,
                        data_categories=["病历照片（会发送给所配置的模型服务商）"],
                        network_hosts=["VLM_BASE_URL 指向的服务商"], requires_user_confirmation=True,
                        tested_on_this_machine=True,   # Kimi k3 vision, 2026-11-16
                        setup=["VLM_BASE_URL", "VLM_API_KEY", "VLM_MODEL（例如 qwen-vl-max）"],
                        notes="上传前页面会提示：照片会发送给模型服务商。")

    def read(self, image_bytes: bytes, mime: str) -> dict:
        out = vision_json(image_bytes, mime, PROMPT)
        return {k: out.get(k, [] if k == "uncertain" else "") for k in FIELDS}


def build():
    if settings.ocr_provider == "vlm" and settings.vlm_ready():
        return VLMOCR()
    return MockOCR()
