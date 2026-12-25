# Busca de Imóveis

Sistema pessoal de busca de **imóveis para alugar** (Porto Alegre/RS) que unifica
portais e imobiliárias num lugar só — dashboard web/PWA + API REST — com
deduplicação entre portais, custo total real (aluguel + condomínio + IPTU),
favoritos (inclusive por link compartilhado) e varredura automática.

> Uso pessoal, em baixo volume, com intervalos respeitosos. Bloqueios dos
> portais são reportados como `blocked` no painel — nenhum anti-bot é
> contornado por fingerprint/stealth além do uso de navegador real local
> na ImovelWeb (ver seção própria). Os portais mudam o HTML com frequência;
> conectores podem precisar de ajustes.

## Portais monitorados

| Portal | Coleta | Observações |
|---|---|---|
| **QuintoAndar** | `__NEXT_DATA__` (JSON) | até 5 fetches mesclados/run; traz custo total pronto |
| **VivaReal** | JSON-LD + card DOM | até 5 páginas; vagas/taxas do DOM; mesmo inventário do ZAP |
| **ZAP Imóveis** | JSON-LD + card DOM | idêntico ao VivaReal (mesmo grupo); alterna bloqueio com ele |
| **ImovelWeb** | navegador real (só lab Kiri) | cliente HTTP é sempre 403; ver “ImovelWeb no lab” |
| **Auxiliadora Predial** | JSON-LD `@graph` | taxas não expostas na listagem (total = aluguel informado) |
| **Chaves na Mão** | cards DOM | condomínio/IPTU quando o card expõe |
| **Guarida** | `__NEXT_DATA__` estruturado | valores/lat-lon/quartos/vaga/área; total = total do portal |

O mesmo imóvel no VivaReal e no ZAP vira **um card só** (badge com os portais),
e favoritar vale para os dois lados.

## O que faz

- **Região por bairros (o desenho de retângulo foi removido):** base canônica dos
  **94 bairros oficiais** (Lei 12.112/2016) agrupados em **17 regiões**
  (RGP-1…RGP-8) — `app/bairros_poa.py`, servida em `GET /api/bairros`.
  Aliases de portal (ex.: *Centro Histórico ↔ Centro*) são normalizados.
  A seleção é pelo menu de filtros (região inteira ou bairros avulsos).
- **Custo total de verdade:** `total_cost = aluguel + condomínio + IPTU`.
  Com teto de valor ativo, anúncio **sem taxas conhecidas não entra**
  (não dá para provar que cabe no teto). Taxas faltantes são completadas
  depois pela página de detalhe (ver “Enriquecimento”).
- **Vagas confiáveis:** extraídas do card e **conferidas no detalhe**
  (inclusive correção de falsos positivos do card do vizinho).
  Filtro de vagas é estrito (`parking >= min`).
- **Filtros:** valor máximo total, quartos mínimos, vagas mínimas, região,
  bairros (checkboxes com contagem), portais (com contagem), só novos de hoje.
  **Padrão inicial: até R$ 2.500 total, 1+ quarto, 1+ vaga, todas as regiões.**
  “Limpar todos os filtros” volta a esse padrão (não zera tudo).
  Os filtros escolhidos persistem no navegador até você limpar.
- **Ordenação padrão:** distância ao Centro Histórico (Praça da Matriz),
  do mais perto ao mais longe; alternativas: menor preço total, mais novos.
  O card mostra “a X km do Centro Histórico” quando há coordenadas.
- **Favoritos persistentes (servidor):** coração no card e no popup do mapa;
  aba **Favoritos** (ícone ♥) lista só os favoritados. Limpar filtros
  **não** apaga favoritos.
- **Compartilhar:** ícone no card gera link `/?fav=<id>` (Web Share no Android,
  fallback copiar). Quem abre o link já **favorita automaticamente**, cai na
  aba de favoritos com o card destacado (também funciona com o app aberto).
- **Varredura automática:** a cada `SCRAPE_INTERVAL_MINUTES` (padrão 60) roda os
  portais das buscas salvas, grava no SQLite e marca anúncios novos.
  Histórico em `/api/scrapes`; status por portal em `/api/sources`.
- **Geocodificação em segundo plano:** anúncios sem lat/lon (QuintoAndar,
  Chaves) são geocodificados via Nominatim (1 req/s, cacheado no banco)
  para aparecerem como pinos no mapa.

## Enriquecimento automático (taxas e vagas)

Thread em segundo plano visita a **página de detalhe** dos anúncios sem
condomínio/IPTU conhecidos (lotes de 25, com pausas) e lê o bloco “Valores”
(aluguel/condomínio/IPTU/total previsto) + a faixa de características
(quartos/banheiros/**vagas**: “Vagas --” = sem vaga). Corrige também
totais inconsistentes (total = aluguel com taxas já conhecidas) e
divergências VivaReal×ZAP, com fallback para o detalhe do portal irmão.
Até 3 tentativas por anúncio; o upsert nunca rebaixa um total já corrigido.

## Dashboard / PWA

Produção: **https://busca-imoveis.7lrt3i.easypanel.host** · Lab: `https://busca-imoveis.kiri.local`

- **PWA instalável** (Android pelo link): manifest + service worker (escopo `/`),
  ícones 192/512/maskable, “Instalar app”. A casca é offline; **API nunca usa
  cache** (`no-store` em tudo) e resultado de filtro anterior não vaza para o
  próximo. O SW checa atualização a cada 60s e ao voltar ao app e **recarrega
  sozinho** quando sai versão nova (suba a versão em `app/static/sw.js` a cada
  deploy de front — a versão visível fica no rodapé do menu de filtros).
- **Sem zoom de página** (`user-scalable=no`): comporta-se como app nativo;
  a pinça continua funcionando **dentro do mapa**.
- **Overlay bloqueante** no centro enquanto filtra/carrega e durante a
  varredura manual nos portais.
- **Mobile (até 900px):** filtros num **menu lateral** (botão “Filtros”);
  a tela inicial mostra **só os anúncios** (lista rolável com margens);
  barra de abas **Anúncios | 🗺 | ♥** — arrastar para o lado ou tocar no ícone
  abre o **mapa em tela cheia** (margens em cima/embaixo, sem card de
  descrição — só botões circulares no canto: **GPS**; desenhar/limpar/raio
  só no desktop, embaixo do mapa).
- **GPS** pede a permissão do aparelho, marca “você está aqui” e dá zoom —
  **não filtra resultados** nem desenha área; você navega pelo mapa.
- **Mapa:** pinos com o preço; tocar abre pré-visualização (foto, total,
  detalhamento, quartos/vagas/área, bairro) com **favoritar**, **compartilhar**
  e **abrir no portal**. O ícone de alfinete no card faz o mesmo com animação
  de voo até o anúncio. Sem retângulo de região (removido de propósito).
- Desktop: barra lateral de filtros + mapa em cima + grade (com **“Carregar
  mais”** e total real via `count` da API).

## API REST

Documentação interativa (OpenAPI): `GET /docs`

| Método | Rota | Descrição |
|---|---|---|
| GET | `/api/health` | saúde + totais (inclui `favoritos`) |
| GET | `/api/listings` | anúncios deduplicados (`portais[]`, `ids[]`, `favorited`, `dist_centro_km`); `count` = total filtrado |
| GET | `/api/listings/{id}` | um anúncio |
| POST | `/api/listings/{id}/favorite` | alterna favorito; body `{"favorite": true/false}` força o estado |
| GET/POST/DELETE | `/api/searches`, `/api/searches/{id}` | buscas salvas (filtros + bairros) |
| POST | `/api/scrapes/run` | dispara varredura (`{"search_id": 1}` ou todas) |
| GET | `/api/scrapes` | histórico de varreduras |
| GET | `/api/sources` | status/contagem por portal |
| GET | `/api/stats` | totais, novos de hoje, favoritos |
| GET | `/api/bairros` | 94 bairros em 17 regiões, com contagens |

Parâmetros de `/api/listings`: `max_total` (exige taxas conhecidas),
`min_bedrooms`, `min_parking`, `portal` (um ou lista por vírgula), `bairro`
(texto), `bairros` (lista), `regiao` (nome RGP), `bbox`
(`min_lat,max_lat,min_lon,max_lon` — mantido para clientes da API; a UI não usa),
`search_id`, `order` (`nearest` padrão | `price` | `new`), `favorites=1`,
`only_new=1`, `limit`, `offset`.

A **busca padrão** é criada na primeira subida: *“Porto Alegre (todas as
regiões)”* — teto 2500, 1+ quarto, 1+ vaga, sem restrição de bairro.
A migração de inicialização aplica esses padrões a ela uma vez (não sobrescreve
valores que você alterar depois).

Segurança opcional: defina `API_TOKEN` e passe `X-API-Key` nas rotas de
escrita/scrape. Sem token, a API fica aberta (padrão atual do lab e da produção).

## Variáveis de ambiente

| Variável | Padrão | Descrição |
|---|---|---|
| `TZ` | `America/Sao_Paulo` | fuso dos logs |
| `PYTHONUNBUFFERED` | `1` | logs em stdout |
| `DB_PATH` | `/data/busca-imoveis.db` | SQLite (volume persistente) |
| `SCRAPE_INTERVAL_MINUTES` | `60` | intervalo da varredura das buscas salvas |
| `PROXY_URL` / `PROXY_URLS` | — | proxy(s) residencial(is) via Tailscale para portais que bloqueiam o IP do servidor (Viva/ZAP/ImovelWeb); lista separada por vírgula, com rotação e fallback em 403/erro |
| `IMOVELWEB_BROWSER=1` | — | liga o conector de navegador da ImovelWeb (**só lab Kiri**) |
| `IMOVELWEB_PROFILE_DIR` | `/data/imovelweb-profile` | perfil persistente do Chromium (cookies/sessão) |
| `IMOVELWEB_HEADED=1` | — | Chromium headed sob Xvfb (passa no desafio com mais facilidade) |
| `IMOVELWEB_UA` | Chrome 126 | User-Agent do navegador embutido |
| `API_TOKEN` | — | protege escritas/scrapes via `X-API-Key` (se definido) |

## Proxy residencial via Tailscale (MacBook e/ou celular)

Portais do Grupo OLX bloqueiam o IP de datacenter do Easypanel. As buscas
deles saem por um túnel CONNECT **cego ao TLS** rodando num dispositivo da
tailnet (MacBook hoje; o celular pode entrar na rotação):

- `tools/mac-proxy.py` — proxy mínimo (só tunel TCP, saída IPv4), escuta
  **somente no IP da tailnet** do aparelho. No Mac já roda via launchd
  (`com.romeci.buscaimoveis.proxy`, porta 8897 nos logs/`~/Library/Logs`).
- **Android:** instale **Tailscale** (mesma conta, conectado) e **Termux**;
  desative a otimização de bateria dos dois e rode
  `termux-wake-lock && python ~/busca-imoveis/tools/mac-proxy.py <IP-100.x-do-celular> 8897`
  com o Termux aberto. Depois adicione o IP em `PROXY_URLS` no Easypanel
  (ex.: `PROXY_URLS=http://<IP-Mac>,http://<IP-celular>:8897`) — em caso de
  403/erro o conector tenta o próximo da lista.
- Se o dispositivo estiver desligado, Viva/ZAP voltam a `blocked` naquela
  rodada (o resto segue). No lab Kiri a coleta é direta pelo IP residencial.

## ImovelWeb no lab (navegador real, só Kiri)

Cliente HTTP leva 403 em qualquer ambiente; cookie injetado (`cf_clearance`)
expira em minutos e é amarrado ao fingerprint TLS. A solução robusta local é
**Chromium real sob Xvfb** com perfil persistente no volume:

- Imagem do lab: `busca-imoveis:lab-kiri` (de `Dockerfile.kiri`: base
  `busca-imoveis:lab` + Playwright/Chromium + `xauth/xvfb`), serviço
  `busca-imoveis` do grupo `dev` com `IMOVELWEB_BROWSER=1`,
  `IMOVELWEB_HEADED=1`, `DISPLAY=:99`, perfil em `/data/imovelweb-profileN`
  e entrypoint subindo o Xvfb antes do uvicorn.
- A URL é a SEO filtrada (`/apartamentos-aluguel-<cidade>-<uf>-mais-de-N-quarto…`),
  os anúncios são lidos dos cards DOM (`data-to-posting`) com preço/taxas/vagas.
- Em **produção o conector de navegador fica desligado** (ImovelWeb aparece
  como `blocked`); QuintoAndar/Auxiliadora/Chaves/Guarida/Viva/ZAP coletam
  normalmente do servidor (estes dois últimos via proxy residencial).

## Rodar local (sem Docker)

```bash
pip install -r requirements.txt
DB_PATH=./data/busca-imoveis.db uvicorn app.main:app --port 8080
# dashboard em http://127.0.0.1:8080
```

ImovelWeb no lab local (opcional): `pip install -r requirements-playwright.txt
&& playwright install --with-deps chromium` e `IMOVELWEB_BROWSER=1`.

## Docker / Kiri (lab)

- Imagens: `busca-imoveis:lab` (base, de `./Dockerfile`) e
  `busca-imoveis:lab-kiri` (de `./Dockerfile.kiri`, com Chromium).
  Montar a base antes da `-kiri` (ela deriva dela).
- Serviço `busca-imoveis` no grupo **`dev`** (`~/docker-lab/dev/compose.yaml`):
  domínio `busca-imoveis.kiri.local` (label `dev.kiri.domain` +
  `dev.kiri.http.port=8080`), porta publicada `53117→8080`, código montado
  por bind (`~/www/busca-imoveis/app:/app/app:ro` — editar e só reiniciar
  o container), volume `dev_busca_imoveis_data` em `/data`, Xvfb na `:99`
  para o Chromium headed da ImovelWeb.

```bash
docker --context kiri build -t busca-imoveis:lab ~/www/busca-imoveis
docker --context kiri build -t busca-imoveis:lab-kiri -f ~/www/busca-imoveis/Dockerfile.kiri ~/www/busca-imoveis
docker --context kiri compose -f ~/docker-lab/dev/compose.yaml up -d --no-deps busca-imoveis
```

## Easypanel (conta pessoal `romeci`)

Serviço `busca-imoveis` no projeto **`ferramentas`**, criado via
`createFromSchema` (fonte `git` HTTPS do repo público, branch `master`,
`Dockerfile` da raiz), domínio **busca-imoveis.7lrt3i.easypanel.host**
(Let’s Encrypt, porta interna 8080, sem porta publicada), volume
`busca_imoveis_data` em `/data`, env com `TZ`, `PYTHONUNBUFFERED=1`,
`DB_PATH`, `SCRAPE_INTERVAL_MINUTES=60` e os proxies residenciais.
Atualizações: push + `deployAppService` (1 deploy por vez; conferir
`listActions` antes/depois). Segredos só via ambiente do serviço — nada
de credencial no repo.

## Estrutura

```
app/main.py             API FastAPI + PWA (rotas /sw.js e manifest) + agendadores
                        (varredura, geocodificador, enriquecedor de taxas/vagas)
app/db.py               SQLite: listings, searches, scrape_runs, favorites
app/connectors.py       QuintoAndar (__NEXT_DATA__), JSON-LD generico
                        (VivaReal/ZAP/Auxiliadora/ImovelWeb) + vagas/taxas
                        do DOM, Chaves na Mao (cards), Guarida (__NEXT_DATA__),
                        ImovelWeb via Chromium (lab), enriquecimento por detalhe
app/bairros_poa.py      94 bairros oficiais em 17 regioes (RGP) + aliases
app/static/index.html   dashboard/PWA (drawer mobile, pager Anuncios/Mapa, mapa)
app/static/sw.js        service worker (versao manual a cada deploy de front)
app/static/manifest.webmanifest, app/static/icons/  icones do PWA
tools/mac-proxy.py      tunel CONNECT p/ MacBook/celular via Tailscale
Dockerfile              imagem de producao (Easypanel)
Dockerfile.kiri         imagem do lab com Chromium/Playwright (so Kiri)
requirements.txt        fastapi + uvicorn
requirements-playwright.txt  playwright (so lab)
```

## Limitações conhecidas

- **ImovelWeb** só coleta no lab (navegador); em produção fica `blocked`.
- **VivaReal/ZAP** alternam bloqueio por rate-limit do IP residencial —
  a cadência via proxy é curta (2 páginas e pausas); na outra rodada passa.
- **Auxiliadora** não expõe condomínio/IPTU na listagem: sem teto de valor
  ela aparece (total = aluguel); com teto ativo, só entra após o
  enriquecedor conseguir ler as taxas no detalhe.
- Cobertura é por relevância/paginação (primeiras páginas por portal),
  não o inventário inteiro da cidade; com filtros, os portais filtram
  no servidor antes da paginação.
- Geocodificação e enriquecimento rodam em segundo plano: anúncio novo pode
  aparecer por alguns minutos sem pinos/taxas até a fila andar.
