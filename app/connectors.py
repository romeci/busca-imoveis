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

# Proxy opcional (ex.: http://100.x.x.x:8899 do MacBook via Tailscale) para
# portais que bloqueiam o IP de datacenter do servidor. Vazio = direto.
PROXY_URL = os.environ.get("PROXY_URL", "")
_OPENER = (urllib.request.build_opener(urllib.request.ProxyHandler(
    {"http": PROXY_URL, "https": PROXY_URL})) if PROXY_URL else None)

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
    try:
        abrir = _OPENER.open if (proxy and _OPENER) else urllib.request.urlopen
        with abrir(req, timeout=25) as r:
            return r.status, r.read().decode("utf-8", "ignore")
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
                ext = re.search(r"id-(\d+)", url or "") or re.search(r"/(\d+)\s*$", url or "")
                rent = num(offers.get("price"))
                out.append({
                    "source": source,
                    "external_id": ext.group(1) if ext else slug(url + name),
                    "title": name, "url": url if url.startswith("http") else None,
                    "photo": img if isinstance(img, str) and img.startswith("http") else None,
                    "rent": rent, "condo": None, "iptu": None, "condo_iptu": None,
                    "total_cost": rent,
                    "bedrooms": item.get("numberOfBedrooms"),
                    "bathrooms": item.get("numberOfBathroomsTotal") or item.get("numberOfBathrooms"),
                    "parking": parking or None, "area": num(floor.get("value")) if isinstance(floor, dict) else None,
                    "bairro": bairro,
                    "endereco": addr.get("streetAddress"),
                    "cidade": addr.get("addressLocality"),
                    "lat": geo_num(geo.get("latitude")) if isinstance(geo, dict) else None,
                    "lon": geo_num(geo.get("longitude")) if isinstance(geo, dict) else None,
                    "tipo": t, "furnished": False,
                })
    return out


def _parking_from_dom(html, listings):
    """Vagas nem sempre vem no JSON-LD; busca 'N vagas' no card (DOM) do anuncio."""
    body = re.sub(r"<script.*?</script>", "", html, flags=re.S)
    body = re.sub(r"<!--[^>]*-->", "", body)
    for l in listings:
        if l.get("parking") is not None:
            continue
        m = re.search(rf'id-{re.escape(str(l["external_id"]))}[\"/]', body)
        if not m:
            # ultimo recurso: slug do anuncio diz "com garagem"
            if l.get("url") and "com-garagem" in l["url"]:
                l["parking"] = 1
            continue
        fim = m.start() + 15000
        for nm in re.finditer(r'id-(\d{7,})[\"/]', body[m.start() + 10:]):
            if nm.group(1) != str(l["external_id"]):
                fim = m.start() + 10 + nm.start()
                break
        win = body[m.start():min(fim, m.start() + 15000)]
        mv = re.search(r"(\d+)\s*vagas?\b", win.lower())
        if mv:
            l["parking"] = int(mv.group(1))
        elif l.get("url") and "com-garagem" in l["url"]:
            l["parking"] = 1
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
    return jsonld_connector("vivareal", url, paginas=(2 if PROXY_URL else 5), proxy=True)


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
    return jsonld_connector("zap", url, paginas=(2 if PROXY_URL else 5), proxy=True)


def imovelweb(search):
    cidade = slug(search.get("cidade", "Porto Alegre"))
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
        bslug = re.search(rf"-{uf}-{cidade}-(.+?)(?:-\d+m2|-RA|/)", href)
        bairro = bslug.group(1).replace("-", " ").title() if bslug else None
        img = re.search(r'<img[^>]+src="([^"]+)"', win)
        out.append({
            "source": "chavesnamao", "external_id": ext,
            "title": f"Imovel - {bairro or ''}".strip(" -"),
            "url": f"https://www.chavesnamao.com.br{href}",
            "photo": img.group(1) if img else None,
            "rent": rent, "condo": None, "iptu": None, "condo_iptu": None,
            "total_cost": rent,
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


CONNECTORS = {
    "quintoandar": quintoandar,
    "vivareal": vivareal,
    "zap": zap,
    "imovelweb": imovelweb,
    "auxiliadora": auxiliadora,
    "chavesnamao": chavesnamao,
}

LABELS = {
    "quintoandar": "QuintoAndar", "vivareal": "VivaReal", "zap": "ZAP Imoveis",
    "imovelweb": "ImovelWeb", "auxiliadora": "Auxiliadora Predial",
    "chavesnamao": "Chaves na Mao",
}
