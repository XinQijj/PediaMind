"""Generate fictional medical-record photos (with ground truth) to test record reading.

Why synthetic: real record photos found online contain other people's health data, and without
the true text we could not measure accuracy. All names, hospitals and values here are invented.

  python scripts/make_test_records.py ../tools/fonts tests/fixtures/records

Output per record: <id>.jpg / .png plus <id>.json with the ground-truth fields and follow-ups.
Fonts: system SimHei / SimSun / KaiTi, plus two SIL-OFL handwriting fonts from google/fonts
(志莽行书 ZhiMangXing, 刘建毛草 LiuJianMaoCao) placed in the fonts folder.
"""
import json
import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

WIN = Path(r"C:\Windows\Fonts")


def font(path, size, index=0):
    return ImageFont.truetype(str(path), size, index=index)


def wrap(draw, text, fnt, width):
    lines, cur = [], ""
    for ch in text:
        if draw.textlength(cur + ch, font=fnt) > width:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    return lines + ([cur] if cur else [])


def perspective_coeffs(src, dst):
    a = []
    for (x, y), (u, v) in zip(dst, src):
        a.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        a.append([0, 0, 0, x, y, 1, -v * x, -v * y])
    b = np.array([c for pt in src for c in pt], dtype=float)
    return np.linalg.solve(np.array(a, dtype=float), b).tolist()


def photo_effects(img, rng, tilt=0.03, shadow=0.25, noise=6, blur=0.6, bg=(70, 66, 60)):
    """Phone-photo look: perspective tilt on a table-colored background, uneven light, noise, blur."""
    w, h = img.size
    pad = int(0.06 * w)
    canvas = Image.new("RGB", (w + 2 * pad, h + 2 * pad), bg)
    canvas.paste(img, (pad, pad))
    W, H = canvas.size
    j = lambda s: rng.uniform(-s, s) * W
    src = [(0, 0), (W, 0), (W, H), (0, H)]
    dst = [(j(tilt), j(tilt)), (W + j(tilt), j(tilt)), (W + j(tilt), H + j(tilt)), (j(tilt), H + j(tilt))]
    canvas = canvas.transform((W, H), Image.PERSPECTIVE, perspective_coeffs(src, dst), Image.BICUBIC, fillcolor=bg)
    arr = np.asarray(canvas).astype(float)
    yy, xx = np.mgrid[0:H, 0:W]
    light = 1 - shadow * (xx / W) * 0.8 - shadow * (yy / H) * 0.4          # darker to one corner
    arr = arr * light[..., None] + rng.normal(0, noise, arr.shape)
    canvas = Image.fromarray(np.clip(arr, 0, 255).astype("uint8"))
    return canvas.filter(ImageFilter.GaussianBlur(blur))


def printed_record(out_dir, rng):
    W, H = 1240, 1754
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    hei, song = WIN / "simhei.ttf", WIN / "simsun.ttc"
    d.text((W / 2, 90), "示例市儿童医院", font=font(hei, 56), fill="black", anchor="mm")
    d.text((W / 2, 170), "门 诊 病 历", font=font(hei, 46), fill="black", anchor="mm")
    body = font(song, 30)
    d.text((90, 240), "姓名：小宇      性别：男      年龄：3岁8月", font=body, fill="black")
    d.text((90, 288), "科别：小儿呼吸科      就诊日期：2026-11-12", font=body, fill="black")
    d.line((80, 340, W - 80, 340), fill=(120, 120, 120), width=2)
    sections = [
        ("主诉", "咳嗽3天，发热1天。"),
        ("现病史", "患儿3天前受凉后出现咳嗽，有痰，1天前出现发热，体温最高38.9℃，精神可，食欲稍差，二便正常。"),
        ("既往史", "婴儿期湿疹。"), ("过敏史", "鸡蛋过敏。"),
        ("体格检查", "T 38.2℃，咽充血，双肺呼吸音粗，未闻及明显湿啰音。"),
        ("辅助检查", "血常规：WBC 11.2×10^9/L，N 68%。"),
        ("诊断", "急性支气管炎"),
        ("处理", "雾化吸入治疗；对症退热（按体重计算剂量，见处方）。"),
        ("医嘱", "多饮水，注意休息；3天后复诊，1周后复查血常规；如出现呼吸急促、精神差及时就诊。"),
    ]
    y = 370
    for title, text in sections:
        lines = wrap(d, title + "：" + text, body, W - 180)
        for ln in lines:
            d.text((90, y), ln, font=body, fill="black")
            y += 48
        y += 14
    d.text((W - 420, y + 40), "医生签名：王明（演示）", font=body, fill="black")
    img = photo_effects(img, rng, tilt=0.012, shadow=0.15, noise=4, blur=0.4, bg=(200, 200, 205))
    img.save(out_dir / "record_printed.jpg", quality=88)
    truth = {"visit_date": "2026-11-12", "hospital": "示例市儿童医院", "department": "小儿呼吸科", "doctor": "王明（演示）",
             "chief_complaint": "咳嗽3天，发热1天。", "diagnosis": "急性支气管炎",
             "treatment": "雾化吸入治疗；对症退热（按体重计算剂量，见处方）。",
             "advice": "多饮水，注意休息；3天后复诊，1周后复查血常规；如出现呼吸急促、精神差及时就诊。",
             "follow_up": "3天后复诊，1周后复查血常规",
             "expected_reminders": [["2026-11-15", "复诊"], ["2026-11-19", "复查血常规"]]}
    (out_dir / "record_printed.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8")


def handwritten(out_dir, rng, font_path, name, lines, truth, size=56, ink=(25, 35, 95)):
    W, H = 1100, 1450
    page = Image.new("RGB", (W, H), (250, 247, 236))
    d = ImageDraw.Draw(page)
    for y in range(160, H - 60, 92):                                # ruled lines of a 病历本
        d.line((50, y, W - 50, y), fill=(170, 195, 225), width=2)
    d.line((120, 60, 120, H - 60), fill=(230, 160, 160), width=2)  # margin
    d.text((W / 2, 70), "门诊病历记录", font=font(WIN / "simhei.ttf", 34), fill=(90, 90, 90), anchor="mm")
    fnt = font(font_path, size)
    # wrap long lines so no character falls off the page (cursive fonts are wide)
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    wrapped = []
    for text, indent in lines:
        chunk = ""
        for ch in text:
            if probe.textlength(chunk + ch, font=fnt) * 1.05 > W - 220 - indent:
                wrapped.append((chunk, indent))
                chunk = ch
            else:
                chunk += ch
        wrapped.append((chunk, indent))
    y = 115
    for text, indent in wrapped:
        layer = Image.new("RGBA", (W, 130), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        x = 140 + indent
        for ch in text:                                             # per-character jitter = hand feel
            ld.text((x, 30 + rng.uniform(-4, 4)), ch, font=fnt, fill=ink + (255,))
            x += ld.textlength(ch, font=fnt) * rng.uniform(0.88, 1.05) + (6 if ch in "，。：；" else 0)
        layer = layer.rotate(rng.uniform(-1.6, 1.6), resample=Image.BICUBIC, center=(140, 65))
        page.paste(layer, (0, y), layer)
        y += 92
    img = photo_effects(page, rng)
    img.save(out_dir / f"{name}.jpg", quality=82)
    (out_dir / f"{name}.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    fonts, out_dir = Path(sys.argv[1]), Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(20261116)
    random.seed(20261116)
    printed_record(out_dir, rng)
    handwritten(out_dir, rng, fonts / "ZhiMangXing-Regular.ttf", "record_handwritten", [
        ("2026.11.14     儿科门诊", 0), ("咳嗽2天，流涕，无发热", 0), ("查：咽稍红，双肺呼吸音清", 0),
        ("诊：急性上呼吸道感染", 0), ("处理：对症治疗", 0), ("嘱：多饮水，5天后复诊，不适随诊", 0), ("李（演示）", 560)],
        {"visit_date": "2026-11-14", "hospital": "", "department": "儿科门诊", "doctor": "李（演示）",
         "chief_complaint": "咳嗽2天，流涕，无发热", "diagnosis": "急性上呼吸道感染", "treatment": "对症治疗",
         "advice": "多饮水，5天后复诊，不适随诊", "follow_up": "5天后复诊，不适随诊",
         "expected_reminders": [["2026-11-19", "复诊"]]})
    handwritten(out_dir, rng, fonts / "LiuJianMaoCao-Regular.ttf", "record_cursive", [
        ("2026年11月15日  小儿消化科", 0), ("腹泻1天，每日4-5次，稀水样便，无血", 0), ("精神可，尿量正常", 0),
        ("诊：急性胃肠炎", 0), ("嘱：口服补液，清淡饮食，2天后复诊", 0), ("张（演示）", 560)],
        {"visit_date": "2026-11-15", "hospital": "", "department": "小儿消化科", "doctor": "张（演示）",
         "chief_complaint": "腹泻1天，每日4-5次，稀水样便，无血", "diagnosis": "急性胃肠炎", "treatment": "",
         "advice": "口服补液，清淡饮食，2天后复诊", "follow_up": "2天后复诊",
         "expected_reminders": [["2026-11-17", "复诊"]]}, size=60, ink=(20, 20, 40))
    for p in sorted(out_dir.iterdir()):
        print(p.name, p.stat().st_size)


if __name__ == "__main__":
    main()
