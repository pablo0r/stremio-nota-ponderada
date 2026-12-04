# Nota Ponderada IMDb (addon do Stremio)

Catálogos de filmes e séries por gênero, ordenados por uma pontuação que junta a nota do IMDb e o número de votos.

- **Pontuação** = nota ponderada (fórmula bayesiana, a mesma ideia do Top 250 do IMDb: quem tem poucos votos é puxado para a média do gênero) + um bônus pequeno para quem tem muito mais votos que o normal do gênero.
- **"Votos de confiança"** de cada gênero = percentil 90 dos votos dos títulos daquele gênero.
- **Cinema:** filmes lançados há menos de 100 dias, sem data de lançamento digital, ficam de fora.
- **Dados:** bases públicas do IMDb (datasets.imdbws.com, uso pessoal e não comercial), refeitas toda segunda pelo GitHub Actions e publicadas no GitHub Pages (branch `gh-pages`).

Instalar: abra a página do GitHub Pages deste repositório e clique em "Instalar no Stremio", ou cole o endereço do `manifest.json` em Addons.

Ajustes ficam no topo do `build.py` (`PERCENTIL_M`, `BONUS_POP`, `ITENS`, `DIAS_CINEMA`, `PISO`, `CATALOGOS`).
