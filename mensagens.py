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
MANUAIS = {"pedido_ajuda", "sugestao_resposta"}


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
    # ── Inteligência avançada: previsão, tempo anormal, cruzamentos ──
    try:
        import previsao
        vv = previsao.vao_vencer(db, hoje, uid)
        if vv:
            out.append({"chave": "vao_vencer", "tipo": "vao_vencer", "gravidade": "atencao" if len(vv) >= 3 else "info",
                        "titulo": f"{len(vv)} OS suas vencem nos próximos 2 dias",
                        "corpo": f"{p}, ainda dá tempo de resolver antes de virar atraso. Começar pela que vence primeiro evita a pressa de última hora.",
                        "passos": ["Abra a fila e veja a que vence primeiro", "Confirme se falta peça ou retorno do cliente e resolva hoje", "Se não der, registre o motivo na situação da OS"],
                        "linhas": [f"{r['so_nro']} · {r['cliente'] or '—'} · vence {r['app_data'][8:10]}/{r['app_data'][5:7]} · {r['status']}" for r in vv[:3]], "pagina": "fila", "sub": sub or ""})
        es = previsao.estagnadas(db, hoje, uid, 5)
        if es:
            out.append({"chave": "estagnadas", "tipo": "estagnadas", "gravidade": "atencao",
                        "titulo": f"{len(es)} OS suas estão paradas além do normal",
                        "corpo": f"{p}, estas ficaram no mesmo status por mais tempo do que a loja costuma levar. Alguma coisa pode estar travada.",
                        "passos": ["Descubra o que está esperando: peça, cliente ou aprovação", "Cobre ou resolva e atualize a situação da OS"],
                        "linhas": [f"{r['so_nro']} · \"{r['status']}\" há {r['dias']} dias" + (f" (normal ~{int(r['normal'])})" if r["normal"] is not None else "") for r in es[:3]], "pagina": "fila", "sub": sub or ""})
        cz = previsao.cruzados(db, hoje, uid)
        if len(cz["cliente_sem_retorno"]) >= 1:
            c = cz["cliente_sem_retorno"]
            out.append({"chave": "cliente_sem_retorno", "tipo": "cliente_sem_retorno", "gravidade": "atencao",
                        "titulo": f"{len(c)} OS aguardando cliente sem contato há mais de 5 dias",
                        "corpo": f"{p}, quando o cliente some, a OS fica parada e o prazo corre. Um novo contato hoje costuma destravar.",
                        "passos": ["Ligue ou mande mensagem ao cliente", "Registre o contato na situação da OS", "Sem resposta após novas tentativas, combine com o gerente o que fazer"],
                        "linhas": [f"{r['so_nro']} · {r['cliente'] or '—'} · {r['modelo'] or '—'}" for r in c[:3]], "pagina": "fila", "sub": sub or ""})
        ns = previsao._q(db, """SELECT c.so_nro FROM gspn_contatos c JOIN gspn_trabalho t ON t.so_nro=c.so_nro JOIN gspn_os o ON o.so_nro=c.so_nro
            WHERE o.ativa=1 AND t.responsavel_id=? AND c.resultado='sem_resposta'
            AND c.id > COALESCE((SELECT MAX(x.id) FROM gspn_contatos x WHERE x.so_nro=c.so_nro AND x.resultado<>'sem_resposta'), 0) GROUP BY c.so_nro HAVING COUNT(*)>=3""", uid)
        if ns:
            out.append({"chave": "contato_sem_resposta", "tipo": "contato_sem_resposta", "gravidade": "atencao",
                        "titulo": f"{len(ns)} cliente(s) sem resposta após 3 tentativas",
                        "corpo": f"{p}, você já tentou várias vezes e o cliente não respondeu. Insistir do mesmo jeito costuma não resolver; é hora de mudar a abordagem ou escalar.",
                        "passos": ["Tente outro canal (mensagem, e-mail) e outro horário", "Se continuar sem resposta, toque em Preciso de ajuda para o gerente decidir", "Registre a nova tentativa na OS"],
                        "linhas": [f"OS {r['so_nro']}" for r in ns[:4]], "pagina": "fila", "sub": sub or ""})
        if len(cz["vencida_sem_toque"]) >= 3:
            c = cz["vencida_sem_toque"]
            out.append({"chave": "vencida_sem_toque", "tipo": "vencida_sem_toque", "gravidade": "grave" if len(c) >= 8 else "atencao",
                        "titulo": f"{len(c)} OS vencidas que ninguém atualizou há mais de 3 dias",
                        "corpo": f"{p}, estão vencidas e sem movimento registrado. Mesmo uma anotação curta mostra que a OS não foi esquecida.",
                        "passos": ["Abra a mais antiga e veja o que falta", "Atualize a situação (aguardando peça, cliente, agendado…)", "Resolva as que dependem só de você"],
                        "linhas": [f"{r['so_nro']} · {r['cliente'] or '—'} · {r['modelo'] or '—'}" for r in c[:3]], "pagina": "fila", "sub": sub or ""})
    except Exception:
        pass
    try:
        import gestao
        a = gestao.analisar_pessoa(db, uid, hoje)
        if a["dicas"] or a["hipoteses"]:
            out.append({"chave": "leitura_gestora", "tipo": "leitura_gestora", "gravidade": "info", "titulo": "Minha leitura da sua fila e o que pode ajudar",
                        "corpo": " ".join(a["leitura"]) + (" " + a["elogio"] if a["elogio"] else ""),
                        "passos": a["dicas"][:5], "linhas": ["Hipótese: " + x for x in a["hipoteses"][:4]], "pagina": "fila", "sub": sub or ""})
        elif a["elogio"]:
            out.append({"chave": "leitura_gestora", "tipo": "leitura_gestora", "gravidade": "info", "titulo": "Bom trabalho",
                        "corpo": a["elogio"], "passos": [], "linhas": [], "pagina": "", "sub": ""})
    except Exception:
        pass
    for c in out:
        if c["tipo"] in ("os_vencidas", "tarefas_atrasadas", "vencida_sem_toque", "cliente_sem_retorno", "estagnadas"):
            try:
                import previsao as _pv
                n, med = _pv.tempo_resolucao_aviso(db, c["tipo"])
                if n >= 3 and med is not None:
                    c["corpo"] += f" Por aqui, avisos assim costumam ser resolvidos em ~{int(med)} dia(s)."
            except Exception:
                pass
    if perfil == "admin":
        try:
            import gestao
            ops = gestao.analisar_operacao(db, hoje, setor_sql)
            if ops:
                out.append({"chave": "leitura_operacao", "tipo": "leitura_operacao", "gravidade": "atencao", "titulo": "Minha leitura da operação, com hipóteses e o que fazer",
                            "corpo": f"{p}, olhei o conjunto e vi {len(ops)} ponto(s) que merecem decisão. As hipóteses abaixo são o que os números sugerem; confirme com a equipe.",
                            "passos": [o["sugestao"] for o in ops[:5]], "linhas": [o["titulo"] + ". " + o["hipotese"] for o in ops[:5]], "pagina": "indicadores", "sub": ""})
        except Exception:
            pass
        try:
            import previsao
            sob = [x for x in previsao.carga(db, hoje) if x["sobrecarregado"]]
            if sob:
                liv = [x for x in previsao.carga(db, hoje) if x["livre"]]
                out.append({"chave": "sobrecarga", "tipo": "sobrecarga", "gravidade": "atencao", "titulo": f"{len(sob)} pessoa(s) sobrecarregada(s)",
                            "corpo": f"{p}, vale redistribuir antes que as OS vençam." + (f" Com folga agora: {', '.join(x['nome'].split()[0] for x in liv[:3])}." if liv else ""),
                            "passos": ["Abra a fila do setor e reatribua parte das OS", "Converse com quem está no limite", "Eu confiro na próxima leitura"],
                            "linhas": [f"{x['nome']}: {x['abertas']} abertas, {x['vencidas']} vencidas" for x in sob[:5]], "pagina": "fila", "sub": ""})
            pad, geral = previsao.padroes(db, hoje)
            if pad:
                out.append({"chave": "modelos_atrasam", "tipo": "modelos_atrasam", "gravidade": "info", "titulo": "Modelos que mais atrasam",
                            "corpo": f"{p}, estes modelos têm atraso bem acima da média da loja ({geral:.0%}). Pode faltar peça ou procedimento.",
                            "passos": ["Veja se falta peça em estoque para esses modelos", "Defina um responsável para acompanhar"],
                            "linhas": [f"{x['modelo']}: {x['vencidas']} de {x['n']} vencidas" for x in pad[:4]], "pagina": "fila", "sub": ""})
            du = _q(db, "SELECT texto, vezes FROM ia_erros WHERE tipo='nao_entendida' AND vezes>=2 ORDER BY vezes DESC, ultima_em DESC LIMIT 3")
            if du:
                out.append({"chave": "duvidas_sem_resposta", "tipo": "duvidas_sem_resposta", "gravidade": "info", "titulo": f"{len(du)} pergunta(s) repetidas que eu não soube responder",
                            "corpo": f"{p}, a equipe pergunta isso e eu fico sem resposta. Me ensine uma vez e eu respondo sempre (ensine: pergunta = resposta).",
                            "passos": ["Escreva na Morgana: ensine: pergunta = resposta"], "linhas": [f"{r['texto'][:80]} ({r['vezes']}x)" for r in du], "pagina": "morgana", "sub": ""})
        except Exception:
            pass
        sr = _q(db, "SELECT COUNT(*) FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro WHERE o.ativa=1 AND t.responsavel_id IS NULL")
        if sr and sr[0][0] > 20:
            out.append({"chave": "sem_responsavel", "tipo": "sem_responsavel", "gravidade": "atencao", "titulo": f"{sr[0][0]} OS sem responsável",
                        "corpo": f"{p}, o rodízio ainda não distribuiu estas OS. Normalmente ele roda a cada leitura do GSPN.",
                        "passos": ["Em Sincronização, veja se a última leitura deu certo", "Se deu, confira se há pessoas ativas no setor", "Se não, peça a leitura manual da rotina das 09:40"],
                        "linhas": [], "pagina": "sync", "sub": ""})
        try:
            sa = _sem_acesso(db, hoje, p)
            if sa:
                out.append(sa)
        except Exception:
            pass
        try:
            sc = _sem_acao(db, hoje, p)
            if sc:
                out.append(sc)
        except Exception:
            pass
        # Equipe parada: avisos graves ignorados há mais de 24h
        lim = (dt.datetime.utcnow() - dt.timedelta(hours=3, days=1)).strftime("%Y-%m-%d %H:%M:%S")
        eq = _q(db, """SELECT u.nome, COUNT(*) n FROM ia_mensagens m JOIN usuarios u ON u.id=m.usuario_id
                       WHERE m.gravidade='grave' AND m.status IN ('nova','vista','adiada') AND m.criada_em < ? AND m.usuario_id<>? AND m.tipo!='pedido_ajuda' GROUP BY m.usuario_id""", lim, uid)
        if eq:
            out.append({"chave": "equipe_parada", "tipo": "equipe_parada", "gravidade": "grave", "titulo": f"{len(eq)} pessoa(s) com aviso grave sem ação há mais de 1 dia",
                        "corpo": f"{p}, eu avisei e não vi movimento. Vale uma conversa rápida.",
                        "passos": ["Fale com cada pessoa da lista", "Ajude a destravar o que estiver impedindo", "Eu confiro na próxima leitura e aviso se resolveu"],
                        "linhas": [f"{r['nome']}: {r['n']} aviso(s) grave(s)" for r in eq[:6]], "pagina": "usuarios", "sub": ""})
    if perfil != "admin":
        try:
            import iniciativa
            cb = iniciativa.cobranca(db, uid, nome, hoje)
            if cb:
                out.append(cb)
        except Exception:
            pass
    return out


def registrar_atividade(db, uid):
    """Marca que a pessoa usou o sistema agora (no máximo uma escrita por minuto)."""
    agora = (dt.datetime.utcnow() - dt.timedelta(hours=3))
    dia, hm = agora.strftime("%Y-%m-%d"), agora.strftime("%Y-%m-%d %H:%M:%S")
    db.execute("CREATE TABLE IF NOT EXISTS ia_atividade (usuario_id INTEGER, dia TEXT, primeira TEXT, ultima TEXT, PRIMARY KEY (usuario_id, dia))")
    db.execute("INSERT INTO ia_atividade (usuario_id, dia, primeira, ultima) VALUES (?,?,?,?) "
               "ON CONFLICT(usuario_id, dia) DO UPDATE SET ultima=excluded.ultima WHERE ultima < datetime(excluded.ultima, '-60 seconds')", (uid, dia, hm, hm))
    db.commit()


def _agora_brt():
    return dt.datetime.utcnow() - dt.timedelta(hours=3)


def _sem_acesso(db, hoje, p):
    """Gerente: quem ainda não abriu o sistema hoje (dia útil, depois das 11h; grave depois das 14h)."""
    ag = _agora_brt()
    if ag.strftime("%Y-%m-%d") != hoje or ag.weekday() >= 5 or ag.hour < 11:
        return None
    try:
        import previsao
        if previsao._feriados(db, ag.date(), ag.date()):
            return None
    except Exception:
        pass
    db.execute("CREATE TABLE IF NOT EXISTS ia_atividade (usuario_id INTEGER, dia TEXT, primeira TEXT, ultima TEXT, PRIMARY KEY (usuario_id, dia))")
    rows = _q(db, """SELECT u.nome FROM usuarios u JOIN perfis pf ON pf.id=u.perfil_id
                     WHERE u.ativo=1 AND pf.slug<>'admin' AND date(u.criado_em) < ?
                       AND NOT EXISTS (SELECT 1 FROM ia_atividade a WHERE a.usuario_id=u.id AND a.dia=?) ORDER BY u.nome""", hoje, hoje)
    if not rows:
        return None
    grave = ag.hour >= 14
    return {"chave": "sem_acesso", "tipo": "sem_acesso", "gravidade": "grave" if grave else "atencao",
            "titulo": f"{len(rows)} pessoa(s) ainda não abriram o sistema hoje",
            "corpo": f"{p}, passou das {'14h' if grave else '11h'} e estas pessoas não acessaram o painel hoje. Pode ser folga ou atestado; se não for, vale cobrar.",
            "passos": ["Confirme se alguma delas está de folga ou fora", "Peça às demais que abram o painel e os Avisos da Morgana", "Eu confiro de novo na próxima abertura"],
            "linhas": [r["nome"] for r in rows[:8]], "pagina": "usuarios", "sub": ""}


def _sem_acao(db, hoje, p):
    """Gerente: quem abriu o painel mas não fez nada hoje (nenhuma OS atualizada, contato, tarefa ou aviso tratado), com trabalho na fila. Depois das 14h."""
    ag = _agora_brt()
    if ag.strftime("%Y-%m-%d") != hoje or ag.weekday() >= 5 or ag.hour < 14:
        return None
    try:
        import previsao
        if previsao._feriados(db, ag.date(), ag.date()):
            return None
    except Exception:
        pass
    rows = _q(db, """SELECT u.id, u.nome,
                (SELECT COUNT(*) FROM gspn_trabalho t JOIN gspn_os o ON o.so_nro=t.so_nro WHERE o.ativa=1 AND t.responsavel_id=u.id) fila
            FROM usuarios u JOIN perfis pf ON pf.id=u.perfil_id
            WHERE u.ativo=1 AND pf.slug<>'admin' AND date(u.criado_em) < ?""", hoje)
    parados = []
    for r in rows:
        if not r["fila"]:
            continue
        feitas = 0
        for sql in ("SELECT COUNT(*) FROM gspn_trabalho WHERE atualizado_por=? AND date(atualizado_em)=?",
                    "SELECT COUNT(*) FROM gspn_contatos WHERE usuario_id=? AND date(criado_em)=?",
                    "SELECT COUNT(*) FROM tarefas WHERE responsavel_id=? AND date(atualizado_em, '-3 hours')=?",
                    "SELECT COUNT(*) FROM ia_mensagens WHERE usuario_id=? AND status IN ('conferindo','resolvida','adiada') AND date(atualizada_em)=?"):
            try:
                feitas += (_q(db, sql, r["id"], hoje) or [[0]])[0][0]
            except Exception:
                pass
        if not feitas:
            parados.append(f"{r['nome']}: {r['fila']} OS na fila e nenhuma ação hoje")
    if not parados:
        return None
    return {"chave": "sem_acao", "tipo": "sem_acao", "gravidade": "grave" if ag.hour >= 16 else "atencao",
            "titulo": f"{len(parados)} pessoa(s) sem nenhuma ação registrada hoje",
            "corpo": f"{p}, já passou das 14h e não vi movimento destas pessoas (OS atualizada, contato, tarefa ou aviso tratado). Pode ser que estejam trabalhando direto no GSPN sem registrar aqui; vale perguntar.",
            "passos": ["Pergunte o que está travando cada uma", "Lembre de registrar contato e andamento no painel", "Eu confiro de novo na próxima abertura"],
            "linhas": parados[:8], "pagina": "usuarios", "sub": ""}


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
    elif acao in ("aprovar", "rejeitar") and m["tipo"] == "sugestao_resposta":
        import assistente
        if not m["chave"].startswith("regra:"):
            return {"erro": "Ação inválida."}, 400
        adm = db.execute("SELECT 1 FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE u.id=? AND p.slug='admin'", (uid,)).fetchone()
        if not adm:
            return {"erro": "Só o gerente decide."}, 403
        assistente.decidir_regra(db, int(m["chave"].split(":")[1]), acao, uid)
        db.execute("UPDATE ia_mensagens SET status='resolvida', resolvida_em=?, avisada=1, nota=? WHERE id=?", (agora, "Resposta aprovada. Já uso." if acao == "aprovar" else "Sugestão recusada.", mid))
    elif acao == "feito":
        if m["tipo"] in MANUAIS:
            db.execute("UPDATE ia_mensagens SET status='resolvida', resolvida_em=?, avisada=1 WHERE id=?", (agora, mid))
        else:
            db.execute("UPDATE ia_mensagens SET status='conferindo', nota='Combinado! Vou conferir na próxima leitura do GSPN e te aviso.', atualizada_em=? WHERE id=?", (agora, mid))
    elif acao == "adiar":
        ate = (dt.date.fromisoformat(hoje) + dt.timedelta(days=1)).isoformat() if hoje else None
        db.execute("UPDATE ia_mensagens SET status='adiada', adiada_ate=?, nota='Adiado por 1 dia. Eu volto a avisar.', atualizada_em=? WHERE id=?", (ate, agora, mid))
    elif acao == "ajuda" and db.execute("SELECT 1 FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE u.id=? AND p.slug='admin'", (uid,)).fetchone():
        # Quem aperta é o próprio gerente: não adianta avisar o gerente (nem outros administradores).
        # A Morgana ajuda de verdade: sugere o que dizer a cada pessoa citada no aviso.
        nomes = []
        for l in json.loads(m["linhas"] or "[]"):
            n = _primeiro(str(l).split(":")[0].strip())
            if n and n not in nomes:
                nomes.append(n)
        if nomes:
            dica = ("Sugestão de mensagem para " + ", ".join(nomes) + ": “Oi! Vi que você tem aviso grave na sua fila sem movimento. "
                    "O que está travando? Se for peça, cliente ou aprovação, me diga que eu ajudo a destravar hoje.” "
                    "Mande pelo Chat Interno e marque “Já fiz”; eu confiro na próxima leitura.")
        else:
            dica = "Fale com as pessoas da lista, pergunte o que está travando e marque “Já fiz”; eu confiro na próxima leitura."
        db.execute("UPDATE ia_mensagens SET nota=?, atualizada_em=? WHERE id=?", (dica, agora, mid))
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
