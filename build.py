#!/usr/bin/env python3
"""Gera um addon estático do Stremio: catálogos por gênero ordenados por uma
pontuação que junta a nota do IMDb e o número de votos.

Pontuação = nota ponderada (fórmula bayesiana, a mesma ideia do Top 250 do IMDb)
          + bônus pequeno para quem tem muito mais votos que o normal do gênero.

As listas "em alta agora" (recente + em alta + nota alta) ficam no emalta.py.

Dados: bases públicas do IMDb (https://datasets.imdbws.com/, uso pessoal).
Filmes recentes só entram depois de chegar ao streaming.
"""
import argparse
import datetime as dt
import gzip
import io
import json
import math
import os
import shutil
import sys
import unicodedata
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import emalta  # noqa: E402

IMDB = "https://datasets.imdbws.com/"
POSTER = "https://images.metahub.space/poster/medium/{}/img"
UA = {"User-Agent": "stremio-nota-ponderada/1.0"}

ADDON_ID = "io.github.notaponderada"
ADDON_NAME = "Nota Ponderada IMDb"

# --- ajustes da pontuação -------------------------------------------------
PERCENTIL_M = 0.90    # "votos de confiança" = percentil 90 dos votos do gênero
BONUS_POP = 0.25      # bônus por cada 10x de votos acima dos votos de confiança
ITENS = 200           # títulos por catálogo (2 páginas de 100)
PAGINA = 100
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
# listas "em alta agora": (tipo, slug, nome, gêneros do IMDb ou None = todos)
EM_ALTA = [
    ("movie", "geral", "Em alta", None),
    ("series", "geral", "Em alta", None),
    ("movie", "drama", "Drama", ["Drama"]),
    ("series", "drama", "Drama", ["Drama"]),
    ("movie", "acao-aventura", "Ação e aventura", ["Action", "Adventure"]),
    ("series", "acao-aventura", "Ação e aventura", ["Action", "Adventure"]),
    ("movie", "comedia", "Comédia", ["Comedy"]),
    ("series", "comedia", "Comédia", ["Comedy"]),
    ("movie", "suspense-crime", "Suspense, crime e mistério", ["Thriller", "Crime", "Mystery"]),
    ("series", "suspense-crime", "Suspense, crime e mistério", ["Thriller", "Crime", "Mystery"]),
    ("movie", "ficcao-fantasia", "Ficção científica e fantasia", ["Sci-Fi", "Fantasy"]),
    ("series", "ficcao-fantasia", "Ficção científica e fantasia", ["Sci-Fi", "Fantasy"]),
    ("movie", "documentario", "Documentários", ["Documentary"]),
    ("series", "documentario", "Documentários", ["Documentary"]),
    ("movie", "animacao", "Animação", ["Animation"]),
    ("series", "animacao", "Animação", ["Animation"]),
    ("movie", "terror", "Terror", ["Horror"]),
    ("series", "terror", "Terror", ["Horror"]),
    ("movie", "romance", "Romance", ["Romance"]),
    ("series", "romance", "Romance", ["Romance"]),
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
        return f"{v / 1_000_000:.1f}".replace(".", ",") + " mi de"
    if v >= 1000:
        return f"{round(v / 1000)} mil"
    return str(v)


def latino(txt):
    """Falso para nomes em outro alfabeto (coreano, japonês...), que não servem na tela."""
    return bool(txt) and all("LATIN" in unicodedata.name(c, "") for c in txt if c.isalpha())


def meta_preview(x, nomes, resumo):
    nota = f"{x['nota']:.1f}"
    ano = str(x["ano"]) + (f"–{x['fim']}" if x["tipo"] == "series" and x.get("fim") else "")
    nome_br = x.get("nome_br") if latino(x.get("nome_br")) else None
    return {
        "id": x["id"],
        "type": x["tipo"],
        "name": nomes.get(x["id"]) or nome_br or x["nome"],
        "poster": x.get("poster") or POSTER.format(x["id"]),
        "posterShape": "poster",
        "imdbRating": nota,
        "releaseInfo": ano,
        "genres": [GENERO_PT.get(g, g) for g in sorted(x["generos"])],
        "description": f"IMDb {nota.replace('.', ',')} · {votos_txt(x['votos'])} votos · {resumo}",
    }


def resumo_nota(s):
    return f"pontuação {f'{s:.2f}'.replace('.', ',')}"


def resumo_alta(x):
    que = "estreou" if x["tipo"] == "movie" else "último episódio"
    return f"{que} em {x['data'].strftime('%d/%m/%Y')} · em alta: {round(x['calor'] * 100)}/100"


def gravar_catalogo(out, tipo, cid, metas, no_inicio=True):
    """Páginas de 100 + uma vazia no fim. Fora da tela inicial, o filtro de gênero é obrigatório."""
    base = os.path.join(out, "catalog", tipo)
    paginas = [metas[i:i + PAGINA] for i in range(0, max(len(metas), 1), PAGINA)] + [[]]
    for n, pag in enumerate(paginas):
        skip = n * PAGINA
        arqs = [f"{cid}/skip={skip}.json" if skip else f"{cid}.json"]
        if not no_inicio:
            g = f"genre={OPCAO_DESCOBRIR}"
            arqs += [f"{cid}/{g}&skip={skip}.json", f"{cid}/skip={skip}&{g}.json"] if skip else [f"{cid}/{g}.json"]
        for arq in arqs:
            gravar(os.path.join(base, arq), {"metas": pag})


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

    # em alta agora
    quentes, info_alta = emalta.candidatos(titulos, hoje)
    print(f"em alta: {info_alta}")
    altas = {(tipo, slug): emalta.montar(quentes, tipo, generos, hoje)
             for tipo, slug, _nome, generos in EM_ALTA}
    for tipo in ("movie", "series"):  # fonte fora do ar: não publica lista vazia por cima da boa
        if len(altas[(tipo, "geral")][0]) < 10:
            sys.exit(f"poucos títulos em alta ({tipo}): mantendo o que já está publicado")

    # filmes recentes perto do topo: confere se já estão no streaming
    recentes = {}
    for (tipo, _slug), (lista, _info) in rankings.items():
        if tipo == "movie":
            recentes.update({x["id"]: x for _s, x in lista[: ITENS + 100] if x["ano"] >= hoje.year - 1})
    no_cinema = set() if a.sem_cinema else emalta.fora_do_streaming(list(recentes.values()), hoje)
    print(f"{len(recentes)} filmes recentes conferidos, {len(no_cinema)} fora do streaming: não entram")

    escolhidos = {}
    for chave, (lista, info) in rankings.items():
        escolhidos[chave] = [(s, x) for s, x in lista if x["id"] not in no_cinema][:ITENS]
    ids = {x["id"] for lst in escolhidos.values() for _s, x in lst}
    ids |= {x["id"] for lst, _degrau in altas.values() for x in lst}
    nomes = {} if a.sem_nomes_br else nomes_ptbr(a.data, ids)
    print(f"{len(ids)} títulos nos catálogos, {len(nomes)} com nome em português")

    if os.path.exists(a.out):
        shutil.rmtree(a.out)
    gravar(os.path.join(a.out, "streaming.json"), {"ok": sorted(emalta.carregar_base()["ok"])})
    stats = {"gerado_em": hoje.isoformat(), "em_alta": info_alta, "catalogos": {}}

    fogo = []
    for tipo, slug, nome, generos in EM_ALTA:
        cid, (lista, degrau) = f"np.alta.{tipo}.{slug}", altas[(tipo, slug)]
        metas = [meta_preview(x, nomes, resumo_alta(x)) for x in lista]
        gravar_catalogo(a.out, tipo, cid, metas)
        fogo.append({"type": tipo, "id": cid, "name": f"🔥 {nome}", "extra": [{"name": "skip"}]})
        stats["catalogos"][cid] = {"itens": len(metas), "alta_minima": degrau[0], "janela_dias": degrau[1],
                                   "top5": [m["name"] for m in metas[:5]]}

    estrela = []
    for tipo, slug, nome, generos, inicio in CATALOGOS:
        cid = f"np.{tipo}.{slug}"
        extra = [{"name": "skip"}] if inicio else [
            {"name": "genre", "options": [OPCAO_DESCOBRIR], "isRequired": True}, {"name": "skip"}]
        estrela.append({"type": tipo, "id": cid, "name": f"★ {nome}", "extra": extra})
        metas = [meta_preview(x, nomes, resumo_nota(s)) for s, x in escolhidos[(tipo, slug)]]
        gravar_catalogo(a.out, tipo, cid, metas, inicio)
        stats["catalogos"][cid] = {**rankings[(tipo, slug)][1], "itens": len(metas),
                                   "top5": [m["name"] for m in metas[:5]]}

    # tela inicial: os 4 gerais, depois os gêneros em alta, depois os gêneros de sempre
    catalogos_manifest = fogo[:2] + estrela[:2] + fogo[2:] + estrela[2:]

    manifest = {
        "id": ADDON_ID,
        "version": "1.1.2",
        "name": ADDON_NAME,
        "description": "🔥 O que está em alta agora, é recente e tem nota alta, somando todas as "
                       "assinaturas. ★ Os melhores de sempre por gênero, pela nota do IMDb e pelo "
                       "número de votos. Só o que já chegou ao streaming, nada de cinema. Atualizado todo dia.",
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
