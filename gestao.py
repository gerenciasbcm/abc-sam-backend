"""A Morgana como gestora: lê a fila de cada pessoa e a operação inteira, aponta o gargalo, levanta hipóteses do que pode estar acontecendo
e sugere ações práticas (dicas avançadas). Tudo vem dos dados do painel; as hipóteses são ditas como hipóteses, nunca como fato."""
import datetime as dt
from collections import Counter

import previsao

PEÇA = ("peça", "peca", "armaz", "pedido")
CLIENTE = ("cliente", "orçamento", "orcamento", "aprova")


def _tipo_status(st):
    s = (st or "").lower()
    if any(k in s for k in PEÇA):
        return "peca"
    if any(k in s for k in CLIENTE):
        return "cliente"
    if "reparo completo" in s or "pronto" in s:
        return "pronto"
    return "outro"


def _primeiro(n):
    return (n or "").split(" ")[0] or "pessoal"


def analisar_pessoa(db, uid, hoje):
    """{'leitura': [...], 'hipoteses': [...], 'dicas': [...], 'elogio': str|None} para a fila desta pessoa."""
    h = previsao._d(hoje)
    rows = previsao._q(db, """SELECT o.so_nro, o.cliente, o.modelo, o.status, o.app_data, t.atualizado_em FROM gspn_os o
        JOIN gspn_trabalho t ON t.so_nro=o.so_nro WHERE o.ativa=1 AND t.responsavel_id=?""", uid)
    out = {"leitura": [], "hipoteses": [], "dicas": [], "elogio": None}
    if not rows:
        return out
    venc = [r for r in rows if r["app_data"] and r["app_data"] < hoje]
    logo = [r for r in rows if r["app_data"] and hoje <= r["app_data"] <= (h + dt.timedelta(days=2)).isoformat()]
    out["leitura"].append(f"Você tem {len(rows)} OS abertas: {len(venc)} vencidas e {len(logo)} vencendo em até 2 dias.")
    if venc:
        por_tipo = Counter(_tipo_status(r["status"]) for r in venc)
        so_voce = por_tipo.get("outro", 0)
        if so_voce:
            out["dicas"].append(f"{so_voce} das vencidas dependem só de você (sem peça nem cliente na espera): comece por elas, é onde o seu esforço rende mais rápido.")
        if por_tipo.get("peca", 0) >= 3:
            out["hipoteses"].append(f"{por_tipo['peca']} vencidas estão esperando peça: pode ser gargalo de reposição, não de execução.")
            out["dicas"].append("Mande ao estoque uma única mensagem com a lista das OS que esperam peça e peça a previsão de cada uma. Depois avise os clientes em lote, antes de eles cobrarem.")
        if por_tipo.get("cliente", 0) >= 3:
            out["hipoteses"].append(f"{por_tipo['cliente']} vencidas esperam o cliente: o contato pode estar caindo em horário ruim.")
            out["dicas"].append("Tente o cliente em horários diferentes (fim da manhã e fim da tarde), com uma mensagem curta que diga o que falta e o prazo. Registre cada tentativa na OS.")
        top, n = Counter(r["status"] for r in venc).most_common(1)[0]
        if n >= 4 and n / len(venc) >= 0.5:
            out["hipoteses"].append(f"Mais da metade do seu atraso está em \"{top}\" ({n} de {len(venc)}). Isso aponta para um gargalo nessa etapa.")
        modelos = Counter(r["modelo"] for r in venc if r["modelo"])
        if modelos and modelos.most_common(1)[0][1] >= 3:
            m, c = modelos.most_common(1)[0]
            out["hipoteses"].append(f"{c} OS vencidas são do mesmo modelo ({m}): pode faltar a mesma peça ou haver um procedimento repetido travando.")
            out["dicas"].append(f"Faça um único pedido de peça para as {c} OS do {m} e trate todas na mesma rodada.")
    sem = previsao._q(db, """SELECT c.so_nro, SUM(1) n FROM gspn_contatos c JOIN gspn_trabalho t ON t.so_nro=c.so_nro WHERE t.responsavel_id=? AND c.resultado='sem_resposta'
        AND c.id > COALESCE((SELECT MAX(x.id) FROM gspn_contatos x WHERE x.so_nro=c.so_nro AND x.resultado<>'sem_resposta'), 0) GROUP BY c.so_nro HAVING n>=3""", uid)
    if sem:
        out["hipoteses"].append(f"{len(sem)} OS têm 3 ou mais tentativas seguidas sem resposta do cliente: insistir pelo mesmo canal provavelmente não vai funcionar.")
        out["dicas"].append("Mude o canal (ligação, mensagem, e-mail) e o horário; se ainda assim não responder, leve ao gerente para decidir o próximo passo.")
    cli = Counter(r["cliente"] for r in rows if r["cliente"])
    rep = [c for c, n in cli.items() if n >= 2]
    if rep:
        out["dicas"].append(f"{', '.join(rep[:2])} tem mais de uma OS com você: uma única ligação resolve todas e evita o cliente ligar várias vezes.")
    if len(logo) >= 3:
        out["dicas"].append(f"{len(logo)} OS vencem em até 2 dias. Reserve 15 minutos hoje para uma rodada rápida só nelas: é mais barato evitar o atraso do que recuperar depois.")
    sem_toque = [r for r in venc if (r["atualizado_em"] or "0000")[:10] < (h - dt.timedelta(days=3)).isoformat()]
    if len(sem_toque) >= 3:
        out["hipoteses"].append(f"{len(sem_toque)} vencidas estão sem nenhuma atualização há mais de 3 dias, então do lado de fora parecem esquecidas.")
        out["dicas"].append("Atualize a situação de cada uma, mesmo que seja só 'aguardando peça'. Isso mostra controle e tira a OS da lista de cobrança do gerente.")
    if h.weekday() == 4 and venc:
        out["dicas"].append("Hoje é sexta: o que ficar vencido vira fim de semana de atraso. Resolva ou registre o motivo até o fim do expediente.")
    if h.weekday() == 0 and venc:
        out["dicas"].append("Segunda-feira: comece pelas OS que venceram no fim de semana, antes que acumulem mais um dia.")
    res = previsao._q(db, "SELECT COUNT(*) n FROM ia_mensagens WHERE usuario_id=? AND status='resolvida' AND resolvida_em >= datetime('now','-7 days','-3 hours')", uid)
    if res and res[0]["n"] >= 2:
        out["elogio"] = f"Você resolveu {res[0]['n']} avisos esta semana. Bom trabalho, é esse ritmo que derruba o atraso."
    elif not venc and rows:
        out["elogio"] = "Nenhuma OS sua está vencida. Se sobrar tempo, pergunte ao gerente se algum colega precisa de apoio."
    return out


def analisar_operacao(db, hoje, setor_sql):
    """Leitura da gestora para o gerente: gargalos, hipóteses e sugestões de ação. Lista de dicts {titulo, hipotese, sugestao}."""
    itens = []
    rows = previsao._q(db, "SELECT status, COUNT(*) n, SUM(CASE WHEN app_data IS NOT NULL AND app_data < ? THEN 1 ELSE 0 END) v FROM gspn_os WHERE ativa=1 GROUP BY status", hoje)
    tv = sum((r["v"] or 0) for r in rows)
    if tv >= 10:
        top = max(rows, key=lambda r: r["v"] or 0)
        if (top["v"] or 0) / tv >= 0.35:
            tipo = _tipo_status(top["status"])
            causa = {"peca": "ressuprimento de peças", "cliente": "retorno do cliente e orçamentos", "pronto": "retirada pelo cliente", "outro": "execução ou análise técnica"}[tipo]
            sug = {"peca": "Reúna o estoque e cobre as previsões do GSPN dos pedidos mais antigos; avise os clientes em lote.",
                   "cliente": "Padronize uma mensagem de cobrança com prazo e dê aos responsáveis uma meta de contatos por dia.",
                   "pronto": "Ligue para quem tem aparelho pronto; avalie lembrete por mensagem 2 dias após o aviso.",
                   "outro": "Veja se há técnico sobrecarregado ou falta de procedimento: redistribua as OS mais antigas."}[tipo]
            itens.append({"titulo": f"Gargalo: {top['v']} das {tv} OS vencidas estão em \"{top['status']}\"",
                          "hipotese": f"Isso sugere que o problema principal hoje está no {causa}, mais do que no ritmo da equipe.", "sugestao": sug})
    eq = previsao.carga(db, hoje)
    sob = [x for x in eq if x["sobrecarregado"]]; liv = [x for x in eq if x["livre"] and x["perfil"] != "estoque"]
    if sob and liv:
        s = sob[0]; mover = max(3, s["vencidas"] // 3)
        itens.append({"titulo": f"Desequilíbrio: {_primeiro(s['nome'])} tem {s['abertas']} OS ({s['vencidas']} vencidas) e {_primeiro(liv[0]['nome'])} está com folga",
                      "hipotese": "A distribuição por rodízio não considera o peso de cada fila; quem recebeu OS antigas ficou para trás.",
                      "sugestao": f"Passe cerca de {mover} OS mais antigas de {_primeiro(s['nome'])} para {_primeiro(liv[0]['nome'])} (seletor Responsável na fila do setor)."})
    pad, geral = previsao.padroes(db, hoje)
    if pad:
        m = pad[0]
        itens.append({"titulo": f"Modelo problemático: {m['modelo']} ({m['vencidas']} de {m['n']} vencidas)",
                      "hipotese": "Atraso concentrado em um modelo costuma ser peça em falta ou procedimento difícil, não preguiça de ninguém.",
                      "sugestao": f"Confira se há peça do {m['modelo']} em estoque e se alguém tem experiência no modelo para puxar esses casos."})
    graves = previsao._q(db, "SELECT COUNT(DISTINCT usuario_id) n FROM ia_mensagens WHERE gravidade='grave' AND status IN ('nova','vista','adiada') AND criada_em < datetime('now','-1 day','-3 hours') AND tipo NOT IN ('pedido_ajuda','equipe_parada')")
    if graves and graves[0]["n"]:
        itens.append({"titulo": f"{graves[0]['n']} pessoa(s) com aviso grave sem ação há mais de 1 dia",
                      "hipotese": "Pode ser excesso de trabalho, dúvida sobre o que fazer ou o aviso simplesmente não ser visto.",
                      "sugestao": "Converse 5 minutos com cada uma: pergunte o que está travando em vez de cobrar o prazo."})
    sr = previsao._q(db, "SELECT COUNT(*) n FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro WHERE o.ativa=1 AND t.responsavel_id IS NULL")[0]["n"]
    if sr > 20:
        itens.append({"titulo": f"{sr} OS sem responsável", "hipotese": "OS sem dono não têm quem cobrar: o atraso nelas cresce sem ninguém perceber.",
                      "sugestao": "Confira se o rodízio rodou na última leitura e se os setores têm pessoas ativas."})
    w = previsao.o_que_mudou(db, hoje)
    if w and w["vencidas_antes"] is not None and w["vencidas_agora"] > w["vencidas_antes"] * 1.15:
        itens.append({"titulo": f"Atraso crescendo: vencidas foram de {w['vencidas_antes']} para {w['vencidas_agora']}",
                      "hipotese": "Entram mais OS vencendo do que a equipe consegue fechar.", "sugestao": "Priorize fechar as vencidas antes de aceitar novos compromissos de prazo com clientes."})
    return itens
