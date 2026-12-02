"""Assistente de perguntas do painel (versão 1: regras, somente leitura).

Entende perguntas comuns em português, responde só com dados do próprio banco e
respeita o perfil de quem pergunta. Quando não entende, diz que não entendeu.
"""
import re
import unicodedata

PERFIS_OS = {"admin", "balcao", "inhome", "dtv", "mx", "estoque"}
SUGESTOES = [
    "Quais OS vencem hoje?",
    "Quantas OS estão com prazo vencido?",
    "Quantas OS estão aguardando peça?",
    "O que o balcão ainda não abriu no GSPN?",
    "Quais tarefas estão atrasadas?",
]


def _norm(t):
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", t).strip()


def _tem(t, *palavras):
    return any(p in t for p in palavras)


def _itens(rows):
    return [{"os": r["so_nro"], "cliente": r["cliente"] or "—", "modelo": r["modelo"] or "—",
             "data": r["app_data"] or "—", "status": r["status"] or "—"} for r in rows]


def _negado(o_que):
    return {"ok": False, "resposta": f"Seu perfil não tem acesso a {o_que}."}


def responder(db, texto, perfil, usuario_id, hoje_brt, hoje_iso, sem_gspn_const, setor_sql="o.area_auto"):
    t = _norm(texto)
    if len(t) < 3:
        return {"ok": False, "resposta": "Escreva uma pergunta, por exemplo: " + SUGESTOES[0]}

    # Dados financeiros: só pelo menu Fechamento, nunca por aqui
    if _tem(t, "fechamento", "financeir", "lucro", "faturamento", "credito a receber", "quanto ganhamos"):
        if perfil != "admin":
            return _negado("dados financeiros")
        return {"ok": True, "resposta": "Os números do fechamento ficam no menu Fechamento financeiro. Por aqui eu ainda não respondo sobre dinheiro, para não arriscar um valor errado."}

    if _tem(t, "tarefa"):
        filtro, args = ("", [])
        if perfil != "admin":
            filtro, args = (" AND responsavel_id = ?", [usuario_id])
        if _tem(t, "atrasad", "vencid"):
            rows = db.execute("SELECT titulo, data_vencimento FROM tarefas WHERE status!='Concluído' AND data_vencimento < ?" + filtro + " ORDER BY data_vencimento LIMIT 8", [hoje_iso] + args).fetchall()
            n = db.execute("SELECT COUNT(*) FROM tarefas WHERE status!='Concluído' AND data_vencimento < ?" + filtro, [hoje_iso] + args).fetchone()[0]
            quem = "no sistema" if perfil == "admin" else "suas"
            txt = f"Há {n} tarefa(s) atrasada(s) {quem}." if n else "Nenhuma tarefa atrasada. Está tudo em dia."
            return {"ok": True, "resposta": txt, "linhas": [f"{r['titulo']} (venceu em {r['data_vencimento']})" for r in rows]}
        if _tem(t, "hoje"):
            rows = db.execute("SELECT titulo FROM tarefas WHERE status!='Concluído' AND data_vencimento = ?" + filtro + " LIMIT 8", [hoje_iso] + args).fetchall()
            n = len(rows)
            return {"ok": True, "resposta": f"{n} tarefa(s) para hoje." if n else "Nenhuma tarefa para hoje.", "linhas": [r["titulo"] for r in rows]}

    if _tem(t, "peca") and _tem(t, "90", "parada", "antiga", "criticas"):
        if perfil not in ("admin", "estoque"):
            return _negado("o estoque de peças")
        n = db.execute("SELECT COUNT(*) FROM pecas WHERE date(data_entrada) <= date(?, '-90 days')", [hoje_iso]).fetchone()[0]
        return {"ok": True, "resposta": f"{n} peça(s) estão no estoque há mais de 90 dias."}

    if _tem(t, "balcao", "sem gspn", "nao abriu", "entrada no gspn"):
        if perfil not in ("admin", "balcao"):
            return _negado("a fila do Balcão")
        n = db.execute("""SELECT COUNT(*) FROM ssam_os WHERE aberta=1 AND situacao<>?
            AND date(COALESCE(substr(entrada,1,10), substr(primeira_leitura,1,10))) >= date(?, '-30 days')""", [sem_gspn_const, hoje_brt]).fetchone()[0]
        return {"ok": True, "resposta": f"{n} OS do SSAM (até 30 dias) ainda não têm entrada no GSPN. A lista completa está em Entrada no GSPN (Balcão)."}

    if _tem(t, " os", "ordem", "ordens", "aparelho", "prazo", "vence", "venc", "peca", "atrasad") or t.startswith("os "):
        if perfil not in PERFIS_OS:
            return _negado("as ordens de serviço")
        base = "FROM gspn_os WHERE ativa=1"
        if _tem(t, "aguardando peca", "esperando peca", "falta peca", "sem peca"):
            n = db.execute(f"SELECT COUNT(*) FROM gspn_os o WHERE o.ativa=1 AND {setor_sql}='pecas_chegada'").fetchone()[0]
            rows = db.execute(f"SELECT o.so_nro, o.cliente, o.modelo, o.status, o.app_data FROM gspn_os o WHERE o.ativa=1 AND {setor_sql}='pecas_chegada' ORDER BY o.app_data LIMIT 8").fetchall()
            return {"ok": True, "resposta": f"{n} OS estão aguardando a peça chegar (fila Peças a chegar)." if n else "Nenhuma OS aguardando a chegada de peça.", "itens": _itens(rows)}
        if _tem(t, "hoje"):
            n = db.execute(f"SELECT COUNT(*) {base} AND app_data = ?", [hoje_brt]).fetchone()[0]
            rows = db.execute(f"SELECT so_nro, cliente, modelo, status, app_data {base} AND app_data = ? ORDER BY so_nro LIMIT 8", [hoje_brt]).fetchall()
            return {"ok": True, "resposta": f"{n} OS têm atendimento marcado para hoje." + (" Mostrando as 8 primeiras." if n > 8 else ""), "itens": _itens(rows)}
        if _tem(t, "atrasad", "vencid", "fora do prazo"):
            n = db.execute(f"SELECT COUNT(*) {base} AND app_data IS NOT NULL AND app_data < ?", [hoje_brt]).fetchone()[0]
            rows = db.execute(f"SELECT so_nro, cliente, modelo, status, app_data {base} AND app_data IS NOT NULL AND app_data < ? ORDER BY app_data LIMIT 8", [hoje_brt]).fetchall()
            return {"ok": True, "resposta": f"{n} OS estão com a data de atendimento vencida. Mostrando as 8 mais antigas.", "itens": _itens(rows)}

    return {"ok": False, "resposta": "Ainda não entendi essa pergunta. Tente algo como: " + "; ".join(SUGESTOES[:3]) + "."}
