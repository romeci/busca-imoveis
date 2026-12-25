"""SQLite: listings, buscas salvas e historico de scrapes."""
import json
import os
import sqlite3
import unicodedata
from datetime import datetime, timezone

DB_PATH = os.environ.get("DB_PATH", "/data/busca-imoveis.db")


def norm(s):
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c)).strip()


def now():
    return datetime.now(timezone.utc).isoformat()


def conn():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init():
    with conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS listings (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          source TEXT NOT NULL, external_id TEXT NOT NULL,
          title TEXT, url TEXT, photo TEXT,
          rent REAL, condo REAL, iptu REAL, condo_iptu REAL, total_cost REAL,
          bedrooms INTEGER, bathrooms INTEGER, parking INTEGER, area REAL,
          bairro TEXT, endereco TEXT, cidade TEXT, uf TEXT,
          lat REAL, lon REAL, tipo TEXT, furnished INTEGER DEFAULT 0,
          dedup_key TEXT,
          first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
          active INTEGER DEFAULT 1, seen_count INTEGER DEFAULT 1, geo_tried INTEGER DEFAULT 0,
          parking_checked INTEGER DEFAULT 0, verified INTEGER DEFAULT 0,
          UNIQUE(source, external_id)
        );
        CREATE INDEX IF NOT EXISTS ix_listings_total ON listings(total_cost);
        CREATE INDEX IF NOT EXISTS ix_listings_seen ON listings(last_seen);
        CREATE TABLE IF NOT EXISTS searches (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          nome TEXT NOT NULL, cidade TEXT DEFAULT 'Porto Alegre', uf TEXT DEFAULT 'RS',
          bbox TEXT, bairros TEXT DEFAULT '',
          max_total REAL, min_bedrooms INTEGER, min_parking INTEGER,
          portals TEXT DEFAULT 'quintoandar,vivareal,zap,imovelweb,auxiliadora,chavesnamao,guarida',
          intervalo_min INTEGER DEFAULT 60, ativo INTEGER DEFAULT 1,
          last_run_at TEXT, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS favorites (
          listing_id INTEGER PRIMARY KEY,
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS scrape_runs (
          -- (geo_tried adicionado por migracao abaixo)
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          search_id INTEGER, source TEXT, status TEXT, found INTEGER DEFAULT 0,
          new_count INTEGER DEFAULT 0, message TEXT, ran_at TEXT NOT NULL
        );
        """)
        cols = {r[1] for r in c.execute("PRAGMA table_info(listings)")}
        if "geo_tried" not in cols:  # banco criado antes da geocodificacao
            c.execute("ALTER TABLE listings ADD COLUMN geo_tried INTEGER DEFAULT 0")
        if "fees_tried" not in cols:  # banco criado antes do enriquecimento de taxas
            c.execute("ALTER TABLE listings ADD COLUMN fees_tried INTEGER DEFAULT 0")
        if "parking_checked" not in cols:  # verificacao de vagas pelo detalhe
            c.execute("ALTER TABLE listings ADD COLUMN parking_checked INTEGER DEFAULT 0")
        if "verified" not in cols:  # campos conferidos na pagina de detalhe
            c.execute("ALTER TABLE listings ADD COLUMN verified INTEGER DEFAULT 0")
        # destrava reparo de vagas falsas (tentativas gastas em rodada bloqueada)
        c.execute("UPDATE listings SET fees_tried=0 WHERE parking=1 AND EXISTS "
                  "(SELECT 1 FROM listings d WHERE d.external_id=listings.external_id "
                  "AND d.source!=listings.source AND d.parking IS NULL)")


def dedup_key(l):
    # v2: mesmo endereco+area+quartos deduplica mesmo com total divergente
    # entre portais (ex.: taxa de servico da Guarida); v1 como fallback
    import re as _re
    end = _re.sub(r",?\s*\d+$", "", norm(l.get("endereco"))).strip()
    area = str(int(l["area"])) if l.get("area") else ""
    bed = str(l.get("bedrooms") or "")
    if end and area and bed:
        return f"addr|{end}|{area}|{bed}"
    return "|".join([
        norm(l.get("bairro")), area,
        bed, str(int(l["total_cost"])) if l.get("total_cost") else "",
    ])


def upsert_many(listings):
    """Retorna (found, new). Marca last_seen; nao desativa sumidos aqui."""
    ts = now()
    new = found = 0
    with conn() as c:
        for l in listings:
            l = dict(l)
            l["dedup_key"] = dedup_key(l)
            l["furnished"] = 1 if l.get("furnished") else 0
            cols = ["source", "external_id", "title", "url", "photo", "rent", "condo",
                    "iptu", "condo_iptu", "total_cost", "bedrooms", "bathrooms", "parking",
                    "area", "bairro", "endereco", "cidade", "uf", "lat", "lon", "tipo",
                    "furnished", "dedup_key"]
            vals = [l.get(k) for k in cols]
            cur = c.execute(
                f"SELECT id FROM listings WHERE source=? AND external_id=?",
                (l["source"], l["external_id"]))
            exists = cur.fetchone()
            if exists:
                # nao deixar o total "so aluguel" da varredura sobrescrever
                # um total ja corrigido com condominio/IPTU conhecidos
                if l.get("condo") is None and l.get("iptu") is None \
                        and l.get("condo_iptu") is None:
                    ex = c.execute("SELECT condo,iptu,condo_iptu,total_cost FROM listings "
                                   "WHERE id=?", (exists["id"],)).fetchone()
                    if ex["condo"] is not None or ex["iptu"] is not None \
                            or ex["condo_iptu"] is not None:
                        l["total_cost"] = ex["total_cost"]
                        vals = [l.get(k) for k in cols]
                sets = ", ".join(f"{k}=COALESCE(?,{k})" for k in cols[2:])
                c.execute(f"""UPDATE listings SET {sets},
                    last_seen=?, active=1, seen_count=seen_count+1
                    WHERE source=? AND external_id=?""",
                          vals[2:] + [ts, l["source"], l["external_id"]])
            else:
                ph = ",".join("?" * (len(cols) + 2))
                c.execute(f"INSERT INTO listings ({','.join(cols)},first_seen,last_seen) "
                          f"VALUES ({ph})", vals + [ts, ts])
                new += 1
            found += 1
    return found, new


def log_run(search_id, source, status, found, new_count, message):
    with conn() as c:
        c.execute("INSERT INTO scrape_runs (search_id,source,status,found,new_count,message,ran_at) "
                  "VALUES (?,?,?,?,?,?,?)",
                  (search_id, source, status, found, new_count, message, now()))
        if search_id:
            c.execute("UPDATE searches SET last_run_at=? WHERE id=?", (now(), search_id))


def searches():
    with conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM searches ORDER BY id")]
    for r in rows:
        r["bbox"] = json.loads(r["bbox"]) if r.get("bbox") else None
    return rows


def get_search(sid):
    for r in searches():
        if r["id"] == sid:
            return r
    return None


def save_search(data):
    ts = now()
    bbox = json.dumps(data["bbox"]) if data.get("bbox") else None
    vals = (data.get("nome") or "Busca", data.get("cidade") or "Porto Alegre",
            data.get("uf") or "RS", bbox, data.get("bairros") or "",
            data.get("max_total"), data.get("min_bedrooms"), data.get("min_parking"),
            data.get("portals") or "quintoandar,vivareal,zap,imovelweb,auxiliadora,chavesnamao,guarida",
            int(data.get("intervalo_min") or 60), 1, ts)
    with conn() as c:
        if data.get("id"):
            c.execute("""UPDATE searches SET nome=?,cidade=?,uf=?,bbox=?,bairros=?,
                max_total=?,min_bedrooms=?,min_parking=?,portals=?,intervalo_min=?,ativo=1
                WHERE id=?""", vals[:10] + (data["id"],))  # ativo=1 e literal no SQL
            return data["id"]
        cur = c.execute("""INSERT INTO searches (nome,cidade,uf,bbox,bairros,max_total,
            min_bedrooms,min_parking,portals,intervalo_min,ativo,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", vals)
        return cur.lastrowid


def delete_search(sid):
    with conn() as c:
        c.execute("DELETE FROM searches WHERE id=?", (sid,))


try:
    from . import bairros_poa
except ImportError:
    import bairros_poa


CENTRO_HISTORICO = (-30.0285, -51.2245)  # Praca da Matriz, Centro Historico


def dist_centro_km(l, ref=None):
    import math
    lat, lon = l.get("lat"), l.get("lon")
    if lat is None or lon is None:
        return None
    la1, lo1 = ref or CENTRO_HISTORICO
    p1, p2 = math.radians(la1), math.radians(lat)
    dphi = math.radians(lat - la1)
    dl = math.radians(lon - lo1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(6371 * 2 * math.asin(math.sqrt(a)), 2)


def parse_bbox(v):
    if not v:
        return None
    if isinstance(v, dict):
        return v
    try:
        a, b, c, d = (float(x) for x in str(v).split(","))
        return {"min_lat": a, "max_lat": b, "min_lon": c, "max_lon": d}
    except Exception:
        return None


def bbox_bairro_keys(bbox):
    """Bairros (canonicos) com anuncios geocodificados dentro do retangulo."""
    if not bbox:
        return set()
    with conn() as c:
        rows = c.execute(
            "SELECT DISTINCT bairro FROM listings WHERE active=1 AND bairro IS NOT NULL "
            "AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
            (bbox["min_lat"], bbox["max_lat"], bbox["min_lon"], bbox["max_lon"])).fetchall()
    return {bairros_poa.bairro_key(r[0]) for r in rows}


def bairro_counts():
    """Anuncios ativos por bairro canonico (para o seletor da UI)."""
    counts = {}
    with conn() as c:
        for (b,) in c.execute("SELECT bairro FROM listings WHERE active=1 AND bairro IS NOT NULL"):
            can = bairros_poa.canonical(b) or b
            counts[can] = counts.get(can, 0) + 1
    return counts


def query_listings(q):
    where, params = ["active=1"], []
    if q.get("portal"):
        fontes = [p.strip() for p in str(q["portal"]).split(",") if p.strip()]
        if len(fontes) == 1:
            where.append("source=?"); params.append(fontes[0])
        elif fontes:
            where.append(f"source IN ({','.join('?' * len(fontes))})"); params.extend(fontes)
    # (verificacao pelo detalhe corrige os valores em segundo plano,
    # mas nao bloqueia listagens: cobertura em primeiro lugar)
    if q.get("max_total"):
        # teto exige total comprovavel: sem condominio/IPTU conhecidos
        # o total e so o aluguel e nao pode ser assumido <= teto
        where.append("total_cost<=? AND (condo IS NOT NULL OR iptu IS NOT NULL "
                     "OR condo_iptu IS NOT NULL)"); params.append(q["max_total"])
    if q.get("min_bedrooms"):
        where.append("bedrooms>=?"); params.append(q["min_bedrooms"])
    if q.get("min_parking"):
        where.append("parking>=?"); params.append(q["min_parking"])

    if q.get("only_new"):
        today = now()[:10]
        where.append("substr(first_seen,1,10)=?"); params.append(today)
    if q.get("favorites"):
        where.append("EXISTS (SELECT 1 FROM favorites f WHERE f.listing_id=listings.id)")
    if q.get("bairro"):
        where.append("bairro LIKE ?"); params.append(f"%{q['bairro']}%")
    if q.get("search_id"):
        s = get_search(q["search_id"])
        if s:
            if s.get("max_total"):
                where.append("total_cost<=? AND (condo IS NOT NULL OR iptu IS NOT NULL "
                             "OR condo_iptu IS NOT NULL)"); params.append(s["max_total"])
            if s.get("min_bedrooms"):
                where.append("bedrooms>=?"); params.append(s["min_bedrooms"])
            if s.get("min_parking"):
                where.append("parking>=?"); params.append(s["min_parking"])

    limit = min(int(q.get("limit") or 120), 500)
    offset = int(q.get("offset") or 0)
    with conn() as c:
        rows = [dict(r) for r in c.execute(
            f"SELECT * FROM listings WHERE {' AND '.join(where)} "
            f"ORDER BY (first_seen LIKE '{now()[:10]}%') DESC, total_cost IS NULL, total_cost ASC "
            f"LIMIT 5000", params)]
    # filtro de regiao: bairros/regiao canonicos (estrito) + bbox do mapa
    bbox = parse_bbox(q.get("bbox"))
    sel_keys = set()
    if q.get("bairros"):
        bl = q["bairros"] if isinstance(q["bairros"], (list, tuple)) else str(q["bairros"]).split(",")
        sel_keys |= {bairros_poa.bairro_key(b) for b in bl if str(b).strip()}
    if q.get("regiao"):
        sel_keys |= {bairros_poa.bairro_key(b) for b in bairros_poa.bairros_da_regiao(q["regiao"])}
    if q.get("search_id"):
        s = get_search(q["search_id"])
        if s:
            # bbox de buscas salvas nao filtra mais (mapa limpo; regiao
            # se define pelos bairros). Parametro bbox explicito segue valendo.
            if not sel_keys and s.get("bairros"):
                sel_keys = {bairros_poa.bairro_key(b) for b in s["bairros"].split(",") if b.strip()}
    if sel_keys or bbox:
        bx_keys = bbox_bairro_keys(bbox)

        def region_ok(r):
            bk = bairros_poa.bairro_key(r.get("bairro")) if r.get("bairro") else None
            if sel_keys and (bk is None or bk not in sel_keys):
                return False
            if bbox:
                if r.get("lat") is not None and r.get("lon") is not None:
                    if not (bbox["min_lat"] <= r["lat"] <= bbox["max_lat"]
                            and bbox["min_lon"] <= r["lon"] <= bbox["max_lon"]):
                        return False
                elif bk is None or bk not in bx_keys:
                    return False
            return True

        rows = [r for r in rows if region_ok(r)]
    # agrupa duplicados entre portais (mesma chave): mantem 1 card com N portais
    groups, order = {}, []
    for r in rows:
        k = r.get("dedup_key") or f"id{r['id']}"
        if (r.get("area") and r.get("bedrooms") and r.get("total_cost") and r.get("bairro")) \
                or (r.get("area") and r.get("bedrooms") and r.get("endereco")):
            if k not in groups:
                groups[k] = dict(r); groups[k]["portais"] = [r["source"]]
                groups[k]["ids"] = [r["id"]]; order.append(k)
            else:
                groups[k]["portais"].append(r["source"]); groups[k]["ids"].append(r["id"])
                if groups[k].get("lat") is None and r.get("lat") is not None:
                    groups[k]["lat"], groups[k]["lon"] = r["lat"], r["lon"]
                if not groups[k].get("photo") and r.get("photo"):
                    groups[k]["photo"] = r["photo"]
                # o card mostra a linha principal; completa campos que so
                # a irma de outro portal informou (vaga, taxas, quartos...)
                for _f in ("parking", "condo", "iptu", "condo_iptu", "bedrooms",
                           "bathrooms", "area", "endereco", "bairro"):
                    if groups[k].get(_f) is None and r.get(_f) is not None:
                        groups[k][_f] = r[_f]
                if groups[k].get("total_cost") is None and r.get("total_cost") is not None:
                    groups[k]["total_cost"] = r["total_cost"]
        else:
            groups[f"id{r['id']}"] = dict(r); groups[f"id{r['id']}"]["portais"] = [r["source"]]
            groups[f"id{r['id']}"]["ids"] = [r["id"]]
            order.append(f"id{r['id']}")
    favset = favorite_ids()
    out = []
    for k in order:
        g = groups[k]
        g["portais"] = sorted(set(g["portais"]))
        g["favorited"] = any(i in favset for i in g.get("ids", [g["id"]]))
        g["furnished"] = bool(g.get("furnished"))
        g["is_new"] = (g.get("first_seen") or "")[:10] == now()[:10]
        out.append(g)
    _ref = None
    try:
        if q.get("ref_lat") is not None and q.get("ref_lon") is not None:
            _ref = (float(q["ref_lat"]), float(q["ref_lon"]))
    except Exception:
        _ref = None
    for g in out:
        g["dist_ref_km"] = dist_centro_km(g, _ref)
        g["dist_centro_km"] = g["dist_ref_km"]
    ordem = q.get("order") or "nearest"  # padrao: mais perto do Centro Historico
    if ordem == "price":
        out.sort(key=lambda g: (g["total_cost"] is None, g["total_cost"] or 0))
    elif ordem == "new":
        out.sort(key=lambda g: g.get("first_seen") or "", reverse=True)
    else:
        out.sort(key=lambda g: (g["dist_ref_km"] is None, g["dist_ref_km"] or 0,
                                g["total_cost"] is None, g["total_cost"] or 0))
    return len(out), out[offset:offset + limit]


def pending_geocode(limit=25):
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT id,endereco,bairro,cidade,uf FROM listings "
            "WHERE active=1 AND lat IS NULL AND geo_tried=0 "
            "AND (endereco IS NOT NULL OR bairro IS NOT NULL) ORDER BY last_seen DESC LIMIT ?",
            (limit,))]


def pending_fees(limit=15):
    """Anuncios ativos sem condominio/IPTU conhecidos (mais recentes primeiro)."""
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT id,source,external_id,url,rent FROM listings "
            "WHERE active=1 AND url IS NOT NULL "
            "AND source IN ('vivareal','zap','auxiliadora','chavesnamao') AND ("
            " (condo IS NULL AND condo_iptu IS NULL AND iptu IS NULL AND fees_tried<3)"
            " OR (rent IS NOT NULL AND (condo IS NOT NULL OR iptu IS NOT NULL)"
            "     AND total_cost = rent)"
            " OR (parking=1 AND fees_tried<3 AND EXISTS (SELECT 1 FROM listings d"
            "     WHERE d.external_id=listings.external_id AND d.source!=listings.source"
            "     AND d.parking IS NULL))"
            " OR (source IN ('vivareal','zap') AND parking_checked<3)"
            " OR (source IN ('vivareal','zap') AND verified=0))"
            "ORDER BY (parking>=1 AND parking_checked=0) DESC, "
            "(parking IS NULL) ASC, first_seen DESC LIMIT ?", (limit,))]


def mark_fees(lid, condo, iptu, total, parking=None, detail=None):
    """Grava taxas; VivaReal+ZAP compartilham o mesmo external_id (mesmo imovel)."""
    with conn() as c:
        row = c.execute("SELECT source,external_id,rent,condo,iptu FROM listings WHERE id=?",
                        (lid,)).fetchone()
        if not row:
            return
        if row["source"] in ("vivareal", "zap"):
            alvos = [r[0] for r in c.execute(
                "SELECT id FROM listings WHERE external_id=? AND source IN ('vivareal','zap')",
                (row["external_id"],))]
        else:
            alvos = [lid]
        total_final = total
        if total_final is None:
            # cai para as taxas ja gravadas (reparo de total inconsistente)
            eff_condo = condo if condo is not None else row["condo"]
            eff_iptu = iptu if iptu is not None else row["iptu"]
            if (eff_condo is not None or eff_iptu is not None) and row["rent"] is not None:
                total_final = float(row["rent"]) + float(eff_condo or 0) + float(eff_iptu or 0)
        for tid in alvos:
            trow = c.execute("SELECT area,bedrooms,bairro,total_cost FROM listings WHERE id=?",
                             (tid,)).fetchone()
            sets = ["condo=COALESCE(?,condo)", "iptu=COALESCE(?,iptu)",
                    "parking=COALESCE(?,parking)", "parking_checked=parking_checked+1",
                    "total_cost=COALESCE(?,total_cost)", "fees_tried=fees_tried+1"]
            vals = [condo, iptu, parking, total_final]
            if detail:
                # detalhe e a verdade: substitui os campos conferidos
                for f in ("area", "bedrooms", "bathrooms", "bairro", "endereco"):
                    if detail.get(f) is not None:
                        sets.append(f"{f}=?"); vals.append(detail[f])
                sets.append("verified=1")
                # recalcula a chave de dedup com os valores corrigidos
                key = dedup_key({
                    "bairro": detail.get("bairro") or trow["bairro"],
                    "area": detail.get("area") or trow["area"],
                    "bedrooms": detail.get("bedrooms") or trow["bedrooms"],
                    "total_cost": total_final if total_final is not None else trow["total_cost"]})
                sets.append("dedup_key=?"); vals.append(key)
            vals.append(tid)
            c.execute(f"UPDATE listings SET {', '.join(sets)} WHERE id=?", vals)


def mark_geocoded(lid, lat, lon):
    with conn() as c:
        c.execute("UPDATE listings SET lat=?,lon=?,geo_tried=1 WHERE id=?", (lat, lon, lid))


def favorite_ids():
    with conn() as c:
        return {r[0] for r in c.execute("SELECT listing_id FROM favorites")}


def toggle_favorite(lid, target=None):
    """Favorita/desfavorita (ou forca o estado `target`) o anuncio e
    seus duplicados entre portais. Retorna (favorited, ids)."""
    with conn() as c:
        row = c.execute("SELECT dedup_key,area,bedrooms,total_cost,bairro,endereco FROM listings WHERE id=?",
                        (lid,)).fetchone()
        if not row:
            return None
        ids = [lid]
        # so expande para duplicados com chave completa (evita favoritar
        # um monte de anuncios com chave degenerada "bairro|||")
        _completa = (row["area"] is not None and row["bedrooms"] is not None
                     and ((row["total_cost"] is not None and row["bairro"])
                          or row["endereco"]))
        if row["dedup_key"] and _completa:
            ids = [r[0] for r in c.execute(
                "SELECT id FROM listings WHERE dedup_key=?", (row["dedup_key"],))]
        atual = c.execute(
            f"SELECT COUNT(*) FROM favorites WHERE listing_id IN ({','.join('?' * len(ids))})",
            ids).fetchone()[0] > 0
        desejado = atual if target is None else bool(target)
        if target is None:
            desejado = not atual
        if not desejado:
            c.execute(f"DELETE FROM favorites WHERE listing_id IN ({','.join('?' * len(ids))})", ids)
            return False, ids
        c.executemany("INSERT OR IGNORE INTO favorites (listing_id,created_at) VALUES (?,?)",
                      [(i, now()) for i in ids])
        return True, ids


def stats():
    with conn() as c:
        total = c.execute("SELECT COUNT(*) FROM listings WHERE active=1").fetchone()[0]
        novos = c.execute("SELECT COUNT(*) FROM listings WHERE substr(first_seen,1,10)=?",
                           (now()[:10],)).fetchone()[0]
        por_portal = {r[0]: r[1] for r in c.execute(
            "SELECT source, COUNT(*) FROM listings WHERE active=1 GROUP BY source")}
        last = [dict(r) for r in c.execute(
            "SELECT * FROM scrape_runs ORDER BY id DESC LIMIT 12")]
        favoritos = c.execute("SELECT COUNT(*) FROM favorites").fetchone()[0]
    return {"total": total, "novos_hoje": novos, "favoritos": favoritos,
            "por_portal": por_portal, "ultimos_scrapes": last}
