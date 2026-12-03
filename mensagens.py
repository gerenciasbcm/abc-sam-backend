"""Mensagens da Morgana: ela avisa cada pessoa do que é grave nas suas tarefas e acompanha até terminar.

Fluxo: a Morgana olha os dados da pessoa -> cria um aviso com passos -> a pessoa age (abrir, marcar passo, adiar,
pedir ajuda, dizer que fez) -> na próxima leitura do GSPN ela confere: se saiu do problema, comemora; se não saiu, avisa
de novo; se a pessoa ignora por mais de um dia, o gerente é avisado. Tudo só consulta; nada é alterado no GSPN.
"""
import datetime as dt
import json

TABELA = """
CREATE TABLE IF NOT EXISTS ia_mensagens (
    id INTEGER PRIMARY KEY AUTOINCREMENT, usuario_id INTEGER NOT NULL, chave TEXT NOT NULL, tipo TEXT NOT NULL,
    gravidade TEXT NOT NULL DEFAULT 'atencao', titulo TEXT NOT NULL, corpo TEXT, passos TEXT, feitos TEXT, linhas TEXT,
    pagina TEXT, sub TEXT, status TEXT NOT NULL DEFAULT 'nova',  -- nova | vista | conferindo | adiada | resolvida
    nota TEXT, adiada_ate TEXT, avisada INTEGER NOT NULL DEFAULT 0,
    criada_em TEXT DEFAULT (datetime('now')), atualizada_em TEXT DEFAULT (datetime('now')), resolvida_em TEXT,
    UNIQUE (usuario_id, chave)
);
"""
ABERTAS = ("nova", "vista", "conferindo", "adiada")
SETOR_DO_PERFIL = {"balcao": "balcao", "inhome": "inhome", "dtv": "dtv", "mx": "mx", "estoque": "estoque"}
MANUAIS = {"pedido_ajuda"}


def garantir(db):
    db.executescript(TABELA)


def _primeiro(nome):
    return (nome or "").split(" ")[0] or "chefe"


def _q(db, sql, *a):
    try:
        return db.execute(sql, a).fetchall()
    except Exception:
        return []


def _candidatas(db, uid, perfil, nome, hoje, setor_sql):
    """O que existe de grave/atenção para esta pessoa agora. Devolve lista de dicts (com chave estável)."""
    import cerebro
    p = _primeiro(nome)
    sub = SETOR_DO_PERFIL.get(perfil)
    out = []
    # OS vencidas no nome da pessoa
    rows = _q(db, """SELECT o.so_nro, o.cliente, o.modelo, o.status, o.motivo, o.app_data, o.tipo_servico, """ + setor_sql + """ AS setor
                     FROM gspn_os o JOIN gspn_trabalho t ON t.so_nro=o.so_nro
                     WHERE o.ativa=1 AND t.responsavel_id=? AND o.app_data IS NOT NULL AND o.app_data < ? ORDER BY o.app_data""", uid, hoje)
    if rows:
        n = len(rows)
        try:
            dias = (dt.date.fromisoformat(hoje) - dt.date.fromisoformat(rows[0]["app_data"][:10])).days
        except Exception:
            dias = None
        linhas = [f"{r['so_nro']} · {r['cliente'] or '—'} · {r['modelo'] or '—'}: {cerebro.proximo_passo(r['status'], r['motivo'], r['setor'], r['tipo_servico'])}" for r in rows[:3]]
        out.append({"chave": "os_vencidas", "tipo": "os_vencidas", "gravidade": "grave" if n >= 3 or (dias or 0) >= 5 else "atencao",
                    "titulo": f"{n} OS suas estão com o atendimento vencido",
                    "corpo": f"{p}, a mais antiga venceu há {dias} dia(s). Vamos limpar isso juntos, uma de cada vez, começando pela mais antiga." if dias is not None else f"{p}, vamos limpar isso juntos, uma de cada vez.",
                    "passos": [f"Abra a OS {rows[0]['so_nro']} no GSPN e veja o que está travando", "Se falta peça, confira em Peças pendentes; se depende do cliente, registre o contato",
                               "Atualize a Situação da OS na sua fila", "Se não conseguir resolver, toque em Preciso de ajuda"],
                    "linhas": linhas, "pagina": "fila", "sub": sub or ""})
    # Produtos prontos esperando entrega
    pr = _q(db, """SELECT o.so_nro, o.cliente FROM gspn_os o JOIN gspn_trabalho t ON t.so_nro=o.so_nro
                   WHERE o.ativa=1 AND t.responsavel_id=? AND lower(o.status) LIKE '%reparo completo%'""", uid)
    if pr:
        out.append({"chave": "reparo_completo", "tipo": "reparo_completo", "gravidade": "atencao",
                    "titulo": f"{len(pr)} produto(s) pronto(s) esperando entrega",
                    "corpo": f"{p}, tem aparelho pronto parado: o cliente já pode retirar e cada dia parado pesa nos indicadores.",
                    "passos": ["Avise o cliente (ligação ou mensagem) e registre o contato", "Entregue o aparelho", "Registre a entrega (Produto Entregue) no GSPN"],
                    "linhas": [f"{r['so_nro']} · {r['cliente'] or '—'}" for r in pr[:3]], "pagina": "fila", "sub": sub or ""})
    # Tarefas
    ta = _q(db, "SELECT titulo, data_vencimento FROM tarefas WHERE status!='Concluído' AND responsavel_id=? AND data_vencimento < ? ORDER BY data_vencimento", uid, hoje)
    if ta:
        out.append({"chave": "tarefas_atrasadas", "tipo": "tarefas_atrasadas", "gravidade": "grave" if len(ta) >= 3 else "atencao",
                    "titulo": f"{len(ta)} tarefa(s) sua(s) atrasada(s)",
                    "corpo": f"{p}, tarefa atrasada sem retorno costuma virar OS vencida. Vamos resolver ou combinar um novo prazo.",
                    "passos": ["Abra Minhas Tarefas e comece pela mais antiga", "Conclua, ou peça novo prazo se depender de alguém", "Se estiver bloqueado, avise o gerente com o botão Preciso de ajuda"],
                    "linhas": [f"{t['titulo']} (venceu em {t['data_vencimento']})" for t in ta[:3]], "pagina": "tarefas", "sub": ""})
    th = _q(db, "SELECT titulo FROM tarefas WHERE status!='Concluído' AND responsavel_id=? AND data_vencimento = ?", uid, hoje)
    if th:
        out.append({"chave": "tarefas_hoje", "tipo": "tarefas_hoje", "gravidade": "info", "titulo": f"{len(th)} tarefa(s) para hoje",
                    "corpo": f"{p}, estas vencem hoje. Dá tempo de fazer com calma se começar agora.", "passos": ["Abra Minhas Tarefas", "Conclua as de hoje antes do fim do expediente"],
                    "linhas": [t["titulo"] for t in th[:3]], "pagina": "tarefas", "sub": ""})
    if perfil == "admin":
        sr = _q(db, "SELECT COUNT(*) FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro WHERE o.ativa=1 AND t.responsavel_id IS NULL")
        if sr and sr[0][0] > 20:
            out.append({"chave": "sem_responsavel", "tipo": "sem_responsavel", "gravidade": "atencao", "titulo": f"{sr[0][0]} OS sem responsável",
                        "corpo": f"{p}, o rodízio ainda não distribuiu estas OS. Normalmente ele roda a cada leitura do GSPN.",
                        "passos": ["Em Sincronização, veja se a última leitura deu certo", "Se deu, confira se há pessoas ativas no setor", "Se não, peça a leitura manual da rotina das 09:40"],
                        "linhas": [], "pagina": "sync", "sub": ""})
        # Equipe parada: avisos graves ignorados há mais de 24h
        lim = (dt.datetime.utcnow() - dt.timedelta(hours=3, days=1)).strftime("%Y-%m-%d %H:%M:%S")
        eq = _q(db, """SELECT u.nome, COUNT(*) n FROM ia_mensagens m JOIN usuarios u ON u.id=m.usuario_id
                       WHERE m.gravidade='grave' AND m.status IN ('nova','vista','adiada') AND m.criada_em < ? AND m.usuario_id<>? AND m.tipo!='pedido_ajuda' GROUP BY m.usuario_id""", lim, uid)
        if eq:
            out.append({"chave": "equipe_parada", "tipo": "equipe_parada", "gravidade": "grave", "titulo": f"{len(eq)} pessoa(s) com aviso grave sem ação há mais de 1 dia",
                        "corpo": f"{p}, eu avisei e não vi movimento. Vale uma conversa rápida.",
                        "passos": ["Fale com cada pessoa da lista", "Ajude a destravar o que estiver impedindo", "Eu confiro na próxima leitura e aviso se resolveu"],
                        "linhas": [f"{r['nome']}: {r['n']} aviso(s) grave(s)" for r in eq[:6]], "pagina": "usuarios", "sub": ""})
    return out


def gerar(db, uid, perfil, nome, hoje, setor_sql):
    """Atualiza as mensagens da pessoa e devolve (lista aberta, resolvidas agora)."""
    garantir(db)
    agora = (dt.datetime.utcnow() - dt.timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")
    cands = _candidatas(db, uid, perfil, nome, hoje, setor_sql)
    ativas = {c["chave"] for c in cands}
    for c in cands:
        ex = db.execute("SELECT id, status, adiada_ate FROM ia_mensagens WHERE usuario_id=? AND chave=?", (uid, c["chave"])).fetchone()
        campos = (c["gravidade"], c["titulo"], c["corpo"], json.dumps(c["passos"], ensure_ascii=False), json.dumps(c["linhas"], ensure_ascii=False), c["pagina"], c["sub"])
        if not ex:
            db.execute("INSERT INTO ia_mensagens (usuario_id, chave, tipo, gravidade, titulo, corpo, passos, linhas, pagina, sub, feitos) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (uid, c["chave"], c["tipo"], c["gravidade"], c["titulo"], c["corpo"], campos[3], campos[4], c["pagina"], c["sub"], "[]"))
            continue
        status, nota = ex["status"], None
        if status == "resolvida":
            status, nota = "nova", "Isto voltou a aparecer: reabri o aviso."
            db.execute("UPDATE ia_mensagens SET feitos='[]', criada_em=?, resolvida_em=NULL, avisada=0 WHERE id=?", (agora, ex["id"]))
        elif status == "conferindo":
            status, nota = "nova", "Conferi na leitura mais recente e ainda aparece pendente. Se você já resolveu, a atualização do GSPN pode levar até a próxima leitura."
        elif status == "adiada" and (ex["adiada_ate"] or "") <= hoje:
            status, nota = "nova", "O prazo que você pediu acabou."
        if status == "adiada":
            db.execute("UPDATE ia_mensagens SET gravidade=?, titulo=?, corpo=?, passos=?, linhas=?, pagina=?, sub=?, atualizada_em=? WHERE id=?", campos + (agora, ex["id"]))
        else:
            db.execute("UPDATE ia_mensagens SET gravidade=?, titulo=?, corpo=?, passos=?, linhas=?, pagina=?, sub=?, status=?, nota=COALESCE(?, nota), atualizada_em=? WHERE id=?",
                       campos + (status, nota, agora, ex["id"]))
    # O que deixou de ser problema: comemora
    resolvidas = []
    for m in db.execute("SELECT id, chave, titulo, tipo, avisada FROM ia_mensagens WHERE usuario_id=? AND status IN ('nova','vista','conferindo','adiada')", (uid,)).fetchall():
        if m["chave"] not in ativas and m["tipo"] not in MANUAIS:
            db.execute("UPDATE ia_mensagens SET status='resolvida', resolvida_em=?, avisada=0, nota=NULL WHERE id=?", (agora, m["id"]))
    for m in db.execute("SELECT id, titulo FROM ia_mensagens WHERE usuario_id=? AND status='resolvida' AND avisada=0", (uid,)).fetchall():
        resolvidas.append(m["titulo"]); db.execute("UPDATE ia_mensagens SET avisada=1 WHERE id=?", (m["id"],))
    db.commit()
    return listar(db, uid), resolvidas


def listar(db, uid):
    ordem = {"grave": 0, "atencao": 1, "info": 2}
    rows = db.execute("SELECT * FROM ia_mensagens WHERE usuario_id=? AND (status IN ('nova','vista','conferindo','adiada') OR (status='resolvida' AND resolvida_em >= datetime('now','-1 day','-3 hours'))) ORDER BY id DESC", (uid,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        for k in ("passos", "feitos", "linhas"):
            try:
                d[k] = json.loads(d.get(k) or "[]")
            except Exception:
                d[k] = []
        out.append(d)
    out.sort(key=lambda d: (d["status"] == "resolvida", d["status"] == "adiada", ordem.get(d["gravidade"], 3)))
    return out


def agir(db, mid, uid, acao, valor=None, nome="", hoje=""):
    m = db.execute("SELECT * FROM ia_mensagens WHERE id=? AND usuario_id=?", (mid, uid)).fetchone()
    if not m:
        return {"erro": "Aviso não encontrado."}, 404
    agora = (dt.datetime.utcnow() - dt.timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")
    if acao == "vista":
        if m["status"] == "nova":
            db.execute("UPDATE ia_mensagens SET status='vista', atualizada_em=? WHERE id=?", (agora, mid))
    elif acao == "passo":
        feitos = json.loads(m["feitos"] or "[]")
        try:
            i = int(valor)
        except (TypeError, ValueError):
            return {"erro": "Passo inválido."}, 400
        if i in feitos:
            feitos.remove(i)
        else:
            feitos.append(i)
        db.execute("UPDATE ia_mensagens SET feitos=?, status=CASE WHEN status='nova' THEN 'vista' ELSE status END, atualizada_em=? WHERE id=?", (json.dumps(sorted(feitos)), agora, mid))
    elif acao == "feito":
        if m["tipo"] in MANUAIS:
            db.execute("UPDATE ia_mensagens SET status='resolvida', resolvida_em=?, avisada=1 WHERE id=?", (agora, mid))
        else:
            db.execute("UPDATE ia_mensagens SET status='conferindo', nota='Combinado! Vou conferir na próxima leitura do GSPN e te aviso.', atualizada_em=? WHERE id=?", (agora, mid))
    elif acao == "adiar":
        ate = (dt.date.fromisoformat(hoje) + dt.timedelta(days=1)).isoformat() if hoje else None
        db.execute("UPDATE ia_mensagens SET status='adiada', adiada_ate=?, nota='Adiado por 1 dia. Eu volto a avisar.', atualizada_em=? WHERE id=?", (ate, agora, mid))
    elif acao == "ajuda":
        admins = db.execute("SELECT u.id FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE p.slug='admin' AND u.ativo=1").fetchall()
        for a in admins:
            db.execute("""INSERT OR IGNORE INTO ia_mensagens (usuario_id, chave, tipo, gravidade, titulo, corpo, passos, linhas, pagina, sub, feitos)
                          VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                       (a["id"], f"ajuda:{mid}", "pedido_ajuda", "grave", f"{nome or 'Um funcionário'} pediu ajuda: {m['titulo']}",
                        f"{_primeiro(nome)} tentou resolver e pediu apoio. Vale falar com a pessoa.", json.dumps(["Fale com " + _primeiro(nome), "Ajude a destravar", "Marque como resolvido quando terminar"], ensure_ascii=False),
                        m["linhas"], m["pagina"], m["sub"], "[]"))
        db.execute("UPDATE ia_mensagens SET nota='Avisei o gerente que você pediu ajuda.', atualizada_em=? WHERE id=?", (agora, mid))
    else:
        return {"erro": "Ação inválida."}, 400
    db.commit()
    return {"ok": True}, 200
