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
    # Se o universo de OS mudou muito entre as leituras (ex.: leitura completa depois de uma parcial), a comparação enganaria
    if tot_ant and tot_agora and abs(tot_agora - tot_ant) / max(tot_agora, tot_ant) > 0.25:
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
            import cerebro_base as _cb
            for _perg, _resp in _cb.BASE:
                v.update(w for w in _n(_resp).split() if len(w) >= 5)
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
        if any((x.startswith(wn) or wn.startswith(x)) and abs(len(x) - len(wn)) <= 3 for x in v if x[0] == wn[0]):
            return w
        if wn + 's' in conhecidos or (wn.endswith('s') and wn[:-1] in conhecidos) or wn + 'es' in conhecidos or wn + 'r' in conhecidos:
            return w
        c = [x for x in difflib.get_close_matches(wn, v, n=3, cutoff=0.7) if x[0] == wn[0] and abs(len(x) - len(wn)) <= 1 and sorted(x) == sorted(wn) or
             (x[0] == wn[0] and abs(len(x) - len(wn)) <= 1 and difflib.SequenceMatcher(None, x, wn).ratio() >= 0.9)]
        return c[0] if c else w
    return re.sub(r"[A-Za-zÀ-ÿ]+", troca, texto)


def _salvar_ctx(db, uid, intencao, alvo=""):
    garantir(db)
    db.execute("INSERT INTO ia_contexto (usuario_id, intencao, alvo, em) VALUES (?,?,?,datetime('now')) ON CONFLICT(usuario_id) DO UPDATE SET intencao=excluded.intencao, alvo=excluded.alvo, em=excluded.em", (uid, intencao, alvo))


def _ctx(db, uid):
    r = _q(db, "SELECT intencao, alvo FROM ia_contexto WHERE usuario_id=? AND em >= datetime('now','-20 minutes')", uid)
    return (r[0]["intencao"], r[0]["alvo"]) if r else (None, None)


def R(txt, linhas=None, pagina=None):
    return {"ok": True, "tipo": "previsao", "resposta": txt, **({"linhas": linhas} if linhas else {}), **({"pagina": pagina} if pagina else {})}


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



_SETORES = [("in home", "inhome"), ("inhome", "inhome"), ("balcao", "balcao"), ("mx", "mx"), ("dtv", "dtv"), ("tv", "dtv"), ("estoque", "estoque"), ("trocas", "troca"), ("troca", "troca")]


def _setor_da_frase(tn):
    for k, v in _SETORES:
        if re.search(rf"\b{k}\b", tn):
            return v
    return None


def _periodo_exec_ids(db, hoje, dias):
    ini = (_d(hoje) - dt.timedelta(days=dias - 1)).isoformat()
    return [r["id"] for r in _q(db, "SELECT id FROM gspn_execucoes WHERE status='ok' AND substr(concluida_em,1,10) >= ?", ini)]


def _dados(db, tn, perfil, uid, hoje, setor_sql):
    """Perguntas sobre números e listas: setor pior, sem fazer nada, urgência, entradas/saídas, tempo médio, qualidade dos dados."""
    adm = perfil == "admin"
    R = lambda txt, linhas=None, pagina=None: {"ok": True, "tipo": "previsao", "resposta": txt, **({"linhas": linhas} if linhas else {}), **({"pagina": pagina} if pagina else {})}
    if re.search(r"\b(qual|que) setor (esta|ta|anda) (pior|mais atrasado|com mais atraso)|setor (mais atrasado|pior)\b", tn):
        if not adm:
            return R("Essa comparação entre setores é do gerente. Posso mostrar o seu setor se você perguntar quantas OS estão vencidas.")
        rows = _q(db, f"SELECT {setor_sql} AS setor, COUNT(*) n, SUM(CASE WHEN o.app_data IS NOT NULL AND o.app_data < ? THEN 1 ELSE 0 END) v FROM gspn_os o WHERE o.ativa=1 GROUP BY 1", hoje)
        rows = [r for r in rows if r["setor"] and r["setor"] != "pecas_chegada" and r["n"]]
        if not rows:
            return R("Ainda não tenho OS por setor para comparar.")
        rows.sort(key=lambda r: -(r["v"] or 0) / r["n"])
        top = rows[0]
        return R(f"O setor mais atrasado é {top['setor']}: {top['v'] or 0} de {top['n']} OS vencidas ({(top['v'] or 0) / top['n']:.0%}).",
                 [f"{r['setor']}: {r['v'] or 0} de {r['n']} vencidas ({(r['v'] or 0) / r['n']:.0%})" for r in rows[:6]], "fila")
    if adm and re.search(r"\b(quem (esta|ta) (sem fazer nada|parado|livre|sem os|ocioso)|quem pode (pegar|ajudar)|quem tem folga)\b", tn):
        liv = [x for x in carga(db, hoje) if x["livre"]]
        if not liv:
            return R("Ninguém está claramente com folga agora.")
        return R("Com folga agora: " + ", ".join(f"{x['nome'].split()[0]} ({x['abertas']} abertas)" for x in liv[:6]) + ". Dá para passar OS para eles.")
    if re.search(r"\b(tem|existe|ha)\b.*\b(urgente|urgentes|critic[ao]s?|grave|graves)\b|\bo que (esta|ta) (mais )?(urgente|critico|grave)\b", tn):
        q = "" if adm else " AND t.responsavel_id=?"
        rows = _q(db, f"""SELECT o.so_nro, o.cliente, o.modelo, o.status, o.app_data FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro
            WHERE o.ativa=1 AND o.app_data IS NOT NULL AND o.app_data < ?{q} ORDER BY o.app_data LIMIT 5""", hoje, *([] if adm else [uid]))
        if not rows:
            return R("Nada vencido" + ("" if adm else " com você") + " no momento. Veja o que vence nos próximos dias perguntando: o que vai vencer?")
        return R("O mais urgente são as OS que venceram há mais tempo:", [f"{r['so_nro']} · {r['cliente'] or '—'} · vencida em {r['app_data'][8:10]}/{r['app_data'][5:7]} · {r['status']}" for r in rows], "fila")
    if re.search(r"\b(o que (aconteceu|rolou|houve)|como (foi|esta) (o dia|hoje))\b", tn):
        ids = _periodo_exec_ids(db, hoje, 1)
        if ids:
            ent = _q(db, f"SELECT COUNT(*) n FROM gspn_os WHERE primeira_execucao IN ({','.join('?' * len(ids))})", *ids)[0]["n"]
            sai = _q(db, f"SELECT COUNT(*) n FROM gspn_os WHERE ativa=0 AND ultima_execucao IN ({','.join('?' * len(ids))})", *ids)[0]["n"]
            return R(f"Na leitura de hoje: entraram {ent} OS e saíram {sai}. Para ver a tendência, pergunte: o que mudou desde ontem?")
        return R("Ainda não houve leitura do GSPN hoje, então não tenho o movimento do dia. A rotina roda às 09:40.")
    if re.search(r"\b(quantas|quantos)\b.*\b(os|ordens)\b.*\b(entraram|chegaram|abriram|novas|foram abertas)\b|\bos novas\b", tn) or re.search(r"\b(quantas|quantos)\b.*\b(fecharam|sairam|encerraram|foram (fechadas|encerradas|concluidas)|concluidas)\b", tn):
        dias = 7 if re.search(r"semana", tn) else 30 if re.search(r"\bmes\b", tn) else 1
        ids = _periodo_exec_ids(db, hoje, dias)
        rot = "hoje" if dias == 1 else "nos últimos 7 dias" if dias == 7 else "nos últimos 30 dias"
        if not ids:
            return R(f"Não tenho leituras do GSPN {rot} para contar.")
        marc = ",".join("?" * len(ids))
        ent = _q(db, f"SELECT COUNT(*) n FROM gspn_os WHERE primeira_execucao IN ({marc})", *ids)[0]["n"]
        sai = _q(db, f"SELECT COUNT(*) n FROM gspn_os WHERE ativa=0 AND ultima_execucao IN ({marc})", *ids)[0]["n"]
        return R(f"Pelas leituras do GSPN {rot}: entraram {ent} OS e saíram {sai} (encerradas ou entregues).")
    if re.search(r"\b(tempo medio|quanto tempo (leva|demora)|media de dias)\b.*\b(reparo|os|conserto|atendimento)\b", tn):
        rows = _q(db, "SELECT criado, ultima_execucao FROM gspn_os WHERE ativa=0 AND criado IS NOT NULL")
        ex = {r["id"]: _d(r["concluida_em"]) for r in _q(db, "SELECT id, concluida_em FROM gspn_execucoes WHERE status='ok'")}
        v = [(ex[r["ultima_execucao"]] - _d(r["criado"])).days for r in rows if r["ultima_execucao"] in ex and ex[r["ultima_execucao"]] and _d(r["criado"])]
        v = [x for x in v if 0 <= x < 400]
        if len(v) < 5:
            return R("Ainda não tenho OS encerradas suficientes para calcular um tempo médio confiável. Conforme as leituras diárias acumulam, eu passo a responder.")
        return R(f"Pelas {len(v)} OS que já saíram, o tempo típico entre abrir e sair é de ~{int(_mediana(v))} dia(s) (mediana); 3 em cada 4 saem em até {int(_p75(v))} dia(s). Considera a data em que o GSPN deixou de listar a OS.")
    if re.search(r"\bquando\b.*\b(painel|dados|sistema|gspn)\b.*\b(atualiz|leu|le|lido|sincroniz)", tn) or re.search(r"\bultima (leitura|atualizacao)\b", tn):
        r = _q(db, "SELECT concluida_em FROM gspn_execucoes WHERE status='ok' AND concluida_em IS NOT NULL ORDER BY id DESC LIMIT 1")
        if not r:
            return R("Ainda não há leitura do GSPN registrada.")
        c = r[0]["concluida_em"]
        return R(f"A última leitura boa do GSPN foi em {c[8:10]}/{c[5:7]} às {c[11:16]}. A próxima roda no próximo dia útil, às 09:40.")
    if re.search(r"\bos\b.*\bsem (modelo|cliente|data|serie|responsavel)\b|\b(sem (modelo|cliente|data)).*\bos\b", tn):
        campo = "modelo" if "modelo" in tn else "cliente" if "cliente" in tn else "serie" if "serie" in tn else "app_data"
        if "responsavel" in tn:
            return None
        n = _q(db, f"SELECT COUNT(*) n FROM gspn_os WHERE ativa=1 AND ({campo} IS NULL OR {campo}='')")[0]["n"]
        return R(f"{_plural(n, 'OS aberta está', 'OS abertas estão')} sem {'data de atendimento' if campo == 'app_data' else campo} nos dados do GSPN." + (" Isso costuma ser falha de cadastro; vale conferir no GSPN." if n else ""))
    if re.search(r"\b(minhas tarefas|tarefas minhas|o que tenho de tarefa|tarefas de hoje)\b", tn):
        rows = _q(db, "SELECT titulo, data_vencimento FROM tarefas WHERE status!='Concluído' AND responsavel_id=? ORDER BY data_vencimento LIMIT 8", uid)
        if not rows:
            return R("Você não tem tarefas abertas. Aproveite para adiantar a fila.")
        return R(f"Você tem {_plural(len(rows), 'tarefa aberta', 'tarefas abertas')}:", [f"{r['titulo']} — {('vence ' + r['data_vencimento'][8:10] + '/' + r['data_vencimento'][5:7]) if r['data_vencimento'] else 'sem prazo'}" + (" (ATRASADA)" if r["data_vencimento"] and r["data_vencimento"] < hoje else "") for r in rows], "tarefas")
    if re.search(r"\b(qual|quais) (cliente|clientes)\b.*\b(mais|varias)\b.*\bos\b|\bcliente com mais os\b", tn):
        rows = _q(db, "SELECT cliente, COUNT(*) n FROM gspn_os WHERE ativa=1 AND cliente IS NOT NULL AND cliente<>'' GROUP BY cliente HAVING n>=2 ORDER BY n DESC LIMIT 5")
        if not rows:
            return R("Nenhum cliente tem mais de uma OS aberta agora.")
        return R("Clientes com mais de uma OS aberta:", [f"{r['cliente']}: {r['n']} OS" for r in rows])
    ms = re.search(r"\b(aguardam|aguardando|esperam|esperando)\b.*\b(cliente|clientes|peca|pecas)\b", tn)
    if ms and re.search(r"\b(quais|quantas|quantos|liste|mostre|mostra|ver|tem)\b", tn):
        chave = "cliente" if "cliente" in ms.group(2) else "peca"
        filtro = "" if adm else " AND t.responsavel_id=?"
        rows = _q(db, f"""SELECT o.so_nro, o.cliente, o.modelo, o.app_data FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro
            WHERE o.ativa=1 AND lower(o.status) LIKE ?{filtro} ORDER BY (o.app_data IS NULL), o.app_data""", f"%{'cliente' if chave == 'cliente' else 'pe'}%", *([] if adm else [uid]))
        rows = [r for r in rows] if chave == "cliente" else [r for r in rows]
        if not rows:
            return R(f"Nenhuma OS aguardando {chave}" + ("" if adm else " com você") + " agora.")
        return R(f"{_plural(len(rows), 'OS aguarda', 'OS aguardam')} {chave}. As de prazo mais curto:", [f"{r['so_nro']} · {r['cliente'] or '—'} · {r['modelo'] or '—'}" + (f" · prazo {r['app_data'][8:10]}/{r['app_data'][5:7]}" if r["app_data"] else "") for r in rows[:6]], "fila")
    setor = _setor_da_frase(tn)
    if setor and re.search(r"\b(os|ordens)\b", tn) and re.search(r"\b(quantas|quantos|quais|mostra|mostre|liste|lista|ver|tem)\b", tn) and not re.search(r"\b(vencidas?|atrasadas?|sem responsavel|aguardando)\b", tn):
        if not adm and perfil != setor and setor not in ("troca",):
            return R("Você vê só as OS do seu setor. Posso mostrar as suas se perguntar: minhas OS.")
        rows = _q(db, f"""SELECT o.so_nro, o.cliente, o.modelo, o.status, o.app_data FROM gspn_os o WHERE o.ativa=1 AND {setor_sql}=? ORDER BY (o.app_data IS NULL), o.app_data LIMIT 8""", setor)
        tot = _q(db, f"SELECT COUNT(*) n FROM gspn_os o WHERE o.ativa=1 AND {setor_sql}=?", setor)[0]["n"]
        if not tot:
            return R(f"Nenhuma OS aberta no setor {setor} agora.")
        _salvar_ctx(db, uid, "lista_setor", setor)
        return R(f"O setor {setor} tem {_plural(tot, 'OS aberta', 'OS abertas')}. As de prazo mais curto:",
                 [f"{r['so_nro']} · {r['cliente'] or '—'} · {r['modelo'] or '—'} · {r['status']}" + (f" · prazo {r['app_data'][8:10]}/{r['app_data'][5:7]}" if r["app_data"] else "") for r in rows], "fila")
    return None



# ── Rodada 3: minha carga, janelas de data, feriados, idade das OS, identidade e continuidade ──
_DIAS = {"segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6}
_NOMES_DIAS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]


def _janela(tn, hoje):
    h = _d(hoje)
    if re.search(r"\bamanha\b", tn):
        d = h + dt.timedelta(days=1); return d, d, "amanhã"
    if re.search(r"\bhoje\b", tn):
        return h, h, "hoje"
    if re.search(r"\b(proxima semana|semana que vem)\b", tn):
        ini = h + dt.timedelta(days=7 - h.weekday()); return ini, ini + dt.timedelta(days=6), "na próxima semana"
    if re.search(r"\b(esta|essa|nesta|nessa|na) semana\b", tn):
        return h, h + dt.timedelta(days=6 - h.weekday()), "até domingo"
    for nome, idx in _DIAS.items():
        if re.search(rf"\b{nome}(-feira)?\b", tn):
            d = h + dt.timedelta(days=(idx - h.weekday()) % 7); return d, d, f"na {_NOMES_DIAS[idx]}" if idx < 5 else f"no {_NOMES_DIAS[idx]}"
    if re.search(r"\b(este|esse|neste|nesse|no) mes\b", tn):
        fim = (h.replace(day=28) + dt.timedelta(days=4)); fim = fim - dt.timedelta(days=fim.day); return h, fim, "até o fim do mês"
    return None


def _feriados(db, de, ate):
    """Feriados nacionais e dias sem expediente cadastrados entre as duas datas: [(iso, nome)]."""
    try:
        import sync_gspn
        out = {}
        for ano in range(de.year, ate.year + 1):
            for d, n in sync_gspn.feriados_nacionais(ano):
                out[d] = n
        for r in _q(db, "SELECT data, descricao FROM feriados_extra"):
            out[r["data"]] = r["descricao"]
        return sorted((d, n) for d, n in out.items() if de.isoformat() <= d <= ate.isoformat())
    except Exception:
        return []


def _fim_mes(h):
    f = h.replace(day=28) + dt.timedelta(days=4)
    return f - dt.timedelta(days=f.day)


def _dados2(db, tn, perfil, uid, hoje, setor_sql):
    adm = perfil == "admin"
    h = _d(hoje)
    R = lambda txt, linhas=None, pagina=None: {"ok": True, "tipo": "previsao", "resposta": txt, **({"linhas": linhas} if linhas else {}), **({"pagina": pagina} if pagina else {})}
    # identidade
    if re.search(r"\b(qual (e )?(o )?meu (perfil|setor|cargo|nome|acesso)|quem sou eu|com que perfil)\b", tn):
        u = _q(db, "SELECT u.nome, p.nome pn FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE u.id=?", uid)
        if u:
            return R(f"Você é {u[0]['nome']}, perfil {u[0]['pn']}." + ("" if adm else " Você vê as OS e tarefas do seu setor."))
    # minha carga / meu dia
    if re.search(r"\b(quantas os (eu )?tenho|minha carga|minhas os|estou sobrecarregad[oa]|como (esta|ta|foi) meu dia|tenho muita coisa|quanto tenho (pra|para) fazer)\b", tn):
        c = next((x for x in carga(db, hoje) if x["id"] == uid), None)
        if not c:
            return R("Você é do perfil gerente e não recebe fila de OS. Para ver a equipe, pergunte: como está a equipe?" if adm else "Não achei OS atribuídas a você agora.")
        pr = prioridades(db, uid, hoje)
        txt = f"Você tem {_plural(c['abertas'], 'OS aberta', 'OS abertas')}: {c['vencidas']} vencida(s) e {c['logo']} vencendo nos próximos 2 dias."
        if c["sobrecarregado"]:
            txt += " Sua fila está pesada, e vale pedir ajuda ao gerente para redistribuir."
        elif c["abertas"] == 0:
            txt += " Você está com a fila livre."
        return R(txt, [f"{i + 1}. {x['titulo']} — {x['detalhe']}" for i, x in enumerate(pr)] or None, "fila")
    if re.search(r"\b(tem alguma coisa|o que|algo)\b.*\b(resolver|fazer)\b.*\b(agora|ja)\b|\bo que e mais importante\b|\bmais importante (hoje|agora)\b|\bme ajuda a priorizar\b|\bquais os meus atrasos\b|\bmeus atrasos\b", tn):
        p = prioridades(db, uid, hoje)
        if not p:
            return R("Nada seu está vencido ou vencendo hoje. Dá para adiantar a fila ou ajudar alguém.")
        return R("O mais importante para você agora, nesta ordem:", [f"{i + 1}. {x['titulo']} — {x['detalhe']}" for i, x in enumerate(p)])
    # distribuição / rodízio
    if adm and re.search(r"\b(quantas os por (pessoa|funcionario|tecnico)|por pessoa|distribuicao das os)\b", tn):
        eq = carga(db, hoje)
        return R("OS abertas por pessoa:", [f"{x['nome']}: {x['abertas']} abertas, {x['vencidas']} vencidas" for x in eq] or None) if eq else R("Ainda não há OS distribuídas.")
    if adm and re.search(r"\b(tem alguem sem os|alguem sem os|quem nao tem os|sem nenhuma os)\b", tn):
        v = [x for x in carga(db, hoje) if x["abertas"] == 0]
        return R(("Sem nenhuma OS agora: " + ", ".join(x["nome"].split()[0] for x in v) + ".") if v else "Todos têm pelo menos uma OS.")
    if re.search(r"\b(rodizio|distribuir as os|distribuicao automatica)\b", tn) and not re.match(r"^(como|o que)", tn):
        sr = _q(db, "SELECT COUNT(*) n FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro WHERE o.ativa=1 AND t.responsavel_id IS NULL")[0]["n"]
        ult = _q(db, "SELECT concluida_em FROM gspn_execucoes WHERE status='ok' ORDER BY id DESC LIMIT 1")
        quando = f" A última leitura foi em {ult[0]['concluida_em'][8:10]}/{ult[0]['concluida_em'][5:7]} às {ult[0]['concluida_em'][11:16]}." if ult else " Ainda não há leitura registrada."
        return R(f"O rodízio roda junto com cada leitura do GSPN. Hoje há {sr} OS sem responsável." + (" Se o número é alto, o rodízio ainda não rodou desde a última leitura." if sr > 20 else " Está em dia.") + quando)
    if re.search(r"\bcomo distribuo\b|\bdistribuir as os\b", tn):
        return R("A distribuição é automática (rodízio) a cada leitura do GSPN. Para mudar uma OS de pessoa, o gerente usa o seletor Responsável na fila do setor.")
    # janela de datas
    j = _janela(tn, hoje)
    if j and re.search(r"\b(vence|vencem|vencer|vencendo|vencimento|prazo|os (de|da|do|para|pra|na|no)|tem os)\b", tn) and not re.search(r"\b(feriado|dias uteis|dia util)\b", tn):
        ini, fim, rot = j
        filtro = "" if adm else " AND t.responsavel_id=?"
        rows = _q(db, f"""SELECT o.so_nro, o.cliente, o.modelo, o.status, o.app_data FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro
            WHERE o.ativa=1 AND o.app_data >= ? AND o.app_data <= ?{filtro} ORDER BY o.app_data""", ini.isoformat(), fim.isoformat(), *([] if adm else [uid]))
        if not rows:
            return R(f"Nenhuma OS{'' if adm else ' sua'} com atendimento marcado {rot}.")
        return R(f"{_plural(len(rows), 'OS tem', 'OS têm')} atendimento marcado {rot}:", [f"{r['so_nro']} · {r['cliente'] or '—'} · {r['app_data'][8:10]}/{r['app_data'][5:7]} · {r['status']}" for r in rows[:8]], "fila")
    # feriados e dias
    if re.search(r"\bferiado\b", tn):
        if re.search(r"\b(proximo|seguinte|quando e o proximo)\b", tn):
            f = _feriados(db, h, h + dt.timedelta(days=400))
            if f:
                d = _d(f[0][0]); return R(f"O próximo feriado é {f[0][1]}, em {d.strftime('%d/%m')} ({_NOMES_DIAS[d.weekday()]}).")
        jj = _janela(tn, hoje) or (h, h + dt.timedelta(days=6 - h.weekday()), "esta semana")
        f = _feriados(db, jj[0], jj[1])
        return R(("Sim: " + "; ".join(f"{n} em {_d(d).strftime('%d/%m')}" for d, n in f) + ".") if f else f"Nenhum feriado nacional ou sem expediente cadastrado {jj[2]}.")
    if re.search(r"\bdias? uteis\b.*\b(fim|final|acabar)\b.*\bmes\b|\bfaltam\b.*\bdias? uteis\b.*\bmes\b", tn):
        fim = _fim_mes(h); hol = {d for d, _n in _feriados(db, h, fim)}
        n = sum(1 for k in range((fim - h).days) if (h + dt.timedelta(days=k + 1)).weekday() < 5 and (h + dt.timedelta(days=k + 1)).isoformat() not in hol)
        return R(f"Faltam {_plural(n, 'dia útil', 'dias úteis')} depois de hoje até o fim do mês ({fim.strftime('%d/%m')}), já descontando feriados cadastrados.")
    if re.search(r"\b(quantos )?dias faltam\b.*\bfim do mes\b|\bquanto falta para (acabar|o fim d)o mes\b", tn):
        fim = _fim_mes(h); return R(f"Faltam {_plural((fim - h).days, 'dia', 'dias')} para o fim do mês ({fim.strftime('%d/%m')}).")
    mdia = re.search(r"\b(que dia|qual (e )?a data|quando)\b.*\b(cai|e|sera)\b.*\b(proxim[oa]|essa|esta)\b.*\b(segunda|terca|quarta|quinta|sexta|sabado|domingo)\b", tn)
    if mdia:
        idx = _DIAS[mdia.group(5)]; d = h + dt.timedelta(days=(idx - h.weekday()) % 7 or 7)
        return R(f"O próximo {_NOMES_DIAS[idx]} é dia {d.strftime('%d/%m/%Y')}.")
    # idade das OS
    mi = re.search(r"\b(criadas?|abertas?|com)\b.*\bmais de (\d{1,3}) dias\b", tn)
    if mi and re.search(r"\bos\b", tn):
        n = int(mi.group(2)); lim = (h - dt.timedelta(days=n)).isoformat()
        rows = _q(db, f"SELECT so_nro, cliente, modelo, criado, status FROM gspn_os WHERE ativa=1 AND criado IS NOT NULL AND substr(criado,1,10) < ? ORDER BY criado LIMIT 6", lim)
        tot = _q(db, "SELECT COUNT(*) n FROM gspn_os WHERE ativa=1 AND criado IS NOT NULL AND substr(criado,1,10) < ?", lim)[0]["n"]
        return R(f"{_plural(tot, 'OS aberta tem', 'OS abertas têm')} mais de {n} dias desde a abertura." + (" As mais antigas:" if tot else ""),
                 [f"{r['so_nro']} · {r['cliente'] or '—'} · aberta em {r['criado'][8:10]}/{r['criado'][5:7]} · {r['status']}" for r in rows] or None, "fila")
    if re.search(r"\b(qual (e )?a (maior|mais antiga|mais velha) os|os mais (antigas|velhas)|maior os)\b", tn) and not re.search(r"\bvencid", tn):
        rows = _q(db, "SELECT so_nro, cliente, modelo, criado, status FROM gspn_os WHERE ativa=1 AND criado IS NOT NULL ORDER BY criado LIMIT 5")
        if not rows:
            return R("Não tenho data de abertura das OS abertas para dizer qual é a mais antiga. Para as vencidas, pergunte: qual a OS vencida mais antiga?")
        if rows:
            return R("As OS abertas há mais tempo:", [f"{r['so_nro']} · {r['cliente'] or '—'} · aberta em {r['criado'][8:10]}/{r['criado'][5:7]}/{r['criado'][:4]} ({(h - _d(r['criado'])).days} dias) · {r['status']}" for r in rows], "fila")
    if re.search(r"\b(idade media|tempo medio de abertura|media de dias (das|de) os)\b", tn):
        v = [(h - _d(r["criado"])).days for r in _q(db, "SELECT criado FROM gspn_os WHERE ativa=1 AND criado IS NOT NULL") if _d(r["criado"])]
        return R(f"As OS abertas têm em média {int(sum(v) / len(v))} dias desde a abertura (mediana {int(_mediana(v))})." if v else "Ainda não tenho datas de abertura para calcular.")
    if re.search(r"\b(produto|produtos|aparelho|aparelhos)\b.*\b(abandonad|esquecid|parad)|\bprodutos? abandonad", tn):
        lim = (h - dt.timedelta(days=60)).isoformat()
        n = _q(db, "SELECT COUNT(*) n FROM gspn_os WHERE ativa=1 AND criado IS NOT NULL AND substr(criado,1,10) <= ? AND lower(status) LIKE '%reparo completo%'", lim)[0]["n"]
        return R(f"{_plural(n, 'produto pronto está', 'produtos prontos estão')} há 60 dias ou mais na loja sem retirada." + (" Veja o Descarte (+60 dias) com o gerente." if n else ""), pagina="descarte" if n else None)
    if re.search(r"\b(pronto|prontos|prontas?)\b.*\b(entregar|retirar|entrega)|\bquais (os )?produtos prontos\b|\bo que esta pronto\b|\breparo completo\b.*\b(quais|quantos)\b", tn):
        filtro = "" if adm else " AND t.responsavel_id=?"
        rows = _q(db, f"""SELECT o.so_nro, o.cliente, o.modelo FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro
            WHERE o.ativa=1 AND lower(o.status) LIKE '%reparo completo%'{filtro} ORDER BY o.app_data""", *([] if adm else [uid]))
        return R(f"{_plural(len(rows), 'produto pronto aguarda', 'produtos prontos aguardam')} entrega. Avise o cliente e registre a entrega no GSPN:" if rows else "Nenhum produto pronto esperando entrega agora.",
                 [f"{r['so_nro']} · {r['cliente'] or '—'} · {r['modelo'] or '—'}" for r in rows[:8]] or None, "fila")
    if re.search(r"\b(alguma peca chegou|chegou alguma peca|pecas chegaram|peca chegou|chegaram pecas)\b", tn):
        n = _q(db, "SELECT COUNT(*) n FROM gspn_os WHERE ativa=1 AND lower(status||' '||COALESCE(motivo,'')) LIKE '%disponível no armazém%' OR (ativa=1 AND lower(status||' '||COALESCE(motivo,'')) LIKE '%disponivel no armazem%')")[0]["n"]
        e = _q(db, "SELECT COUNT(*) n FROM pecas WHERE data_entrada >= ?", (h - dt.timedelta(days=2)).isoformat())[0]["n"]
        return R(f"{_plural(e, 'peça entrou', 'peças entraram')} no estoque nos últimos 2 dias e {_plural(n, 'OS está', 'OS estão')} com peça disponível no armazém aguardando chegada.", pagina="estoque")
    # modelos
    if re.search(r"\bqual (o )?modelo (mais (comum|aparece|frequente|repetido)|aparece mais|tem mais)\b|\bmodelos? mais (comuns?|frequentes?)\b", tn):
        rows = _q(db, "SELECT modelo, COUNT(*) n FROM gspn_os WHERE ativa=1 AND modelo IS NOT NULL AND modelo<>'' GROUP BY modelo ORDER BY n DESC LIMIT 5")
        return R("Modelos mais frequentes nas OS abertas:", [f"{r['modelo']}: {r['n']} OS" for r in rows]) if rows else R("Ainda não há OS com modelo para contar.")
    mm = re.search(r"\bquantas os (de|do|da|com)\s+([a-z0-9-]{3,})\b", tn)
    if mm and not _setor_da_frase(tn) and not _pessoa(db, mm.group(2)) and mm.group(2) not in ("hoje", "ontem", "amanha", "cliente", "clientes", "peca", "pecas", "garantia", "orcamento", "tarefa", "tarefas"):
        k = mm.group(2)
        n = _q(db, "SELECT COUNT(*) n FROM gspn_os WHERE ativa=1 AND lower(modelo) LIKE ?", f"%{k}%")[0]["n"]
        n2 = _q(db, "SELECT COUNT(*) n FROM gspn_os WHERE ativa=1 AND lower(cliente) LIKE ?", f"%{k}%")[0]["n"]
        if n or n2:
            return R(f"Achei {n} OS aberta(s) com modelo contendo \"{k}\"" + (f" e {n2} com cliente de nome parecido." if n2 else "."))
        return R(f"Não achei OS abertas com modelo ou cliente \"{k}\".")
    # conversa e ajuda
    if re.search(r"\b(voce|vc|tu) (e|eh) (muito )?(inteligente|esperta|boa|legal|incrivel|demais)\b|\bque inteligente\b", tn):
        return R("Obrigada! Eu sou só uma ajudante de regras e números: quanto mais vocês me corrigem, mais eu acerto. Se algo parecer errado, diga: errado, o certo é...")
    if tn in ("help", "ajuda", "socorro", "me ajuda", "ajudar"):
        import assistente
        return R("Posso ajudar com: OS vencidas e que vão vencer, carga da equipe, o que mudou, tarefas, peças e dúvidas do sistema. Tente:", list(assistente.SUGESTOES[:6]) + ["Como está a equipe?", "O que vai vencer amanhã?"])
    return None


def salvar_ultima(db, uid, pergunta, resposta, linhas):
    garantir(db)
    db.executescript("CREATE TABLE IF NOT EXISTS ia_ultima (usuario_id INTEGER PRIMARY KEY, pergunta TEXT, resposta TEXT, linhas TEXT, em TEXT DEFAULT (datetime('now')));")
    db.execute("INSERT INTO ia_ultima (usuario_id, pergunta, resposta, linhas, em) VALUES (?,?,?,?,datetime('now')) ON CONFLICT(usuario_id) DO UPDATE SET pergunta=excluded.pergunta, resposta=excluded.resposta, linhas=excluded.linhas, em=excluded.em",
               (uid, pergunta[:300], (resposta or "")[:1500], json.dumps(linhas or [], ensure_ascii=False)[:6000]))


def seguimento(db, uid, texto):
    """'repete', 'mais detalhes', 'por que?', 'não entendi': continua a última resposta desta pessoa (até 30 minutos)."""
    tn = _n(texto)
    if not tn or len(tn.split()) > 4:
        return None
    r = _q(db, "SELECT pergunta, resposta, linhas FROM ia_ultima WHERE usuario_id=? AND em >= datetime('now','-30 minutes')", uid) if db.execute("SELECT name FROM sqlite_master WHERE name='ia_ultima'").fetchone() else []
    if not r:
        return None
    u = r[0]
    linhas = json.loads(u["linhas"] or "[]")
    if re.fullmatch(r"(repete|repita|de novo|outra vez|fala de novo|pode repetir|repete por favor)", tn):
        return {"ok": True, "tipo": "previsao", "resposta": u["resposta"], **({"linhas": linhas} if linhas else {})}
    if re.fullmatch(r"(mais detalhes|detalhes|detalha|detalhe|mostra tudo|mostre tudo|lista completa|me da mais detalhes|quais)", tn):
        if linhas:
            return {"ok": True, "tipo": "previsao", "resposta": "Aqui está o que tenho dessa resposta:", "linhas": linhas}
        return {"ok": True, "tipo": "previsao", "resposta": "Essa resposta não tem mais detalhes além do que mostrei. Pergunte de forma mais específica, por exemplo por setor ou por pessoa."}
    if re.fullmatch(r"(por que|porque|pq|como voce sabe|de onde veio isso|de onde vem isso|como chegou nisso|explica|explica melhor|nao entendi|nao entendi nada|como assim|explique)", tn):
        return {"ok": True, "tipo": "previsao", "resposta":
                f"Sobre \"{u['pergunta'][:80]}\": eu respondi olhando os dados da última leitura do GSPN e as regras do painel, sem inventar nada. Em outras palavras: {u['resposta'][:300]} "
                "Se parece errado, diga: errado, o certo é ... e eu aprendo."}
    return None


def _da_pessoa(db, tn, adm, uid, hoje):
    """"quais OS são da Marcela?" / "o que o Marcos tem?": lista a carga de uma pessoa da equipe (gerente vê todos; os demais só a si)."""
    if not re.search(r"\b(os|ordens?|tarefas?|fila|carga|trabalho|servicos?|atrasad\w*|vencid\w*|tem|tinha|sao|esta com)\b", tn):
        return None
    achados = []
    for u in _q(db, "SELECT id, nome FROM usuarios WHERE ativo=1"):
        p = (_n(u["nome"]).split() or [""])[0]
        if len(p) >= 4 and re.search(r"\b" + re.escape(p) + r"\b", tn):
            achados.append(u)
    if not achados:
        return None
    if len(achados) > 1:
        return R("Falou de mais de uma pessoa. Pergunte de uma por vez, por exemplo: quais OS são da " + achados[0]["nome"].split()[0] + "?")
    u = achados[0]; nome = u["nome"].split()[0]
    if not adm and u["id"] != uid:
        return R("As OS de cada pessoa da equipe quem vê é o gerente. Posso mostrar as suas se você perguntar: minhas OS.")
    tot = _q(db, "SELECT COUNT(*) n, SUM(CASE WHEN o.app_data IS NOT NULL AND o.app_data < ? THEN 1 ELSE 0 END) v FROM gspn_os o JOIN gspn_trabalho t ON t.so_nro=o.so_nro WHERE o.ativa=1 AND t.responsavel_id=?", hoje, u["id"])[0]
    rows = _q(db, """SELECT o.so_nro, o.cliente, o.modelo, o.status, o.app_data FROM gspn_os o JOIN gspn_trabalho t ON t.so_nro=o.so_nro
                     WHERE o.ativa=1 AND t.responsavel_id=? ORDER BY (o.app_data IS NULL), o.app_data LIMIT 8""", u["id"])
    tar = _q(db, "SELECT COUNT(*) n FROM tarefas WHERE status!='Concluído' AND responsavel_id=?", u["id"])[0]["n"]
    if not tot["n"]:
        return R(f"{nome} não tem OS do GSPN no nome dela agora" + (f", e tem {tar} tarefa(s) em aberto." if tar else "."))
    itens = [f"{r['so_nro']} · {r['cliente'] or '—'} · {r['modelo'] or '—'} · {r['status']}" + (f" · prazo {r['app_data'][8:10]}/{r['app_data'][5:7]}" if r["app_data"] else "") for r in rows]
    resp = f"{nome} está com {tot['n']} OS abertas, {tot['v'] or 0} com atendimento vencido" + (f" e {tar} tarefa(s) em aberto" if tar else "") + ". As de prazo mais curto:"
    return R(resp, itens, "fila")


def responder(db, texto, perfil, uid, hoje, setor_sql="o.area_auto"):
    """Perguntas de equipe, previsão e 'o que mudou'. Devolve dict ou None."""
    tn = _n(texto)
    if not tn:
        return None
    adm = perfil == "admin"
    try:
        rp = _da_pessoa(db, tn, adm, uid, hoje)
        if rp:
            return rp
    except Exception:
        pass
    # Fechamento financeiro (só gerente): "como estamos de fechamento em novembro?"
    if adm:
        try:
            import fechamento_morgana
            rf = fechamento_morgana.responder(db, tn, uid, hoje, _ctx(db, uid))
            if rf:
                _salvar_ctx(db, uid, rf.get("intencao", "fech"), rf.get("alvo", ""))
                return R(rf["resposta"], rf.get("linhas"), rf.get("pagina"))
        except Exception:
            pass
    # Continuação de pessoa: "e a do Carlos?", "e o Carlos?"
    intencao, _alvo = _ctx(db, uid)
    m = re.match(r"^e (?:a |o |do |da |de |com )?(?:do |da )?(\w+)$", tn)
    if adm and m and intencao == "pessoa":
        pes = _pessoa(db, m.group(1))
        if pes:
            _salvar_ctx(db, uid, "pessoa", str(pes["id"]))
            return _resp_pessoa(db, pes, hoje)
    r2 = _dados2(db, tn, perfil, uid, hoje, setor_sql)
    if r2:
        return r2
    if re.search(r"\b(me da uma dica|uma dica|dicas?|o que (voce )?(sugere|recomenda|acha)|como (eu )?(posso )?melhor(o|ar)|o que (eu )?posso melhorar|onde (esta|ta) o gargalo|qual (e )?o (maior )?problema|o que esta travando|o que esta atrapalhando)\b", tn):
        import gestao
        if adm and re.search(r"\b(gargalo|operacao|problema|travando|atrapalhando|equipe|sugere|recomenda|acha)\b", tn):
            ops = gestao.analisar_operacao(db, hoje, setor_sql)
            if not ops:
                return R("Não vejo gargalo claro nos dados de hoje. A operação está equilibrada; mantenha o acompanhamento diário.")
            return R("Minha leitura da operação (hipóteses a partir dos números, confirme com a equipe):", [f"{i + 1}. {o['titulo']}. {o['hipotese']} → {o['sugestao']}" for i, o in enumerate(ops[:5])], "indicadores")
        a = gestao.analisar_pessoa(db, uid, hoje)
        if not a["dicas"] and not a["hipoteses"]:
            return R(a["elogio"] or "Sua fila está equilibrada e eu não vejo ajuste a sugerir agora. Continue registrando a situação das OS.")
        return R(" ".join(a["leitura"]) + (" " + a["elogio"] if a["elogio"] else "") + " O que eu faria:", [f"• {d}" for d in a["dicas"][:5]] + [f"Hipótese: {x}" for x in a["hipoteses"][:3]], "mensagens")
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
    r = _dados(db, tn, perfil, uid, hoje, setor_sql)
    if r:
        return r
    if re.search(r"\b(pecas?|pedidos?)\b", tn) and re.search(r"\b(parad[ao]s?|pendentes?|atrasad[ao]s?|sem atender)\b", tn):
        rows = _q(db, """SELECT pedido, descricao, previsao FROM gspn_pecas WHERE ultima_execucao=(SELECT MAX(ultima_execucao) FROM gspn_pecas)
                         AND previsao IS NOT NULL AND previsao < ? ORDER BY previsao LIMIT 6""", hoje)
        tot = _q(db, "SELECT COUNT(*) n FROM gspn_pecas WHERE ultima_execucao=(SELECT MAX(ultima_execucao) FROM gspn_pecas) AND previsao IS NOT NULL AND previsao < ?", hoje)
        n = tot[0]["n"] if tot else 0
        if not n:
            return {"ok": True, "tipo": "previsao", "resposta": "Nenhum pedido de peça passou da previsão de chegada nos dados da última leitura."}
        return {"ok": True, "tipo": "previsao", "resposta": f"{_plural(n, 'pedido de peça passou', 'pedidos de peça passaram')} da previsão de chegada. Os mais antigos:",
                "linhas": [f"{r['pedido'] or '—'} · {(r['descricao'] or '')[:40]} · previsão {r['previsao'][8:10]}/{r['previsao'][5:7]}" for r in rows], "pagina": "pecaspend"}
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
