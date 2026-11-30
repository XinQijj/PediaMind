"""python -m app  -> start the website on http://127.0.0.1:8765 (set HOST / PORT to change).

Behind a reverse proxy (Caddy in docker-compose, or a tunnel) set FORWARDED_ALLOW_IPS to the proxy's
address so the real client IP and https scheme are used (rate limits, Secure cookies).
"""
import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run("app.main:app", host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8765")),
                reload=False, proxy_headers=True,
                forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"))
