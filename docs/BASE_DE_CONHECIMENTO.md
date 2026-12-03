# Base de conhecimento do ABC SAM (ler antes de mexer)

## Arquitetura
- **Servidor**: Flask 3 + SQLite (`operacional.db`), PythonAnywhere plano grátis (1 processo, sem tarefa agendada, renovar todo mês).
- **Tela**: um arquivo só, `operacional.html` (painel) + `index.html` (fechamento, em iframe, dados no Supabase).
- **Publicar**: `git push`, depois no console do servidor `git pull` e `touch /var/www/abcsam_pythonanywhere_com_wsgi.py`. O recarregamento leva 10 a 20 s.
- **Módulos**: `app.py` (login, usuários, tarefas, rotas), `sync_gspn.py` (leitura do GSPN, filas, prazos, relógio por status),
  `inteligencia.py` (vigia, conformidade Samsung, alertas, avisos por pessoa, resumo do gerente, registro de erros),
  `chat.py` (Chat Interno e intervenções), `biblioteca.py` (informativos), `reflexao.py`/`evolucao.py`/`vida.py` (reflexões, propostas, diário),
  `assistente.py`/`previsao.py`/`cerebro.py` (respostas), `mensagens.py` (avisos pessoais), `fechamento*.py`.

## Regras de negócio que não podem ser quebradas
- Nunca alterar nada no GSPN/SSAM: o painel só lê e organiza.
- O que a Samsung define é inegociável; a Morgana só sugere, o gerente decide.
- LP: limite 3 dias (In-Home 7). OW: painel usa 7 dias para aprovação; Samsung fala em 5 (sugestão aberta).
- Troca (Return Handling) fica fora de LTP/EXLTP. Descarte: 60+ dias.
- Aportes não são receita: lucro real = lucro líquido + custo das peças − aportes.
- Cada pessoa só vê o que é do seu perfil; conversas do chat só para participantes.
- Morgana não muda regras, permissões nem código sozinha; aprendizado passa pelo gerente.

## Padrões de interface
- Cores só por variável (`--text`, `--text2`, `--text3`, `--blue`, `--surface1..3`); nada de cor fixa em texto (quebra o tema escuro).
- Texto pequeno precisa de contraste 4.5:1. Botão principal: `btn btn-primary` ou `btn btn-blue`; secundário: `btn`.
- Quadro: `.panel` + `.panel-head`/`.panel-header` + `.panel-body`. Tabela sempre dentro de quadro (rola sozinha).
- Nada fixo na tela pode cobrir conteúdo (chat à direita embaixo, tema à esquerda embaixo / topo no celular).
- No celular, botão com no mínimo 36 px de altura.

## Lições (erro → causa → como evitar)
| Erro | Causa | Prevenção |
|---|---|---|
| Morgana respondia trecho de informativo para pergunta de número | Biblioteca vinha antes dos dados | Teste `test_pergunta_de_dados_nao_vira_informativo` |
| Logout por inatividade parou de funcionar | Consultas automáticas contavam como uso | Consulta de fundo usa `api(..., true)` e cabeçalho `X-Fundo`; teste `test_fundo_nao_conta_atividade...` |
| Código podia rodar via nome de arquivo no chat | Nome posto dentro de `onclick` | Dados vão em `data-*`, nunca dentro de atributo de script |
| Disse que a vigia rodava 1x por dia sozinha | Plano grátis não tem tarefa agendada | Conferir a infraestrutura antes de prometer; texto corrigido |
| Botões largos e apagados | Classe reaproveitada da tela de login | Laboratório visual + camada de qualidade |
| Tabela de nome repetido (`ia_achados`) | Não conferi os módulos existentes | `grep` do nome antes de criar tabela ou rota |

## Pendências abertas
Ver `docs/LABORATORIO.md` e o painel Morgana > Inteligência (erros do sistema e limites).

## Arquitetura de inteligência (03/12/2026)
Duas inteligências diferentes, que não devem ser confundidas:
- **Morgana (dentro do sistema)**: regras + consultas ao banco + IA gratuita só de apoio. Roda no servidor grátis. Não navega na internet, não baixa PDF, não escreve código.
- **Sessões de desenvolvimento (Claude)**: pesquisam, escrevem código, rodam o laboratório e os testes. A memória delas é este arquivo, `docs/LABORATORIO.md`, os testes e o histórico do git.

Camadas de memória da Morgana (todas já no banco, não recriar):
| Camada | Onde |
|---|---|
| Operacional | `ia_alertas_vigia`, `ia_cobrancas`, `ia_mensagens`, `chat_avisos` |
| Permanente | `ia_regras`, `ia_conhecimento`, `bib_docs`, `ia_aprendizados` |
| Experimental | `ia_reflexoes` (hipótese, antes, depois, resultado), `ia_propostas` |
| Capacidades / limites | painel Inteligência ("o que ainda não consigo") e este arquivo |
| Estratégica | `ia_objetivos` (vida.py), `ia_metas` |
| Avaliação | `ia_autoavaliacao` (uma linha por dia), `ia_conf_hist`, `ia_vigia`, `sis_erros` |

Escada de evolução: `inteligencia.escada()` mede 10 níveis nos dados. Nível não é declarado por existir tela.
Decisões: não usar banco vetorial nem vários agentes de IA enquanto houver 3 documentos e servidor grátis (custo e complexidade sem ganho medido).

## Consolidação de 03/12/2026 (tarde)
- **Quem dispara o quê**: a vigia (`inteligencia.vigiar`) é o único relógio. A cada rodada confere as OS; uma vez por dia roda `reflexao.rotina` e `vida.ciclo` (que já chama `evolucao`), registra em `ia_rotinas_dia` e grava falha em `sis_erros`. Antes esses ciclos só rodavam em dia de leitura do GSPN ou quando o gerente abria a tela.
- **O que acorda a vigia**: (1) qualquer uso do painel; (2) o despertador do GitHub (`.github/workflows/vigia.yml`, seg a sáb, 8h às 18h, a cada 30 min). O plano grátis do PythonAnywhere não tem tarefa agendada nem processo contínuo.
- **Investigação de piora**: `inteligencia.investigar` compara a autoavaliação de hoje com a anterior; se piorou além do mínimo, abre `ia_investigacoes` com causas e proposta e volta a medir em 2 dias (até 3 vezes). Só fecha como "melhorou" com o número de volta.
- **Escada**: critérios por efeito medido (uso real de regra, pessoa que melhorou após aviso, rodada sem usuário, investigação que resolveu). Acumular dias não sobe nível (teste `test_escada_nao_sobe_por_acumulo`).
- **Segurança**: teste `test_toda_rota_de_dados_exige_login` e `test_tecnico_so_abre_o_que_e_do_perfil` travam rota nova sem proteção. Sobreposição ainda existente e mantida de propósito: `vida` (achados do Diário) e `inteligencia` (alertas da vigia) olham coisas parecidas; não foram unificados por risco.
- **Erro de 03/12 16:22** ("reading 'map'" na tela Inteligência): tela nova falando com servidor ainda antigo durante a publicação. Correção: a tela aceita campo ausente; teste `test_painel_entrega_tudo_que_a_tela_le`.

## Coletor da Morgana (03/12/2026)
- Extensão do Chrome em `coletor_extensao/` (baixada pelo painel em Morgana > Inteligência). Roda no Chrome da loja, onde o GSPN está logado.
- A cada 60 min, seg a sáb, 8h às 18h, executa `coleta.js` na aba do GSPN: abre a lista de Service Orders pelo menu interno, pesquisa 6 status e lê `jsonObj.etSvcInfo`. Só leitura. Se alguém está usando o GSPN naquele instante, tenta de novo em 5 min (até 30 min).
- Envia para `POST /api/coletor/leitura` com a chave do coletor (`X-Coletor-Chave`), que não abre nenhuma outra rota e pode ser cancelada no painel.
- **Sombra** (padrão): só compara com `gspn_os` e grava em `coletor_leituras`. **Oficial**: só com aprovação do gerente e 3 leituras seguidas em sombra com diferença de até 2 OS; cada leitura oficial ainda é recusada se não bater com o total do Monitoramento do GSPN.
- Testes: `tests/test_coletor.py` (fluxo no servidor e `coleta.js` rodando num GSPN simulado). Não testado ainda contra o GSPN real: a primeira leitura em sombra é o teste.

## Coletor da Morgana — as 8 rotinas (03/12/2026, extensão 1.6.0)

Cada rotina foi escrita, rodada no site real com o código da própria extensão e conferida antes de entrar. Todas começam em
sombra (só comparam) e o gerente aprova uma a uma no painel depois de 3 leituras boas.

| Rotina (tipo) | Onde lê | Como sabe que leu tudo | Medido em 03/12 |
|---|---|---|---|
| OS abertas (`os`) | GSPN `ServiceOrderListLite.jsp`, 6 buscas por status | total do Monitoramento (tolerância 2) | 339 = 339, 29 s |
| Estoque geral (`estoque`) | GSPN `StockOverview.jsp`, opção Estoque | "Total Search" | 222 = 222, 8 s |
| Estoque dos técnicos (`tecnicos`) | mesma tela, opção "Estoque do técnico", técnico "-- All --" | "Total Search" | 11 = 11, 9 s |
| Peças pendentes (`pecas`) | GSPN `POPendingList.jsp`, 12 janelas de 30 dias | 12 de 12 janelas responderam | 18 pedidos, 30 s |
| Entregues e canceladas (`entradas`) | GSPN Service Orders, aba secundária (`setTab('2')`), ST040/ST051/ST052, 5 janelas de 7 dias | 15 de 15 consultas | 484 OS, 28 s |
| Custo real (`custos`) | GSPN `POStatus.jsp` → `displayDetail(nº de confirmação)`; preço de dentro do pedido | detalhe devolvido é do pedido pedido | 12 pedidos, 31 s |
| Compatibilidade (`compat`) | GSPN `ModelByPartNo.jsp` + `PartListByModelVersion.jsp`, 1 peça e até 15 versões por leitura | peça `completa` só com todas as versões | 10 versões, 49 s |
| OSs abertas do SSAM (`ssam`) | SSAM `/lista-cs-oss-abertas`: pede a página e o arquivo do botão "Exportar para CSV" (não mexe na tela) | linhas do arquivo = total do rodapé | 2379 = 2379, 3,5 s |

Armadilhas já pagas (não repetir):
- Esperar a tela CERTA pelo endereço do frame; várias telas do GSPN têm `displaySearch` e a anterior engana a leitura.
- Nunca passar do limite de dias de cada tela (31 pedidos pendentes, 7 aba secundária, 60 Visualizar Pedido): a tela abre um aviso que trava a aba. Data final sempre antes da inicial.
- Funções proibidas (alteram): `goChange`, `poChange`, `poChangeVerify`, `addToCart`, `createPo`. A extensão só chama as de consulta.
- Peças pendentes NÃO podem criar uma "consulta" nova em `gspn_execucoes`: o relógio das OS usa a última consulta (por isso `_pecas_gravar`).
- No SSAM, paginar a grade são 238 pedidos; o arquivo exportado traz tudo em um.
- Achado de auditoria: em `pecas_custo` há custos com o valor certo mas o nº do pedido trocado (ex.: GH82-37134A R$ 1.006,23 está no pedido 4177157927 no GSPN e gravado como 4177169025). A leitura da extensão confere pedido e confirmação antes de gravar.

Continuam com as rotinas do Claude: fechamento financeiro (Supabase) e o Cérebro.

### Regra do estoque (gerente, 03/12/2026): peça que sumiu do GSPN foi usada
Se a peça não existe mais no Estoque Geral do GSPN, ela sai do estoque do painel. Implementado em `importar_pecas_gspn`:
só quando a leitura é completa (`escopo_completo`, que só o coletor em modo oficial envia, depois de conferir com o "Total Search");
a peça fica com quantidade 0 e `saiu_gspn_em` preenchido, com movimento `saiu_gspn` guardando quanto havia; nada é apagado;
some da lista normal (`/api/pecas`; `?saidas=1` mostra todas); se voltar a aparecer no GSPN, volta com a quantidade de lá
(movimento `voltou_gspn`). Trava: se mais da metade do estoque sumiria de uma vez, não tira nenhuma e avisa na leitura.
