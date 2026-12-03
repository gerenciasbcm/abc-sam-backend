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
CATEGORIAS = {"tecnica": "Técnica", "atendimento": "Atendimento", "pecas": "Peças", "gestao": "Gestão"}
# quem enxerga e responde cada categoria (o gerente enxerga todas)
SETOR_DA_CATEGORIA = {"tecnica": ("inhome", "dtv", "mx"), "atendimento": ("balcao", "administrativo"), "pecas": ("estoque",), "gestao": ()}
KW_PECAS = ("peca", "pecas", "estoque", "codigo", "devolu", "doa", "pedido")
KW_ATEND = ("cliente", "orcamento", "entrega", "retirada", "retirar", "buscar", "busca", "cobrar", "ligar", "prazo", "reparo completo", "produto entregue", "agendad", "atendimento")
SEMENTES = [
    ("seed:cliente_nao_busca", "atendimento", "Quando o aparelho está pronto e o cliente não vem buscar, qual é o procedimento da loja (prazo, quantas tentativas de contato, o que fazer depois)?", "o que fazer quando o cliente nao busca o aparelho pronto"),
    ("seed:orcamento_sem_resposta", "atendimento", "Quando o cliente não responde ao orçamento fora de garantia, como e quando a loja cobra e quando encerra a OS?", "o que fazer quando o cliente nao responde ao orcamento"),
    ("seed:peca_defeito", "pecas", "Quando chega uma peça errada ou com defeito, qual é o passo a passo (conferência, foto, devolução à Samsung, prazo)?", "o que fazer quando a peca chega errada ou com defeito"),
    ("seed:peca_conferencia", "pecas", "Como é feita a conferência de peças recebidas e quem precisa ser avisado quando a peça chega?", "como conferir pecas recebidas"),
    ("seed:reincidencia", "tecnica", "Quando o aparelho volta com o mesmo defeito (reincidência), o que o técnico deve fazer e o que precisa registrar?", "o que fazer quando o aparelho volta com o mesmo defeito"),
    ("seed:sem_defeito", "tecnica", "Quando o técnico não encontra defeito no aparelho, qual é o procedimento correto com o cliente e no GSPN?", "o que fazer quando nao encontra defeito no aparelho"),
]


def garantir(db):
    db.executescript(DDL)
    cols = {r["name"] for r in db.execute("PRAGMA table_info(ia_duvidas)")}
    for c, tp in (("categoria", "TEXT DEFAULT 'tecnica'"), ("respondida_por", "INTEGER"), ("regra_id", "INTEGER")):
        if c not in cols:
            db.execute(f"ALTER TABLE ia_duvidas ADD COLUMN {c} {tp}")


def categoria_de(texto):
    t = assistente._norm(texto)
    if any(k in t for k in KW_PECAS):
        return "pecas"
    if any(k in t for k in KW_ATEND):
        return "atendimento"
    return "tecnica"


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
        for e in db.execute("SELECT texto, vezes FROM ia_erros WHERE tipo='nao_entendida' AND vezes>=2 ORDER BY vezes DESC LIMIT 15"):
            c.append(("nent:" + assistente._norm(e["texto"])[:60], "equipe", f"A equipe perguntou \"{e['texto'][:120]}\" {e['vezes']} vezes e eu não soube responder. Qual é a resposta certa?", e["texto"][:200]))
    except Exception:
        pass
    for r in db.execute("SELECT status, COUNT(*) n FROM gspn_os WHERE ativa=1 AND status IS NOT NULL AND status<>'' GROUP BY status HAVING n>=3 ORDER BY n DESC LIMIT 25"):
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
    c = [(k, o, p, f, categoria_de((f or "") + " " + p) if o in ("equipe", "status") else ("gestao" if o == "pessoa" else "tecnica")) for k, o, p, f in c]
    c += [(k, "semente", p, f, cat) for k, cat, p, f in SEMENTES]
    return c


def gerar_duvidas(db, hoje):
    garantir(db)
    novas = 0   # sem limite: ela pergunta o que quiser aprender; as perguntas ficam até serem respondidas
    for chave, origem, perg, frase, cat in _candidatas(db, hoje):
        if db.execute("SELECT 1 FROM ia_duvidas WHERE chave=?", (chave,)).fetchone():
            continue
        db.execute("INSERT INTO ia_duvidas (chave, origem, pergunta, frase, categoria) VALUES (?,?,?,?,?)", (chave, origem, perg, frase, cat))
        novas += 1
    return novas


def _ha(criada, agora):
    try:
        mins = int((agora - dt.datetime.fromisoformat(criada.replace(" ", "T"))).total_seconds() // 60)
    except Exception:
        return ""
    if mins < 60:
        return "há poucos minutos"
    if mins < 60 * 24:
        return f"há {mins // 60} h"
    d = mins // (60 * 24)
    return f"há {d} dia" + ("s" if d > 1 else "")


def categorias_do(perfil):
    if perfil == "admin":
        return list(CATEGORIAS)
    return [c for c, setores in SETOR_DA_CATEGORIA.items() if perfil in setores]


def listar(db, perfil="admin"):
    garantir(db)
    agora = dt.datetime.utcnow() - dt.timedelta(hours=3)
    cats = categorias_do(perfil)
    if not cats:
        return {"pendentes": [], "revisar": [], "aprendi": 0, "destrave": [], "categorias": CATEGORIAS}
    ph = ",".join("?" * len(cats))
    pend = [{"id": r["id"], "origem": r["origem"], "pergunta": r["pergunta"], "categoria": r["categoria"], "categoria_nome": CATEGORIAS.get(r["categoria"], ""),
             "ha": _ha(r["criada_em"], agora)} for r in db.execute(f"SELECT * FROM ia_duvidas WHERE status='pendente' AND categoria IN ({ph}) ORDER BY id", cats)]
    out = {"pendentes": pend, "aprendi": db.execute("SELECT COUNT(*) FROM ia_duvidas WHERE status='respondida'").fetchone()[0], "categorias": CATEGORIAS,
           "revisar": [], "destrave": []}
    if perfil == "admin":
        out["revisar"] = [{"id": r["id"], "pergunta": r["pergunta"], "resposta": r["resposta"], "por": r["por"] or "equipe", "categoria_nome": CATEGORIAS.get(r["categoria"], ""),
                           "ha": _ha(r["respondida_em"] or r["criada_em"], agora)}
                          for r in db.execute("SELECT d.*, u.nome por FROM ia_duvidas d LEFT JOIN usuarios u ON u.id=d.respondida_por WHERE d.status='em_revisao' ORDER BY d.id")]
        out["destrave"] = taxa_destrave(db)
    return out


def responder_duvida(db, did, acao, resposta, uid, perfil="admin"):
    garantir(db)
    r = db.execute("SELECT * FROM ia_duvidas WHERE id=?", (did,)).fetchone()
    if not r:
        return False
    adm = perfil == "admin"
    if acao in ("aprovar", "rejeitar"):   # só o gerente decide sobre resposta de funcionário
        if not adm or r["status"] != "em_revisao":
            return False
        if acao == "aprovar":
            if r["regra_id"]:
                assistente.decidir_regra(db, r["regra_id"], "aprovar", uid)
            db.execute("UPDATE ia_duvidas SET status='respondida' WHERE id=?", (did,))
        else:
            if r["regra_id"]:
                assistente.decidir_regra(db, r["regra_id"], "rejeitar", uid)
            db.execute("UPDATE ia_duvidas SET status='pendente', resposta=NULL, regra_id=NULL, respondida_por=NULL WHERE id=?", (did,))
        return True
    if r["status"] != "pendente" or r["categoria"] not in categorias_do(perfil):
        return False
    if acao == "dispensar":
        if not adm:
            return False
        db.execute("UPDATE ia_duvidas SET status='dispensada', respondida_em=datetime('now','-3 hours') WHERE id=?", (did,))
        return True
    resposta = (resposta or "").strip()[:700]
    if acao != "responder" or len(resposta) < 3:
        return False
    rid = assistente.propor_regra(db, uid, r["frase"], resposta) if r["frase"] else None
    if adm:   # a gerente está ensinando: vale na hora
        if rid:
            assistente.decidir_regra(db, rid, "aprovar", uid)
        db.execute("UPDATE ia_duvidas SET status='respondida', resposta=?, respondida_por=?, regra_id=?, respondida_em=datetime('now','-3 hours') WHERE id=?", (resposta, uid, rid, did))
    else:     # resposta de funcionário: o gerente confere antes de virar regra
        db.execute("UPDATE ia_duvidas SET status='em_revisao', resposta=?, respondida_por=?, regra_id=?, respondida_em=datetime('now','-3 hours') WHERE id=?", (resposta, uid, rid, did))
    return True


def rotina(db, hoje):
    garantir(db)
    acompanhar(db, hoje)
    return gerar_duvidas(db, hoje)

# ── Conhecimento fixo ensinado pelo gerente (procedimentos que não mudam) ─────
COMO_COMPATIBILIDADE = (
    "Para saber em quais modelos uma peça funciona, uso o GSPN: Informações gerais > Informações de peças > Lista de modelos por peça. "
    "1) Digito o número da peça em 'Parts Number' (Flag LOCAL) e busco: aparecem os códigos de modelo (ex.: UN43RU7100GXZD) e o nome do modelo (ex.: UN43RU7100G). "
    "2) Essa lista não diz qual é compatível. Para descobrir, pego um código da lista e vou em 'Lista de peças por Modelo', digito em 'Código de Modelo' e busco: aparecem as versões (ex.: AA03, CC07, DA05). "
    "3) Entro em cada versão, de cima para baixo, digito o código da peça em 'Part No' e busco. Se a peça aparecer (com 'Versão: AA03' no topo), aquele modelo e versão são compatíveis. "
    "Repito com todos os modelos da lista para ter o trabalho completo. Na rotina diária só confiro peças que ainda não têm essa informação, para não gastar créditos à toa.")


def responder_fixo(db, texto):
    """Respostas fixas que o gerente ensinou. Retorna {'ok','resposta'} ou None."""
    t = assistente._norm(texto)
    if "peca" in t and ("modelo" in t or "aparelho" in t) and any(k in t for k in ("compativ", "funciona", "serve", "descobr", "como saber", "como ver", "como consult", "gspn")):
        return {"ok": True, "resposta": COMO_COMPATIBILIDADE}
    return None
