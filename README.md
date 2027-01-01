# Nota Ponderada IMDb (addon do Stremio)

Dois tipos de lista, em filmes e séries:

## 🔥 Em alta agora (`emalta.py`)

O que está sendo visto hoje, é recente e tem nota alta, sem separar por serviço de streaming.

1. **Recente:** filme lançado, ou série com episódio novo, nos últimos 12 meses.
2. **Nota alta:** nota do IMDb ajustada pelo número de votos, no mínimo 7,0 (filmes) ou 7,5 (séries).
3. **Em alta:** média da posição em três termômetros: em alta no TMDB, popular no Stremio e mais assistido no Trakt.

A ordem soma a nota ajustada com o termômetro, medido dentro do gênero. Gênero com poucos títulos afrouxa o termômetro e depois o prazo (até 24 meses); a nota mínima nunca afrouxa.

## ★ Melhores de sempre (`build.py`)

- **Pontuação** = nota ponderada (fórmula bayesiana, a mesma ideia do Top 250 do IMDb) + um bônus pequeno para quem tem muito mais votos que o normal do gênero.
- **"Votos de confiança"** de cada gênero = percentil 90 dos votos dos títulos daquele gênero.

## Como funciona

- **Só streaming:** tudo que está em 🔥 e todo filme recente em ★ precisa estar num serviço de assinatura ou grátis no Brasil, na Espanha ou nos EUA (dados do JustWatch). Aluguel ou compra não conta. Filme em cartaz no Brasil ou na Espanha não entra, nem o que não dá para confirmar.
- **Dados:** bases públicas do IMDb (datasets.imdbws.com, uso pessoal e não comercial), JustWatch, Cinemeta e uma configuração do AIOMetadata.
- **Atualização:** todo dia pelo GitHub Actions, publicado no GitHub Pages (branch `gh-pages`). Se uma fonte falhar, o que já está publicado fica como está.
- **Segredo `AIO_URL`:** endereço do manifest do AIOMetadata, de onde vem o "em alta" do TMDB. Sem ele, o addon usa só o Cinemeta.

Instalar: abra a página do GitHub Pages deste repositório e clique em "Instalar no Stremio". Os ajustes ficam no topo de cada arquivo.
