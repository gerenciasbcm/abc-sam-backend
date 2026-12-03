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
