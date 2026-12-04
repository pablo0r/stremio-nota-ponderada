#!/usr/bin/env python3
"""Gera um addon estático do Stremio: catálogos por gênero ordenados por uma
pontuação que junta a nota do IMDb e o número de votos.

Pontuação = nota ponderada (fórmula bayesiana, a mesma ideia do Top 250 do IMDb)
          + bônus pequeno para quem tem muito mais votos que o normal do gênero.

Dados: bases públicas do IMDb (https://datasets.imdbws.com/, uso pessoal).
Filmes que ainda estão só no cinema ficam de fora (data de lançamento pelo Cinemeta).
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import gzip
import io
import json
import math
import os
import shutil
import urllib.request

IMDB = "https://datasets.imdbws.com/"
CINEMETA = "https://v3-cinemeta.strem.io/meta/movie/{}.json"
POSTER = "https://images.metahub.space/poster/medium/{}/img"
UA = {"User-Agent": "stremio-nota-ponderada/1.0"}

ADDON_ID = "io.github.notaponderada"
ADDON_NAME = "Nota Ponderada IMDb"

# --- ajustes da pontuação -------------------------------------------------
PERCENTIL_M = 0.90    # "votos de confiança" = percentil 90 dos votos do gênero
BONUS_POP = 0.25      # bônus por cada 10x de votos acima dos votos de confiança
ITENS = 200           # títulos por catálogo (2 páginas de 100)
PAGINA = 100
DIAS_CINEMA = 100     # filme lançado há menos que isso (sem data de digital) = ainda no cinema
PISO = {("movie", False): 1000, ("series", False): 500,
        ("movie", True): 300, ("series", True): 200}  # (tipo, é documentário)

FORA = {"Talk-Show", "Game-Show", "News", "Reality-TV", "Short", "Adult"}
TIPOS = {"movie": {"movie"}, "series": {"tvSeries", "tvMiniSeries"}}

GENERO_PT = {
    "Action": "Ação", "Adventure": "Aventura", "Animation": "Animação",
    "Biography": "Biografia", "Comedy": "Comédia", "Crime": "Crime",
    "Documentary": "Documentário", "Drama": "Drama", "Family": "Família",
    "Fantasy": "Fantasia", "Film-Noir": "Noir", "History": "História",
    "Horror": "Terror", "Music": "Música", "Musical": "Musical",
    "Mystery": "Mistério", "Romance": "Romance", "Sci-Fi": "Ficção científica",
    "Sport": "Esporte", "Thriller": "Suspense", "War": "Guerra", "Western": "Faroeste",
}

# (tipo, slug, nome, gêneros do IMDb ou None = todos, aparece na tela inicial)
CATALOGOS = [
    ("movie", "geral", "Melhores filmes", None, True),
    ("series", "geral", "Melhores séries", None, True),
    ("movie", "documentario", "Documentários", ["Documentary"], True),
    ("series", "documentario", "Documentários", ["Documentary"], True),
    ("movie", "drama", "Drama", ["Drama"], True),
    ("series", "drama", "Drama", ["Drama"], True),
    ("movie", "acao", "Ação", ["Action"], True),
    ("movie", "aventura", "Aventura", ["Adventure"], True),
    ("series", "acao-aventura", "Ação e aventura", ["Action", "Adventure"], True),
    ("movie", "comedia", "Comédia", ["Comedy"], True),
    ("series", "comedia", "Comédia", ["Comedy"], True),
    ("movie", "ficcao", "Ficção científica", ["Sci-Fi"], True),
    ("series", "ficcao-fantasia", "Ficção científica e fantasia", ["Sci-Fi", "Fantasy"], True),
    ("movie", "suspense", "Suspense", ["Thriller"], True),
    ("movie", "crime", "Crime", ["Crime"], True),
    ("series", "crime", "Crime", ["Crime"], True),
    ("movie", "misterio", "Mistério", ["Mystery"], True),
    ("series", "misterio", "Mistério", ["Mystery"], True),
    ("movie", "animacao", "Animação", ["Animation"], True),
    ("series", "animacao", "Animação", ["Animation"], True),
    ("movie", "terror", "Terror", ["Horror"], True),
    ("movie", "fantasia", "Fantasia", ["Fantasy"], True),
    ("movie", "romance", "Romance", ["Romance"], True),
    # só no Descobrir
    ("movie", "guerra", "Guerra", ["War"], False),
    ("movie", "historia", "História", ["History"], False),
    ("movie", "biografia", "Biografia", ["Biography"], False),
    ("movie", "familia", "Família", ["Family"], False),
    ("movie", "faroeste", "Faroeste", ["Western"], False),
    ("movie", "musica", "Música e musicais", ["Music", "Musical"], False),
    ("movie", "esporte", "Esporte", ["Sport"], False),
    ("series", "suspense", "Suspense", ["Thriller"], False),
    ("series", "terror", "Terror", ["Horror"], False),
    ("series", "guerra-historia", "Guerra e história", ["War", "History"], False),
    ("series", "familia", "Família", ["Family"], False),
    ("series", "biografia", "Biografia", ["Biography"], False),
]
OPCAO_DESCOBRIR = "Todos"  # catálogos "só no Descobrir" usam um filtro obrigatório com esta opção


def abrir_tsv(data_dir, nome):
    """Abre a base do IMDb do disco (se já baixada) ou direto da internet, em streaming."""
    caminho = os.path.join(data_dir, nome) if data_dir else None
    if caminho and os.path.exists(caminho):
        return gzip.open(caminho, "rt", encoding="utf-8")
    resp = urllib.request.urlopen(urllib.request.Request(IMDB + nome, headers=UA), timeout=120)
    return io.TextIOWrapper(gzip.GzipFile(fileobj=resp), encoding="utf-8")


def carregar_titulos(data_dir, hoje):
    notas = {}
    with abrir_tsv(data_dir, "title.ratings.tsv.gz") as f:
        next(f)
        for linha in f:
            t, r, v = linha.rstrip("\n").split("\t")
            v = int(v)
            if v >= 200:
                notas[t] = (float(r), v)
    titulos = []
    validos = TIPOS["movie"] | TIPOS["series"]
    with abrir_tsv(data_dir, "title.basics.tsv.gz") as f:
        next(f)
        for linha in f:
            p = linha.rstrip("\n").split("\t")
            if len(p) < 9 or p[0] not in notas or p[1] not in validos or p[4] == "1":
                continue
            t, tipo_imdb, nome, _orig, _adulto, ano, fim, _dur, generos = p[:9]
            if not ano.isdigit() or int(ano) > hoje.year:
                continue
            gs = set(generos.split(",")) - {"\\N"}
            if gs & FORA:
                continue
            r, v = notas[t]
            titulos.append({
                "id": t, "tipo": "movie" if tipo_imdb in TIPOS["movie"] else "series",
                "nome": nome, "ano": int(ano), "fim": fim if fim.isdigit() else None,
                "generos": gs, "nota": r, "votos": v,
            })
    return titulos


def ranquear(titulos, tipo, generos):
    doc = generos == ["Documentary"]
    piso = PISO[(tipo, doc)]
    pool = []
    for x in titulos:
        if x["tipo"] != tipo or x["votos"] < piso:
            continue
        if generos and not (x["generos"] & set(generos)):
            continue
        if "Documentary" in x["generos"] and not doc:
            continue
        pool.append(x)
    votos = sorted(x["votos"] for x in pool)
    m = votos[int(PERCENTIL_M * (len(votos) - 1))]
    c = sum(x["nota"] for x in pool) / len(pool)
    pontuados = []
    for x in pool:
        v, r = x["votos"], x["nota"]
        s = (v / (v + m)) * r + (m / (v + m)) * c + BONUS_POP * max(0.0, math.log10(v / m))
        pontuados.append((s, x))
    pontuados.sort(key=lambda z: (-z[0], -z[1]["votos"]))
    return pontuados, {"m": m, "media": round(c, 3), "titulos": len(pool), "piso": piso}


def _data(txt):
    if not txt:
        return None
    try:
        return dt.date.fromisoformat(txt[:10])
    except ValueError:
        return None


def checar_cinema(ids, hoje):
    """Devolve o conjunto de filmes recentes que ainda NÃO saíram do cinema (ou sem dados)."""
    def um(tt):
        try:
            req = urllib.request.Request(CINEMETA.format(tt), headers=UA)
            meta = json.load(urllib.request.urlopen(req, timeout=30)).get("meta") or {}
        except Exception:
            return tt, False
        dvd, lanc = _data(meta.get("dvdRelease")), _data(meta.get("released"))
        if dvd and dvd <= hoje:
            return tt, True
        if lanc and lanc <= hoje - dt.timedelta(days=DIAS_CINEMA):
            return tt, True
        return tt, False
    with cf.ThreadPoolExecutor(8) as ex:
        return {tt for tt, ok in ex.map(um, sorted(ids)) if not ok}


def nomes_ptbr(data_dir, ids):
    """Título brasileiro (região BR) de cada id, pela base title.akas do IMDb."""
    melhor = {}
    with abrir_tsv(data_dir, "title.akas.tsv.gz") as f:
        next(f)
        for linha in f:
            if "\tBR\t" not in linha:
                continue
            p = linha.rstrip("\n").split("\t")
            if len(p) < 8 or p[3] != "BR" or p[0] not in ids:
                continue
            tipos, attrs = p[5], p[6]
            if "literal" in attrs or "working" in tipos:
                continue
            prio = 0 if tipos == "imdbDisplay" else 1 if tipos == "\\N" else 2
            atual = melhor.get(p[0])
            if atual is None or prio < atual[0]:
                melhor[p[0]] = (prio, p[2])
    return {k: v[1] for k, v in melhor.items()}


def votos_txt(v):
    if v >= 1_000_000:
        return f"{v / 1_000_000:.1f}".replace(".", ",") + " mi"
    if v >= 1000:
        return f"{round(v / 1000)} mil"
    return str(v)


def meta_preview(x, s, nomes):
    nota = f"{x['nota']:.1f}"
    ano = str(x["ano"]) + (f"–{x['fim']}" if x["tipo"] == "series" and x.get("fim") else "")
    return {
        "id": x["id"],
        "type": x["tipo"],
        "name": nomes.get(x["id"], x["nome"]),
        "poster": POSTER.format(x["id"]),
        "posterShape": "poster",
        "imdbRating": nota,
        "releaseInfo": ano,
        "genres": [GENERO_PT.get(g, g) for g in sorted(x["generos"])],
        "description": f"IMDb {nota.replace('.', ',')} · {votos_txt(x['votos'])} de votos · "
                       f"pontuação {f'{s:.2f}'.replace('.', ',')}",
    }


def gravar(caminho, obj):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="site")
    ap.add_argument("--data", default=None, help="pasta com as bases já baixadas (opcional)")
    ap.add_argument("--sem-nomes-br", action="store_true", help="pula a base de títulos em português")
    ap.add_argument("--sem-cinema", action="store_true", help="pula a checagem de filmes no cinema")
    a = ap.parse_args()
    hoje = dt.date.today()

    titulos = carregar_titulos(a.data, hoje)
    print(f"{len(titulos)} títulos com nota")

    rankings = {}
    for tipo, slug, nome, generos, inicio in CATALOGOS:
        rankings[(tipo, slug)] = ranquear(titulos, tipo, generos)

    # filmes recentes perto do topo: confere se já saíram do cinema
    recentes = set()
    for (tipo, _slug), (lista, _info) in rankings.items():
        if tipo == "movie":
            recentes |= {x["id"] for _s, x in lista[: ITENS + 100] if x["ano"] >= hoje.year - 1}
    no_cinema = set() if a.sem_cinema else checar_cinema(recentes, hoje)
    print(f"{len(recentes)} filmes recentes conferidos, {len(no_cinema)} ainda no cinema: fora")

    escolhidos = {}
    for chave, (lista, info) in rankings.items():
        escolhidos[chave] = [(s, x) for s, x in lista if x["id"] not in no_cinema][:ITENS]
    ids = {x["id"] for lst in escolhidos.values() for _s, x in lst}
    nomes = {} if a.sem_nomes_br else nomes_ptbr(a.data, ids)
    print(f"{len(ids)} títulos nos catálogos, {len(nomes)} com nome em português")

    if os.path.exists(a.out):
        shutil.rmtree(a.out)
    catalogos_manifest, stats = [], {"gerado_em": hoje.isoformat(), "catalogos": {}}
    for tipo, slug, nome, generos, inicio in CATALOGOS:
        cid = f"np.{tipo}.{slug}"
        extra = [{"name": "skip"}] if inicio else [
            {"name": "genre", "options": [OPCAO_DESCOBRIR], "isRequired": True}, {"name": "skip"}]
        catalogos_manifest.append({"type": tipo, "id": cid, "name": f"★ {nome}", "extra": extra})
        metas = [meta_preview(x, s, nomes) for s, x in escolhidos[(tipo, slug)]]
        paginas = [metas[i:i + PAGINA] for i in range(0, max(len(metas), 1), PAGINA)] + [[]]
        base = os.path.join(a.out, "catalog", tipo)
        for n, pag in enumerate(paginas):
            skip = n * PAGINA
            nomes_arq = []
            if inicio:
                nomes_arq.append(f"{cid}.json" if skip == 0 else f"{cid}/skip={skip}.json")
            else:
                g = f"genre={OPCAO_DESCOBRIR}"
                nomes_arq += [f"{cid}/{g}.json"] if skip == 0 else [
                    f"{cid}/{g}&skip={skip}.json", f"{cid}/skip={skip}&{g}.json"]
                nomes_arq.append(f"{cid}.json" if skip == 0 else f"{cid}/skip={skip}.json")
            for arq in nomes_arq:
                gravar(os.path.join(base, arq), {"metas": pag})
        info = rankings[(tipo, slug)][1]
        stats["catalogos"][cid] = {**info, "itens": len(metas),
                                   "top5": [m["name"] for m in metas[:5]]}

    manifest = {
        "id": ADDON_ID,
        "version": "1.0.0",
        "name": ADDON_NAME,
        "description": "Filmes e séries por gênero, ordenados por uma pontuação que junta a nota "
                       "do IMDb e o número de votos. Sem filmes que ainda estão só no cinema. "
                       "Atualizado toda semana.",
        "resources": ["catalog"],
        "types": ["movie", "series"],
        "idPrefixes": ["tt"],
        "catalogs": catalogos_manifest,
        "behaviorHints": {"configurable": False, "configurationRequired": False},
    }
    gravar(os.path.join(a.out, "manifest.json"), manifest)
    gravar(os.path.join(a.out, "stats.json"), stats)
    with open(os.path.join(a.out, ".nojekyll"), "w") as f:
        f.write("")
    shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"),
                os.path.join(a.out, "index.html"))
    print(f"ok: {len(catalogos_manifest)} catálogos em {a.out}")


if __name__ == "__main__":
    main()
