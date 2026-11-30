"""Serve the IMCS-21 fine-tuned models on this computer with a minimal OpenAI-compatible API.

    python training/serve_local_model.py [--port 8001] [--mem-gb 4.5]

One 4-bit Qwen3-4B base with two LoRA adapters, chosen by the request's "model" field:
  pediamind-imcs21   record model: symptoms + record draft (training/qlora_imcs21.yaml)
  pediamind-ask      question model: the next symptom a pediatrician would ask about (training/qlora_inquiry.yaml)
  qwen3-4b-base      the base model without adapter (evaluation only)

POST /v1/chat/completions  {"model", "messages", "max_tokens", "stop": [..], "n": beams, "prefill": ".."}
     -> {"choices": [{"message": {"content"}}, ...]}   (n > 1 = beam search, best first)
GET  /v1/models, /health

Why not llamafactory-cli api: on this laptop running the 8 GB GPU out of memory crashes Windows
(bug check 0x20001, see infer_local.py). This server caps its own GPU memory, answers one request at a
time (a lock), uses greedy decoding / beam search, and listens on 127.0.0.1 only.
"""
import argparse
import sys
import threading
import time
from pathlib import Path

import torch
import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent))
from infer_local import DEFAULT_BASE, cap_memory, load  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT.parent / "tools" / "models"
ADAPTERS = {"pediamind-imcs21": MODELS / "pediamind-imcs21-lora", "pediamind-ask": MODELS / "pediamind-ask-lora"}
BASE_NAME = "qwen3-4b-base"


class Msg(BaseModel):
    role: str
    content: str


class ChatReq(BaseModel):
    model: str = "pediamind-imcs21"
    messages: list[Msg]
    max_tokens: int = 768
    temperature: float = 0.0
    stop: list[str] | None = None
    n: int = 1
    prefill: str = ""


def build_app(tok, model, names):
    app = FastAPI(title="PediaMind local model")
    lock = threading.Lock()

    @app.get("/health")
    def health():
        return {"ok": True, "models": names}

    @app.get("/v1/models")
    def models():
        return {"object": "list", "data": [{"id": n, "object": "model"} for n in names]}

    def _generate(prompt, req):
        enc = tok([prompt], return_tensors="pt", add_special_tokens=False).to(model.device)
        n = max(1, min(int(req.n), 5))
        kw = dict(max_new_tokens=min(int(req.max_tokens), 768), do_sample=False, temperature=None, top_p=None,
                  top_k=None, pad_token_id=tok.pad_token_id)
        if req.stop:
            kw.update(stop_strings=req.stop, tokenizer=tok)
        if n > 1:
            kw.update(num_beams=n, num_return_sequences=n, early_stopping=True)
        with torch.inference_mode():
            if req.model == BASE_NAME and hasattr(model, "disable_adapter"):
                with model.disable_adapter():
                    out = model.generate(**enc, **kw)
            else:
                if req.model != BASE_NAME:
                    model.set_adapter(req.model)
                out = model.generate(**enc, **kw)
        texts = tok.batch_decode(out[:, enc["input_ids"].shape[1]:], skip_special_tokens=True)
        if req.stop:                                   # cut at the first stop string, as OpenAI does
            for i, t in enumerate(texts):
                cut = min([t.find(s) for s in req.stop if s in t] or [len(t)])
                texts[i] = t[:cut]
        return [req.prefill + t for t in texts]

    @app.post("/v1/chat/completions")
    def chat(req: ChatReq):
        if req.model not in names:
            raise HTTPException(404, f"unknown model {req.model}; available: {names}")
        prompt = tok.apply_chat_template([m.model_dump() for m in req.messages], tokenize=False,
                                         add_generation_prompt=True) + req.prefill
        n_in = len(tok(prompt, add_special_tokens=False)["input_ids"])
        if n_in > 3000:
            raise HTTPException(413, "input too long")
        t0 = time.time()
        with lock:                                   # one generation at a time keeps memory bounded
            try:
                texts = _generate(prompt, req)
            except torch.OutOfMemoryError:
                torch.cuda.empty_cache()
                raise HTTPException(503, "GPU memory limit reached, try again")
            torch.cuda.empty_cache()
        return {"id": f"local-{int(t0 * 1000)}", "object": "chat.completion", "model": req.model,
                "choices": [{"index": i, "finish_reason": "stop", "message": {"role": "assistant", "content": t}}
                            for i, t in enumerate(texts)],
                "usage": {"prompt_tokens": n_in, "seconds": round(time.time() - t0, 2)}}

    return app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8001)
    ap.add_argument("--base", default=str(DEFAULT_BASE))
    ap.add_argument("--mem-gb", type=float, default=4.5)
    a = ap.parse_args()
    cap_memory(a.mem_gb)
    tok, model = load(a.base, None)
    from peft import PeftModel
    names = []
    for name, path in ADAPTERS.items():
        if not (path / "adapter_config.json").exists():
            print(f"adapter {name} not found at {path}, skipped", flush=True)
            continue
        if not names:
            model = PeftModel.from_pretrained(model, str(path), adapter_name=name)
        else:
            model.load_adapter(str(path), adapter_name=name)
        names.append(name)
    model.eval()
    names.append(BASE_NAME)
    print(f"models {names} loaded, GPU memory {torch.cuda.memory_allocated() / 2**30:.1f} GiB; "
          f"serving on http://127.0.0.1:{a.port}/v1", flush=True)
    uvicorn.run(build_app(tok, model, names), host="127.0.0.1", port=a.port, log_level="info")


if __name__ == "__main__":
    main()
