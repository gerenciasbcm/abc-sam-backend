"""Evolução da Morgana (Fase 1): memória persistente, ciclo diário e fila de propostas.

Regras de honestidade:
- A Morgana NÃO reescreve o próprio código nem altera regras sozinha. Ela observa, mede e PROPÕE.
- Toda mudança de comportamento passa por aprovação de um gerente (ia_permissoes).
- Tudo fica em disco (SQLite), com data, origem e histórico (ia_ciclos, ia_alteracoes).
"""
import difflib
import json
import re
from datetime import datetime, timedelta

import assistente

TABELAS = """
CREATE TABLE IF NOT EXISTS ia_conhecimento (
    id INTEGER PRIMARY KEY AUTOINCREMENT, fato TEXT NOT NULL, fonte TEXT, confianca TEXT DEFAULT 'media',
    status TEXT NOT NULL DEFAULT 'pendente',  -- pendente | aprovado | revisar | descartado
    versao INTEGER NOT NULL DEFAULT 1, aprovado_por INTEGER, criado_em TEXT DEFAULT (datetime('now')), revisado_em TEXT);
CREATE TABLE IF NOT EXISTS ia_erros (
    id INTEGER PRIMARY KEY AUTOINCREMENT, tipo TEXT NOT NULL,  -- nao_entendida | nao_ajudou
    chave TEXT NOT NULL, texto TEXT NOT NULL, vezes INTEGER NOT NULL DEFAULT 1,
    primeira_em TEXT DEFAULT (datetime('now')), ultima_em TEXT DEFAULT (datetime('now')), UNIQUE (tipo, chave));
CREATE TABLE IF NOT EXISTS ia_propostas (
    id INTEGER PRIMARY KEY AUTOINCREMENT, origem_chave TEXT NOT NULL UNIQUE, tipo TEXT NOT NULL,
    titulo TEXT NOT NULL, descricao TEXT, impacto INTEGER DEFAULT 1, esforco INTEGER DEFAULT 2, risco INTEGER DEFAULT 1,
    prioridade INTEGER DEFAULT 0, estado TEXT NOT NULL DEFAULT 'nova',  -- nova | aprovada | recusada | resolvida | reaberta
    criada_em TEXT DEFAULT (datetime('now')), decidida_por INTEGER, decidida_em TEXT);
CREATE TABLE IF NOT EXISTS ia_ciclos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, inicio TEXT DEFAULT (datetime('now')), fim TEXT,
    status TEXT NOT NULL DEFAULT 'rodando',  -- rodando | ok | falhou
    origem TEXT, resumo TEXT, erro TEXT);
CREATE TABLE IF NOT EXISTS ia_permissoes (acao TEXT PRIMARY KEY, nivel TEXT NOT NULL, descricao TEXT);
CREATE TABLE IF NOT EXISTS ia_alteracoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, proposta_id INTEGER, descricao TEXT NOT NULL, por INTEGER, em TEXT DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS ia_sinonimos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chave TEXT NOT NULL, original TEXT NOT NULL, escolhido TEXT NOT NULL,
    vezes INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'pendente',  -- pendente | aprovado | recusado
    em TEXT DEFAULT (datetime('now')), UNIQUE (chave, escolhido));
CREATE TABLE IF NOT EXISTS ia_deixadas (
    id INTEGER PRIMARY KEY AUTOINCREMENT, usuario_id INTEGER NOT NULL, texto TEXT NOT NULL, chave TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'aguardando',  -- aguardando | respondida | sem_resposta
    resposta TEXT, fonte TEXT, criada_em TEXT DEFAULT (datetime('now')), respondida_em TEXT, visto INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS ia_avisos_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT, usuario_id INTEGER, chave TEXT NOT NULL, titulo TEXT, util INTEGER NOT NULL, em TEXT DEFAULT (datetime('now')));
"""

PERMISSOES = [
    ("registrar_erro", "sozinha", "Anotar perguntas sem resposta e respostas rejeitadas"),
    ("medir", "sozinha", "Calcular métricas e comparar com o ciclo anterior"),
    ("gerar_proposta", "sozinha", "Criar propostas de melhoria na fila"),
    ("aplicar_regra", "aprovacao", "Fazer uma regra valer: só depois de um gerente aprovar"),
    ("alterar_conhecimento", "aprovacao", "Gravar conhecimento novo: só depois de um gerente aprovar"),
    ("alterar_codigo", "proibida", "Mudar o programa: sempre feito por pessoa, com teste"),
    ("acessar_dados_sensiveis", "proibida", "Ler dados fora do perfil de quem pergunta"),
]

HORAS_ALERTA = 26


def garantir(db):
    db.executescript(TABELAS)
    for acao, nivel, desc in PERMISSOES:
        db.execute("INSERT OR IGNORE INTO ia_permissoes (acao, nivel, descricao) VALUES (?,?,?)", [acao, nivel, desc])


MAX_DEIXADAS_ABERTAS = 5


def deixar_pergunta(db, usuario_id, texto):
    """A pessoa pede que a Morgana pesquise uma pergunta que ela não entendeu; o Cérebro responde na manhã seguinte."""
    garantir(db)
    texto = (texto or "").strip()[:300]
    chave = re.sub(r"[^\w ]", "", assistente._norm(texto))
    if len(chave) < 4:
        return {"erro": "Escreva a pergunta com um pouco mais de detalhe."}, 400
    if db.execute("SELECT 1 FROM ia_deixadas WHERE usuario_id=? AND chave=? AND status='aguardando'", [usuario_id, chave]).fetchone():
        return {"ok": True, "ja_estava": True}, 200
    if db.execute("SELECT COUNT(*) FROM ia_deixadas WHERE usuario_id=? AND status='aguardando'", [usuario_id]).fetchone()[0] >= MAX_DEIXADAS_ABERTAS:
        return {"erro": "Você já deixou %d perguntas esperando resposta. Aguarde a Morgana responder." % MAX_DEIXADAS_ABERTAS}, 429
    cur = db.execute("INSERT INTO ia_deixadas (usuario_id, texto, chave) VALUES (?,?,?)", [usuario_id, texto, chave])
    return {"ok": True, "id": cur.lastrowid}, 201


def minhas_deixadas(db, usuario_id, marcar_vistas=True):
    garantir(db)
    rows = [dict(r) for r in db.execute("""SELECT id, texto, status, resposta, fonte, criada_em, respondida_em, visto FROM ia_deixadas
                                           WHERE usuario_id=? ORDER BY id DESC LIMIT 12""", [usuario_id]).fetchall()]
    if marcar_vistas:
        db.execute("UPDATE ia_deixadas SET visto=1 WHERE usuario_id=? AND status<>'aguardando' AND visto=0", [usuario_id])
    return rows


def _chave_aviso(titulo):
    return re.sub(r"\d+", "#", (titulo or "").lower()).strip()[:120]


def registrar_feedback_aviso(db, usuario_id, titulo, util):
    garantir(db)
    db.execute("INSERT INTO ia_avisos_feedback (usuario_id, chave, titulo, util) VALUES (?,?,?,?)",
               [usuario_id, _chave_aviso(titulo), (titulo or "")[:200], 1 if util else 0])


def parecidas(db, texto, limite=3):
    """'Você quis dizer…?': perguntas conhecidas (exemplos e regras aprovadas) mais parecidas com o texto."""
    alvo = assistente._norm(texto)
    if len(alvo) < 3:
        return []
    candidatas = list(assistente.SUGESTOES)
    try:
        candidatas += [r["pergunta"] for r in db.execute("SELECT pergunta FROM ia_regras WHERE status='aprovada'").fetchall()]
    except Exception:
        pass
    pontos = []
    for c in candidatas:
        s = difflib.SequenceMatcher(None, alvo, assistente._norm(c)).ratio()
        if s >= 0.45:
            pontos.append((s, c))
    vistos, saida = set(), []
    for s, c in sorted(pontos, reverse=True):
        if c not in vistos:
            vistos.add(c); saida.append(c)
    return saida[:limite]


def registrar_sinonimo(db, original, escolhido):
    """Usuário clicou em 'Você quis dizer X' depois de uma pergunta não entendida: guarda o par (nada vale ainda)."""
    garantir(db)
    chave = assistente._norm(original)
    escolhido = (escolhido or "").strip()[:300]
    if len(chave) < 3 or not escolhido or chave == assistente._norm(escolhido):
        return False
    db.execute("""INSERT INTO ia_sinonimos (chave, original, escolhido) VALUES (?,?,?)
                  ON CONFLICT(chave, escolhido) DO UPDATE SET vezes=vezes+1""", [chave, original[:300], escolhido])
    return True


def sinonimo_aprovado(db, texto):
    """Só pares APROVADOS por um gerente traduzem a pergunta. Devolve o texto equivalente ou None."""
    r = db.execute("SELECT escolhido FROM ia_sinonimos WHERE chave=? AND status='aprovado' ORDER BY vezes DESC LIMIT 1",
                   [assistente._norm(texto)]).fetchone()
    return r["escolhido"] if r else None


def _prioridade(impacto, esforco, risco):
    return impacto * 3 - esforco - risco


MIN_DECISOES = 3  # abaixo disso ela não tem base para ter opinião sobre o gosto do gerente


def perfil_decisoes(db):
    """O que o gerente costuma aprovar ou recusar, por tipo de proposta. É assim que ela se adapta."""
    perfil = {}
    for r in db.execute("""SELECT tipo, SUM(estado IN ('aprovada','resolvida','reaberta')) ap, SUM(estado='recusada') rec
                           FROM ia_propostas WHERE decidida_em IS NOT NULL GROUP BY tipo""").fetchall():
        n = (r["ap"] or 0) + (r["rec"] or 0)
        perfil[r["tipo"]] = {"aprovadas": r["ap"] or 0, "recusadas": r["rec"] or 0, "decisoes": n,
                             "taxa": round((r["ap"] or 0) / n, 2) if n else None}
    return perfil


def _ajuste(perfil, tipo):
    p = perfil.get(tipo)
    if not p or p["decisoes"] < MIN_DECISOES:
        return 0
    return round((p["taxa"] - 0.5) * 4)  # -2 a +2


def opiniao(p, perfil, vezes=None):
    """Posição da Morgana sobre uma proposta, com motivo, nível de confiança e o que a embasa."""
    pf = perfil.get(p["tipo"])
    motivos, voto = [], 0
    if p["impacto"] >= 3:
        voto += 1; motivos.append(f"o problema se repete (impacto {p['impacto']}/5)")
    if p["risco"] >= 2:
        voto -= 1; motivos.append("mexe em algo com risco maior, então vale conferir antes")
    if p["esforco"] <= 1:
        voto += 1; motivos.append("é uma mudança pequena")
    base = "só pelos números"
    conf = "baixa"
    if pf and pf["decisoes"] >= MIN_DECISOES:
        if pf["taxa"] >= 0.7:
            voto += 2; motivos.append(f"você aprovou {pf['aprovadas']} de {pf['decisoes']} propostas desse tipo")
        elif pf["taxa"] <= 0.3:
            voto -= 2; motivos.append(f"você recusou {pf['recusadas']} de {pf['decisoes']} propostas desse tipo")
        base, conf = f"nas suas {pf['decisoes']} decisões anteriores desse tipo", "alta" if abs(pf["taxa"] - 0.5) >= 0.3 else "média"
    elif p["impacto"] >= 4:
        conf = "média"
    rec = "aprovar" if voto >= 1 else "recusar" if voto <= -1 else "decidir com você"
    texto = f"Minha opinião: {rec}. " + ("Motivo: " + "; ".join(motivos) + "." if motivos else "Não tenho argumento forte para nenhum lado.")
    return {"recomendacao": rec, "confianca": conf, "texto": texto, "baseada_em": base}


def _propor(db, chave, tipo, titulo, descricao, impacto, esforco=2, risco=1):
    if db.execute("SELECT 1 FROM ia_propostas WHERE origem_chave=?", [chave]).fetchone():
        return False
    db.execute("INSERT INTO ia_propostas (origem_chave, tipo, titulo, descricao, impacto, esforco, risco, prioridade) VALUES (?,?,?,?,?,?,?,?)",
               [chave, tipo, titulo[:200], descricao[:600], impacto, esforco, risco, _prioridade(impacto, esforco, risco)])
    return True


def _upsert_erro(db, tipo, texto):
    chave = assistente._norm(texto)
    if not chave:
        return
    db.execute("""INSERT INTO ia_erros (tipo, chave, texto, vezes) VALUES (?,?,?,1)
                  ON CONFLICT(tipo, chave) DO UPDATE SET vezes=vezes+1, ultima_em=datetime('now')""", [tipo, chave, texto[:300]])


def metricas_ciclo(db):
    m = assistente.metricas(db)
    return {k: m[k] for k in ("perguntas", "pct_entendidas", "pct_uteis", "regras_aprovadas", "regras_pendentes")}


def rodar_ciclo(db, origem="manual"):
    """Observar → identificar → propor → priorizar → medir → reavaliar. Cada passo isolado: um erro não derruba o ciclo."""
    garantir(db); assistente.garantir_tabelas(db)
    ciclo_id = db.execute("INSERT INTO ia_ciclos (origem) VALUES (?)", [origem]).lastrowid
    db.commit()
    prev = db.execute("SELECT resumo FROM ia_ciclos WHERE status='ok' AND id<? ORDER BY id DESC LIMIT 1", [ciclo_id]).fetchone()
    try:
        desde_id = json.loads(prev["resumo"]).get("ultima_pergunta_id", 0) if prev and prev["resumo"] else 0
    except Exception:
        desde_id = 0
    r = {"ultima_pergunta_id": desde_id, "novas_perguntas": 0, "erros_anotados": 0, "propostas_novas": 0, "reabertas": 0, "resolvidas": 0, "falhas": []}

    def passo(nome, fn):
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - registrar e seguir
            r["falhas"].append(f"{nome}: {e}")

    def observar_e_identificar():
        qs = db.execute("SELECT id, texto, entendeu, util FROM ia_perguntas WHERE id > ? ORDER BY id", [desde_id]).fetchall()
        r["ultima_pergunta_id"] = qs[-1]["id"] if qs else desde_id
        r["novas_perguntas"] = len(qs)
        for q in qs:
            if q["entendeu"] == 0:
                _upsert_erro(db, "nao_entendida", q["texto"]); r["erros_anotados"] += 1
            elif q["util"] == 0:
                _upsert_erro(db, "nao_ajudou", q["texto"]); r["erros_anotados"] += 1

    def propor():
        for e in db.execute("SELECT * FROM ia_erros WHERE vezes>=2").fetchall():
            chave = f"erro:{e['tipo']}:{e['chave']}"
            if e["tipo"] == "nao_entendida":
                ok = _propor(db, chave, "regra", f"Ensinar a Morgana: “{e['texto']}”",
                             f"Perguntada {e['vezes']} vezes sem resposta. Um gerente pode cadastrar a resposta certa em Sugerir a resposta certa.",
                             impacto=min(5, e["vezes"]))
            else:
                ok = _propor(db, chave, "revisao", f"Revisar resposta para: “{e['texto']}”",
                             f"Marcada como não ajudou {e['vezes']} vezes. Conferir se a resposta está correta.",
                             impacto=min(5, e["vezes"]), esforco=2, risco=2)
            r["propostas_novas"] += 1 if ok else 0
        for y in db.execute("SELECT chave, original, escolhido, vezes FROM ia_sinonimos WHERE status='pendente' AND vezes>=2").fetchall():
            ok = _propor(db, f"sin:{y['chave']}:{y['escolhido']}", "sinonimo", f"Tratar “{y['original']}” como “{y['escolhido']}”",
                         f"{y['vezes']} pessoas escolheram essa equivalência depois de a Morgana não entender. Aprovando, ela passa a responder assim.",
                         impacto=min(5, y["vezes"]), esforco=1, risco=1)
            r["propostas_novas"] += 1 if ok else 0
        for s in db.execute("SELECT id, texto FROM ia_retornos WHERE tipo='sugestao' AND status='novo'").fetchall():
            ok = _propor(db, f"retorno:{s['id']}", "sugestao_usuario", f"Sugestão de usuário: {s['texto'][:80]}", s["texto"], impacto=2, esforco=3)
            r["propostas_novas"] += 1 if ok else 0
        for a in db.execute("""SELECT chave, MAX(titulo) titulo, COUNT(*) n FROM ia_avisos_feedback WHERE util=0
                               GROUP BY chave HAVING n>=3""").fetchall():
            ok = _propor(db, f"aviso:{a['chave']}", "aviso_ruido", f"Aviso ignorado {a['n']} vezes: {a['titulo']}",
                         "Os usuários marcam este aviso como ignorar. Rever o critério ou o nível dele.", impacto=2, esforco=1, risco=1)
            r["propostas_novas"] += 1 if ok else 0

    def priorizar():
        perfil = perfil_decisoes(db)
        for p in db.execute("SELECT id, tipo, impacto, esforco, risco FROM ia_propostas WHERE estado IN ('nova','reaberta')").fetchall():
            db.execute("UPDATE ia_propostas SET prioridade=? WHERE id=?",
                       [_prioridade(p["impacto"], p["esforco"], p["risco"]) + _ajuste(perfil, p["tipo"]), p["id"]])

    def reavaliar():
        for p in db.execute("SELECT * FROM ia_propostas WHERE estado='aprovada' AND tipo IN ('regra','revisao') AND decidida_em IS NOT NULL").fetchall():
            if db.execute("SELECT julianday('now') - julianday(?)", [p["decidida_em"]]).fetchone()[0] < 1:
                continue
            tipo = "nao_entendida" if p["tipo"] == "regra" else "nao_ajudou"
            chave = p["origem_chave"].split(":", 2)[-1]
            e = db.execute("SELECT texto FROM ia_erros WHERE tipo=? AND chave=? AND ultima_em > ?", [tipo, chave, p["decidida_em"]]).fetchone()
            if e:
                db.execute("UPDATE ia_propostas SET estado='reaberta' WHERE id=?", [p["id"]]); r["reabertas"] += 1
            else:
                db.execute("UPDATE ia_propostas SET estado='resolvida' WHERE id=?", [p["id"]]); r["resolvidas"] += 1

    passo("observar/identificar", observar_e_identificar)
    passo("propor", propor)
    def samsung():
        import biblioteca
        r["propostas_novas"] += biblioteca.propor_conferencias(db, lambda *a, **k: _propor(db, *a, **k))
    passo("samsung", samsung)
    passo("priorizar", priorizar)
    passo("reavaliar", reavaliar)
    atual = {}
    passo("medir", lambda: atual.update(metricas_ciclo(db)))
    ant = db.execute("SELECT resumo FROM ia_ciclos WHERE status='ok' AND id<? ORDER BY id DESC LIMIT 1", [ciclo_id]).fetchone()
    try:
        ant_m = json.loads(ant["resumo"]).get("metricas", {}) if ant and ant["resumo"] else {}
    except Exception:
        ant_m = {}
    r["metricas"], r["metricas_anterior"] = atual, ant_m
    status = "falhou" if r["falhas"] and not atual else "ok"
    db.execute("UPDATE ia_ciclos SET fim=datetime('now'), status=?, resumo=?, erro=? WHERE id=?",
               [status, json.dumps(r, ensure_ascii=False), "; ".join(r["falhas"])[:500] or None, ciclo_id])
    db.commit()
    r["ciclo_id"], r["status"] = ciclo_id, status
    return r


def horas_desde_ultimo(db):
    row = db.execute("SELECT (julianday('now') - julianday(fim)) * 24 h FROM ia_ciclos WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
    return None if not row or row["h"] is None else round(row["h"], 1)


def rodar_se_atrasado(db, horas=20):
    """Garante continuidade mesmo sem tarefa agendada: roda ao abrir o painel se passou muito tempo."""
    garantir(db)
    h = horas_desde_ultimo(db)
    if h is None or h >= horas:
        return rodar_ciclo(db, origem="automatico")
    return None


def decidir_proposta(db, pid, acao, admin_id, resposta=None):
    p = db.execute("SELECT * FROM ia_propostas WHERE id=?", [pid]).fetchone()
    if not p:
        return None
    if acao == "ensinar":
        if p["tipo"] != "regra":
            return None
        e = db.execute("SELECT texto FROM ia_erros WHERE tipo='nao_entendida' AND chave=?", [p["origem_chave"].split(":", 2)[-1]]).fetchone()
        rid = assistente.propor_regra(db, admin_id, e["texto"] if e else p["titulo"], resposta)
        if not rid:
            return None
        assistente.decidir_regra(db, rid, "aprovar", admin_id)
        acao_final, desc = "aprovada", f"Regra ensinada pela proposta: {p['titulo']}"
    else:
        acao_final = {"aprovar": "aprovada", "recusar": "recusada"}.get(acao)
        if not acao_final:
            return None
        desc = f"Proposta {acao_final}: {p['titulo']}"
        if p["tipo"] == "sinonimo":
            _, chave, escolhido = p["origem_chave"].split(":", 2)
            db.execute("UPDATE ia_sinonimos SET status=? WHERE chave=? AND escolhido=?",
                       ["aprovado" if acao_final == "aprovada" else "recusado", chave, escolhido])
    db.execute("UPDATE ia_propostas SET estado=?, decidida_por=?, decidida_em=datetime('now') WHERE id=?", [acao_final, admin_id, pid])
    db.execute("INSERT INTO ia_alteracoes (proposta_id, descricao, por) VALUES (?,?,?)", [pid, desc, admin_id])
    return acao_final


def painel(db):
    garantir(db)
    h = horas_desde_ultimo(db)
    ciclos = []
    for c in db.execute("SELECT id, inicio, fim, status, origem, resumo, erro FROM ia_ciclos ORDER BY id DESC LIMIT 7").fetchall():
        try:
            res = json.loads(c["resumo"]) if c["resumo"] else {}
        except Exception:
            res = {}
        ciclos.append({"id": c["id"], "inicio": c["inicio"], "status": c["status"], "origem": c["origem"],
                       "erro": c["erro"], "propostas_novas": res.get("propostas_novas"), "novas_perguntas": res.get("novas_perguntas")})
    perfil = perfil_decisoes(db)
    props = [dict(x) for x in db.execute("""SELECT id, tipo, titulo, descricao, impacto, esforco, risco, prioridade, estado FROM ia_propostas
        WHERE estado IN ('nova','reaberta') ORDER BY prioridade DESC, id LIMIT 20""").fetchall()]
    for x in props:
        x["opiniao"] = opiniao(x, perfil)
    cont = {k: db.execute("SELECT COUNT(*) FROM ia_propostas WHERE estado=?", [k]).fetchone()[0] for k in ("aprovada", "recusada", "resolvida")}
    m = metricas_ciclo(db)
    ult = db.execute("SELECT resumo FROM ia_ciclos WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
    try:
        anterior = (json.loads(ult["resumo"]).get("metricas_anterior") or {}) if ult and ult["resumo"] else {}
    except Exception:
        anterior = {}
    return {"horas_desde_ultimo_ciclo": h, "atrasado": h is None or h > HORAS_ALERTA, "metricas": m, "metricas_anterior": anterior,
            "ciclos": ciclos, "propostas": props, "perfil_decisoes": perfil, "contagem": cont,
            "permissoes": [dict(x) for x in db.execute("SELECT acao, nivel, descricao FROM ia_permissoes ORDER BY nivel, acao").fetchall()]}


# ───────────── Cérebro externo (Claude lê os dados e PROPÕE; nada vale sem aprovação) ─────────────
MAX_ITENS_CEREBRO = 10


def dados_para_cerebro(db):
    """O que o cérebro precisa ler para sugerir melhorias. Só dados de aprendizado, sem dados de clientes."""
    garantir(db); assistente.garantir_tabelas(db)
    f = lambda sql, a=(): [dict(r) for r in db.execute(sql, a).fetchall()]
    return {
        "nao_entendidas": f("SELECT texto, vezes, ultima_em FROM ia_erros WHERE tipo='nao_entendida' ORDER BY vezes DESC, ultima_em DESC LIMIT 30"),
        "nao_ajudaram": f("SELECT texto, vezes FROM ia_erros WHERE tipo='nao_ajudou' ORDER BY vezes DESC LIMIT 20"),
        "sugestoes_usuarios": f("SELECT tipo, texto FROM ia_retornos ORDER BY id DESC LIMIT 30"),
        "regras_aprovadas": f("SELECT pergunta, resposta FROM ia_regras WHERE status='aprovada' LIMIT 100"),
        "regras_pendentes": f("SELECT pergunta FROM ia_regras WHERE status='pendente' LIMIT 100"),
        "sinonimos": f("SELECT original, escolhido, status, vezes FROM ia_sinonimos ORDER BY id DESC LIMIT 50"),
        "perguntas_deixadas": f("SELECT id, texto FROM ia_deixadas WHERE status='aguardando' ORDER BY id LIMIT 10"),
        "propostas_abertas": f("SELECT tipo, titulo, estado FROM ia_propostas WHERE estado IN ('nova','reaberta') LIMIT 50"),
        "perfil_decisoes": perfil_decisoes(db),
        "exemplos_de_perguntas_que_ela_sabe": assistente.SUGESTOES,
    }


def receber_do_cerebro(db, itens):
    """Itens do cérebro entram SEMPRE como pendentes: regra → fila de regras; sinônimo → fila de sinônimos; ideia → proposta."""
    garantir(db); assistente.garantir_tabelas(db)
    res = {"regras": 0, "sinonimos": 0, "ideias": 0, "respostas": 0, "ignorados": 0}
    for it in (itens or [])[:MAX_ITENS_CEREBRO]:
        t = (it or {}).get("tipo")
        if t == "regra":
            ja = db.execute("SELECT 1 FROM ia_regras WHERE pergunta_norm=? AND status IN ('pendente','aprovada')", [assistente._norm(it.get("pergunta") or "")]).fetchone()
            rid = None if ja else assistente.propor_regra(db, None, it.get("pergunta"), it.get("resposta"))
            res["regras" if rid else "ignorados"] += 1
        elif t == "sinonimo":
            ch, esc_ = assistente._norm(it.get("original") or ""), (it.get("escolhido") or "").strip()[:300]
            if len(ch) < 3 or not esc_ or ch == assistente._norm(esc_):
                res["ignorados"] += 1; continue
            db.execute("""INSERT INTO ia_sinonimos (chave, original, escolhido, vezes) VALUES (?,?,?,2)
                          ON CONFLICT(chave, escolhido) DO NOTHING""", [ch, (it.get("original") or "")[:300], esc_])
            res["sinonimos"] += 1
        elif t == "ideia":
            titulo = (it.get("titulo") or "").strip()
            ok = len(titulo) >= 5 and _propor(db, f"cerebro:{assistente._norm(titulo)[:80]}", "ideia", titulo, it.get("descricao") or "",
                                              impacto=max(1, min(5, int(it.get("impacto") or 2))), esforco=max(1, min(3, int(it.get("esforco") or 2))),
                                              risco=max(1, min(3, int(it.get("risco") or 1))))
            res["ideias" if ok else "ignorados"] += 1
        elif t == "resposta":
            # resposta a uma pergunta deixada: vai só para quem perguntou (não vira regra); sem resposta segura = "sem_resposta"
            try:
                did = int(it.get("id"))
            except (TypeError, ValueError):
                res["ignorados"] += 1; continue
            texto = (it.get("resposta") or "").strip()[:1200]
            fonte = (it.get("fonte") or "").strip()[:300] or None
            ok = it.get("ok") is not False and len(texto) >= 5
            cur = db.execute("""UPDATE ia_deixadas SET status=?, resposta=?, fonte=?, respondida_em=datetime('now'), visto=0
                                WHERE id=? AND status='aguardando'""",
                             ["respondida" if ok else "sem_resposta", texto or None, fonte, did])
            res["respostas" if cur.rowcount else "ignorados"] += 1
        else:
            res["ignorados"] += 1
    db.execute("INSERT INTO ia_alteracoes (descricao) VALUES (?)", [f"Cérebro externo enviou: {res}"])
    return res
