"""Generate IMCS-21 test predictions with a local model (4-bit Qwen3, optionally with the trained LoRA adapter).

    python training/infer_local.py --name qwen3-4b-base   --zero-shot                [--ids ...] [--limit N]
    python training/infer_local.py --name pediamind-imcs  --adapter PATH_TO_LORA     [--ids ...]

--zero-shot  the base model gets the same prompt as Kimi (task, vocabulary, conventions, one example)
--adapter    the fine-tuned model gets the short training instruction only (as during training)
Greedy decoding, 4-bit NF4 weights with bf16 compute (the same quantisation as QLoRA training).
Batches are built by length under a token budget; results are appended to
data/derived/imcs21_eval/preds/<name>.jsonl so an interrupted run resumes.

GPU memory is capped (--mem-gb, default 5 GB on the 8 GB card; other apps use up to 1.6 GB). On this Windows laptop, running the
GPU out of memory crashed the whole computer twice (bug check 0x20001 HYPERVISOR_ERROR, Arg1 0x28 =
hypervisor IOMMU; same signature as microsoft/WSL#40732). With the cap PyTorch raises an ordinary
out-of-memory error first; the batch is then split in half and retried.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.knowledge.imcs_task import INSTRUCTION, zero_shot_prompt  # noqa: E402

SFT = ROOT / "data" / "derived" / "imcs21_sft"
PRED = ROOT / "data" / "derived" / "imcs21_eval" / "preds"
DEFAULT_BASE = ROOT.parent / "tools" / "models" / "Qwen3-4B-Instruct-2507"


def cap_memory(gb):
    total = torch.cuda.get_device_properties(0).total_memory
    torch.cuda.set_per_process_memory_fraction(min(0.95, gb * 2**30 / total), 0)


def load(base, adapter=None):
    tok = AutoTokenizer.from_pretrained(base)
    tok.padding_side = "left"
    q = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                           bnb_4bit_compute_dtype=torch.bfloat16)
    model = AutoModelForCausalLM.from_pretrained(base, quantization_config=q, dtype=torch.bfloat16,
                                                 device_map={"": 0}, attn_implementation="sdpa")
    if adapter:
        from peft import PeftModel
        model = PeftModel.from_pretrained(model, adapter)
    model.eval()
    return tok, model


def messages_for(inp, zero_shot_system=None):
    if zero_shot_system:
        return [{"role": "system", "content": zero_shot_system}, {"role": "user", "content": inp}]
    return [{"role": "user", "content": INSTRUCTION + "\n" + inp}]   # LLaMA-Factory alpaca: prompt + "\n" + query


def generate_safe(tok, model, prompts, max_new_tokens):
    """Generate; on CUDA out-of-memory split the batch in half instead of overflowing GPU memory."""
    try:
        return generate(tok, model, prompts, max_new_tokens)
    except torch.OutOfMemoryError:
        oom = True              # retry after leaving the except block so the failed attempt's tensors are freed
    if oom:
        import gc
        gc.collect()
        torch.cuda.empty_cache()
        if len(prompts) == 1:
            raise RuntimeError("out of GPU memory even for a single prompt")
        h = len(prompts) // 2
        print(f"  out of memory at batch {len(prompts)}, splitting", flush=True)
        return generate_safe(tok, model, prompts[:h], max_new_tokens) + generate_safe(tok, model, prompts[h:], max_new_tokens)


@torch.inference_mode()
def generate(tok, model, prompts, max_new_tokens):
    enc = tok(prompts, return_tensors="pt", padding=True, add_special_tokens=False).to(model.device)
    out = model.generate(**enc, max_new_tokens=max_new_tokens, do_sample=False, temperature=None, top_p=None,
                         top_k=None, pad_token_id=tok.pad_token_id)
    return tok.batch_decode(out[:, enc["input_ids"].shape[1]:], skip_special_tokens=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--base", default=str(DEFAULT_BASE))
    ap.add_argument("--adapter")
    ap.add_argument("--zero-shot", action="store_true")
    ap.add_argument("--ids")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--max-new-tokens", type=int, default=768)
    ap.add_argument("--token-budget", type=int, default=6000, help="padded tokens (prompt + new) per batch")
    ap.add_argument("--max-batch", type=int, default=6)
    ap.add_argument("--mem-gb", type=float, default=5.0, help="hard cap on GPU memory used by this process")
    a = ap.parse_args()

    tests = [json.loads(x) for x in (SFT / "test.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    if a.ids:
        keep = set(Path(a.ids).read_text().split())
        tests = [t for t in tests if t["id"] in keep]
    PRED.mkdir(parents=True, exist_ok=True)
    out = PRED / f"{a.name}.jsonl"
    done = {json.loads(x)["id"] for x in out.read_text(encoding="utf-8").splitlines() if x.strip()} if out.exists() else set()
    todo = [t for t in tests if t["id"] not in done]
    if a.limit:
        todo = todo[: a.limit]
    print(f"{len(done)} done, {len(todo)} to go -> {out.name}", flush=True)
    if not todo:
        return

    system = None
    if a.zero_shot:
        ex = json.loads((SFT / "zero_shot.json").read_text(encoding="utf-8"))
        system = zero_shot_prompt(ex["input"], ex["output"])
    cap_memory(a.mem_gb)
    tok, model = load(a.base, a.adapter)
    for t in todo:
        t["prompt"] = tok.apply_chat_template(messages_for(t["input"], system), tokenize=False, add_generation_prompt=True)
        t["n"] = len(tok(t["prompt"], add_special_tokens=False)["input_ids"])
    todo.sort(key=lambda t: t["n"])

    batches, cur = [], []
    for t in todo:
        if cur and ((len(cur) + 1) * (t["n"] + a.max_new_tokens) > a.token_budget or len(cur) >= a.max_batch):
            batches.append(cur)
            cur = []
        cur.append(t)
    if cur:
        batches.append(cur)

    t_all, n_done = time.time(), 0
    for i, b in enumerate(batches):
        t0 = time.time()
        texts = generate_safe(tok, model, [t["prompt"] for t in b], a.max_new_tokens)
        dt = time.time() - t0
        torch.cuda.empty_cache()
        with out.open("a", encoding="utf-8") as f:
            for t, text in zip(b, texts):
                f.write(json.dumps({"id": t["id"], "output": text, "prompt_tokens": t["n"],
                                    "seconds": round(dt / len(b), 2)}, ensure_ascii=False) + "\n")
        n_done += len(b)
        el = time.time() - t_all
        print(f"batch {i + 1}/{len(batches)} size {len(b)} prompt~{b[-1]['n']} {dt:.0f}s | {n_done}/{len(todo)} "
              f"eta {el / n_done * (len(todo) - n_done) / 60:.0f} min | peak {torch.cuda.max_memory_allocated() / 2**30:.1f} GiB",
              flush=True)


if __name__ == "__main__":
    main()
