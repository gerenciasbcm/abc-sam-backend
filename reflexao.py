"""Iniciativa da Morgana: depois de cada leitura ela mede a loja, compara com as metas do gerente, levanta hipóteses,
sugere uma ação, confere dias depois se funcionou e passa a repetir só o que dá resultado. Ela só sugere e pergunta;
nunca mexe sozinha em OS, dinheiro ou pessoas."""
import datetime as dt
import previsao
import assistente

DDL = """
CREATE TABLE IF NOT EXISTS ia_metricas (data TEXT, chave TEXT, valor INTEGER, PRIMARY KEY (data, chave));
CREATE TABLE IF NOT EXISTS ia_metas (chave TEXT PRIMARY KEY, alvo INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS ia_reflexoes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, tipo TEXT, titulo TEXT, observacao TEXT, hipotese TEXT, sugestao TEXT,
  metrica TEXT, antes INTEGER, depois INTEGER, verificar_em TEXT, status TEXT DEFAULT 'nova', resultado TEXT, resposta TEXT, ia INTEGER DEFAULT 0);
"""
NOMES = {"sem_resp": "OS sem responsável", "vencidas": "OS vencidas", "paradas": "OS paradas", "sobrecarga": "Pessoas sobrecarregadas"}
PADRAO = {"sem_resp": 0, "vencidas": 20, "paradas": 0, "sobrecarga": 0}


def garantir(db):
    db.executescript(DDL)
    for k, v in PADRAO.items():
        db.execute("INSERT OR IGNORE INTO ia_metas (chave, alvo) VALUES (?,?)", (k, v))


def _d(s):
    return dt.date.fromisoformat(s)


def medir(db, hoje):
    q = lambda sql, *a: db.execute(sql, a).fetchone()[0] or 0
    m = {"vencidas": q("SELECT COUNT(*) FROM gspn_os WHERE ativa=1 AND app_data IS NOT NULL AND app_data < ?", hoje),
         "sem_resp": q("SELECT COUNT(*) FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro WHERE o.ativa=1 AND t.responsavel_id IS NULL")}
    try:
        m["paradas"] = len(previsao.estagnadas(db, hoje, None, 500))
    except Exception:
        m["paradas"] = 0
    try:
        m["sobrecarga"] = sum(1 for x in previsao.carga(db, hoje) if x["sobrecarregado"])
    except Exception:
        m["sobrecarga"] = 0
    return m


def _snapshot(db, hoje):
    m = medir(db, hoje)
    for k, v in m.items():
        db.execute("INSERT OR REPLACE INTO ia_metricas (data, chave, valor) VALUES (?,?,?)", (hoje, k, v))
    return m


def eficacia(db, tipo):
    r = db.execute("SELECT SUM(resultado='melhorou') ok, COUNT(*) n FROM ia_reflexoes WHERE tipo=? AND status='aceita' AND resultado IS NOT NULL", (tipo,)).fetchone()
    return (r["ok"] or 0, r["n"] or 0)


def _recente(db, tipo, hoje, dias):
    de = (_d(hoje) - dt.timedelta(days=dias)).isoformat()
    return db.execute("SELECT 1 FROM ia_reflexoes WHERE tipo=? AND data>=?", (tipo, de)).fetchone() is not None


def _frase_eficacia(db, tipo):
    ok, n = eficacia(db, tipo)
    return f" Das {n} vezes que você aceitou isso, melhorou {ok}." if n else ""


def _candidatas(db, hoje, m):
    metas = {r["chave"]: r["alvo"] for r in db.execute("SELECT chave, alvo FROM ia_metas")}
    c = []
    try:
        eq = previsao.carga(db, hoje)
    except Exception:
        eq = []
    if m["sem_resp"] > metas.get("sem_resp", 0):
        c.append(dict(tipo="sem_resp", metrica="sem_resp", titulo=f"{m['sem_resp']} OS sem responsável",
                      observacao=f"Meta é {metas.get('sem_resp', 0)} e hoje há {m['sem_resp']} OS sem dono.",
                      hipotese="OS sem dono ninguém cobra: ficam paradas e viram vencidas. Provável que o rodízio não cobre algum setor ou tipo de OS.",
                      sugestao="Rodar a distribuição na tela de OS e conferir quem está fora do rodízio."))
    try:
        am = previsao.vao_vencer(db, hoje, None, 1)
        if len(am) >= 3:
            por = {}
            for o in am:
                por[o["responsavel_id"]] = por.get(o["responsavel_id"], 0) + 1
            nomes = {x["id"]: x["nome"].split()[0] for x in eq}
            top = max(por.items(), key=lambda kv: kv[1])
            quem = nomes.get(top[0], "sem responsável")
            c.append(dict(tipo="amanha", metrica="vencidas", titulo=f"{len(am)} OS vencem até amanhã",
                          observacao=f"{len(am)} OS passam do prazo até amanhã; a maior parte está com {quem} ({top[1]}).",
                          hipotese="Se ninguém agir hoje, elas entram na conta das vencidas.",
                          sugestao="Pedir prioridade para essas OS hoje, começando por " + quem + "."))
    except Exception:
        pass
    sobre = [x for x in eq if x["sobrecarregado"]]
    livres = [x for x in eq if x["livre"]]
    if sobre and metas.get("sobrecarga", 0) < len(sobre):
        a = sobre[0]
        dest = f" para {livres[0]['nome'].split()[0]}, que está com poucas" if livres else ""
        c.append(dict(tipo="sobrecarga", metrica="vencidas", titulo=f"{a['nome'].split()[0]} está sobrecarregado(a)",
                      observacao=f"{a['nome'].split()[0]} tem {a['abertas']} OS abertas e {a['vencidas']} vencidas.",
                      hipotese="Quando uma pessoa acumula vencidas, o resto da fila dela também atrasa.",
                      sugestao=f"Passar parte das OS dela{dest}."))
    if m["vencidas"] > metas.get("vencidas", 20):
        ant = db.execute("SELECT valor FROM ia_metricas WHERE chave='vencidas' AND data<? ORDER BY data DESC LIMIT 1 OFFSET 2", (hoje,)).fetchone()
        sub = f" Três leituras atrás eram {ant['valor']}." if ant else ""
        c.append(dict(tipo="vencidas", metrica="vencidas", titulo=f"{m['vencidas']} OS vencidas (meta {metas.get('vencidas', 20)})",
                      observacao=f"Hoje há {m['vencidas']} vencidas.{sub}",
                      hipotese="As vencidas costumam se concentrar em poucas pessoas ou em OS aguardando peça.",
                      sugestao="Começar pelas vencidas de garantia (prazo menor) e cobrar peça pendente."))
    if m["paradas"] > metas.get("paradas", 0):
        c.append(dict(tipo="paradas", metrica="paradas", titulo=f"{m['paradas']} OS paradas além do normal",
                      observacao=f"{m['paradas']} OS estão no mesmo status há mais tempo do que o habitual.",
                      hipotese="Provável espera por peça, resposta do cliente ou aprovação que ninguém está cobrando.",
                      sugestao="Abrir a lista de paradas e pedir uma ação por OS hoje."))
    try:
        pad, _g = previsao.padroes(db, hoje)
        if pad:
            p = pad[0]
            c.append(dict(tipo="modelo", metrica="vencidas", titulo=f"Modelo {p['modelo']} atrasa mais",
                          observacao=f"{p['vencidas']} de {p['n']} OS desse modelo estão vencidas ({round(p['taxa'] * 100)}%).",
                          hipotese="Pode faltar peça ou procedimento padrão para esse modelo.",
                          sugestao="Verificar estoque de peças desse modelo e combinar um responsável fixo."))
    except Exception:
        pass
    return c


# ---------- O que a Samsung define (ESI/IT da Biblioteca) x o que o painel faz ----------
SABE_DO_PAINEL = [
    (r"garantia|\bLP\b|\bEXLTP\b", 3, "Hoje o painel trata garantia (LP) com limite de 3 dias: urgente no dia 2 e prioridade máxima no dia 3."),
    (r"or[cç]amento|aprova[cç]", 7, "Hoje o painel dá 7 dias para o cliente aprovar o orçamento (OW)."),
]


def _samsung(db, hoje, limite=4):
    """Lê as regras dos informativos oficiais e sugere conferir o painel. Só sugere: nada muda sem o gerente."""
    import re
    try:
        import biblioteca
        regras = biblioteca.regras_samsung(db)
    except Exception:
        return []
    cand = []
    for d in regras:
        rot = f"{d['tipo']} {d['codigo']}" + (f" v{d['versao']}" if d.get("versao") else "")
        for fr in d["regras"]:
            titulo = f"Samsung ({rot}): {fr[:90]}"
            if db.execute("SELECT 1 FROM ia_reflexoes WHERE tipo='samsung' AND titulo=?", (titulo,)).fetchone():
                continue
            dias = [int(x) for x in re.findall(r"(\d+)\s*dias", fr)]
            hint, div = "Ainda não sei se o painel cobra isso; vale conferir.", False
            for pad, dref, txt in SABE_DO_PAINEL:
                if re.search(pad, fr, re.I):
                    hint = txt
                    if dias and dref not in dias:
                        hint += f" O informativo fala em {dias[0]} dias: pode haver diferença."; div = True
                    break
            cand.append((2 if div else (1 if dias else 0), titulo, fr, hint, rot))
    cand.sort(key=lambda x: -x[0])
    novas = []
    for _, titulo, fr, hint, rot in cand[:limite]:
        cur = db.execute("INSERT INTO ia_reflexoes (data, tipo, titulo, observacao, hipotese, sugestao) VALUES (?,?,?,?,?,?)",
                         (hoje, "samsung", titulo, f"O informativo {rot} define: “{fr}”", "Minha leitura: " + hint,
                          "Conferir se o painel segue isso. Se não seguir, me diga o que ajustar. O que a Samsung define é inegociável."))
        novas.append(cur.lastrowid)
    return novas


def refletir(db, hoje):
    garantir(db)
    m = _snapshot(db, hoje)
    novas = []
    for x in _candidatas(db, hoje, m):
        if _recente(db, x["tipo"], hoje, 3):
            continue
        try:
            import iniciativa
            sit = iniciativa.situacao_tipo(db, x["tipo"])
        except Exception:
            sit = "normal"
        if sit == "parei":
            continue   # o gerente costuma descartar este tipo
        if sit == "prioridade":
            x["titulo"] = "Prioridade: " + x["titulo"]
        ok, n = eficacia(db, x["tipo"])
        ultimas = db.execute("SELECT resultado FROM ia_reflexoes WHERE tipo=? AND status='aceita' AND resultado IS NOT NULL ORDER BY id DESC LIMIT 2", (x["tipo"],)).fetchall()
        if len(ultimas) == 2 and all(u["resultado"] != "melhorou" for u in ultimas):
            if _recente(db, x["tipo"] + "_duvida", hoje, 7):
                continue   # já perguntei: não insisto
            x.update(tipo=x["tipo"] + "_duvida", titulo="Preciso da sua ajuda: " + x["titulo"],
                     sugestao="Sugeri isso duas vezes e não melhorou. O que está impedindo? Responda aqui e eu aprendo.")
        else:
            x["sugestao"] += _frase_eficacia(db, x["tipo"])
        cur = db.execute("INSERT INTO ia_reflexoes (data, tipo, titulo, observacao, hipotese, sugestao, metrica, antes, verificar_em) VALUES (?,?,?,?,?,?,?,?,?)",
                         (hoje, x["tipo"], x["titulo"], x["observacao"], x["hipotese"], x["sugestao"], x["metrica"], m.get(x["metrica"]),
                          (_d(hoje) + dt.timedelta(days=3)).isoformat()))
        novas.append(cur.lastrowid)
    try:
        novas += _samsung(db, hoje)
    except Exception:
        pass
    try:   # uma análise a mais, com IA gratuita, só se estiver ligada (1 chamada por dia)
        import llm
        if novas and not _recente(db, "analise_ia", hoje, 0):
            txt, _ = llm.perguntar(db, "Com base nos números do contexto, dê 1 hipótese e 1 ação prática para a loja hoje, em até 3 frases.", "admin", hoje)
            if txt:
                cur = db.execute("INSERT INTO ia_reflexoes (data, tipo, titulo, observacao, hipotese, sugestao, status, ia) VALUES (?,?,?,?,?,?,?,1)",
                                 (hoje, "analise_ia", "Minha análise do dia (com IA)", txt, "", "", "info"))
                novas.append(cur.lastrowid)
    except Exception:
        pass
    return novas


def verificar(db, hoje):
    garantir(db)
    m = medir(db, hoje)
    n = 0
    for r in db.execute("SELECT id, metrica, antes FROM ia_reflexoes WHERE resultado IS NULL AND metrica IS NOT NULL AND status IN ('aceita') AND verificar_em<=?", (hoje,)).fetchall():
        agora = m.get(r["metrica"])
        if agora is None or r["antes"] is None:
            continue
        res = "melhorou" if agora < r["antes"] else ("piorou" if agora > r["antes"] else "igual")
        db.execute("UPDATE ia_reflexoes SET depois=?, resultado=? WHERE id=?", (agora, res, r["id"])); n += 1
    return n


def rotina(db, hoje):
    garantir(db)
    verificar(db, hoje)
    novas = refletir(db, hoje)
    try:
        import saber
        saber.rotina(db, hoje)
    except Exception:
        pass
    try:
        import iniciativa
        iniciativa.garantir(db); iniciativa.snapshot(db, hoje); iniciativa.semanal_automatico(db, hoje)
    except Exception:
        pass
    return novas


def painel(db, hoje):
    garantir(db)
    m = medir(db, hoje)
    metas = [{"chave": r["chave"], "nome": NOMES.get(r["chave"], r["chave"]), "alvo": r["alvo"], "atual": m.get(r["chave"], 0)}
             for r in db.execute("SELECT chave, alvo FROM ia_metas ORDER BY chave")]
    de7 = (_d(hoje) - dt.timedelta(days=7)).isoformat()   # só o que ainda pede algo: respondidas, descartadas e já conferidas saem da tela
    ref = [dict(r) for r in db.execute("""SELECT * FROM ia_reflexoes WHERE status='nova' OR (status='aceita' AND resultado IS NULL)
        OR (status='info' AND data>=?) ORDER BY id DESC LIMIT 12""", (de7,))]
    try:
        import iniciativa
        extra = iniciativa.painel_extra(db, hoje)
    except Exception:
        extra = {}
    return {"metas": metas, "reflexoes": ref, "iniciativa": extra}


def decidir(db, rid, acao, resposta=None, uid=None):
    r = db.execute("SELECT * FROM ia_reflexoes WHERE id=?", (rid,)).fetchone()
    if not r:
        return False
    if acao == "aceitar":
        db.execute("UPDATE ia_reflexoes SET status=? WHERE id=?", ("feita" if r["tipo"] == "samsung" else "aceita", rid))
    elif acao == "descartar":
        db.execute("UPDATE ia_reflexoes SET status='descartada' WHERE id=?", (rid,))
    elif acao == "responder" and (resposta or "").strip():
        db.execute("UPDATE ia_reflexoes SET status='respondida', resposta=? WHERE id=?", (resposta.strip()[:500], rid))
        assistente.propor_regra(db, uid, r["titulo"].replace("Preciso da sua ajuda: ", "Por que não melhora: "), resposta.strip())
    else:
        return False
    return True


def definir_meta(db, chave, alvo):
    garantir(db)
    if chave not in PADRAO:
        return False
    db.execute("INSERT OR REPLACE INTO ia_metas (chave, alvo) VALUES (?,?)", (chave, max(0, min(int(alvo), 9999))))
    return True


def responder(db, texto, hoje):
    """Pergunta do gerente: 'o que você percebeu / pensou hoje?'"""
    t = assistente._norm(texto)
    if not any(k in t for k in ("o que voce pensou", "o que voce percebeu", "suas reflexoes", "sua reflexao", "como estao as metas", "o que voce acha da loja", "o que voce sugere", "resumo da semana", "resumo semanal")):
        return None
    if "semana" in t or "semanal" in t:
        import iniciativa
        tt, ll = iniciativa.resumo_semanal(db, hoje)
        return {"ok": True, "resposta": tt + "\n" + "\n".join("• " + x for x in ll)}
    p = painel(db, hoje)
    if not [x for x in p["reflexoes"] if x["status"] in ("nova", "aceita", "info")]:
        refletir(db, hoje); p = painel(db, hoje)
    abertas = [x for x in p["reflexoes"] if x["status"] in ("nova", "info")][:3]
    metas = "; ".join(f"{x['nome']}: {x['atual']} (meta {x['alvo']})" for x in p["metas"])
    if not abertas:
        return {"ok": True, "resposta": f"Hoje não tenho nada novo para sugerir. Metas: {metas}."}
    linhas = [f"• {x['titulo']}: {x['sugestao'] or x['observacao']}" for x in abertas]
    return {"ok": True, "resposta": "Pensei nisso hoje:\n" + "\n".join(linhas) + f"\nMetas: {metas}. Veja os detalhes na página da Morgana."}
