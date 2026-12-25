"""Busca de Imoveis — API REST + dashboard + agendador de scrapes.

API publica (para um futuro app consumir):
  GET  /api/health
  GET  /api/listings?max_total=&min_bedrooms=&min_parking=&portal=&bairro=&search_id=&only_new=&limit=
  GET  /api/listings/{id}
  GET  /api/searches            POST /api/searches        DELETE /api/searches/{id}
  POST /api/scrapes/run         GET  /api/scrapes
  GET  /api/sources             GET  /api/stats
  GET  /docs (OpenAPI automatico do FastAPI)

Seguranca opcional: se API_TOKEN estiver definida, escrita e scrape exigem
header X-API-Key. Sem a variavel (lab local), tudo aberto.
"""
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

try:
    from . import db
    from .connectors import CONNECTORS, LABELS, geocode, enrich_fees, PROXIES
except ImportError:  # execucao direta (python main.py / testes)
    import db
    from connectors import CONNECTORS, LABELS, geocode, enrich_fees, PROXIES

API_TOKEN = os.environ.get("API_TOKEN", "")
INTERVALO = int(os.environ.get("SCRAPE_INTERVAL_MINUTES", "60"))
STATIC = Path(__file__).parent / "static"

app = FastAPI(title="Busca de Imoveis", version="1.0.0",
              description="Busca unificada de aluguel: QuintoAndar, VivaReal, ZAP, "
                          "ImovelWeb, Auxiliadora Predial e Chaves na Mao.")
FRONT = {"name": "Busca de Imoveis — Porto Alegre e regiao"}


def guard(x_api_key: str | None):
    if API_TOKEN and x_api_key != API_TOKEN:
        raise HTTPException(403, "X-API-Key invalida")


def run_search(search):
    """Roda todos os portais da busca; devolve resumo. UPSERT + historico."""
    portals = [p.strip() for p in (search.get("portals") or "").split(",") if p.strip()]
    resumo = []
    for src in portals:
        if src == "zap" and PROXIES:
            time.sleep(8)  # mesmo grupo/IP do VivaReal: respira entre um e outro
        fn = CONNECTORS.get(src)
        if not fn:
            continue
        try:
            listings, status, msg = fn(search)
        except Exception as e:  # um portal quebrado nao derruba os outros
            listings, status, msg = [], "error", f"{type(e).__name__}: {e}"
        found = new = 0
        if listings:
            found, new = db.upsert_many(listings)
        db.log_run(search["id"], src, status, found, new, msg)
        resumo.append({"source": src, "label": LABELS.get(src, src),
                       "status": status, "found": found, "new": new, "message": msg})
    return resumo


def due(s):
    if not s.get("last_run_at"):
        return True
    try:
        last = datetime.fromisoformat(s["last_run_at"])
    except Exception:
        return True
    return datetime.now(timezone.utc) - last >= timedelta(minutes=int(s.get("intervalo_min") or INTERVALO))


def scheduler():
    while True:
        try:
            for s in db.searches():
                if s.get("ativo") and due(s):
                    run_search(s)
        except Exception as e:  # nunca derruba o processo
            import traceback; traceback.print_exc()
        time.sleep(60)


def seed():
    try:
        from . import bairros_poa
    except ImportError:
        import bairros_poa
    existentes = db.searches()
    if existentes:
        # canoniza os bairros das buscas salvas (ex.: "Centro Historico" -> canonico)
        for s in existentes:
            toks = [bairros_poa.canonical(t.strip()) or t.strip()
                    for t in (s.get("bairros") or "").split(",")]
            toks = [t for t in dict.fromkeys(toks) if t]
            novo = ",".join(toks)
            portais = [p.strip() for p in (s.get("portals") or "").split(",") if p.strip()]
            for _novo in ("guarida", "wimoveis", "creditoreal", "rentola"):
                if _novo not in portais:
                    portais.append(_novo)
            upd = {**s, "bairros": novo, "portals": ",".join(portais)}
            # filtro padrao inicial pedido: ate 2500 total, 1+ quartos, 1+ vaga
            if (s.get("nome") or "").startswith("Porto Alegre") and s.get("max_total") is None:
                upd.update({"max_total": 2500, "min_bedrooms": 1, "min_parking": 1})
            # padrao inicial em todas as regioes: limpa os bairros da busca
            # padrao antiga (so se ela ainda estiver com a lista original)
            _antigo = {"Centro Histórico", "Cidade Baixa", "Bom Fim", "Rio Branco",
                       "Moinhos de Vento", "Farroupilha", "Floresta", "São Geraldo",
                       "Navegantes", "Menino Deus", "Praia de Belas", "Santa Cecília",
                       "Santana", "Auxiliadora"}
            _centro = set(bairros_poa.REGIOES["Centro (RGP-1)"])
            if (s.get("nome") or "").startswith("Porto Alegre") \
                    and set(toks) in (_antigo, _centro):
                upd["bairros"] = ""
                if s.get("nome") == "Porto Alegre — Centro":
                    upd["nome"] = "Porto Alegre (todas as regiões)"
            if upd != s:
                db.save_search(upd)
        return
    db.save_search({
        "nome": "Porto Alegre (todas as regiões)",
        "cidade": "Porto Alegre", "uf": "RS",
        "bairros": "",
        "max_total": 2500, "min_bedrooms": 1, "min_parking": 1,
        "intervalo_min": INTERVALO,
    })


def geocoder():
    """Geocodifica lotes pendentes via Nominatim (max. 1 req/s, politica do servico)."""
    while True:
        try:
            lote = db.pending_geocode(20)
            for l in lote:
                r = geocode(l.get("endereco"), l.get("bairro"),
                            l.get("cidade") or "Porto Alegre", l.get("uf") or "RS")
                if r:
                    db.mark_geocoded(l["id"], r[0], r[1])
                else:
                    db.mark_geocoded(l["id"], None, None)
                time.sleep(1.1)
            if not lote:
                time.sleep(60)
        except Exception:
            time.sleep(60)


def enrich_one(l):
    """Uma tentativa de enriquecer (detalhe proprio ou do irmao Viva/ZAP).
    Retorna True se conseguiu gravar algo util."""
    condo, iptu, total, parking, detail = enrich_fees(l["url"], l["source"])
    if parking is None and l["source"] in ("vivareal", "zap"):
        # detalhe do outro portal (mesmo imovel/grupo) destrava
        with db.conn() as c:
            sib = c.execute(
                "SELECT url,source FROM listings WHERE external_id=? "
                "AND source!=? AND url IS NOT NULL LIMIT 1",
                (l["external_id"], l["source"])).fetchone()
        if sib:
            c2, i2, t2, p2, d2 = enrich_fees(sib["url"], sib["source"])
            if p2 is not None:
                condo, iptu, total, parking, detail = c2, i2, t2, p2, d2
    if condo is None and iptu is None and parking is None:
        return False  # detalhe bloqueado/falhou: nao gasta tentativa
    db.mark_fees(l["id"], condo, iptu, total, parking, detail)
    return True


def fees_enricher():
    """Completa condominio/IPTU/vagas dos anuncios pela pagina de detalhe
    (lotes, com pausa entre requests). Roda sempre: novos entram na fila."""
    while True:
        try:
            lote = db.pending_fees(25)
            algum_ok = False
            for l in lote:
                if enrich_one(l):
                    algum_ok = True
                    time.sleep(1.0)
            if not lote or not algum_ok:
                time.sleep(30 if lote else 60)
            elif PROXIES:
                time.sleep(20)  # nao disputar o IP residencial com a varredura
        except Exception:
            time.sleep(60)


@app.on_event("startup")
def boot():
    db.init()
    seed()
    threading.Thread(target=scheduler, daemon=True).start()
    threading.Thread(target=lambda: [run_search(s) for s in db.searches()
                                     if s.get("ativo")], daemon=True).start()
    threading.Thread(target=geocoder, daemon=True).start()
    threading.Thread(target=fees_enricher, daemon=True).start()


@app.get("/api/health")
def health():
    return {"ok": True, "service": "busca-imoveis", **db.stats()}


@app.get("/api/stats")
def stats():
    return db.stats()


@app.get("/api/sources")
def sources():
    st = db.stats()
    last = {}
    for r in st["ultimos_scrapes"]:
        last.setdefault(r["source"], r)
    out = []
    for src, label in LABELS.items():
        r = last.get(src)
        out.append({"source": src, "label": label,
                    "active_listings": st["por_portal"].get(src, 0),
                    "last_status": r["status"] if r else None,
                    "last_message": r["message"] if r else None,
                    "last_run_at": r["ran_at"] if r else None})
    return out


@app.get("/api/bairros")
def bairros():
    """94 bairros oficiais agrupados por regiao (RGP), com contagem de anuncios."""
    try:
        from . import bairros_poa
    except ImportError:
        import bairros_poa
    counts = db.bairro_counts()
    regioes = []
    for nome, bl in bairros_poa.REGIOES.items():
        regioes.append({"nome": nome,
                        "bairros": [{"nome": b, "ativos": counts.get(b, 0)} for b in bl]})
    conhecidos = {b for bl in bairros_poa.REGIOES.values() for b in bl}
    outros = [{"nome": b, "ativos": n} for b, n in sorted(counts.items())
              if b not in conhecidos]
    return {"regioes": regioes, "outros": outros, "total_bairros": len(conhecidos)}


@app.get("/api/listings")
def listings(max_total: float | None = None, min_bedrooms: int | None = None,
             min_parking: int | None = None, portal: str | None = None,
             bairro: str | None = None, search_id: int | None = None,
             regiao: str | None = None, bairros: str | None = None,
             bbox: str | None = None, order: str | None = None,
             favorites: bool = False, ref_lat: float | None = None, ref_lon: float | None = None,
             only_new: bool = False, limit: int = 120, offset: int = 0):
    q = {"max_total": max_total, "min_bedrooms": min_bedrooms,
         "min_parking": min_parking, "portal": portal, "bairro": bairro,
         "search_id": search_id, "regiao": regiao, "bairros": bairros, "bbox": bbox,
         "order": order or "nearest", "favorites": favorites,
         "ref_lat": ref_lat, "ref_lon": ref_lon,
         "only_new": only_new, "limit": limit, "offset": offset}
    total, items = db.query_listings(q)
    return {"count": total, "items": items}


@app.get("/api/export")
def export_rows(limit: int = 5000):
    """Linhas cruas ativas (para carga inicial entre ambientes)."""
    with db.conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM listings WHERE active=1 ORDER BY id LIMIT ?", (min(limit, 20000),))]
    return {"count": len(rows), "listings": rows}


@app.post("/api/ingest")
async def ingest(request: Request, x_api_key: str | None = Header(None)):
    """Upsert em lote de anuncios vindos de outro ambiente (carga inicial)."""
    guard(x_api_key)
    data = await request.json()
    listings = data.get("listings") or []
    if not isinstance(listings, list):
        raise HTTPException(400, "listings deve ser lista")
    total = 0
    novos = 0
    for i in range(0, len(listings), 200):
        f, n = db.upsert_many(listings[i:i + 200])
        total += f; novos += n
    return {"ingested": total, "new": novos}


@app.get("/api/listings/{lid}")
def listing(lid: int):
    with db.conn() as c:
        r = c.execute("SELECT * FROM listings WHERE id=?", (lid,)).fetchone()
    if not r:
        raise HTTPException(404, "anuncio nao encontrado")
    return dict(r)


@app.post("/api/listings/{lid}/favorite")
async def toggle_favorite(lid: int, request: Request, x_api_key: str | None = Header(None)):
    """Alterna favorito ou forca {"favorite": true/false} (inclui duplicados)."""
    guard(x_api_key)
    try:
        body = await request.json()
    except Exception:
        body = {}
    r = db.toggle_favorite(lid, body.get("favorite"))
    if r is None:
        raise HTTPException(404, "anuncio nao encontrado")
    favorited, ids = r
    return {"favorited": favorited, "ids": ids}


@app.post("/api/listings/{lid}/enrich")
def enrich_listing(lid: int, x_api_key: str | None = Header(None)):
    """Repara um anuncio na hora (taxas/vagas pelo detalhe, com fallback irmao)."""
    guard(x_api_key)
    with db.conn() as c:
        row = c.execute("SELECT id,source,external_id,url FROM listings WHERE id=?",
                        (lid,)).fetchone()
    if not row:
        raise HTTPException(404, "anuncio nao encontrado")
    ok = enrich_one(dict(row))
    with db.conn() as c:
        r = c.execute("SELECT parking,condo,iptu,total_cost FROM listings WHERE id=?",
                      (lid,)).fetchone()
    return {"ok": ok, **(dict(r) if r else {})}


@app.get("/api/searches")
def list_searches():
    return db.searches()


@app.post("/api/searches")
async def create_search(request: Request, x_api_key: str | None = Header(None)):
    guard(x_api_key)
    data = await request.json()
    sid = db.save_search(data)
    return {"id": sid}


@app.delete("/api/searches/{sid}")
def remove_search(sid: int, x_api_key: str | None = Header(None)):
    guard(x_api_key)
    db.delete_search(sid)
    return {"ok": True}


@app.post("/api/scrapes/run")
async def scrape_run(request: Request, x_api_key: str | None = Header(None)):
    guard(x_api_key)
    try:
        body = await request.json()
    except Exception:
        body = {}
    sid = body.get("search_id")
    targets = [db.get_search(sid)] if sid else [s for s in db.searches() if s.get("ativo")]
    # roda em thread: a varredura (1-2 min) nao trava mais a API/dashboard
    import asyncio
    def _trabalho():
        resumo = []
        for s in targets:
            if s:
                resumo.append({"search_id": s["id"], "nome": s["nome"], "portals": run_search(s)})
        return resumo
    resumo = await asyncio.to_thread(_trabalho)
    return {"runs": resumo}


@app.get("/api/scrapes")
def scrapes(limit: int = 30):
    with db.conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM scrape_runs ORDER BY id DESC LIMIT ?", (min(limit, 200),))]


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest",
                        media_type="application/manifest+json",
                        headers={"Cache-Control": "no-cache"})


@app.get("/sw.js")
def service_worker():
    # na raiz para o escopo do PWA ser "/" (script em /static so controlaria /static)
    # no-cache: o navegador sempre compara os bytes e atualiza o PWA sozinho
    return FileResponse(STATIC / "sw.js", media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/",
                                 "Cache-Control": "no-cache, no-store, must-revalidate"})


@app.get("/")
def root():
    return FileResponse(STATIC / "index.html",
                        headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"error": str(exc)})
