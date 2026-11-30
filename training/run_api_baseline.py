"""Zero-shot baseline through the OpenAI-compatible API configured in .env (Kimi in this project).

    python training/run_api_baseline.py [--ids data/derived/imcs21_sft/test_subset200.txt] [--limit N] [--workers 4]
    python training/run_api_baseline.py --balance

The model gets the same zero-shot prompt as base Qwen (task, 331-name symptom vocabulary, conventions,
one worked example from the training split) and one test dialogue per call. Results are appended to
data/derived/imcs21_eval/preds/<model>.jsonl, so an interrupted run resumes where it stopped.
Token usage is recorded per call (field "usage") to report the cost.
"""
import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import settings  # noqa: E402
from app.knowledge.imcs_task import zero_shot_prompt  # noqa: E402

SFT = ROOT / "data" / "derived" / "imcs21_sft"
PRED = ROOT / "data" / "derived" / "imcs21_eval" / "preds"


def balance():
    url = settings.llm_base_url.rstrip("/") + "/users/me/balance"
    r = requests.get(url, headers={"Authorization": f"Bearer {settings.llm_api_key}"}, timeout=20)
    return r.json().get("data", r.json())


def call(system, user, max_tokens=4000):
    payload = {"model": settings.llm_model, "max_tokens": max_tokens,
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
               "response_format": {"type": "json_object"}}
    if settings.llm_reasoning_effort:
        payload["reasoning_effort"] = settings.llm_reasoning_effort
    else:
        payload["temperature"] = 0
    err = None
    for attempt in range(5):
        try:
            r = requests.post(settings.llm_base_url.rstrip("/") + "/chat/completions", json=payload, timeout=180,
                              headers={"Authorization": f"Bearer {settings.llm_api_key}"})
            if r.status_code == 429 or r.status_code >= 500:
                err = f"HTTP {r.status_code}"
                time.sleep(5 * (attempt + 1))
                continue
            r.raise_for_status()
            d = r.json()
            return d["choices"][0]["message"]["content"], d.get("usage", {})
        except requests.RequestException as e:
            err = e
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"API failed after retries: {err}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--balance", action="store_true")
    a = ap.parse_args()
    if not settings.llm_ready():
        sys.exit("LLM_* is not configured in .env")
    if a.balance:
        print(json.dumps(balance(), ensure_ascii=False))
        return
    ex = json.loads((SFT / "zero_shot.json").read_text(encoding="utf-8"))
    system = zero_shot_prompt(ex["input"], ex["output"])
    tests = [json.loads(x) for x in (SFT / "test.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    if a.ids:
        keep = set(Path(a.ids).read_text().split())
        tests = [t for t in tests if t["id"] in keep]
    PRED.mkdir(parents=True, exist_ok=True)
    out = PRED / f"{settings.llm_model}.jsonl"
    done = set()
    if out.exists():
        done = {json.loads(x)["id"] for x in out.read_text(encoding="utf-8").splitlines() if x.strip()}
    todo = [t for t in tests if t["id"] not in done][: a.limit] if a.limit else [t for t in tests if t["id"] not in done]
    print(f"{len(done)} done, {len(todo)} to go, model {settings.llm_model}", flush=True)
    lock = threading.Lock()

    def work(t):
        t0 = time.time()
        text, usage = call(system, t["input"])
        with lock, out.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"id": t["id"], "output": text, "usage": usage, "seconds": round(time.time() - t0, 1)},
                               ensure_ascii=False) + "\n")
        return usage

    n = 0
    with ThreadPoolExecutor(a.workers) as pool:
        for usage in pool.map(work, todo):
            n += 1
            if n % 10 == 0:
                print(f"{n}/{len(todo)} last usage {usage}", flush=True)
    print("finished", n)


if __name__ == "__main__":
    main()
