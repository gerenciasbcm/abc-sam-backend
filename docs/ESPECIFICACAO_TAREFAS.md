# Especificação das rotinas diárias (para o sistema próprio reproduzir)

Fonte: texto exato das tarefas agendadas do Claude em 02/12/2026. Serve de contrato: a versão
própria só substitui a tarefa do Claude quando produzir o MESMO resultado, lado a lado, por alguns dias.

Regras comuns (invioláveis)
- GSPN e SSAM: somente consulta. Nunca salvar, criar, alterar, finalizar ou excluir. Nunca salvar pedido.
- Nunca digitar senha (o login do GSPN exige biometria do gerente).
- Nunca navegar, recarregar nem fechar a aba do GSPN. Usar só abas novas.
- Falhou: registrar (`/api/sync/falha`), avisar, não insistir em laço e não inventar dados.
- Dia útil: `GET /api/sync/hoje` → `executa=false` encerra a rotina.
- Banco oficial do fechamento: Supabase `davnzhbpotqsxlrvkwgh` (planilha antiga = só histórico).

## Rotina 1 — 09:20 (seg–sex): SSAM → painel (fila do Balcão)
1. Ler `OSs Abertas` do SSAM (grade Telerik, ~230 páginas de 10 linhas; colunas 0=OS, 2=Nome, 4=Modelo, 9=Emissão, 11=Status).
2. Só enviar se a quantidade lida == TOTAL do rodapé.
3. Enviar com chave de uso único (`/api/sync/chave`) para `/api/sync/ingest-form` (`tipo=ssam`, `escopo_completo:true`).
4. Conferir `/api/ssam/balcao`: `ultima_leitura.em` de agora e `total` igual ao lido.
5. Resumo: total aberto, `sem_gspn`, quantas com até 30 dias, confirmadas no GSPN desde a última leitura.

## Rotina 2 — 09:40 (seg–sex): GSPN → painel, estoque e fechamento
Parte A (GSPN → painel)
- A2 OS pendentes: tela `ServiceOrderListLite.jsp`, `displaySearch(0,0)`, dados em `jsonObj.etSvcInfo`; conferir contagem == "Total". Campos: so_nro, asc_job, criado, modelo, serie, cliente, cidade, tipo_servico, status, motivo, app_data, garantia. Datas mm.dd.yyyy → yyyy-mm-dd.
- A3 envio por formulário (`tipo=ingest`, `os_escopo_completo:true`, `origem:'agendada'`).
- A4 estoque geral (`StockOverview.jsp`, 100 linhas/página) → `tipo=estoque`; servidor ignora JIG e preserva contagem física.
- A5 conferência em `/api/sync/execucoes` e `/api/gspn/prazos` (LP em EXLTP/limite, OW em emergência, recusadas sem retirada, aprovadas aguardando peça).
- A6 pedidos de peças pendentes/recebimento: ainda não implementado.
Parte B (fechamento → Supabase)
- Ler regras em memória `fechamento-goldenparts`; comparar por número e data o que já está lançado.
- Fontes: SSAM (caixa/extrato, OS pagas, vendas, sinais, estornos), planilha CAIXA (OneDrive), custo pelo pedido do GSPN (com imposto).
- Gravar `fech_lancamentos` / `fech_itens` / `fech_meses` (origem 'rotina', `on conflict do nothing`); nunca apagar; julgamento duvidoso vira `pendencia`.
- Conferir `fech_resumo` e `fech_inconsistencias`.

## Rotina 3 — Fechamento diário (disparo manual)
Igual à Parte B, executada à parte (09:50 no texto original).

## Rotina 4 — Renovação mensal do PythonAnywhere
Aviso nos dias 25 e 28 às 10:07 para clicar em "Run until 1 month from today".

## Critério de migração
Rodar a versão própria e a do Claude em paralelo, comparar contagens e totais por 5 dias úteis;
só então desligar a do Claude. Diferenças viram regra nova nesta especificação.
