# Laboratório de qualidade do ABC SAM

## O que é
`lab/inspecao.py` sobe o sistema numa cópia de teste (banco temporário com dados variados: nomes longos, campos vazios, 70 OS),
abre **todas as telas do menu** em 3 tamanhos (desktop 1440, notebook 1100, celular 390) no tema claro e no desktop escuro,
fotografa cada uma e mede defeitos no navegador de verdade (Chrome, via Playwright). Nunca toca no banco real.

Rodar: `python3 lab/inspecao.py /tmp/lab` → fotos `.png` + `relatorio.json`. Leva cerca de 3 minutos.
Testes de regra e API: `python3 -m pytest -q tests` (200 testes).

## O que o detector mede
| Medida | Como |
|---|---|
| Texto cortado | elemento com texto maior que a caixa e `overflow` escondido |
| Fora da tela | elemento passando da largura da janela sem estar numa área que rola |
| Rolagem lateral | página mais larga que a janela |
| Sobreposição | botões/campos se cruzando |
| Contraste | texto abaixo de 4.5:1 (3:1 se grande), padrão WCAG AA |
| Alvo pequeno | botão menor que 30 px no celular |
| Erros de console e telas vazias | capturados durante a navegação |

## Rodada de 03/12/2026 (136 capturas)
| Medida | Antes | Depois |
|---|---|---|
| Elementos fora da tela | 60 | 0 |
| Rolagem lateral | 2 | 0 |
| Problemas de contraste | 1086 | 20 |
| Alvos pequenos no celular | 82 | 0 |
| Texto cortado | 0 | 0 |
| Erros de console | 0 | 0 |
| Sobreposições apontadas | 20 | 25 (ver pendências) |

### Causas encontradas e correções (todas na "camada de qualidade" no fim do CSS)
1. **Cor `--text3` clara demais** (2.9:1): usada em títulos de tabela, legendas e seções do menu. Trocada por um tom com 4.5:1 nos dois temas.
2. **Tabelas largas empurravam a tela no celular**: agora rolam dentro do próprio quadro.
3. **Cartões da Morgana estouravam no celular** (Avisos, Diário): largura mínima zerada e uma coluna.
4. **Botão de tema fixo cobria o crédito do rodapé e, no celular, os filtros**: crédito deslocado; no celular o botão sobe para a barra do topo.
5. **Avisos (toast) nasciam em cima do botão do chat**: subiram.
6. **`btn btn-primary` era o botão da tela de login** (largura total, sem cor dentro do painel): 17 botões ficavam largos e apagados. Agora é o botão principal padrão.
7. **`panel-header` não existia no CSS** (títulos colados na borda na tela Inteligência): criado.
8. **Item ativo do menu ilegível no tema escuro** (2.2:1) e faixa de prazo estourado (1.8:1): cores corrigidas.
9. **Parede de texto em cada OS** (até 9 orientações): mostra as 4 mais importantes (alertas e Samsung primeiro) e o resto em "ver mais".

## Pendências conhecidas (não escondidas)
- Sobreposição apontada no campo de busca das filas (campo × campo): ainda não investigada; pode ser falso positivo do detector.
- As 4 sobreposições do chat são esperadas (a janela do chat flutua sobre a página).
- 20 contrastes restantes: textos sobre fundos coloridos pontuais.
- A fonte Inter vem do Google; no laboratório (sem internet) a fonte é a reserva, então a largura dos textos pode variar um pouco.
- Não cobre: tela de login, Fechamento (roda em outro banco), janelas modais, perfis que não são admin.
- Comparação antes/depois é por números (`lab/historico.json`), ainda não por diferença de imagem.

## Regra da casa
Mudança visual relevante só é dada como pronta depois de rodar o laboratório e os testes, e de registrar o resultado aqui.
