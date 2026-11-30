"""Pack only what the website needs into dist/pediamind-site.zip, to upload to a cloud server.

Leaves out .env (keys), app_data/ (family data), data/ (research data), .venv, docs and tests.
Usage (from the pediamind folder):  python scripts/pack_for_server.py
Then:  scp dist/pediamind-site.zip root@<server-ip>:/opt/      (see docs/部署指南.md)
"""
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ["Dockerfile", ".dockerignore", "docker-compose.yml", "requirements-app.txt", ".env.example",
         "registration_links.example.json", "deploy/Caddyfile"]
DIRS = ["app"]


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    out = ROOT / "dist" / "pediamind-site.zip"
    out.parent.mkdir(exist_ok=True)
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in FILES:
            z.write(ROOT / f, f"pediamind/{f}")
            n += 1
        for d in DIRS:
            for p in sorted((ROOT / d).rglob("*")):
                if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".log"):
                    z.write(p, f"pediamind/{p.relative_to(ROOT).as_posix()}")
                    n += 1
    names = zipfile.ZipFile(out).namelist()
    assert not any(x.endswith("/.env") or "app_data" in x for x in names), "secrets or data slipped in"
    print(f"{out}  ({n} files, {out.stat().st_size // 1024} KB) — contains no .env and no family data")


if __name__ == "__main__":
    main()
