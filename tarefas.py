"""Rotinas da Morgana: ela conhece as 5 automações do ABC SAM, confere por DADOS se cada uma realmente rodou
(não basta "abrir a página"), detecta atraso, falha e resultado fora do normal, guarda o histórico e sugere melhorias.

Hoje as 5 rotinas são EXECUTADAS pelo Claude, no computador da loja (único lugar com o GSPN logado). Este módulo NÃO
executa nem altera nenhuma delas: ele só OBSERVA o que cada uma deixou no painel. É a fase de comparação da migração.
Nada aqui escreve no GSPN/SSAM nem muda as instruções originais.
"""
import datetime as dt
import json

DDL = """
CREATE TABLE IF NOT EXISTS ia_tarefas_dia (tarefa TEXT NOT NULL, dia TEXT NOT NULL, estado TEXT, resumo TEXT, valor REAL, ate TEXT,
  atualizado_em TEXT, PRIMARY KEY (tarefa, dia));
"""

# id, nome, horário, dias, objetivo, quem lê o resultado, tolerância (min) até considerar atrasada, dependências
ROTINAS = [
    {"id": "ssam", "nome": "Leitura do SSAM para o Balcão", "hora": "09:20", "dias": "uteis", "tol": 25,
     "objetivo": "Ler as OS abertas do SSAM (só consulta) e enviar ao painel, que compara com o GSPN e monta a fila de OS sem entrada.",
     "depende": [], "recurso": "SSAM aberto no Chrome", "trigger": "trig_01E1qxYfQq8saewchjMmKUie",
     "valida": "Total lido igual ao total do rodapé do SSAM e leitura marcada como completa."},
    {"id": "gspn", "nome": "Rotina diária 09:40 (GSPN + tarefas + fechamento)", "hora": "09:40", "dias": "uteis", "tol": 35,
     "objetivo": "Parte A: ler as OS abertas e o estoque do GSPN para o painel. Parte B: lançar o fechamento financeiro no banco Supabase.",
     "depende": ["ssam"], "recurso": "GSPN logado no Chrome", "trigger": "trig_014av6CUMXYF6cAzbyas2FdY",
     "valida": "Execução 'ok' com OS lidas e total igual ao Monitoramento do GSPN. A parte B (Supabase) não aparece neste banco.",
     "fora": "Parte B (fechamento financeiro) grava no Supabase: eu não consigo conferir daqui."},
    {"id": "conferencia", "nome": "Conferência GSPN (entradas e peças pendentes)", "hora": "09:52", "dias": "todos", "tol": 45,
     "objetivo": "Indexar as entradas de OS, ler entregues/canceladas, peças pendentes há 60+ dias, estoque por técnico e custo real das peças.",
     "depende": ["gspn"], "recurso": "GSPN logado no Chrome (mesma aba da rotina 09:40)", "trigger": "trig_01PGFEj239qHSFYKPVFC9BiJ",
     "valida": "Entradas, peças pendentes e estoque por técnico atualizados hoje. O custo real só grava pedidos novos, então não conta como falha se não mudar."},
    {"id": "cerebro", "nome": "Cérebro da Morgana (sugere melhorias)", "hora": "10:17", "dias": "uteis", "tol": 20,
     "objetivo": "Responder as perguntas deixadas pela equipe e sugerir regras, sinônimos e ideias, sempre pendentes até o gerente aprovar.",
     "depende": ["gspn"], "recurso": "Painel + pesquisa na web", "trigger": "trig_016GbdUN8DWjcc9D4SihBTsF",
     "valida": "Quando há novidade, o envio fica registrado. Quando não há, ela não envia nada, então a ausência de registro não prova falha."},
    {"id": "compat", "nome": "Compatibilidade de peças x modelos (GSPN)", "hora": "10:32", "dias": "uteis", "tol": 40,
     "objetivo": "Descobrir no GSPN em quais modelos e versões cada peça do radar funciona (só quando há peça sem essa informação).",
     "depende": ["conferencia"], "recurso": "GSPN logado no Chrome (mesma aba)", "trigger": "trig_01DHLppozEShLBzQ5rH3R71Y",
     "valida": "Peças do radar com modelos lidos. Se não há peça pendente, a rotina não abre o GSPN de propósito."},
]
POR_ID = {r["id"]: r for r in ROTINAS}
NOMES_DIA = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
DIAS_HIST = 14


def garantir(db):
    db.executescript(DDL)


def _iso(s):
    return (s or "").replace("T", " ")[:19]


def _brt(s, utc=False):
    """Texto de data/hora do banco -> datetime em Brasília (None se inválido)."""
    try:
        d = dt.datetime.strptime(_iso(s), "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None
    return d - dt.timedelta(hours=3) if utc else d


def _rows(db, sql, *a):
    try:
        return db.execute(sql, a).fetchall()
    except Exception:
        return []


def _dias_de(ts_list):
    out = {}
    for t in ts_list:
        if t:
            out.setdefault(t.date().isoformat(), []).append(t)
    return out


# ── Evidências: o que cada rotina deixou no painel, dia a dia ───────────────
def evidencias(db, desde):
    """Devolve {rotina: {dia: {"ok": bool|None, "parcial": bool, "hora": 'HH:MM', "valor": n, "resumo": txt, "falha": txt}}}.
    ok=None quer dizer 'sem sinal' (a rotina pode ter rodado sem deixar rastro)."""
    ev = {r["id"]: {} for r in ROTINAS}
    d0 = desde + " 00:00:00"
    # 1) SSAM
    for r in _rows(db, "SELECT em, total, novas, saidas, sem_gspn, escopo_completo FROM ssam_leituras WHERE em >= ? ORDER BY id", d0):
        t = _brt(r["em"])
        if not t:
            continue
        ok = bool(r["escopo_completo"]) and (r["total"] or 0) > 0
        ev["ssam"][t.date().isoformat()] = {"ok": ok, "hora": t.strftime("%H:%M"), "valor": r["total"],
            "resumo": f"{r['total']} OS abertas no SSAM, {r['sem_gspn']} aguardando entrada no GSPN" + ("" if r["escopo_completo"] else ". Leitura incompleta: não conta como feita")}
    # 2) GSPN (09:40 parte A) e falhas
    for r in _rows(db, "SELECT COALESCE(concluida_em, iniciada_em) em, status, total_os, novas_os, os_atrasadas, mensagem, origem FROM gspn_execucoes WHERE COALESCE(concluida_em, iniciada_em) >= ? ORDER BY id", d0):
        t = _brt(r["em"])
        if not t:
            continue
        dia = t.date().isoformat()
        alvo = "ssam" if (r["mensagem"] or "").upper().startswith("SSAM") else "gspn"
        if r["status"] == "falha":
            ev[alvo].setdefault(dia, {"ok": False, "hora": t.strftime("%H:%M"), "valor": None, "resumo": ""})
            if not ev[alvo][dia].get("falha"):
                ev[alvo][dia]["falha"] = (r["mensagem"] or "Falha sem detalhe")[:200]
                ev[alvo][dia]["ok"] = False if ev[alvo][dia].get("ok") is None else ev[alvo][dia]["ok"]
        elif alvo == "gspn" and r["origem"] == "agendada":
            ok = (r["total_os"] or 0) > 0
            ev["gspn"][dia] = {"ok": ok, "hora": t.strftime("%H:%M"), "valor": r["total_os"],
                "resumo": f"{r['total_os']} OS abertas lidas, {r['novas_os']} novas, {r['os_atrasadas']} atrasadas" + ("" if ok else ". Leitura vazia: não conta como feita")}
    # 3) Conferência: entradas, peças pendentes, estoque por técnico e custos
    partes = {"entradas": ("SELECT substr(lida_em,1,10) d, COUNT(*) n, MAX(lida_em) m FROM gspn_entradas WHERE lida_em >= ? GROUP BY d", False),
              "peças pendentes": ("SELECT substr(lida_em,1,10) d, COUNT(*) n, MAX(lida_em) m FROM gspn_pecas WHERE lida_em >= ? GROUP BY d", False),
              "estoque dos técnicos": ("SELECT substr(lida_em,1,10) d, COUNT(*) n, MAX(lida_em) m FROM pecas_tecnico_gspn WHERE lida_em >= ? GROUP BY d", True),
              "custo real": ("SELECT substr(lido_em,1,10) d, COUNT(*) n, MAX(lido_em) m FROM pecas_custo WHERE lido_em >= ? GROUP BY d", True)}
    dias = {}
    for nome, (sql, utc) in partes.items():
        for r in _rows(db, sql, d0):
            t = _brt(r["m"], utc)
            if not t:
                continue
            dias.setdefault(t.date().isoformat(), {})[nome] = (r["n"], t)
    for dia, p in dias.items():
        nucleo = [k for k in ("entradas", "peças pendentes", "estoque dos técnicos") if k in p]
        if not nucleo:
            continue
        falta = [k for k in ("entradas", "peças pendentes", "estoque dos técnicos") if k not in p]
        hora = max(p[k][1] for k in nucleo).strftime("%H:%M")
        ev["conferencia"][dia] = {"ok": not falta, "parcial": bool(falta), "hora": hora, "valor": p.get("entradas", (0,))[0],
            "resumo": ", ".join(f"{k}: {p[k][0]}" for k in p) + (f". Faltou hoje: {', '.join(falta)}" if falta else "")}
    # 4) Cérebro
    for r in _rows(db, "SELECT em, descricao FROM ia_alteracoes WHERE descricao LIKE 'Cérebro externo enviou%' AND em >= ? ORDER BY id", d0):
        t = _brt(r["em"], True)
        if t:
            ev["cerebro"][t.date().isoformat()] = {"ok": True, "hora": t.strftime("%H:%M"), "valor": None,
                                                    "resumo": (r["descricao"] or "").replace("Cérebro externo enviou: ", "Enviou ")[:200]}
    # 5) Compatibilidade
    for r in _rows(db, "SELECT substr(lida_em,1,10) d, COUNT(*) n, MAX(lida_em) m, SUM(completa) c FROM peca_consulta WHERE lida_em >= ? GROUP BY d", d0):
        t = _brt(r["m"], True)
        if t:
            ev["compat"][t.date().isoformat()] = {"ok": True, "hora": t.strftime("%H:%M"), "valor": r["n"],
                                                  "resumo": f"{r['n']} peça(s) consultada(s), {r['c'] or 0} completa(s)"}
    return ev


def _util(db, dia):
    try:
        import sync_gspn
        return sync_gspn._executa_hoje(db, dia)
    except Exception:
        return dia.weekday() < 5, ""


def _roda_no_dia(r, db, dia):
    if r["dias"] == "todos":
        return True, ""
    return _util(db, dia)


def _pendentes_compat(db, hoje):
    try:
        import movimento
        return len(movimento.pendentes_compat(db, hoje, limite=500))
    except Exception:
        return None


def _mediana(v):
    v = sorted(v)
    return v[len(v) // 2] if v else None


def _estado_hoje(r, db, agora, ev):
    """Estado da rotina HOJE: agendada | andamento | ok | parcial | atrasada | sem_sinal | nada | folga."""
    hoje = agora.date()
    roda, motivo = _roda_no_dia(r, db, hoje)
    h, m = map(int, r["hora"].split(":"))
    marco = dt.datetime.combine(hoje, dt.time(h, m))
    e = ev.get(hoje.isoformat())
    if not roda:
        return "folga", motivo or "Não roda hoje", e
    if e and e.get("falha") and not e.get("ok"):
        return "falhou", e["falha"], e
    if e and e.get("parcial"):
        return "parcial", e["resumo"], e
    if e and e.get("ok"):
        return "ok", e["resumo"], e
    if agora < marco:
        return "agendada", f"Roda às {r['hora']}", None
    if agora < marco + dt.timedelta(minutes=r["tol"]):
        return "andamento", f"Deveria ter começado às {r['hora']}; ainda dentro do prazo normal", None
    if r["id"] == "cerebro":
        return "sem_sinal", "Sem registro. Se não havia novidade, ela não envia nada; eu não consigo diferenciar.", None
    if r["id"] == "compat":
        p = _pendentes_compat(db, hoje.isoformat())
        if p == 0:
            return "nada", "Todas as peças do radar já têm a conferência; ela não abre o GSPN de propósito.", None
    return "atrasada", f"Sem registro depois das {(marco + dt.timedelta(minutes=r['tol'])).strftime('%H:%M')}", None


def proxima(r, db, agora):
    for i in range(0, 10):
        d = agora.date() + dt.timedelta(days=i)
        h, m = map(int, r["hora"].split(":"))
        t = dt.datetime.combine(d, dt.time(h, m))
        if t <= agora:
            continue
        if _roda_no_dia(r, db, d)[0]:
            return t
    return None


def _fora_do_padrao(r, ev, hoje_iso):
    """Compara o número de hoje com a mediana dos dias anteriores."""
    e = ev.get(hoje_iso)
    if not e or e.get("valor") in (None, 0) or not e.get("ok"):
        return None
    ant = [x["valor"] for d, x in ev.items() if d < hoje_iso and x.get("valor") and x.get("ok")][-7:]
    if len(ant) < 3:
        return None
    med = _mediana(ant)
    if med and (e["valor"] < med * 0.6 or e["valor"] > med * 1.6):
        return f"Hoje {int(e['valor'])}; nos últimos dias o normal é cerca de {int(med)}. Confira se a leitura veio completa."
    return None


def acompanhar(db, agora):
    """Guarda a foto do dia de cada rotina (histórico persistente) e devolve o painel."""
    garantir(db)
    ini = (agora.date() - dt.timedelta(days=DIAS_HIST)).isoformat()
    ev = evidencias(db, ini)
    for r in ROTINAS:
        for dia, e in ev[r["id"]].items():
            est = "ok" if e.get("ok") and not e.get("parcial") else "parcial" if e.get("parcial") else "falhou" if e.get("falha") else "ok" if e.get("ok") else "sem_sinal"
            db.execute("""INSERT INTO ia_tarefas_dia (tarefa, dia, estado, resumo, valor, ate, atualizado_em) VALUES (?,?,?,?,?,?,?)
                          ON CONFLICT(tarefa, dia) DO UPDATE SET estado=excluded.estado, resumo=excluded.resumo, valor=excluded.valor, ate=excluded.ate, atualizado_em=excluded.atualizado_em""",
                       (r["id"], dia, est, e.get("resumo"), e.get("valor"), e.get("hora"), agora.strftime("%Y-%m-%d %H:%M")))
    return ev


def painel(db, agora):
    ev = acompanhar(db, agora)
    hoje = agora.date().isoformat()
    out = []
    for r in ROTINAS:
        e_r = ev[r["id"]]
        est, det, e = _estado_hoje(r, db, agora, e_r)
        hist = []
        for i in range(DIAS_HIST - 1, -1, -1):
            d = agora.date() - dt.timedelta(days=i)
            roda = _roda_no_dia(r, db, d)[0]
            x = e_r.get(d.isoformat())
            s = "folga" if not roda else ("ok" if x and x.get("ok") and not x.get("parcial") else "parcial" if x and x.get("parcial") else "falhou" if x and x.get("falha") else "ok" if x and x.get("ok") else "sem_sinal" if d < agora.date() else None)
            hist.append({"dia": d.isoformat(), "estado": s, "resumo": (x or {}).get("resumo"), "hora": (x or {}).get("hora")})
        ult_dia = max([d for d, x in e_r.items() if x.get("ok") or x.get("parcial")], default=None)
        ult = e_r.get(ult_dia) if ult_dia else None
        falhas = [{"dia": d, "texto": x["falha"]} for d, x in sorted(e_r.items(), reverse=True) if x.get("falha")][:5]
        prox = proxima(r, db, agora)
        fora = _fora_do_padrao(r, e_r, hoje)
        out.append({**{k: r[k] for k in ("id", "nome", "hora", "objetivo", "recurso", "trigger", "valida")}, "fora": r.get("fora"),
                    "dias": "Seg a sex (dias úteis)" if r["dias"] == "uteis" else "Todos os dias",
                    "depende": [POR_ID[x]["nome"] for x in r["depende"]], "executor": "Claude (computador da loja)", "modo": "claude",
                    "estado": est, "detalhe": det, "proxima": prox.strftime("%Y-%m-%d %H:%M") if prox else None,
                    "ultima": {"dia": ult_dia, "hora": ult.get("hora"), "resumo": ult.get("resumo")} if ult else None,
                    "falhas": falhas, "fora_do_padrao": fora, "historico": hist,
                    "taxa": _taxa(hist)})
    return {"agora": agora.strftime("%Y-%m-%d %H:%M"), "rotinas": out, "resumo": _resumo(out), "migracao": migracao()}


def _taxa(hist):
    v = [h for h in hist if h["estado"] in ("ok", "parcial", "falhou", "sem_sinal")]
    ok = sum(1 for h in v if h["estado"] in ("ok", "parcial"))
    return {"dias": len(v), "ok": ok}


def _resumo(rs):
    c = lambda *s: sum(1 for r in rs if r["estado"] in s)
    return {"ok": c("ok", "nada"), "total": sum(1 for r in rs if r["estado"] != "folga"), "problemas": c("atrasada", "falhou", "parcial"),
            "aguardando": c("agendada", "andamento"), "folga": c("folga")}


def migracao():
    """Honestidade sobre onde a migração está. Nada é desligado sem aprovação do gerente."""
    return {"fase": "Comparação: o Claude continua executando; a Morgana observa e confere os resultados.",
            "passos": [
                {"txt": "Cadastrar as 5 rotinas com horário, objetivo, dependências e como validar", "feito": True},
                {"txt": "Conferir por dados se cada rotina rodou, detectar atraso, falha e resultado fora do padrão", "feito": True},
                {"txt": "Guardar histórico diário de cada rotina", "feito": True},
                {"txt": "Executor no computador da loja que lê o GSPN e o SSAM no Chrome já logado", "feito": False},
                {"txt": "Modo ensaio: a Morgana lê, compara com o Claude e não grava nada", "feito": False},
                {"txt": "Aprovação do gerente, rotina por rotina, antes de pausar a do Claude", "feito": False}],
            "limites": ["O GSPN só abre no Chrome da loja, com a sua biometria: sem esse computador ligado e logado, nenhuma rotina de leitura roda, nem a do Claude nem a minha.",
                        "O fechamento (Supabase) e o cérebro exigem interpretação; sem um modelo de linguagem próprio eu não os reproduzo fielmente."]}


# ── Achados para o cérebro (vida.refletir) ──────────────────────────────────
def achados(db, agora):
    import vida
    out = []
    try:
        p = painel(db, agora)
    except Exception:
        return out
    for r in p["rotinas"]:
        if r["estado"] == "atrasada":
            out.append({"chave": f"rotina_atrasada:{r['id']}", "titulo": f"A rotina “{r['nome']}” não deixou registro hoje",
                        "detalhe": f"Era para rodar às {r['hora']}. {r['detalhe']}. Sem ela, o que depende dela fica com dado velho.",
                        "gravidade": 5 if r["id"] in ("gspn", "ssam") else 4, "opcoes": [
                vida._op("Conferir se o computador da loja está ligado, com o Chrome aberto e o " + r["recurso"].split(" (")[0], "A rotina volta a rodar amanhã", "Nenhum", 1,
                         ["Ver o computador da loja", "Abrir o GSPN/SSAM e entrar, se estiver deslogado", "Pedir ao Claude para rodar a rotina hoje"], b=5, r=0),
                vida._op("Rodar a rotina manualmente agora", "Resolve hoje", "O motivo da falha continua se não for descoberto", 1, ["Pedir a rotina ao Claude"], b=3, r=2)]})
        elif r["estado"] == "falhou":
            out.append({"chave": f"rotina_falhou:{r['id']}", "titulo": f"A rotina “{r['nome']}” registrou falha hoje", "detalhe": r["detalhe"], "gravidade": 4, "opcoes": [
                vida._op("Ler o motivo e refazer a rotina", "Corrige a causa", "Nenhum", 2, ["Ler a falha acima", "Corrigir (login, GSPN fora do ar, aba fechada)", "Rodar de novo"], b=4, r=0)]})
        elif r["estado"] == "parcial":
            out.append({"chave": f"rotina_parcial:{r['id']}", "titulo": f"A rotina “{r['nome']}” rodou pela metade hoje", "detalhe": r["detalhe"], "gravidade": 3, "opcoes": [
                vida._op("Conferir a parte que faltou", "Dado completo no painel", "Nenhum", 2, ["Ver qual parte faltou", "Refazer só essa parte"], b=4, r=0)]})
        if r["fora_do_padrao"]:
            out.append({"chave": f"rotina_numero:{r['id']}", "titulo": f"Resultado fora do normal em “{r['nome']}”", "detalhe": r["fora_do_padrao"], "gravidade": 3, "opcoes": [
                vida._op("Conferir a leitura no GSPN/SSAM", "Evita decisão em cima de dado incompleto", "Nenhum", 1, ["Comparar com a tela original", "Refazer a leitura se vier incompleta"], b=4, r=0)]})
        seq = [h["estado"] for h in r["historico"] if h["estado"] not in (None, "folga")][-4:]
        if r["id"] not in ("cerebro",) and len(seq) == 4 and all(s in ("sem_sinal", "falhou") for s in seq):
            out.append({"chave": f"rotina_parada:{r['id']}", "titulo": f"“{r['nome']}” está há 4 dias úteis sem registro", "detalhe": "Não é um atraso de hoje: parece parada.", "gravidade": 5, "opcoes": [
                vida._op("Revisar a tarefa agendada e o computador da loja", "Volta a funcionar", "Nenhum", 2, ["Abrir as tarefas agendadas no Claude", "Ver se a última execução falhou"], b=5, r=0)]})
    return out


def problemas(db, agora):
    try:
        return sum(1 for r in painel(db, agora)["rotinas"] if r["estado"] in ("atrasada", "falhou", "parcial"))
    except Exception:
        return 0


# ── Conversa ────────────────────────────────────────────────────────────────
ROT = {"ssam": ("ssam", "9 20", "9h20", "leitura do ssam"), "gspn": ("9 40", "9h40", "rotina diaria", "fechamento"),
       "conferencia": ("9 52", "9h52", "conferencia"), "cerebro": ("10 17", "10h17", "cerebro"), "compat": ("10 32", "10h32", "compatibilidade")}


def responder(db, texto, agora):
    import re
    import assistente
    t = assistente._norm(texto).replace(":", " ")
    if not re.search(r"\b(rotinas?|automacoes|automacao|tarefas agendadas|tarefa agendada)\b", t):
        return None
    if re.search(r"\bminhas tarefas\b|\btarefas de hoje\b|\bo que (eu )?(devo|tenho) fazer\b", t):
        return None
    p = painel(db, agora)
    db.commit()
    qual = next((r for r in p["rotinas"] if any(k in t for k in ROT[r["id"]][1:])), None)
    nome_est = {"ok": "rodou e conferi", "parcial": "rodou pela metade", "falhou": "falhou", "atrasada": "está atrasada", "agendada": "ainda não é a hora",
                "andamento": "deve estar rodando", "sem_sinal": "sem registro (não dá para saber)", "nada": "nada a fazer hoje", "folga": "não roda hoje"}
    if qual:
        ls = [f"Objetivo: {qual['objetivo']}", f"Horário: {qual['hora']}, {qual['dias'].lower()}. Executa hoje: {qual['executor']}.",
              f"Hoje: {nome_est.get(qual['estado'], qual['estado'])}. {qual['detalhe']}"]
        if qual["ultima"]:
            ls.append(f"Última vez que conferi: {qual['ultima']['dia'][8:10]}/{qual['ultima']['dia'][5:7]} às {qual['ultima']['hora']}. {qual['ultima']['resumo']}")
        if qual["falhas"]:
            ls.append("Falhas recentes: " + "; ".join(f"{f['dia'][8:10]}/{f['dia'][5:7]}: {f['texto']}" for f in qual["falhas"][:3]))
        if qual["fora_do_padrao"]:
            ls.append("Atenção: " + qual["fora_do_padrao"])
        if qual["fora"]:
            ls.append("Limite: " + qual["fora"])
        return {"ok": True, "tipo": "rotinas", "resposta": f"{qual['nome']}:", "linhas": ls}
    s = p["resumo"]
    return {"ok": True, "tipo": "rotinas", "resposta": f"Das {s['total']} rotinas de hoje, {s['ok']} confirmadas, {s['aguardando']} aguardando o horário e {s['problemas']} com problema.",
            "linhas": [f"{r['hora']} {r['nome']}: {nome_est.get(r['estado'], r['estado'])}" for r in p["rotinas"]] + ["Hoje quem executa é o Claude, no computador da loja; eu confiro o resultado pelos dados."]}
