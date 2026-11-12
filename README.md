# newsletter-coleta

Coletor automático que alimenta a Newsletter📰 diária.

Todo dia às 5h30 (Brasília), o GitHub Actions roda `coletar.py`, que:

1. lê os feeds RSS listados em `feeds.json` (veículos brasileiros e internacionais);
2. busca indicadores de mercado (Banco Central e Yahoo Finance);
3. mantém só o que foi publicado nas últimas 30 horas e ainda não tinha sido coletado;
4. agrupa a mesma história vinda de veículos diferentes;
5. grava `data/latest.md` (resumo compacto lido pela rotina do Claude às 6h20), `data/latest.json` e `data/AAAA-MM-DD.json` (dados completos, guardados por 30 dias).

Nenhuma inteligência artificial é usada aqui, então a coleta não consome a cota do Claude.

## Ajustes comuns

- **Adicionar ou remover um veículo:** edite `feeds.json`. `sec` é a editoria sugerida (B política, C economia BR, K construção civil e mercado imobiliário BR, D geopolítica, E mercados globais, F tecnologia, G esportes, H ciência, I cultura, X geral).
- **Rodar agora:** aba Actions > Coleta diária > Run workflow.
- **Ver feeds com falha:** o log de cada execução lista OK/ERRO por feed; o topo de `data/latest.md` também.

- **Seção K (construção civil):** feeds do setor entram com `sec: K`. Notícias de construção vindas de veículos gerais (editorias B, C ou X) também são movidas para K quando o título contém algum termo de `construcao_termos` em `feeds.json`. Ajuste essa lista se aparecer ruído ou faltar assunto.
