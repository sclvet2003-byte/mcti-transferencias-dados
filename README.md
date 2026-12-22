# MCTI – instrumentos de repasse (dados abertos do TransfereGov)

Coleta diária, feita pelo GitHub Actions, dos instrumentos em que o **MCTI repassa recursos**.
Os arquivos em `dados/` são lidos por uma planilha Excel com Power Query.

| Arquivo | Conteúdo | Fonte |
|---|---|---|
| `dados/teds.csv` | TEDs em que o MCTI é a unidade **descentralizadora** | API pública do módulo TED |
| `dados/transferencias.csv` | Convênios, contratos de repasse e termos de fomento, colaboração, parceria e cooperação do órgão superior 24000 (MCTI, com as unidades vinculadas, menos o CNPq: coluna `Orgao`) | Arquivos abertos do módulo de transferências discricionárias (antigo SICONV) |
| `dados/orcamento.csv` | Orçamento (LOA) das ações do filtro no exercício, por unidade e grupo de despesa, sem o CNPq (24201) | Orçamento da Despesa, Portal da Transparência (CGU) |
| `dados/emendas.csv` | Emendas parlamentares nas ações do filtro; a coluna `Impositiva` marca as individuais e de bancada | Emendas Parlamentares, Portal da Transparência (CGU) |
| `dados/orcamento_emendas.csv` | Por ação do exercício: total da ação e parte executada por emendas impositivas | Os dois arquivos acima |
| `dados/data_carga.txt` | Data da coleta e data da carga na fonte | — |

Só dados públicos. Dados bancários e endereço dos proponentes não são copiados.
Adaptado de [sistac-dados-ted](https://github.com/NropJoensuu/sistac-dados-ted).

## Horário
Todo dia às 09:07 (Brasília), com reserva às 09:47. A fonte do SICONV é atualizada por volta das 08:14.
Para rodar na hora: aba **Actions → Coleta diária MCTI → Run workflow**.

## Ajustes
No início de `scripts/coleta_mcti.py`:
- `SIGLAS_TED`: siglas das unidades que repassam os TEDs (hoje só `MCTI`; acrescente vinculadas se quiser, por exemplo `'FINEP'`).
- `COD_ORGAO_SUP`: órgão superior no SICONV (`24000` = MCTI).
- `UOS_EXCLUIDAS` e `ORGAOS_EXCLUIDOS_SICONV`: unidades que ficam de fora (hoje o CNPq: `24201` no orçamento, `20501` no SICONV).
- `TIPOS_IMPOSITIVOS`: tipos de emenda tratados como impositivos.

## Planilha
As consultas do Power Query estão em `excel/consultas-power-query.txt`.
