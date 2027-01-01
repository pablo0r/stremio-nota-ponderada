"""Listas "em alta agora": o que está sendo visto hoje, é recente e tem nota alta.

Três perguntas, nesta ordem:
  1. É recente?      filme lançado, ou série com episódio novo, nos últimos 12 meses.
  2. A nota é alta?  nota do IMDb ajustada pelos votos >= 7,0 (filme) ou 7,5 (série).
  3. Está em alta?   média da posição em três termômetros do momento, sem olhar o
                     serviço de streaming: TMDB (em alta), Stremio (popular) e Trakt
                     (quem está assistindo).

E uma trava: só entra o que já está num serviço de streaming (fora_do_streaming).

Gênero com poucos títulos afrouxa primeiro o termômetro e depois a janela de tempo
(DEGRAUS). A nota mínima nunca afrouxa.

Ordem da lista = nota ajustada + PESO_ALTA x termômetro, medido contra o título mais
quente daquele gênero (senão documentário perderia sempre para blockbuster).

A lista em alta do TMDB vem de uma configuração do AIOMetadata, lida da variável de
ambiente AIO_URL. Sem ela, usa só o Cinemeta.
"""
import concurrent.futures as cf
import datetime as dt
import json
import math
import os
import time
import urllib.request

UA = {"User-Agent": "stremio-nota-ponderada/1.0"}
CINEMETA = "https://v3-cinemeta.strem.io"
JUSTWATCH = "https://apis.justwatch.com/graphql"

# --- ajustes ---------------------------------------------------------------
NOTA_MINIMA = {"movie": 7.0, "series": 7.5}            # nota ajustada
AJUSTE = {"movie": (2000, 6.3), "series": (1500, 7.1)}  # (votos de confiança, média)
PESO_ALTA = 2.0         # quanto "estar em alta" pesa contra a nota
# (termômetro mínimo de 0 a 1, janela em dias); passa ao próximo se vier menos que MINIMO_LISTA
DEGRAUS = ((0.18, 365), (0.10, 365), (0.03, 365), (0.03, 548), (0.01, 730))
MINIMO_LISTA = 15
ITENS = 100
PAISES = ("BR", "ES", "US")     # onde estar no streaming conta
PAISES_CINEMA = ("BR", "ES")    # em cartaz aqui = não entra (nos EUA o dado inclui reprise antiga)
STREAMING = {"FLATRATE", "FLATRATE_AND_BUY", "FREE", "ADS"}
PAGINAS_TMDB = 30

GENEROS_CINEMETA = ["Action", "Adventure", "Animation", "Biography", "Comedy", "Crime",
                    "Documentary", "Drama", "Fantasy", "History", "Horror", "Mystery",
                    "Romance", "Sci-Fi", "Thriller", "War"]


def _get(url, corpo=None, tentativas=3):
    dados = json.dumps(corpo).encode() if corpo else None
    cabecalho = {**UA, "Content-Type": "application/json"} if corpo else UA
    for n in range(tentativas):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=dados, headers=cabecalho), timeout=40) as r:
                return json.load(r)
        except Exception:
            if n == tentativas - 1:
                return None
            time.sleep(1.5 * (n + 1))


def _aio():
    u = (os.environ.get("AIO_URL") or "").strip().rstrip("/")
    return u[: -len("/manifest.json")] if u.endswith("/manifest.json") else u


def _data(txt):
    try:
        return dt.date.fromisoformat((txt or "")[:10])
    except ValueError:
        return None


def _calor(posicao, total):
    """1º lugar = 1, último = 0, caindo rápido no começo (escala log)."""
    return max(0.0, 1 - math.log(posicao) / math.log(total + 1)) if posicao else 0.0


# --- já está no streaming? ------------------------------------------------------
_no_streaming = {}


def fora_do_streaming(titulos):
    """Ids dos títulos que não dá para confirmar num serviço de streaming (fonte: JustWatch).

    titulos: dicts com id, tipo, nome e, se houver, nome_br. Vale assinatura ou grátis em
    algum dos PAISES; aluguel ou compra não vale. Em cartaz num dos PAISES_CINEMA não passa,
    mesmo que já esteja em algum streaming.
    """
    ofertas = " ".join(f"{p}: offers(country: {p}, platform: WEB) {{ monetizationType }}" for p in PAISES)
    consulta = ("query($q: String!, $c: Country!, $t: [ObjectType!]) { popularTitles(country: $c, first: 10, "
                "filter: {searchQuery: $q, objectTypes: $t}) { edges { node { ... on MovieOrShow { "
                + ofertas + ' content(country: US, language: "en") { externalIds { imdbId } } } } } } }')

    def buscar(nome, pais, tipo):
        corpo = {"query": consulta, "variables": {"q": nome, "c": pais, "t": ["MOVIE" if tipo == "movie" else "SHOW"]}}
        r = _get(JUSTWATCH, corpo)
        if r is None or r.get("errors"):
            return None
        return [e["node"] for e in ((r.get("data") or {}).get("popularTitles") or {}).get("edges") or []]

    def um(x):
        """True/False, ou None se a fonte falhou."""
        falhou = False
        for nome, pais in ((x["nome"], "US"), (x.get("nome_br"), "BR"), (x["nome"], "BR")):
            nos = buscar(nome, pais, x["tipo"]) if nome else []
            falhou = falhou or nos is None
            for n in nos or []:
                if ((n.get("content") or {}).get("externalIds") or {}).get("imdbId") != x["id"]:
                    continue
                tem = {p: {o["monetizationType"] for o in n.get(p) or []} for p in PAISES}
                if any("CINEMA" in tem[p] for p in PAISES_CINEMA):
                    return x["id"], False
                return x["id"], any(tem[p] & STREAMING for p in PAISES)
        return x["id"], None if falhou else False

    novos = [x for x in titulos if x["id"] not in _no_streaming]
    with cf.ThreadPoolExecutor(6) as ex:
        r = dict(ex.map(um, novos))
    falhas = [tt for tt, v in r.items() if v is None]
    if len(falhas) > max(3, len(novos) * 0.1):  # sem confirmação, melhor manter o que já está no ar
        raise SystemExit(f"JustWatch falhou em {len(falhas)} de {len(novos)}: mantendo o que já está publicado")
    _no_streaming.update(r)
    return {x["id"] for x in titulos if not _no_streaming[x["id"]]}


# --- termômetros ---------------------------------------------------------------
def coletar():
    """{(tipo, id): {tmdb, stremio, trakt, nome, poster, lanc}} com a posição em cada fonte."""
    aio, tarefas = _aio(), []
    for tipo in ("movie", "series"):
        for g in [None] + GENEROS_CINEMETA:
            paginas = range(0, 600, 50) if g is None else range(0, 200, 50)
            for skip in paginas:
                extra = "&".join(([f"genre={g}"] if g else []) + ([f"skip={skip}"] if skip else []))
                url = f"{CINEMETA}/catalog/{tipo}/top" + (f"/{extra}" if extra else "") + ".json"
                tarefas.append(("cinemeta", tipo, g, skip, url))
        if aio:
            cid = "tmdb.trending_movie" if tipo == "movie" else "tmdb.trending_series"
            for p in range(PAGINAS_TMDB):
                url = f"{aio}/catalog/{tipo}/{cid}" + (f"/skip={p * 20}" if p else "") + ".json"
                tarefas.append(("tmdb", tipo, None, p * 20, url))
    with cf.ThreadPoolExecutor(8) as ex:
        respostas = list(ex.map(lambda t: _get(t[4]), tarefas))

    pool = {}
    for (fonte, tipo, g, skip, _url), resp in zip(tarefas, respostas):
        for i, m in enumerate((resp or {}).get("metas") or []):
            tt = m.get("imdb_id") or m.get("id") or ""
            if not tt.startswith("tt"):
                continue
            d = pool.setdefault((tipo, tt), {"watchers": 0})
            if fonte == "tmdb":
                d["tmdb"] = min(d.get("tmdb", 10 ** 6), skip + i + 1)
                d["nome"], d["poster"] = m.get("name"), m.get("poster")
            else:
                if g is None:
                    d["stremio"] = min(d.get("stremio", 10 ** 6), skip + i + 1)
                d["watchers"] = max(d["watchers"], (m.get("popularities") or {}).get("trakt") or 0)
                d.setdefault("poster", m.get("poster"))
            d["lanc"] = d.get("lanc") if fonte == "tmdb" and d.get("lanc") else (
                m.get("released") or d.get("lanc") or "")[:10]
    for tipo in ("movie", "series"):
        vistos = sorted((d for (t, _), d in pool.items() if t == tipo and d["watchers"]),
                        key=lambda d: -d["watchers"])
        for i, d in enumerate(vistos):
            d["trakt"] = i + 1
        for (t, _), d in pool.items():
            if t == tipo:
                d["calor"] = (_calor(d.get("tmdb"), PAGINAS_TMDB * 20) + _calor(d.get("stremio"), 600)
                              + _calor(d.get("trakt"), len(vistos))) / (3 if aio else 2)
    return pool


def ultimo_episodio(ids, hoje):
    def um(tt):
        meta = (_get(f"{CINEMETA}/meta/series/{tt}.json") or {}).get("meta") or {}
        datas = [_data(v.get("released") or v.get("firstAired")) for v in meta.get("videos") or []
                 if v.get("season")]
        datas = [d for d in datas if d and d <= hoje]
        return tt, max(datas) if datas else None
    with cf.ThreadPoolExecutor(16) as ex:
        return dict(ex.map(um, sorted(ids)))


# --- montagem ------------------------------------------------------------------
def candidatos(titulos, hoje):
    """Títulos em alta e com nota alta, já com data de novidade e pontuação."""
    pool, por_id = coletar(), {(x["tipo"], x["id"]): x for x in titulos}
    lista = []
    for (tipo, tt), d in pool.items():
        x = por_id.get((tipo, tt))
        if not x or d["calor"] < DEGRAUS[-1][0]:
            continue
        m, c = AJUSTE[tipo]
        if "Documentary" in x["generos"]:
            m /= 4
        ajustada = (x["votos"] * x["nota"] + m * c) / (x["votos"] + m)
        if ajustada >= NOTA_MINIMA[tipo]:
            lista.append({**x, "calor": d["calor"], "ajustada": ajustada, "nome_br": d.get("nome"),
                          "poster": d.get("poster"), "data": _data(d.get("lanc"))})
    episodios = ultimo_episodio({x["id"] for x in lista if x["tipo"] == "series"}, hoje)
    for x in lista:
        if x["tipo"] == "series":
            x["data"] = episodios.get(x["id"])
    lista = [x for x in lista if x["data"] and hoje >= x["data"] >= hoje - dt.timedelta(days=DEGRAUS[-1][1])]
    fora = fora_do_streaming(lista)
    lista = [x for x in lista if x["id"] not in fora]
    return lista, {"avaliados": len(pool), "aprovados": len(lista), "fora_do_streaming": len(fora)}


def montar(lista, tipo, generos, hoje):
    """Lista final de um gênero; devolve (títulos, degrau usado)."""
    doc = generos == ["Documentary"]
    base = [x for x in lista if x["tipo"] == tipo
            and (not generos or x["generos"] & set(generos))
            and (doc or "Documentary" not in x["generos"])]
    sel, degrau = [], DEGRAUS[0]
    for degrau in DEGRAUS:
        minimo, janela = degrau
        sel = [x for x in base if x["calor"] >= minimo and x["data"] >= hoje - dt.timedelta(days=janela)]
        if len(sel) >= MINIMO_LISTA:
            break
    topo = max((x["calor"] for x in sel), default=1)
    sel = [{**x, "pontos": x["ajustada"] + PESO_ALTA * x["calor"] / topo} for x in sel]
    sel.sort(key=lambda x: -x["pontos"])
    return sel[:ITENS], degrau
