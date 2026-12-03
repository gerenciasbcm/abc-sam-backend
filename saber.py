"""A Morgana aprende a ser a melhor funcionária: guarda como cada tipo de OS costuma se resolver (playbooks),
acompanha se suas cobranças destravam as OS e faz perguntas ao gerente sobre o que ela ainda não sabe.
As respostas do gerente viram conhecimento permanente."""
import datetime as dt
import re
import assistente
import cerebro
import previsao

DDL = """
CREATE TABLE IF NOT EXISTS ia_duvidas (id INTEGER PRIMARY KEY AUTOINCREMENT, chave TEXT UNIQUE, origem TEXT, pergunta TEXT, frase TEXT,
  status TEXT DEFAULT 'pendente', resposta TEXT, criada_em TEXT DEFAULT (datetime('now','-3 hours')), respondida_em TEXT);
CREATE TABLE IF NOT EXISTS ia_acompanha (id INTEGER PRIMARY KEY AUTOINCREMENT, so_nro TEXT, status_ini TEXT, dias INTEGER, criada TEXT, verificar_em TEXT, resultado TEXT);
"""
PADRAO_PASSO = cerebro.proximo_passo("zzz", "", "", "")
MAX_PENDENTES, MAX_NOVAS_DIA = 3, 2


def garantir(db):
    db.executescript(DDL)


def _d(s):
    return dt.date.fromisoformat(s[:10])


def _med(v):
    v = sorted(v)
    return v[len(v) // 2] if v else None


# ── Playbooks: como costumamos resolver ─────────────────────────────────────
def playbook(db, trecho, mostrar_nomes=False):
    t = f"%{trecho.strip()}%"
    fech = db.execute("""SELECT o.so_nro, o.modelo, p.concluida_em ini, u.concluida_em fim, w.responsavel_id FROM gspn_os o
        LEFT JOIN gspn_execucoes p ON p.id=o.primeira_execucao LEFT JOIN gspn_execucoes u ON u.id=o.ultima_execucao
        LEFT JOIN gspn_trabalho w ON w.so_nro=o.so_nro WHERE o.ativa=0 AND o.modelo LIKE ?""", (t,)).fetchall()
    abertas = db.execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1 AND modelo LIKE ?", (t,)).fetchone()[0]
    if not fech and not abertas:
        return None
    dias, por = [], {}
    for r in fech:
        try:
            d = (_d(r["fim"]) - _d(r["ini"])).days
        except Exception:
            continue
        dias.append(d); por.setdefault(r["responsavel_id"], []).append(d)
    peca = 0
    if fech:
        ids = [r["so_nro"] for r in fech]
        ph = ",".join("?" * len(ids))
        peca = db.execute(f"SELECT COUNT(DISTINCT so_nro) FROM gspn_os_hist WHERE so_nro IN ({ph}) AND lower(status) LIKE '%pe_a%'", ids).fetchone()[0]
    rapido = None
    cand = [(uid, _med(v), len(v)) for uid, v in por.items() if uid and len(v) >= 3]
    if cand:
        uid, m, n = min(cand, key=lambda x: x[1])
        nome = db.execute("SELECT nome FROM usuarios WHERE id=?", (uid,)).fetchone()
        rapido = {"nome": nome["nome"].split()[0] if nome else "?", "mediana": m, "n": n}
    return {"encerradas": len(fech), "abertas": abertas, "mediana_dias": _med(dias), "pct_peca": round(100 * peca / len(fech)) if fech else None,
            "mais_rapido": rapido if mostrar_nomes else None}


def responder_playbook(db, texto, perfil):
    t = assistente._norm(texto)
    m = re.search(r"(?:como (?:a gente )?(?:costuma|costumamos|se) resolv\w*|como resolver|tempo medio d[aeo]s?|playbook d[aeo]s?|historico d[aeo]s?)\s+(?:(?:os|ordens?)\s+)?(?:d[aeo]s?\s+)?(?:modelo\s+)?([a-z0-9][a-z0-9\- ]{2,28})\??$", t)
    if not m:
        return None
    alvo = m.group(1).strip()
    pb = playbook(db, alvo, perfil == "admin")
    if not pb:
        return {"ok": True, "resposta": f"Ainda não tenho OS do modelo \"{alvo.upper()}\" para comparar. Se você me contar como se resolve, eu guardo (ensine: pergunta = resposta)."}
    ls = [f"Modelo {alvo.upper()}: {pb['encerradas']} OS já encerradas e {pb['abertas']} abertas agora."]
    if pb["mediana_dias"] is not None:
        ls.append(f"Costumam levar cerca de {pb['mediana_dias']} dia(s) entre a primeira e a última leitura.")
    if pb["pct_peca"]:
        ls.append(f"{pb['pct_peca']}% passaram por espera de peça: vale conferir o estoque antes de abrir a OS.")
    if pb["mais_rapido"]:
        r = pb["mais_rapido"]
        ls.append(f"Quem resolve mais rápido: {r['nome']} (mediana de {r['mediana']} dia(s) em {r['n']} OS).")
    return {"ok": True, "resposta": " ".join(ls)}


# ── Acompanhamento: a OS parada destravou depois da minha cobrança? ─────────
def acompanhar(db, hoje):
    garantir(db)
    for r in db.execute("SELECT id, so_nro, status_ini FROM ia_acompanha WHERE resultado IS NULL AND verificar_em<=?", (hoje,)).fetchall():
        o = db.execute("SELECT ativa, status FROM gspn_os WHERE so_nro=?", (r["so_nro"],)).fetchone()
        res = "destravou" if (not o or not o["ativa"] or o["status"] != r["status_ini"]) else "continua"
        db.execute("UPDATE ia_acompanha SET resultado=? WHERE id=?", (res, r["id"]))
    rec = (_d(hoje) - dt.timedelta(days=7)).isoformat()
    for e in previsao.estagnadas(db, hoje, None, 200):
        if db.execute("SELECT 1 FROM ia_acompanha WHERE so_nro=? AND criada>=?", (e["so_nro"], rec)).fetchone():
            continue
        db.execute("INSERT INTO ia_acompanha (so_nro, status_ini, dias, criada, verificar_em) VALUES (?,?,?,?,?)",
                   (e["so_nro"], e["status"], e["dias"], hoje, (_d(hoje) + dt.timedelta(days=3)).isoformat()))


def taxa_destrave(db):
    rows = db.execute("SELECT status_ini, COUNT(*) n, SUM(resultado='destravou') ok FROM ia_acompanha WHERE resultado IS NOT NULL GROUP BY status_ini HAVING n>=3 ORDER BY n DESC LIMIT 6").fetchall()
    return [{"status": r["status_ini"], "n": r["n"], "pct": round(100 * (r["ok"] or 0) / r["n"])} for r in rows]


# ── Dúvidas: ela pergunta o que quer aprender ───────────────────────────────
def _candidatas(db, hoje):
    c = []
    try:
        for e in db.execute("SELECT texto, vezes FROM ia_erros WHERE tipo='nao_entendida' AND vezes>=2 ORDER BY vezes DESC LIMIT 3"):
            c.append(("nent:" + assistente._norm(e["texto"])[:60], "equipe", f"A equipe perguntou \"{e['texto'][:120]}\" {e['vezes']} vezes e eu não soube responder. Qual é a resposta certa?", e["texto"][:200]))
    except Exception:
        pass
    for r in db.execute("SELECT status, COUNT(*) n FROM gspn_os WHERE ativa=1 AND status IS NOT NULL AND status<>'' GROUP BY status HAVING n>=3 ORDER BY n DESC LIMIT 8"):
        if cerebro.proximo_passo(r["status"], "", "", "") == PADRAO_PASSO:
            c.append(("st:" + assistente._norm(r["status"]), "status", f"Tenho {r['n']} OS no status \"{r['status']}\" e não sei o que o responsável deve fazer. Qual é o próximo passo certo?",
                      f"o que fazer quando a os esta em {r['status']}"))
    try:
        pad, _g = previsao.padroes(db, hoje)
        for p in pad[:1]:
            c.append(("mod:" + assistente._norm(p["modelo"]), "modelo", f"{p['vencidas']} de {p['n']} OS do modelo {p['modelo']} estão vencidas. Por que esse modelo atrasa tanto: peça, falta de treino ou outro motivo?",
                      f"por que o modelo {p['modelo']} atrasa"))
        for x in previsao.carga(db, hoje):
            if x["vencidas"] >= 10 and x["abertas"] >= 15:
                c.append(("pes:" + str(x["id"]), "pessoa", f"{x['nome'].split()[0]} tem {x['abertas']} OS e {x['vencidas']} vencidas. É carga demais, falta de treino ou há outro motivo que eu deveria saber?", None))
                break
    except Exception:
        pass
    return c


def gerar_duvidas(db, hoje):
    garantir(db)
    pend = db.execute("SELECT COUNT(*) FROM ia_duvidas WHERE status='pendente'").fetchone()[0]
    hoje_n = db.execute("SELECT COUNT(*) FROM ia_duvidas WHERE date(criada_em)=?", (hoje,)).fetchone()[0]
    novas = 0
    for chave, origem, perg, frase in _candidatas(db, hoje):
        if pend + novas >= MAX_PENDENTES or hoje_n + novas >= MAX_NOVAS_DIA:
            break
        if db.execute("SELECT 1 FROM ia_duvidas WHERE chave=?", (chave,)).fetchone():
            continue
        db.execute("INSERT INTO ia_duvidas (chave, origem, pergunta, frase) VALUES (?,?,?,?)", (chave, origem, perg, frase))
        novas += 1
    return novas


def listar(db):
    garantir(db)
    return {"pendentes": [dict(r) for r in db.execute("SELECT id, origem, pergunta FROM ia_duvidas WHERE status='pendente' ORDER BY id")],
            "aprendi": db.execute("SELECT COUNT(*) FROM ia_duvidas WHERE status='respondida'").fetchone()[0],
            "destrave": taxa_destrave(db)}


def responder_duvida(db, did, acao, resposta, uid):
    garantir(db)
    r = db.execute("SELECT * FROM ia_duvidas WHERE id=? AND status='pendente'", (did,)).fetchone()
    if not r:
        return False
    if acao == "dispensar":
        db.execute("UPDATE ia_duvidas SET status='dispensada', respondida_em=datetime('now','-3 hours') WHERE id=?", (did,))
        return True
    resposta = (resposta or "").strip()[:700]
    if acao != "responder" or len(resposta) < 3:
        return False
    db.execute("UPDATE ia_duvidas SET status='respondida', resposta=?, respondida_em=datetime('now','-3 hours') WHERE id=?", (resposta, did))
    if r["frase"]:   # vira regra aprovada: a gerente é quem está ensinando
        rid = assistente.propor_regra(db, uid, r["frase"], resposta)
        if rid:
            assistente.decidir_regra(db, rid, "aprovar", uid)
    return True


def rotina(db, hoje):
    garantir(db)
    acompanhar(db, hoje)
    return gerar_duvidas(db, hoje)
