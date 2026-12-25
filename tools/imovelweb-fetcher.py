#!/usr/bin/env python3
"""Fetcher da ImovelWeb com navegador real (Playwright) no Mac residencial.

Escuta SOMENTE no IP da tailnet: GET /fetch?url=<absoluta imovelweb>
Responde o HTML renderizado (200) ou o status do portal via header X-Status.
Perfil persistente em ~/.imovelweb-profile (cookies/sessao do Cloudflare).
Uso: imovelweb-fetcher.py [bind_ip] [porta]  (padrao 100.118.93.87 8898)
"""
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BIND = sys.argv[1] if len(sys.argv) > 1 else "100.118.93.87"
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8898
PROFILE = os.path.expanduser("~/.imovelweb-profile")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
LOCK = threading.Lock()


def fetch_page(url):
    from playwright.sync_api import sync_playwright
    headed = os.environ.get("FETCHER_HEADED") == "1"
    args = ["--disable-blink-features=AutomationControlled"]
    if headed:  # fora da tela: nao abre janela para o usuario
        args.append("--window-position=-32000,-32000")
    with LOCK, sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            PROFILE, headless=not headed, user_agent=UA, locale="pt-BR",
            timezone_id="America/Sao_Paulo",
            viewport={"width": 1366, "height": 768},
            args=args)
        try:
            ctx.add_init_script(
                'Object.defineProperty(navigator,"webdriver",{get:()=>undefined});'
                'window.chrome={runtime:{}};')
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            html = ""
            status = 0
            for _ in range(3):
                resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
                status = resp.status if resp else 0
                for _i in range(10):
                    t = page.title().lower()
                    if "moment" not in t and "momento" not in t and "attention" not in t:
                        break
                    page.mouse.move(400, 300)
                    page.wait_for_timeout(2500)
                try:
                    page.mouse.wheel(0, 600)
                except Exception:
                    pass
                page.wait_for_timeout(2500)
                html = page.content()
                if "data-to-posting" in html:
                    status = 200
                    break
                page.reload(wait_until="domcontentloaded", timeout=60000)
            return status, html
        finally:
            ctx.close()


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        u = urlparse(self.path)
        if u.path != "/fetch":
            self.send_response(404); self.end_headers(); return
        target = (parse_qs(u.query).get("url") or [""])[0]
        if urlparse(target).netloc not in ("www.imovelweb.com.br", "imovelweb.com.br"):
            self.send_response(400); self.end_headers(); return
        try:
            status, html = fetch_page(target)
        except Exception as e:
            self.send_response(502); self.end_headers()
            self.wfile.write(f"erro fetcher: {type(e).__name__}".encode())
            return
        body = html.encode("utf-8", "ignore")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("X-Status", str(status))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print(f"imovelweb-fetcher em {BIND}:{PORT}", flush=True)
    ThreadingHTTPServer((BIND, PORT), H).serve_forever()
