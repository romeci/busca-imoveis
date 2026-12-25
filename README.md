# Busca de Imoveis

Sistema pessoal de busca de **apartamentos para alugar** (comeco em Porto Alegre/RS)
unificando os portais num so lugar, com dashboard e API REST.

Portais monitorados: **QuintoAndar, VivaReal, ZAP Imoveis, ImovelWeb,
Auxiliadora Predial (imobiliaria) e Chaves na Mao** — com deduplicacao entre
portais (o mesmo imovel anunciado em dois portais vira um card so).

## O que faz

- **Regiao por mapa:** desenhe um retangulo no mapa de Porto Alegre (ou use a
  busca padrao "Centro" com bairros centrais pre-carregados).
- **Custo total de verdade:** filtra por aluguel + condominio + IPTU
  (`total_cost`), nao so o aluguel.
- **Filtros:** valor maximo total, quartos minimos, vagas minimas, bairro,
  portal, so novos de hoje.
- **Varredura automatica:** a cada `SCRAPE_INTERVAL_MINUTES` (padrao 60) roda
  os portais da busca salva, grava no SQLite e marca anuncios novos.
  Se um portal bloqueia acesso automatizado (Cloudflare/403), o status dele
  aparece como `blocked` no painel — nenhum bloqueio e contornado.

## Dashboard

```
https://busca-imoveis.kiri.local   (lab Kiri)
```

Cards com foto, preco total e detalhamento (aluguel / cond+IPTU quando o
portal informa), quartos/banheiros/vagas/area/bairro e link para o anuncio.

## API REST (para um futuro app consumir)

Documentacao interativa (OpenAPI): `GET /docs`

| Metodo | Rota | Descricao |
|---|---|---|
| GET | `/api/health` | saude + totais |
| GET | `/api/listings?max_total=&min_bedrooms=&min_parking=&portal=&bairro=&search_id=&only_new=&limit=&offset=` | anuncios (deduplicados, com `portais[]`) |
| GET | `/api/listings/{id}` | um anuncio |
| GET/POST/DELETE | `/api/searches` | buscas salvas (regiao + filtros) |
| POST | `/api/scrapes/run` | dispara varredura (`{"search_id": 1}` ou todas) |
| GET | `/api/scrapes` | historico de varreduras |
| GET | `/api/sources` | status por portal |
| GET | `/api/stats` | totais e novos de hoje |

Seguranca opcional: defina `API_TOKEN` no ambiente e passe `X-API-Key`
nas escrita/scrape. Sem token, a API fica aberta (padrao do lab local).

## Rodar local (sem Docker)

```bash
pip install -r requirements.txt
DB_PATH=./data/busca-imoveis.db uvicorn app.main:app --port 8080
# dashboard em http://127.0.0.1:8080
```

## Docker / Kiri (lab)

Imagem `busca-imoveis:lab`, servico `busca-imoveis` no grupo `dev`
(`~/docker-lab/dev/compose.yaml`), dominio `busca-imoveis.kiri.local`
porta publicada `53117->8080`, volume `dev_busca_imoveis_data` em `/data`,
codigo montado por bind (`~/www/busca-imoveis/app:/app/app:ro`).

```bash
docker --context kiri build -t busca-imoveis:lab ~/www/busca-imoveis
docker --context kiri compose -f ~/docker-lab/dev/compose.yaml up -d --no-deps busca-imoveis
```

## Easypanel (conta pessoal `romeci`)

**Somente apos validacao no lab.** Servico `app` a partir deste repo
(`Dockerfile` na raiz), porta interna 8080 atras de dominio no template,
volume de dados em `/data`, env `TZ`, `PYTHONUNBUFFERED=1`, `DB_PATH` e,
se quiser proteger a escrita, `API_TOKEN`. Nada de credencial no repo.

## PWA (Android pelo link)

O dashboard é um PWA instalável: abra o link em produção no Chrome do Android
e use **“Instalar app”** (ou menu ⋮ → Instalar aplicativo). Tem manifest,
service worker (casca offline, API sempre rede-primeiro) e o botão
**“Minha localização”** pede a permissão do aparelho, marca sua posição no
mapa e filtra pelo raio escolhido (1/2/5 km) — tudo salvo até você limpar.

## Proxy pelo celular (Android via Tailscale + Termux)

Portais que bloqueiam IP de datacenter saem por proxy residencial via
Tailscale. Além do MacBook, o próprio celular pode ser mais uma saída
(o PWA em si não consegue ser proxy — o navegador não roda servidor;
quem faz esse papel é um proxy leve no aparelho):

1. Instale **Tailscale** no Android, entre na mesma conta e conecte; anote
   o IP `100.x` do aparelho no app.
2. Instale **Termux** (F-Droid), desative a otimização de bateria dele e do
   Tailscale, e rode:
   ```bash
   pkg update && pkg install -y python git
   git clone https://github.com/romeci/busca-imoveis.git
   termux-wake-lock
   python ~/busca-imoveis/tools/mac-proxy.py <IP-100.x-do-celular> 8897
   ```
3. Deixe o Termux aberto nessa tela (pode ir para segundo plano).
4. No Easypanel, adicione o celular à rotação (ambiente do serviço):
   `PROXY_URLS=http://100.118.93.87:8897,http://<IP-100.x-do-celular>:8897`
   — em caso de 403/erro, o conector tenta o próximo proxy da lista.

Se o celular estiver desligado, a rotação simplesmente usa o MacBook.

## Estrutura

```
app/main.py        API FastAPI + dashboard + agendador
app/db.py          SQLite (listings, searches, scrape_runs)
app/connectors.py  QuintoAndar (__NEXT_DATA__), JSON-LD generico
                   (VivaReal, ZAP, ImovelWeb, Auxiliadora) e Chaves na Mao (cards)
app/static/index.html  dashboard (Leaflet + cards)
Dockerfile
```

Uso pessoal, volumes baixos e intervalos respeitosos com os portais.
Os portais podem mudar o HTML e os conectores precisarao de ajustes;
bloqueios sao reportados, nunca contornados.
