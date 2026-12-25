"""Conectores de portais imobiliarios BR (uso pessoal, baixo volume).

Cada conector recebe uma busca (dict) e devolve (listings, status, msg).
status: "ok" | "blocked" (403/anti-bot) | "error".
Nunca tenta contornar protecao anti-bot: se o portal bloqueia, reporta.
"""
import json
import os
import re
import unicodedata
import urllib.request
import urllib.error

# Proxies residenciais opcionais via Tailscale (MacBook e/ou celular Android
# com Termux rodando tools/mac-proxy.py), para portais que bloqueiam o IP de
# datacenter. PROXY_URLS aceita lista separada por virgula (rotacao com
# fallback em caso de 403/erro); PROXY_URL (unica) mantem compatibilidade.
import itertools as _it
PROXIES = [p.strip() for p in (os.environ.get("PROXY_URLS") or os.environ.get("PROXY_URL") or "").split(",") if p.strip()]
PROXY_URL = PROXIES[0] if PROXIES else ""
_ROT = _it.count()
_OPENERS = {p: urllib.request.build_opener(urllib.request.ProxyHandler({"http": p, "https": p}))
            for p in PROXIES}

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


def slug(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def fetch(url: str, proxy: bool = False):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9",
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})

    def once(abrir):
        with abrir(req, timeout=25) as r:
            return r.status, r.read().decode("utf-8", "ignore")

    if proxy and PROXIES:
        base = next(_ROT)
        ultimo = (0, "")
        for j in range(len(PROXIES)):
            op = _OPENERS[PROXIES[(base + j) % len(PROXIES)]]
            try:
                code, corpo = once(op.open)
                if code != 403:
                    return code, corpo
                ultimo = (403, "")
            except urllib.error.HTTPError as e:
                if e.code != 403:
                    return e.code, ""
                ultimo = (403, "")
            except Exception:
                continue
        return ultimo
    try:
        return once(urllib.request.urlopen)
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception:
        return 0, ""


def num(v):
    try:
        return float(str(v).replace(".", "").replace(",", ".")) if isinstance(v, str) else float(v)
    except Exception:
        return None


def geo_num(v):
    """Coordenada decimal (schema.org): '‐30.0111152' NAO e milhar brasileiro."""
    try:
        return float(str(v).replace(",", "."))
    except Exception:
        return None


def total_de(rent, condo, iptu, condo_iptu, totalcost):
    if totalcost is not None:
        return float(totalcost)
    t = 0.0
    seen = False
    for v, grupo in ((rent, 1), (condo, 1), (iptu, 1)):
        if v is not None:
            t += float(v); seen = True
    if not seen and condo_iptu is not None:
        t += float(condo_iptu); seen = True
    if seen and rent is not None and condo is None and iptu is None and condo_iptu is not None:
        pass  # rent ja somado acima; condo_iptu nao somar de novo
    if seen and rent is not None and condo_iptu is not None and condo is None and iptu is None:
        t += float(condo_iptu)
    return t if seen else None


# ---------------------------------------------------------------- QuintoAndar
def quintoandar(search):
    cidade, uf = slug(search.get("cidade", "Porto Alegre")), (search.get("uf") or "RS").lower()
    url = f"https://www.quintoandar.com.br/alugar/imovel/{cidade}-{uf}-brasil"
    qs = []
    if search.get("min_bedrooms"):
        qs.append(f"bedrooms={int(search['min_bedrooms'])}")
    if qs:
        url += "?" + "&".join(qs)
    houses_all = {}
    for pag in range(1, 6):  # ate 5 paginas (~24/pagina, mescladas e deduplicadas)
        u = url + (("&" if "?" in url else "?") + f"page={pag}") if pag > 1 else url
        code, html = fetch(u)
        if code == 403:
            if pag == 1:
                return [], "blocked", "QuintoAndar bloqueou o acesso automatizado (403)"
            break
        if code != 200 or not html:
            if pag == 1:
                return [], "error", f"HTTP {code}"
            break
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if not m:
            if pag == 1:
                return [], "error", "__NEXT_DATA__ nao encontrado"
            break
        try:
            d = json.loads(m.group(1))
            houses_all.update(d["props"]["pageProps"]["initialState"]["houses"])
        except Exception as e:
            if pag == 1:
                return [], "error", f"parse: {e}"
            break
    out = []
    for hid, h in houses_all.items():
        if not isinstance(h, dict):
            continue
        photos = h.get("photos") or []
        foto = None
        if photos and isinstance(photos[0], dict):
            fn = photos[0].get("url")
            if fn:
                foto = fn if fn.startswith("http") else \
                    f"https://www.quintoandar.com.br/img/crop/landscape/540x360/{fn}"
        rent = h.get("rentPrice")
        ci = h.get("condoIptu")
        total = total_de(rent, None, None, ci, h.get("totalCost"))
        out.append({
            "source": "quintoandar", "external_id": str(hid),
            "title": f"{h.get('type') or 'Imovel'} - {h.get('regionName') or h.get('neighbourhood') or ''}".strip(" -"),
            "url": f"https://www.quintoandar.com.br/imovel/{hid}",
            "photo": foto, "rent": rent, "condo": None, "iptu": None,
            "condo_iptu": ci, "total_cost": total,
            "bedrooms": h.get("bedrooms"), "bathrooms": h.get("bathrooms"),
            "parking": h.get("parkingSpots"), "area": h.get("area"),
            "bairro": h.get("neighbourhood") or h.get("regionName"),
            "endereco": (h.get("address") or {}).get("address"),
            "cidade": (h.get("address") or {}).get("city") or search.get("cidade"),
            "lat": h.get("lat") or h.get("latitude"), "lon": h.get("lon") or h.get("lng") or h.get("longitude"),
            "tipo": h.get("type"), "furnished": bool(h.get("isFurnished")),
        })
    return out, "ok", f"{len(out)} anuncios"


# ------------------------------------------------------- JSON-LD (generico)
def _ldjson_listings(html, source):
    out = []
    for mm in re.finditer(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            j = json.loads(mm.group(1))
        except Exception:
            continue
        stack = [j]
        seen = 0
        while stack and seen < 400:
            seen += 1
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node); continue
            if not isinstance(node, dict):
                continue
            for k in ("@graph", "itemListElement", "item", "mainEntity"):
                v = node.get(k)
                if isinstance(v, (list, dict)):
                    stack.append(v)
            offers = node.get("offers")
            t = node.get("@type")
            if offers and t in ("RealEstateListing", "Apartment", "Residence",
                                "House", "Product", "Accommodation", "SingleFamilyResidence"):
                if isinstance(offers, list):
                    offers = offers[0]
                item = offers.get("itemOffered") or node
                if not isinstance(item, dict):
                    item = node
                addr = item.get("address") or {}
                geo = item.get("geo") or {}
                img = node.get("image") or item.get("image")
                if isinstance(img, dict):
                    img = img.get("url") or img.get("contentUrl")
                elif isinstance(img, list) and img:
                    img = img[0].get("url") if isinstance(img[0], dict) else img[0]
                parking = 0
                for a in (item.get("amenityFeature") or []):
                    if "vaga" in str(a.get("name", "")).lower():
                        parking = int(num(a.get("value")) or 0)
                def _qtd(v):
                    if isinstance(v, dict):
                        return num(v.get("value"))
                    return num(v)
                floor = item.get("floorSize") or {}
                name = node.get("name") or ""
                bairro = None
                parts = [p.strip() for p in name.split(" - ") if p.strip()]
                if len(parts) >= 3:
                    bairro = parts[-2]  # formato Auxiliadora: "Apto - Bairro - Cidade"
                else:
                    mb = re.search(r"\bem\s+([^,]+),\s*[^,]+$", name)  # Viva/ZAP: "...em Bairro, Cidade"
                    bairro = mb.group(1).strip() if mb else None
                if isinstance(addr, dict) and addr.get("addressLocality") and bairro \
                        and bairro.lower() == str(addr["addressLocality"]).lower():
                    bairro = None
                url = node.get("url") or (node.get("@id") or "")
                ext = (re.search(r"id-(\d+)", url or "") or re.search(r"/(\d+)\s*$", url or "")
                       or re.search(r"-(p[0-9a-z]{5,})(?:[/?&#]|$)", url or ""))
                rent = num(offers.get("price"))
                out.append({
                    "source": source,
                    "external_id": ext.group(1) if ext else slug(url + name),
                    "title": name, "url": url if url.startswith("http") else None,
                    "photo": img if isinstance(img, str) and img.startswith("http") else None,
                    "rent": rent, "condo": None, "iptu": None, "condo_iptu": None,
                    "total_cost": rent,
                    "bedrooms": _qtd(item.get("numberOfBedrooms")),
                    "bathrooms": _qtd(item.get("numberOfBathroomsTotal") or item.get("numberOfBathrooms")),
                    "parking": parking or None, "area": num(floor.get("value")) if isinstance(floor, dict) else None,
                    "bairro": bairro or ((re.search(r",\s*([^,]+),\s*Porto Alegre", name) or [None, None])[1] if re.search(r",\s*([^,]+),\s*Porto Alegre", name) else None),
                    "endereco": addr.get("streetAddress"),
                    "cidade": addr.get("addressLocality"),
                    "lat": geo_num(geo.get("latitude")) if isinstance(geo, dict) else None,
                    "lon": geo_num(geo.get("longitude")) if isinstance(geo, dict) else None,
                    "tipo": t, "furnished": False,
                })
    return out


def _parking_from_dom(html, listings):
    """Vagas e taxas nem sempre vem no JSON-LD; busca no card (DOM) do anuncio.

    Alem de vagas, extrai Condominio/IPTU do card (formato Grupo OLX:
    'R$ 2.500 /mes Cond. R$ 270 - IPTU R$ 42') e recalcula o total =
    aluguel + condominio + iptu, que e o valor usado pelo filtro preco."""
    body = re.sub(r"<script.*?</script>", "", html, flags=re.S)
    body = re.sub(r"<!--[^>]*-->", "", body)
    body = re.sub(r"<svg.*?</svg>", " ", body, flags=re.S)
    for l in listings:
        m = re.search(rf'id-{re.escape(str(l["external_id"]))}[\"/]', body)
        if not m:
            if l.get("parking") is None and l.get("url") and "com-garagem" in l["url"]:
                l["parking"] = 1
            continue
        fim = m.start() + 15000
        # fronteira = inicio do PROXIMO card (o title dele pode vir antes
        # do href com o id; id sozinho vazaria o "1 vaga" do vizinho)
        for nm in re.finditer(r'data-ds-component="DS-Card"|<a[^>]+href="[^"]*id-(\d{7,})', body[m.start() + 10:]):
            if nm.group(1) and nm.group(1) == str(l["external_id"]):
                continue
            fim = m.start() + 10 + nm.start()
            break
        win = body[m.start():min(fim, m.start() + 15000)]
        texto = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", win))
        if l.get("parking") is None:
            mv = re.search(r"(\d+)\s*vagas?\b", texto.lower())
            if mv:
                l["parking"] = int(mv.group(1))
            elif l.get("url") and "com-garagem" in l["url"]:
                l["parking"] = 1
        if l.get("condo") is None and l.get("condo_iptu") is None:
            mc = (re.search(r"Cond\.?\s*R\$\s*([\d.,]+)", texto)
                  or re.search(r"R\$\s*([\d.,]+)\s*Condomin", texto))
            if mc:
                l["condo"] = num(mc.group(1).replace(".", "").replace(",", "."))
        if l.get("iptu") is None and l.get("condo_iptu") is None:
            mi = (re.search(r"IPTU\s*R\$\s*([\d.,]+)", texto)
                  or re.search(r"R\$\s*([\d.,]+)\s*(?:de\s+)?IPTU\b", texto))
            if mi:
                l["iptu"] = num(mi.group(1).replace(".", "").replace(",", "."))
        if (l.get("condo") is not None or l.get("iptu") is not None) \
                and l.get("rent") is not None:
            l["total_cost"] = float(l["rent"]) + float(l.get("condo") or 0) \
                + float(l.get("iptu") or 0)
    return listings


def jsonld_connector(source, url, paginas=1, param_pagina="pagina", proxy=False):
    """Busca 1..paginas do portal, mescla e deduplica; anexa vagas do DOM."""
    import time as _t
    ded, seen, status, msg = [], set(), "ok", ""
    for pag in range(1, paginas + 1):
        if pag > 1 and proxy:
            _t.sleep(6)  # IP residencial compartilhado: espacar para nao levar rate-limit
        u = url + (("&" if "?" in url else "?") + f"{param_pagina}={pag}") if pag > 1 else url
        code, html = fetch(u, proxy=proxy)
        if code == 403:
            if pag == 1:
                return [], "blocked", "Portal bloqueou o acesso automatizado (403/Cloudflare)"
            break
        if code != 200 or not html:
            if pag == 1:
                return [], "error", f"HTTP {code}"
            break
        for o in _parking_from_dom(html, _ldjson_listings(html, source)):
            if o["external_id"] in seen:
                continue
            seen.add(o["external_id"]); ded.append(o)
        msg = f"{len(ded)} anuncios"
    return ded, status, msg or f"{len(ded)} anuncios"


UF_NOME = {"rs": "rio-grande-do-sul", "sc": "santa-catarina", "pr": "parana",
           "sp": "sao-paulo", "rj": "rio-de-janeiro", "mg": "minas-gerais",
           "ba": "bahia", "df": "distrito-federal", "go": "goias", "pe": "pernambuco"}


def vivareal(search):
    cidade = slug(search.get("cidade", "Porto Alegre"))
    uf = UF_NOME.get((search.get("uf") or "rs").lower(), (search.get("uf") or "rs").lower())
    url = f"https://www.vivareal.com.br/aluguel/{uf}/{cidade}/apartamento_residencial/"
    qs = []
    if search.get("min_bedrooms"):
        qs.append(f"quartos={int(search['min_bedrooms'])}")
    if search.get("min_parking"):
        qs.append(f"vagas={int(search['min_parking'])}")
    if search.get("max_total"):
        qs.append(f"precos-de-aluguel=ate-{int(search['max_total'])}")
    if qs:
        url += "?" + "&".join(qs)
    return jsonld_connector("vivareal", url, paginas=5, proxy=True)


def zap(search):
    cidade, uf = slug(search.get("cidade", "Porto Alegre")), (search.get("uf") or "rs").lower()
    url = f"https://www.zapimoveis.com.br/aluguel/apartamentos/{uf}+{cidade}/"
    qs = []
    if search.get("min_bedrooms"):
        qs.append(f"quartos={int(search['min_bedrooms'])}")
    if search.get("min_parking"):
        qs.append(f"vagas={int(search['min_parking'])}")
    if search.get("max_total"):
        qs.append(f"precos-de-aluguel=ate-{int(search['max_total'])}")
    if qs:
        url += "?" + "&".join(qs)
    return jsonld_connector("zap", url, paginas=5, proxy=True)


def _imovelweb_url(search):
    """URL SEO filtrada da ImovelWeb (apartamentos-aluguel-<cidade>-<uf>-...)."""
    cidade = slug(search.get("cidade", "Porto Alegre"))
    uf = (search.get("uf") or "RS").lower()
    partes = [cidade, uf]
    if search.get("min_bedrooms"):
        n = int(search["min_bedrooms"])
        partes.append(f"mais-de-{n}-{'quartos' if n > 1 else 'quarto'}")
    if search.get("min_parking"):
        n = int(search["min_parking"])
        partes.append(f"mais-de-{n}-{'vagas' if n > 1 else 'vaga'}")
    if search.get("max_total"):
        partes.append(f"menos-{int(search['max_total'])}-reales")
    return f"https://www.imovelweb.com.br/apartamentos-aluguel-{'-'.join(partes)}.html"


def _fetch_imovelweb_browser(url):
    """Busca via Chromium real (Playwright) com contexto persistente.

    So no lab Kiri (IMOVELWEB_BROWSER=1): o perfil em disco guarda os
    cookies (cf_clearance/__cf_bm renovados pelo proprio navegador).
    Retorna (status_http, html)."""
    import threading
    lock = globals().setdefault("_IW_LOCK", threading.Lock())
    with lock:
        try:
            from playwright.sync_api import sync_playwright
        except Exception as e:
            return 0, f"playwright indisponivel: {e}"
        profile = os.environ.get("IMOVELWEB_PROFILE_DIR", "/data/imovelweb-profile")
        ua = os.environ.get("IMOVELWEB_UA") or (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
        try:
            with sync_playwright() as p:
                ctx = p.chromium.launch_persistent_context(
                    profile, headless=os.environ.get("IMOVELWEB_HEADED") != "1",
                    user_agent=ua, locale="pt-BR",
                    timezone_id="America/Sao_Paulo",
                    viewport={"width": 1366, "height": 768},
                    args=["--no-sandbox", "--disable-dev-shm-usage",
                          "--disable-blink-features=AutomationControlled"])
                try:
                    ctx.add_init_script(
                        'Object.defineProperty(navigator,"webdriver",{get:()=>undefined});'
                        'window.chrome={runtime:{}};')
                    page = ctx.pages[0] if ctx.pages else ctx.new_page()
                    html = ""
                    for _tent in range(3):
                        page.goto(url, wait_until="domcontentloaded", timeout=60000)
                        for _ in range(10):  # espera o desafio JS assentar
                            titulo = page.title().lower()
                            if "moment" not in titulo and "momento" not in titulo \
                                    and "attention" not in titulo:
                                break
                            page.mouse.move(400, 300)
                            page.wait_for_timeout(3000)
                        try:
                            page.mouse.wheel(0, 600)
                        except Exception:
                            pass
                        page.wait_for_timeout(2500)
                        html = page.content()
                        if "data-to-posting" in html:
                            break
                        page.reload(wait_until="domcontentloaded", timeout=60000)
                    status = 403 if ("moment" in page.title().lower()
                                     or "momento" in page.title().lower()) else 200
                    return status, html
                finally:
                    ctx.close()
        except Exception as e:
            return 0, f"erro navegador: {type(e).__name__}: {e}"


def _imovelweb_cards(html, search, source="imovelweb", domain="www.imovelweb.com.br"):
    """Anuncios dos cards DOM da ImovelWeb (data-to-posting/data-id)."""
    body = re.sub(r"<script.*?</script>", "", html, flags=re.S)
    body = re.sub(r"<svg.*?</svg>", " ", body, flags=re.S)
    out, seen = [], set()
    marks = [m.start() for m in re.finditer(r'data-to-posting="', body)]
    for idx, pos in enumerate(marks):
        ini = marks[idx - 1] if idx else max(0, pos - 400)
        fim = marks[idx + 1] if idx + 1 < len(marks) else min(len(body), pos + 12000)
        win = body[max(0, pos - 400):fim]
        mid = re.search(r'data-id="(\d+)"', win[:500])
        hrefm = re.search(r'data-to-posting="([^"]+)"', win)
        if not mid or not hrefm:
            continue
        ext = mid.group(1)
        if ext in seen:
            continue
        seen.add(ext)
        href = hrefm.group(1).split("?")[0].replace("&amp;", "&")
        url = href if href.startswith("http") else f"https://www.imovelweb.com.br{href}"
        texto = re.sub(r"<[^>]+>", " ", win)
        texto = re.sub(r"\s+", " ", texto)
        precos = [num(p.replace(".", "").replace(",", ".")) for p in
                  re.findall(r"R\$\s*([\d.,]+)", texto)]
        precos = [p for p in precos if p and 200 <= p <= 100000]
        rent = precos[0] if precos else None
        condo = iptu = None
        mc = (re.search(r"R\$\s*([\d.,]+)\s*Condomin", texto)
              or re.search(r"[Cc]ondom[íi]nio[^R$]{0,40}R\$\s*([\d.,]+)", texto))
        if mc:
            condo = num(mc.group(1).replace(".", "").replace(",", "."))
        mi = (re.search(r"R\$\s*([\d.,]+)\s*(?:de\s+)?IPTU", texto)
              or re.search(r"IPTU[^R$]{0,40}R\$\s*([\d.,]+)", texto))
        if mi:
            iptu = num(mi.group(1).replace(".", "").replace(",", "."))
        total = total_de(rent, condo, iptu, None, None)
        def _n(pat):
            m = re.search(pat, texto, re.I)
            return int(m.group(1)) if m else None
        img = re.search(r'<img[^>]+src="(https://[^"]+)"', win)
        alt = re.search(r'<img[^>]+alt="([^"]+)"', win)
        bslug = (re.search(r"-em-([a-z0-9-]+?)-\d{6,}\.html", href)
                 or re.search(r"-em-([a-z0-9-]+?)-rs-", href))
        bairro = bslug.group(1).replace("-", " ").title() if bslug else None
        if not bairro:
            mb = re.search(r"\bem\s+([A-Za-zÀ-ú][^·,()]{2,40}?)\s*(?:[-–]|,)\s*RS\b", texto)
            bairro = mb.group(1).strip().title() if mb else None
        endereco = None
        ma = re.search(r"([A-ZÀ-Ú][^<>·]{4,90}?,\s*\d+)\s+([^,·]{2,45}?),\s*Porto Alegre", texto)
        if ma:
            endereco = ma.group(1).strip()
            bairro = ma.group(2).strip()
        out.append({
            "source": source, "external_id": ext,
            "title": (alt.group(1) if alt else f"Imovel - {bairro or ''}").strip(),
            "url": (url if url.startswith("http") else f"https://{domain}{url}"),
            "photo": img.group(1) if img else None,
            "rent": rent, "condo": condo, "iptu": iptu, "condo_iptu": None,
            "total_cost": total,
            "bedrooms": _n(r"(\d+)\s*quartos?"), "bathrooms": _n(r"(\d+)\s*banheiros?"),
            "parking": _n(r"(\d+)\s*vagas?"), "area": _n(r"(\d+)\s*m²"),
            "bairro": bairro, "endereco": endereco,
            "cidade": search.get("cidade") or "Porto Alegre",
            "lat": None, "lon": None, "tipo": None, "furnished": False,
        })
    return out


def _fetch_via_fetcher(url):
    """Busca a pagina pelo servico fetcher no Mac (navegador real residencial)."""
    import urllib.parse as _up
    base = os.environ.get("IMOVELWEB_FETCHER_URL", "").rstrip("/")
    req = urllib.request.Request(
        f"{base}/fetch?url={_up.quote(url, safe='')}",
        headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return int(r.headers.get("X-Status") or r.status), r.read().decode("utf-8", "ignore")
    except Exception as e:
        return 0, f"fetcher: {type(e).__name__}: {e}"


def imovelweb(search):
    cidade = slug(search.get("cidade", "Porto Alegre"))
    if os.environ.get("IMOVELWEB_FETCHER_URL"):
        url = _imovelweb_url(search)
        code, html = _fetch_via_fetcher(url)
        cards = _imovelweb_cards(html, search) if html else []
        if not cards and (code == 403 or "Just a moment" in html[:3000]
                          or "Um momento" in html[:3000]):
            return [], "blocked", "ImovelWeb/Cloudflare desafiou o navegador do Mac (403)"
        if not cards and code != 200:
            return [], "error", f"HTTP {code}"
        return cards, "ok", f"{len(cards)} anuncios"
    if os.environ.get("IMOVELWEB_BROWSER") == "1":
        url = _imovelweb_url(search)
        code, html = _fetch_imovelweb_browser(url)
        cards = _imovelweb_cards(html, search) if html else []
        if not cards and (code == 403 or "Just a moment" in html[:3000]
                          or "Um momento" in html[:3000]):
            return [], "blocked", "ImovelWeb/Cloudflare desafiou o navegador (403)"
        if not cards and code != 200:
            return [], "error", f"HTTP {code}"
        raw = cards or _parking_from_dom(html, _ldjson_listings(html, "imovelweb"))
        ded, seen = [], set()
        for o in raw:
            if o["external_id"] in seen:
                continue
            seen.add(o["external_id"]); ded.append(o)
        return ded, "ok", f"{len(ded)} anuncios"
    return jsonld_connector("imovelweb",
                            f"https://www.imovelweb.com.br/imoveis-aluguel-{cidade}.html",
                            proxy=True)


def auxiliadora(search):
    cidade, uf = slug(search.get("cidade", "Porto Alegre")), (search.get("uf") or "rs").lower()
    return jsonld_connector("auxiliadora",
                            f"https://www.auxiliadorapredial.com.br/alugar/residencial/{uf}+{cidade}",
                            paginas=3)


# ------------------------------------------------------------- Chaves na Mao
def _cnm_page(html, uf, cidade, search, seen):
    # NB: dedup local aqui; `seen` global e do wrapper (nao compartilhar!)
    body = re.sub(r"<script.*?</script>", "", html, flags=re.S)
    out, local = [], set()
    for mm in re.finditer(r'href="(/imovel/[^"]*?/id-(\d+)/)"', body):
        href, ext = mm.group(1), mm.group(2)
        if ext in local:
            continue
        local.add(ext)
        win = body[max(0, mm.start() - 600): mm.start() + 2600]
        prices = [num(p.replace(".", "").replace(",", ".")) for p in
                  re.findall(r"R\$\s*([\d.,]+)", re.sub(r"<!--[^>]*-->", "", win))]
        prices = [p for p in prices if p and 300 <= p <= 30000]
        rent = prices[0] if prices else None
        q = re.search(r"-(\d+)-quartos?", href)
        area = re.search(r"-(\d+)m2", href)
        mv = re.search(r"(\d+)\s*vagas?\b", win.lower())
        parking = int(mv.group(1)) if mv else None
        _txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", win))
        _mc = (re.search(r"Cond\.?\s*R\$\s*([\d.,]+)", _txt)
               or re.search(r"R\$\s*([\d.,]+)\s*Condomin", _txt))
        _mi = (re.search(r"IPTU\s*R\$\s*([\d.,]+)", _txt)
               or re.search(r"R\$\s*([\d.,]+)\s*(?:de\s+)?IPTU\b", _txt))
        condo = num(_mc.group(1).replace(".", "").replace(",", ".")) if _mc else None
        iptu = num(_mi.group(1).replace(".", "").replace(",", ".")) if _mi else None
        bslug = re.search(rf"-{uf}-{cidade}-(.+?)(?:-\d+m2|-RA|/)", href)
        bairro = bslug.group(1).replace("-", " ").title() if bslug else None
        img = re.search(r'<img[^>]+src="([^"]+)"', win)
        out.append({
            "source": "chavesnamao", "external_id": ext,
            "title": f"Imovel - {bairro or ''}".strip(" -"),
            "url": f"https://www.chavesnamao.com.br{href}",
            "photo": img.group(1) if img else None,
            "rent": rent, "condo": condo, "iptu": iptu, "condo_iptu": None,
            "total_cost": total_de(rent, condo, iptu, None, None),
            "bedrooms": int(q.group(1)) if q else None, "bathrooms": None,
            "parking": parking, "area": int(area.group(1)) if area else None,
            "bairro": bairro, "endereco": None, "cidade": search.get("cidade"),
            "lat": None, "lon": None, "tipo": None, "furnished": False,
        })
    return out


def chavesnamao(search):
    cidade, uf = slug(search.get("cidade", "Porto Alegre")), (search.get("uf") or "rs").lower()
    base = f"https://www.chavesnamao.com.br/imoveis-para-alugar/{uf}-{cidade}/"
    out, seen = [], set()
    for pag in range(1, 4):
        u = base + (f"?pagina={pag}" if pag > 1 else "")
        code, html = fetch(u)
        if code == 403:
            if pag == 1:
                return [], "blocked", "Chaves na Mao bloqueou o acesso automatizado (403)"
            break
        if code != 200 or not html:
            if pag == 1:
                return [], "error", f"HTTP {code}"
            break
        for o in _cnm_page(html, uf, cidade, search, seen):
            if o["external_id"] in seen:
                continue
            seen.add(o["external_id"]); out.append(o)
    return out, "ok", f"{len(out)} anuncios"


def enrich_fees(url, source):
    """Condominio/IPTU/vagas da pagina de detalhe (bloco 'Valores').

    Formato Grupo OLX: 'Aluguel R$ 2.300/mês Condomínio R$ 827/mês IPTU R$ 82
    Valor total previsto R$ 3.209' e faixa '... Banheiros 1 Vagas 1 ...'
    ('Vagas --' = sem vaga). Retorna (condo, iptu, total_previsto, parking)."""
    code, html = fetch(url, proxy=source in ("vivareal", "zap", "imovelweb"))
    if code != 200 or not html:
        return None, None, None, None, {}
    texto = re.sub(r"<script.*?</script>", "", html, flags=re.S)
    texto = re.sub(r"<svg.*?</svg>", " ", texto, flags=re.S)
    texto = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", texto))
    def _val(pats, base=None):
        for p in pats:
            m = re.search(p, base if base is not None else texto)
            if m:
                return num(m.group(1).replace(".", "").replace(",", "."))
        return None
    condo = _val([r"Condom[íi]nio\s*R\$\s*([\d.,]+)", r"Cond\.?\s*R\$\s*([\d.,]+)",
                  r"R\$\s*([\d.,]+)\s*Condomin"])
    iptu = _val([r"IPTU[^R$]{0,25}R\$\s*([\d.,]+)", r"R\$\s*([\d.,]+)\s*(?:de\s+)?IPTU\b",
                 r"IPTU\s*R\$\s*([\d.,]+)"])
    total = _val([r"Valor total previsto[^R$]{0,15}R\$\s*([\d.,]+)"])
    # vagas: trecho de caracteristicas (Metragem...Publicado) e a verdade
    seg = texto
    i1, i2 = texto.find("Metragem"), texto.find("Publicado", texto.find("Metragem"))
    if i1 >= 0 and i2 > i1:
        seg = texto[i1:i2]
    # com a faixa de caracteristicas achada, ela e a verdade (ausencia = 0)
    parking = _val([r"Quantidade de vagas\s*(\d+)", r"\bVagas\s*(\d+)"],
                   base=seg if seg is not texto else None)
    if parking is None:
        parking = 0  # detalhe OK mas sem vagas listadas = sem vaga
    # demais campos conferidos no detalhe (mesma faixa + Localizacao)
    detail = {}
    def _n(pat, base):
        m = re.search(pat, base)
        return int(m.group(1)) if m else None
    detail["area"] = _n(r"Metragem\s*([\d.]+)\s*m²", seg) or _n(r"Metragem\s*([\d.]+)\s*m²", texto)
    if isinstance(detail["area"], float):
        detail["area"] = int(detail["area"])
    detail["bedrooms"] = _n(r"Quartos\s*(\d+)", seg)
    detail["bathrooms"] = _n(r"Banheiros\s*(\d+)", seg)
    ml = re.search(r"Localização\s*(.+?)\s*-\s*([A-Za-zÀ-ú][^,]{2,40}?),\s*Porto Alegre", texto)
    if ml:
        detail["endereco"] = ml.group(1).strip()
        detail["bairro"] = ml.group(2).strip()
    return condo, iptu, total, (int(parking) if parking is not None else None), detail


def geocode(endereco, bairro, cidade, uf):
    """Nominatim (1 req/s no chamador): endereco -> (lat, lon) ou None."""
    import urllib.parse
    partes = [p for p in [endereco, bairro, cidade, uf, "Brasil"] if p]
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
        {"q": ", ".join(partes), "format": "json", "limit": 1, "accept-language": "pt-BR"})
    req = urllib.request.Request(url, headers={"User-Agent": "busca-imoveis/1.0 (uso pessoal)"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
    except Exception:
        return None
    if data:
        return float(data[0]["lat"]), float(data[0]["lon"])
    return None


def _brl(v):
    if v is None:
        return None
    s = re.sub(r"[^\d.,]", "", str(v))
    return num(s.replace(".", "").replace(",", ".")) if s else None


def guarida(search):
    """Guarida (imobiliaria POA): __NEXT_DATA__ search.imoveis estruturado."""
    cidade, uf = slug(search.get("cidade", "Porto Alegre")), (search.get("uf") or "RS").lower()
    out, seen = [], set()
    for tipo_url in (f"residencial/{cidade}-{uf}", f"residencial+comercial/{cidade}-{uf}"):
        base = f"https://guarida.com.br/busca/alugar/{tipo_url}"
        found = False
        for pag in range(1, 4):
            u = base + (f"?pagina={pag}" if pag > 1 else "")
            code, html = fetch(u)
            if code == 403:
                if pag == 1 and not out:
                    return [], "blocked", "Guarida bloqueou o acesso automatizado (403)"
                break
            if code != 200 or not html:
                break
            m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
            if not m:
                break
            try:
                itens = json.loads(m.group(1))["props"]["pageProps"]["search"]["imoveis"]
            except Exception:
                break
            found = True
            for it in itens:
                ext = str(it.get("codigo") or "")
                if not ext or ext in seen:
                    continue
                seen.add(ext)
                props = {p.get("slug"): p.get("valor") for p in it.get("propriedades") or []}
                def _pi(k):
                    try:
                        return int(float(str(props.get(k)).replace(",", ".")))
                    except Exception:
                        return None
                vals = it.get("valores") or {}
                rent, condo, iptu = _brl(vals.get("valor")), _brl(vals.get("condominio")), _brl(vals.get("iptu"))
                foto = (it.get("fotos") or [{}])[0].get("url")
                bairro = (it.get("endereco") or "").split(",")[0].strip() or None
                out.append({
                    "source": "guarida", "external_id": ext,
                    "title": it.get("titulo") or f"{(it.get('tipo') or {}).get('nome') or 'Imovel'} - {bairro or ''}",
                    "url": f"https://guarida.com.br{it.get('url')}" if it.get("url") else f"https://guarida.com.br/imovel/alugar/-/{ext}",
                    "photo": foto, "rent": rent, "condo": condo, "iptu": iptu,
                    "condo_iptu": None,
                    "total_cost": _brl(vals.get("total")) or total_de(rent, condo, iptu, None, None),
                    "bedrooms": _pi("dormitorios"), "bathrooms": _pi("banheiro"),
                    "parking": _pi("vaga"), "area": _pi("area"),
                    "bairro": bairro, "endereco": it.get("logradouro"),
                    "cidade": search.get("cidade"),
                    "lat": geo_num(it.get("latitude")), "lon": geo_num(it.get("longitude")),
                    "tipo": (it.get("tipo") or {}).get("nome"),
                    "furnished": "mobiliado" in ((it.get("caracteristicas") or {}).get("imovel") or []),
                })
        if found:
            break
    return out, "ok", f"{len(out)} anuncios"


def wimoveis(search):
    """Wimoveis (Navent): mesmo DOM de cards da ImovelWeb, mas responde 200."""
    cidade, uf = slug(search.get("cidade", "Porto Alegre")), (search.get("uf") or "rs").lower()
    base = f"https://www.wimoveis.com.br/aluguel/apartamentos/{uf}/{cidade}"
    out, seen = [], set()
    for pag in range(1, 3):
        u = base + (f"?pagina={pag}" if pag > 1 else "")
        code, html = fetch(u, proxy=True)
        if code == 403:
            if pag == 1 and not out:
                return [], "blocked", "Wimoveis bloqueou o acesso automatizado (403)"
            break
        if code != 200 or not html:
            if pag == 1 and not out:
                return [], "error", f"HTTP {code}"
            break
        for o in _imovelweb_cards(html, search, "wimoveis", "www.wimoveis.com.br"):
            if o["external_id"] in seen:
                continue
            seen.add(o["external_id"]); out.append(o)
    return out, "ok", f"{len(out)} anuncios"


def creditoreal(search):
    """Credito Real: __NEXT_DATA__ rentals.results estruturado."""
    cidade, uf = slug(search.get("cidade", "Porto Alegre")), (search.get("uf") or "rs").lower()
    base = f"https://www.creditoreal.com.br/alugueis/{cidade}-{uf}/apartamento-residencial"
    out, seen = [], set()
    for pag in range(1, 4):
        u = base + (f"?pagina={pag}" if pag > 1 else "")
        code, html = fetch(u, proxy=True)
        if code == 403:
            if pag == 1 and not out:
                return [], "blocked", "Credito Real bloqueou o acesso automatizado (403)"
            break
        if code != 200 or not html:
            if pag == 1 and not out:
                return [], "error", f"HTTP {code}"
            break
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if not m:
            break
        try:
            itens = json.loads(m.group(1))["props"]["pageProps"]["rentals"]["results"]
        except Exception:
            break
        hrefs = {mm.group(2).upper(): mm.group(1) for mm in
                 re.finditer(r'href="([^"]*cod-(cr[0-9]+))"', html, re.I)}
        for it in itens:
            ext = str(it.get("code") or "")
            if not ext or ext in seen:
                continue
            seen.add(ext)
            addr = it.get("address") or {}
            ch = it.get("characteristics") or {}
            price = it.get("price")
            rent = it.get("outletPrice") or price
            totv = it.get("totalValue")
            condo_iptu = None
            if totv is not None and price is not None and rent is not None:
                condo_iptu = float(totv) - float(price)
                total = float(rent) + condo_iptu
            else:
                total = float(totv) if totv is not None else rent
            geo = it.get("geolocation") or {}
            href = hrefs.get(ext.upper())
            out.append({
                "source": "creditoreal", "external_id": ext,
                "title": f"{(it.get('type') or {}).get('name') if isinstance(it.get('type'), dict) else 'Imovel'} - {addr.get('neighborhood') or ''}".strip(" -"),
                "url": f"https://www.creditoreal.com.br{href}" if href else f"https://www.creditoreal.com.br/alugueis/{cidade}-{uf}/apartamento-residencial",
                "photo": (it.get("images") or [{}])[0].get("url"),
                "rent": float(rent) if rent is not None else None,
                "condo": None, "iptu": None, "condo_iptu": condo_iptu,
                "total_cost": float(total) if total is not None else None,
                "bedrooms": ch.get("rooms"), "bathrooms": ch.get("bathrooms") or ch.get("banheiros"),
                "parking": ch.get("parking"), "area": ch.get("area"),
                "bairro": addr.get("neighborhood"),
                "endereco": addr.get("street"),
                "cidade": addr.get("city") or search.get("cidade"),
                "lat": geo_num(geo.get("lat") or geo.get("latitude")),
                "lon": geo_num(geo.get("lng") or geo.get("longitude")),
                "tipo": (it.get("type") or {}).get("name") if isinstance(it.get("type"), dict) else None,
                "furnished": False,
            })
    return out, "ok", f"{len(out)} anuncios"


def rentola(search):
    cidade = slug(search.get("cidade", "Porto Alegre"))
    return jsonld_connector("rentola",
                            f"https://rentola.com.br/alugar/apartamento/{cidade}",
                            paginas=2, proxy=True)


CONNECTORS = {
    "quintoandar": quintoandar,
    "vivareal": vivareal,
    "zap": zap,
    "imovelweb": imovelweb,
    "auxiliadora": auxiliadora,
    "chavesnamao": chavesnamao,
    "guarida": guarida,
    "wimoveis": wimoveis,
    "creditoreal": creditoreal,
    "rentola": rentola,
}

LABELS = {
    "quintoandar": "QuintoAndar", "vivareal": "VivaReal", "zap": "ZAP Imoveis",
    "imovelweb": "ImovelWeb", "auxiliadora": "Auxiliadora Predial",
    "chavesnamao": "Chaves na Mao", "guarida": "Guarida",
    "wimoveis": "Wimoveis", "creditoreal": "Credito Real", "rentola": "Rentola",
}
