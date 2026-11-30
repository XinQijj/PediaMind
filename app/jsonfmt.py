"""Readable layout for the large JSON data files (knowledge base, model weights): one item per line.

    {
     "meta": {
      "source": "...",
      "classes": ["小儿支气管炎", "小儿发热", ...]
     },
     "cases": [
      {"稀便": "1", "大便粘液": "1", ...},
      ...
     ],
     "w": {
      "s:便秘=1": [-0.069, -0.0647, ...],
      ...
     }
    }

Same content as json.dumps (json.loads gives the identical object); only the line breaks differ, so the files
open readably in an editor. Short lists of plain values (<= 30, e.g. the 10 class names or a weight vector) stay
on one line.
"""
import json


def _one(v) -> str:
    return json.dumps(v, ensure_ascii=False, separators=(", ", ": "))


def _block(v, pad: str) -> str:
    if isinstance(v, dict) and v:
        return "{\n" + ",\n".join(f"{pad} {_one(k)}: {_one(x)}" for k, x in v.items()) + f"\n{pad}}}"
    if isinstance(v, list) and v and (len(v) > 30 or any(isinstance(x, (dict, list)) for x in v)):
        return "[\n" + ",\n".join(f"{pad} {_one(x)}" for x in v) + f"\n{pad}]"
    return _one(v)


def dumps(obj: dict) -> str:
    """Top level: one key per line; each value: one entry (dict) or one element (list) per line."""
    return "{\n" + ",\n".join(f" {_one(k)}: {_block(v, ' ')}" for k, v in obj.items()) + "\n}\n"
