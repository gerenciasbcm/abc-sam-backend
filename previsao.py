"""Inteligência avançada da Morgana: aprende o ritmo real da loja, prevê atrasos, enxerga a equipe e entende perguntas soltas.
Só consulta dados; nada é alterado no GSPN. O que ela 'aprende' fica em ia_aprendizado e é recalculado a partir do histórico."""
import datetime as dt
import difflib
import json
import re
import statistics
import unicodedata

TABELA = """
CREATE TABLE IF NOT EXISTS ia_aprendizado (chave TEXT PRIMARY KEY, valor TEXT NOT NULL, atualizado_em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ia_contexto (usuario_id INTEGER PRIMARY KEY, intencao TEXT, alvo TEXT, em TEXT DEFAULT (datetime('now')));
"""


def garantir(db):
    db.executescript(TABELA)


def _d(s):
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except Exception:
        return None


def _n(t):
    t = unicodedata.normalize("NFD", (t or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]+", " ", t).strip()


def _q(db, sql, *a):
    try:
        return db.execute(sql, a).fetchall()
    except Exception:
        return []


def _mediana(v):
    return statistics.median(v) if v else 0


def _p75(v):
    if not v:
        return 0
    v = sorted(v)
    return v[min(len(v) - 1, int(round(0.75 * (len(v) - 1))))]


# ── 1) Aprender o ritmo real ────────────────────────────────────────────────
def _trechos(db):
    """Para cada OS, os períodos seguidos em que ficou no mesmo status: {so: [(status, inicio, fim)]}."""
    rows = _q(db, """SELECT h.so_nro, h.status, e.concluida_em FROM gspn_os_hist h JOIN gspn_execucoes e ON e.id=h.execucao_id
                     WHERE e.status='ok' AND e.concluida_em IS NOT NULL ORDER BY h.so_nro, h.execucao_id""")
    out = {}
    for r in rows:
        dia = _d(r["concluida_em"])
        if not dia:
            continue
        lst = out.setdefault(r["so_nro"], [])
        if lst and lst[-1][0] == r["status"]:
            lst[-1][2] = dia
        else:
            lst.append([r["status"], dia, dia])
    return out


def aprender(db, forcar=False):
    """Mediana e p75 de dias em cada status (só trechos já encerrados). Recalcula no máximo a cada 6 horas."""
    garantir(db)
    agora = dt.datetime.utcnow()
    r = db.execute("SELECT valor, atualizado_em FROM ia_aprendizado WHERE chave='tempos_status'").fetchone()
    if r and not forcar:
        try:
            if (agora - dt.datetime.fromisoformat(r["atualizado_em"])).total_seconds() < 6 * 3600:
                return json.loads(r["valor"])
        except Exception:
            pass
    ativas = {x["so_nro"] for x in _q(db, "SELECT so_nro FROM gspn_os WHERE ativa=1")}
    tempos = {}
    for so, tr in _trechos(db).items():
        for i, (st, ini, fim) in enumerate(tr):
            if i + 1 < len(tr):
                dias = (tr[i + 1][1] - ini).days
            elif so not in ativas:
                dias = (fim - ini).days
            else:
                continue
            tempos.setdefault(st or "?", []).append(max(dias, 0))
    res = {st: {"n": len(v), "mediana": _mediana(v), "p75": _p75(v)} for st, v in tempos.items()}
    db.execute("INSERT INTO ia_aprendizado (chave, valor, atualizado_em) VALUES ('tempos_status', ?, ?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor, atualizado_em=excluded.atualizado_em",
               (json.dumps(res, ensure_ascii=False), agora.isoformat()))
    db.commit()
    return res


def tempo_resolucao_aviso(db, tipo):
    """Em quantos dias, em média, os avisos deste tipo costumam ser resolvidos (aprendido das mensagens resolvidas)."""
    rows = _q(db, "SELECT criada_em, resolvida_em FROM ia_mensagens WHERE tipo=? AND status='resolvida' AND resolvida_em IS NOT NULL", tipo)
    v = [((_d(r["resolvida_em"]) - _d(r["criada_em"])).days) for r in rows if _d(r["resolvida_em"]) and _d(r["criada_em"])]
    return (len(v), _mediana(v)) if v else (0, None)


def estagnadas(db, hoje, uid=None, limite=50):
    """OS ativas que estão há mais tempo num status do que é normal para esse status."""
    tempos = aprender(db)
    hj = _d(hoje)
    filtro = " AND t.responsavel_id=?" if uid else ""
    ativas = {r["so_nro"]: r for r in _q(db, f"""SELECT o.so_nro, o.cliente, o.modelo, o.status, t.responsavel_id FROM gspn_os o
        LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro WHERE o.ativa=1{filtro}""", *([uid] if uid else []))}
    out = []
    for so, tr in _trechos(db).items():
        o = ativas.get(so)
        if not o or not tr:
            continue
        st, ini, _fim = tr[-1]
        dias = (hj - ini).days
        ref = tempos.get(st or "?")
        limite_dias = max(ref["p75"] * 1.5, 3) if ref and ref["n"] >= 5 else 10
        if dias > limite_dias:
            out.append({"so_nro": so, "cliente": o["cliente"], "modelo": o["modelo"], "status": st, "dias": dias,
                        "normal": ref["mediana"] if ref and ref["n"] >= 5 else None, "responsavel_id": o["responsavel_id"]})
    out.sort(key=lambda x: -x["dias"])
    return out[:limite]


# ── 2) Prever e enxergar a equipe ───────────────────────────────────────────
def vao_vencer(db, hoje, uid=None, dias=2):
    fim = (_d(hoje) + dt.timedelta(days=dias)).isoformat()
    filtro = " AND t.responsavel_id=?" if uid else ""
    return _q(db, f"""SELECT o.so_nro, o.cliente, o.modelo, o.status, o.app_data, t.responsavel_id FROM gspn_os o
        LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro WHERE o.ativa=1 AND o.app_data IS NOT NULL AND o.app_data >= ? AND o.app_data <= ?{filtro}
        ORDER BY o.app_data""", hoje, fim, *([uid] if uid else []))


def carga(db, hoje):
    """Por pessoa: OS abertas, vencidas, a vencer logo, avisos graves parados. Marca quem está sobrecarregado."""
    fim = (_d(hoje) + dt.timedelta(days=2)).isoformat()
    rows = _q(db, """SELECT u.id, u.nome, p.slug perfil, COUNT(o.so_nro) abertas,
        SUM(CASE WHEN o.app_data IS NOT NULL AND o.app_data < ? THEN 1 ELSE 0 END) vencidas,
        SUM(CASE WHEN o.app_data IS NOT NULL AND o.app_data >= ? AND o.app_data <= ? THEN 1 ELSE 0 END) logo
        FROM usuarios u JOIN perfis p ON p.id=u.perfil_id LEFT JOIN gspn_trabalho t ON t.responsavel_id=u.id
        LEFT JOIN gspn_os o ON o.so_nro=t.so_nro AND o.ativa=1 WHERE u.ativo=1 AND p.slug<>'admin' GROUP BY u.id""", hoje, hoje, fim)
    lista = [dict(r, vencidas=r["vencidas"] or 0, logo=r["logo"] or 0) for r in rows]
    graves = {r["usuario_id"]: r["n"] for r in _q(db, "SELECT usuario_id, COUNT(*) n FROM ia_mensagens WHERE gravidade='grave' AND status IN ('nova','vista','adiada') GROUP BY usuario_id")}
    med = _mediana([x["abertas"] for x in lista if x["abertas"]]) or 0
    for x in lista:
        x["graves"] = graves.get(x["id"], 0)
        x["sobrecarregado"] = bool(x["abertas"] >= 15 and (x["abertas"] >= 1.5 * med or (x["vencidas"] >= 5 and x["vencidas"] / x["abertas"] >= 0.4)))
        x["livre"] = x["abertas"] == 0 or (med and x["abertas"] <= 0.4 * med)
    lista.sort(key=lambda x: (-x["vencidas"], -x["abertas"]))
    return lista


def padroes(db, hoje):
    """Modelos que atrasam mais que a média da loja."""
    rows = _q(db, """SELECT o.modelo, COUNT(*) n, SUM(CASE WHEN o.app_data IS NOT NULL AND o.app_data < ? THEN 1 ELSE 0 END) v
        FROM gspn_os o WHERE o.ativa=1 AND o.modelo IS NOT NULL AND o.modelo<>'' GROUP BY o.modelo HAVING n>=5""", hoje)
    tot = _q(db, "SELECT COUNT(*) n, SUM(CASE WHEN app_data IS NOT NULL AND app_data < ? THEN 1 ELSE 0 END) v FROM gspn_os WHERE ativa=1", hoje)
    geral = (tot[0]["v"] or 0) / tot[0]["n"] if tot and tot[0]["n"] else 0
    out = [{"modelo": r["modelo"], "n": r["n"], "vencidas": r["v"] or 0, "taxa": (r["v"] or 0) / r["n"]} for r in rows]
    out = [x for x in out if x["taxa"] >= max(0.5, 1.4 * geral)]
    out.sort(key=lambda x: -x["taxa"] * x["n"])
    return out[:5], geral


# ── Alertas que cruzam fontes ───────────────────────────────────────────────
def cruzados(db, hoje, uid=None):
    """Situações que só aparecem juntando dados: cliente sem retorno, OS vencida sem ninguém ter mexido, parte do estoque sem custo."""
    filtro = " AND t.responsavel_id=?" if uid else ""
    a = [uid] if uid else []
    lim = (_d(hoje) - dt.timedelta(days=5)).isoformat()
    lim3 = (_d(hoje) - dt.timedelta(days=3)).isoformat()
    out = {}
    out["cliente_sem_retorno"] = _q(db, f"""SELECT o.so_nro, o.cliente, o.modelo FROM gspn_os o JOIN gspn_trabalho t ON t.so_nro=o.so_nro
        WHERE o.ativa=1 AND lower(o.status) LIKE '%cliente%' AND COALESCE(substr(t.atualizado_em,1,10),'0000') < ?{filtro} ORDER BY o.app_data""", lim, *a)
    out["vencida_sem_toque"] = _q(db, f"""SELECT o.so_nro, o.cliente, o.modelo FROM gspn_os o JOIN gspn_trabalho t ON t.so_nro=o.so_nro
        WHERE o.ativa=1 AND o.app_data IS NOT NULL AND o.app_data < ? AND COALESCE(substr(t.atualizado_em,1,10),'0000') < ?{filtro} ORDER BY o.app_data""", hoje, lim3, *a)
    return out


# ── 3) Resumo do dia / o que mudou ──────────────────────────────────────────
def o_que_mudou(db, hoje):
    ex = _q(db, "SELECT id, concluida_em FROM gspn_execucoes WHERE status='ok' AND concluida_em IS NOT NULL ORDER BY id DESC LIMIT 60")
    if len(ex) < 2:
        return None
    ult = ex[0]
    alvo = _d(ult["concluida_em"])
    ant = next((e for e in ex[1:] if _d(e["concluida_em"]) and _d(e["concluida_em"]) < alvo), None)
    if not ant:
        return None
    novas = _q(db, "SELECT COUNT(*) n FROM gspn_os WHERE primeira_execucao > ?", ant["id"])[0]["n"]
    sairam = _q(db, "SELECT COUNT(*) n FROM gspn_os WHERE ativa=0 AND ultima_execucao > ?", ant["id"])[0]["n"]
    venc_ant = _q(db, "SELECT COUNT(*) n FROM gspn_os_hist WHERE execucao_id=? AND app_data IS NOT NULL AND app_data < ?", ant["id"], _d(ant["concluida_em"]).isoformat())[0]["n"]
    venc_agora = _q(db, "SELECT COUNT(*) n FROM gspn_os WHERE ativa=1 AND app_data IS NOT NULL AND app_data < ?", hoje)[0]["n"]
    tot_ant = _q(db, "SELECT COUNT(*) n FROM gspn_os_hist WHERE execucao_id=?", ant["id"])[0]["n"]
    tot_agora = _q(db, "SELECT COUNT(*) n FROM gspn_os WHERE ativa=1")[0]["n"]
    # Só compara vencidas quando as duas leituras têm a data de atendimento em proporção parecida (senão a comparação engana)
    cob_ant = _q(db, "SELECT COUNT(*) n FROM gspn_os_hist WHERE execucao_id=? AND app_data IS NOT NULL", ant["id"])[0]["n"] / (tot_ant or 1)
    cob_agora = _q(db, "SELECT COUNT(*) n FROM gspn_os WHERE ativa=1 AND app_data IS NOT NULL")[0]["n"] / (tot_agora or 1)
    if abs(cob_ant - cob_agora) > 0.1:
        venc_ant = None
    return {"desde": _d(ant["concluida_em"]).isoformat(), "novas": novas, "encerradas": sairam, "vencidas_antes": venc_ant, "vencidas_agora": venc_agora,
            "total_antes": tot_ant, "total_agora": tot_agora}


def prioridades(db, uid, hoje, limite=3):
    """As coisas mais importantes de hoje para esta pessoa, em ordem."""
    itens = []
    for r in _q(db, """SELECT o.so_nro, o.cliente, o.modelo, o.status, o.app_data FROM gspn_os o JOIN gspn_trabalho t ON t.so_nro=o.so_nro
                       WHERE o.ativa=1 AND t.responsavel_id=? AND o.app_data IS NOT NULL AND o.app_data <= ? ORDER BY o.app_data LIMIT 30""", uid, hoje):
        atraso = (_d(hoje) - _d(r["app_data"])).days
        itens.append((100 + atraso * 3 if atraso > 0 else 90, f"OS {r['so_nro']} — {r['cliente'] or 'cliente'} ({r['modelo'] or 'aparelho'})",
                      "vence hoje" if atraso <= 0 else f"vencida há {atraso} dia(s) · {r['status']}", "fila"))
    for r in _q(db, "SELECT titulo, data_vencimento FROM tarefas WHERE status!='Concluído' AND responsavel_id=? AND data_vencimento <= ? ORDER BY data_vencimento LIMIT 10", uid, hoje):
        atraso = (_d(hoje) - _d(r["data_vencimento"])).days if _d(r["data_vencimento"]) else 0
        itens.append((80 + atraso, f"Tarefa: {r['titulo']}", "vence hoje" if atraso <= 0 else f"atrasada há {atraso} dia(s)", "tarefas"))
    for r in estagnadas(db, hoje, uid, 5):
        itens.append((60 + r["dias"], f"OS {r['so_nro']} parada em \"{r['status']}\"", f"há {r['dias']} dias" + (f" (o normal é ~{int(r['normal'])})" if r["normal"] is not None else ""), "fila"))
    itens.sort(key=lambda x: -x[0])
    return [{"titulo": t, "detalhe": d, "pagina": p} for _s, t, d, p in itens[:limite]]


def resumo_equipe(db, hoje):
    eq = carga(db, hoje)
    return {"equipe": eq, "mudou": o_que_mudou(db, hoje), "modelos": padroes(db, hoje)[0]}


# ── 4) Entender perguntas soltas ────────────────────────────────────────────
_VOCAB = None
_FIXAS = {"vencidas", "vencida", "vencido", "vencidos", "atrasadas", "atrasada", "quantas", "quantos", "pendentes", "responsavel", "equipe", "sobrecarregado",
          "sobrecarregados", "prioridade", "prioridades", "balcao", "estoque", "tarefas", "ontem", "mudou", "parado", "paradas", "paradas", "peca", "pecas",
          "garantia", "orcamento", "orcamentos", "cliente", "clientes", "fechamento", "resumo", "antiga", "antigas", "hoje", "amanha", "semana"}


def _vocab():
    global _VOCAB
    if _VOCAB is None:
        v = set(_FIXAS)
        try:
            import cerebro
            itens, idf = cerebro._indice()
            for _i, p, _ts in itens:
                v.update(w for w in _n(p).split() if len(w) >= 5)
        except Exception:
            pass
        _VOCAB = sorted(v)
    return _VOCAB


def corrigir(texto, nomes=()):
    """Corrige erros de digitação em palavras comuns (nunca mexe em números, códigos de modelo, nomes de pessoas nem comandos 'ensine:')."""
    if re.match(r"^\s*(ensine|aprenda|memorize)\b", texto, re.I):
        return texto
    v = _vocab(); conhecidos = set(v) | {_n(x) for x in nomes}
    def troca(m):
        w = m.group(0); wn = _n(w)
        if len(wn) < 5 or any(c.isdigit() for c in w) or wn in conhecidos or w[0].isupper() and m.start() > 0:
            return w
        c = difflib.get_close_matches(wn, v, n=1, cutoff=0.84)
        return c[0] if c else w
    return re.sub(r"[A-Za-zÀ-ÿ]+", troca, texto)


def _salvar_ctx(db, uid, intencao, alvo=""):
    garantir(db)
    db.execute("INSERT INTO ia_contexto (usuario_id, intencao, alvo, em) VALUES (?,?,?,datetime('now')) ON CONFLICT(usuario_id) DO UPDATE SET intencao=excluded.intencao, alvo=excluded.alvo, em=excluded.em", (uid, intencao, alvo))


def _ctx(db, uid):
    r = _q(db, "SELECT intencao, alvo FROM ia_contexto WHERE usuario_id=? AND em >= datetime('now','-20 minutes')", uid)
    return (r[0]["intencao"], r[0]["alvo"]) if r else (None, None)


def _plural(n, s, p):
    return f"{n} {s if n == 1 else p}"


def _pessoa(db, tn, ignorar_uid=None):
    for r in _q(db, "SELECT u.id, u.nome FROM usuarios u WHERE u.ativo=1"):
        pn = _n(r["nome"]).split()
        if pn and re.search(rf"\b{re.escape(pn[0])}\b", tn) and len(pn[0]) >= 3:
            return r
    return None


def _resp_pessoa(db, pes, hoje):
    c = next((x for x in carga(db, hoje) if x["id"] == pes["id"]), None)
    prim = pes["nome"].split()[0]
    if not c:
        return {"ok": True, "resposta": f"{prim} é do perfil gerente ou não tem fila de OS, então não tenho números de carga dele."}
    txt = f"{prim} tem {_plural(c['abertas'], 'OS aberta', 'OS abertas')}: {c['vencidas']} vencida(s) e {c['logo']} vencendo nos próximos 2 dias."
    if c["graves"]:
        txt += f" Há {_plural(c['graves'], 'aviso grave', 'avisos graves')} dele sem ação."
    if c["sobrecarregado"]:
        txt += " Está sobrecarregado: vale redistribuir parte da fila."
    elif c["livre"]:
        txt += " Está com folga: dá para passar mais OS para ele."
    return {"ok": True, "tipo": "previsao", "resposta": txt, "pagina": "usuarios" if False else None}


def responder(db, texto, perfil, uid, hoje):
    """Perguntas de equipe, previsão e 'o que mudou'. Devolve dict ou None."""
    tn = _n(texto)
    if not tn:
        return None
    adm = perfil == "admin"
    # Continuação de pessoa: "e a do Carlos?", "e o Carlos?"
    intencao, _alvo = _ctx(db, uid)
    m = re.match(r"^e (?:a |o |do |da |de |com )?(?:do |da )?(\w+)$", tn)
    if adm and m and intencao == "pessoa":
        pes = _pessoa(db, m.group(1))
        if pes:
            _salvar_ctx(db, uid, "pessoa", str(pes["id"]))
            return _resp_pessoa(db, pes, hoje)
    if re.search(r"\b(o que mudou|que mudou|novidade|novidades|diferenca de ontem|desde ontem)\b", tn):
        w = o_que_mudou(db, hoje)
        if not w:
            return {"ok": True, "tipo": "previsao", "resposta": "Ainda não tenho duas leituras do GSPN em dias diferentes para comparar. Assim que a rotina rodar de novo eu respondo."}
        txt = f"Desde {w['desde'][8:10]}/{w['desde'][5:7]}: entraram {w['novas']} OS e saíram {w['encerradas']}. As OS abertas foram de {w['total_antes']} para {w['total_agora']}. "
        if w["vencidas_antes"] is None:
            txt += f"Hoje há {w['vencidas_agora']} vencidas; a leitura anterior não tinha as datas completas, então não comparo."
        else:
            dv = w["vencidas_agora"] - w["vencidas_antes"]
            txt += f"As vencidas foram de {w['vencidas_antes']} para {w['vencidas_agora']}, ou seja, {'piorou' if dv > 0 else 'melhorou' if dv < 0 else 'ficou igual'}."
        return {"ok": True, "tipo": "previsao", "resposta": txt}
    if adm and re.search(r"\b(equipe|time|funcionarios|quem esta sobrecarregado|quem esta com mais|quem esta parado|como esta o pessoal|como estao todos)\b", tn):
        eq = carga(db, hoje)
        if not eq:
            return {"ok": True, "tipo": "previsao", "resposta": "Ainda não há OS distribuídas para a equipe. O rodízio roda a cada leitura do GSPN."}
        sob = [x for x in eq if x["sobrecarregado"]]; liv = [x for x in eq if x["livre"]]
        linhas = [f"{x['nome'].split()[0]}: {x['abertas']} abertas, {x['vencidas']} vencidas, {x['logo']} vencendo logo" + (f", {x['graves']} aviso(s) grave(s) parado(s)" if x["graves"] else "") for x in eq[:8]]
        txt = ("Sobrecarregado(s): " + ", ".join(x["nome"].split()[0] for x in sob) + ". ") if sob else "Ninguém está claramente sobrecarregado. "
        if liv:
            txt += "Com folga: " + ", ".join(x["nome"].split()[0] for x in liv[:4]) + "."
        _salvar_ctx(db, uid, "equipe")
        return {"ok": True, "tipo": "previsao", "resposta": txt, "linhas": linhas}
    pes = _pessoa(db, tn) if adm else None
    if pes and re.search(r"\b(como esta|quanto|quantas|tem|esta com|carga|fila)\b", tn):
        _salvar_ctx(db, uid, "pessoa", str(pes["id"]))
        return _resp_pessoa(db, pes, hoje)
    if re.search(r"\b(vai vencer|vao vencer|vencem|vencendo|proximas a vencer|a vencer|risco de vencer|vencer amanha|vencem amanha)\b", tn):
        v = vao_vencer(db, hoje, None if adm else uid)
        if not v:
            return {"ok": True, "tipo": "previsao", "resposta": "Nenhuma OS" + ("" if adm else " sua") + " vence nos próximos 2 dias. Bom momento para adiantar as já vencidas."}
        return {"ok": True, "tipo": "previsao", "resposta": f"{_plural(len(v), 'OS vence', 'OS vencem')} nos próximos 2 dias. Resolva antes para não virarem atraso:",
                "linhas": [f"{r['so_nro']} · {r['cliente'] or '—'} · vence {r['app_data'][8:10]}/{r['app_data'][5:7]} · {r['status']}" for r in v[:8]]}
    if re.search(r"\b(parad[ao]s?|estagnad[ao]s?|esquecid[ao]s?|travad[ao]s?|empacad[ao]s?|demorando)\b", tn):
        e = estagnadas(db, hoje, None if adm else uid, 8)
        if not e:
            return {"ok": True, "tipo": "previsao", "resposta": "Nenhuma OS está parada além do normal no mesmo status."}
        return {"ok": True, "tipo": "previsao", "resposta": "Estas OS estão há mais tempo no mesmo status do que o normal da loja:",
                "linhas": [f"{r['so_nro']} · {r['cliente'] or '—'} · \"{r['status']}\" há {r['dias']} dias" + (f" (normal ~{int(r['normal'])})" if r["normal"] is not None else "") for r in e]}
    if re.search(r"\b(modelos? que (mais )?atrasa|que modelo atrasa|qual modelo atrasa|modelos? problematic|que aparelho atrasa)\b", tn):
        pad, geral = padroes(db, hoje)
        if not pad:
            return {"ok": True, "tipo": "previsao", "resposta": "Nenhum modelo se destaca no atraso por enquanto."}
        return {"ok": True, "tipo": "previsao", "resposta": f"Modelos com atraso acima da média da loja ({geral:.0%}):",
                "linhas": [f"{x['modelo']}: {x['vencidas']} de {x['n']} vencidas ({x['taxa']:.0%})" for x in pad]}
    if re.search(r"\b(o que (eu )?(devo|tenho que|preciso) fazer (hoje|agora|primeiro)|minhas prioridades|prioridades|por onde (eu )?comec|primeiros passos de hoje|3 coisas)\b", tn):
        p = prioridades(db, uid, hoje)
        if not p:
            return {"ok": True, "tipo": "previsao", "resposta": "Nada seu está vencido ou vencendo hoje. Dá para adiantar a fila ou ajudar alguém."}
        return {"ok": True, "tipo": "previsao", "resposta": "Comece por estas, nesta ordem:", "linhas": [f"{i + 1}. {x['titulo']} — {x['detalhe']}" for i, x in enumerate(p)]}
    return None
