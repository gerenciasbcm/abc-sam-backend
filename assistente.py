"""Morgana, a assistente de perguntas do painel (versão 1: regras, somente leitura).

Entende perguntas comuns em português, responde só com dados do próprio banco e
respeita o perfil de quem pergunta. Quando não entende, diz que não entendeu.
"""
import re
import unicodedata

PERFIS_OS = {"admin", "balcao", "inhome", "dtv", "mx", "estoque", "administrativo"}
SETORES_NOME = {"balcao": "Balcão", "inhome": "In-Home", "mx": "MX", "dtv": "DTV", "troca": "Trocas",
                "pecas_chegada": "Peças a chegar", "estoque": "Pedidos de peça", "outros": "Outros"}
SETOR_PALAVRAS = [("in-home", "inhome"), ("in home", "inhome"), ("inhome", "inhome"), ("troca", "troca"),
                  ("balcao", "balcao"), ("mx", "mx"), ("dtv", "dtv"), ("pecas a chegar", "pecas_chegada")]
SUGESTOES = [
    "Quais OS vencem hoje?",
    "Quantas OS estão com prazo vencido?",
    "Quantas OS estão aguardando peça?",
    "O que o balcão ainda não abriu no GSPN?",
    "Quais tarefas estão atrasadas?",
    "OS vencidas no MX",
    "OS da Maria",
    "Quais OS estão sem responsável?",
    "Qual a OS mais antiga?",
]


def _norm(t):
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", t).strip()


VOCAB = ["quantas", "quantos", "ordens", "ordem", "tarefas", "tarefa", "atrasadas", "atrasada", "vencidas", "vencidos",
         "vencem", "hoje", "aguardando", "peca", "pecas", "balcao", "fechamento", "financeiro", "cliente", "modelo",
         "prazo", "aparelho", "aparelhos", "fila", "inhome", "troca", "trocas", "estoque", "quais", "tem", "gspn"]


def _corrigir(t):
    """Corrige erros de digitação de palavras do vocabulário (ex.: 'vencdas' -> 'vencidas')."""
    import difflib
    saida = []
    for w in t.split():
        if len(w) >= 5 and w not in VOCAB and not w.isdigit():
            c = difflib.get_close_matches(w, VOCAB, n=1, cutoff=0.82)
            saida.append(c[0] if c else w)
        else:
            saida.append(w)
    return " ".join(saida)


def _tem(t, *palavras):
    return any(p in t for p in palavras)


def _itens(rows):
    return [{"os": r["so_nro"], "cliente": r["cliente"] or "—", "modelo": r["modelo"] or "—",
             "data": r["app_data"] or "—", "status": r["status"] or "—"} for r in rows]


def _negado(o_que):
    return {"ok": False, "resposta": f"Seu perfil não tem acesso a {o_que}."}


ELOGIOS = ("parabens", "obrigad", "valeu", "muito bom", "muito boa", "otimo", "otima", "excelente", "gostei", "adorei",
           "perfeito", "ajudou", "voce e demais", "show de bola", "mandou bem")
SUGESTAO = ("sugestao", "sugiro", "sugerir", "seria bom", "seria interessante", "seria legal", "gostaria que", "queria que",
            "falta uma", "falta um", "deveria ter", "podia ter", "poderia ter", "melhorar", "ideia:")


def cor_ensinada(db, codigo):
    """Cor de um código completo (ex.: SM-S911BZGJZTO), só se um gerente já ensinou esse sufixo para o modelo."""
    import conhecimento
    p = conhecimento.separar_codigo(codigo)
    if not p:
        return None
    try:
        r = db.execute("SELECT cor, fonte FROM ia_cores WHERE modelo=? AND sufixo=?", [p["modelo"], p["cor"]]).fetchone()
    except Exception:
        return None
    return (r["cor"], r["fonte"] or "gerência") if r else None


def cores_para_ensinar(db, limite=8):
    """Combinações modelo+sufixo de cor que existem nas OS mas ainda não têm cor ensinada (mais frequentes primeiro)."""
    import conhecimento
    cont = {}
    for r in db.execute("SELECT modelo, COUNT(*) n FROM gspn_os WHERE ativa=1 AND modelo IS NOT NULL GROUP BY modelo").fetchall():
        p = conhecimento.separar_codigo(r["modelo"])
        if p:
            cont[(p["modelo"], p["cor"])] = cont.get((p["modelo"], p["cor"]), 0) + r["n"]
    sabidas = {(r["modelo"], r["sufixo"]) for r in db.execute("SELECT modelo, sufixo FROM ia_cores").fetchall()}
    itens = [{"modelo": m, "sufixo": c, "os": n} for (m, c), n in cont.items() if (m, c) not in sabidas]
    itens.sort(key=lambda x: -x["os"])
    return itens[:limite]


def ensinar_cor(db, modelo, sufixo, cor, admin_id, fonte="gerência"):
    modelo, sufixo, cor = (modelo or "").strip().upper()[:6], (sufixo or "").strip().upper()[:3], (cor or "").strip()[:30]
    if not re.fullmatch(r"[A-Z]\d{3}", modelo) or not re.fullmatch(r"[A-Z0-9]{3}", sufixo) or len(cor) < 3:
        return False
    db.execute("INSERT INTO ia_cores (modelo, sufixo, cor, ensinada_por, fonte) VALUES (?,?,?,?,?) ON CONFLICT(modelo, sufixo) DO UPDATE SET cor=excluded.cor, ensinada_por=excluded.ensinada_por, fonte=excluded.fonte, em=datetime('now')",
               [modelo, sufixo, cor, admin_id, (fonte or "gerência")[:80]])
    return True


def registrar_retorno(db, usuario_id, perfil, tipo, texto):
    try:
        db.executescript(TABELAS)
        db.execute("INSERT INTO ia_retornos (usuario_id, perfil, tipo, texto) VALUES (?,?,?,?)", [usuario_id, perfil, tipo, texto[:500]])
        return True
    except Exception:
        return False


def _sem_acento(x):
    return unicodedata.normalize("NFKD", x or "").encode("ascii", "ignore").decode().lower()


def _por_pessoa_e_dia(db, t, perfil, hoje_brt):
    """"quais OS são da Marcela" (OS no nome de uma pessoa) e "o que temos para hoje" (resumo do dia)."""
    import re as _re
    if perfil not in PERFIS_OS:
        return None
    try:
        m = _re.search(r"\bos (?:sao |estao |ficam )?(?:do|da|de|dos|das|no nome d[aeo]) ([a-z]{3,30})\s*\??$", t)
        if m:
            alvo = m.group(1)
            us = [u for u in db.execute("SELECT id, nome FROM usuarios").fetchall() if alvo in _sem_acento(u["nome"]).split() or _sem_acento(u["nome"]).startswith(alvo)]
            if len(us) == 1:
                if perfil != "admin":
                    return _negado("as OS de outra pessoa")
                u = us[0]
                n = db.execute("SELECT COUNT(*) FROM gspn_os o JOIN gspn_trabalho tr ON tr.so_nro=o.so_nro WHERE o.ativa=1 AND tr.responsavel_id=?", [u["id"]]).fetchone()[0]
                atr = db.execute("SELECT COUNT(*) FROM gspn_os o JOIN gspn_trabalho tr ON tr.so_nro=o.so_nro WHERE o.ativa=1 AND tr.responsavel_id=? AND o.app_data IS NOT NULL AND o.app_data < ?", [u["id"], hoje_brt]).fetchone()[0]
                rows = db.execute("SELECT o.so_nro, o.cliente, o.modelo, o.status, o.app_data FROM gspn_os o JOIN gspn_trabalho tr ON tr.so_nro=o.so_nro WHERE o.ativa=1 AND tr.responsavel_id=? ORDER BY (o.app_data IS NULL), o.app_data LIMIT 8", [u["id"]]).fetchall()
                if not n:
                    return {"ok": True, "resposta": f"{u['nome']} não tem nenhuma OS no nome dela(e) agora. A atribuição é feita na tela de Distribuição de OS."}
                return {"ok": True, "resposta": f"{u['nome']} tem {n} OS no nome, {atr} com atendimento vencido." + (" Mostrando as 8 mais urgentes." if n > 8 else ""), "itens": _itens(rows)}
        if (_re.search(r"\bo que (?:temos|termos|tem|tinha|ha) (?:para|pra|de) hoje", t) or _tem(t, "resumo do dia", "como esta o dia", "como esta hoje")):
            venc = db.execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1 AND app_data IS NOT NULL AND app_data < ?", [hoje_brt]).fetchone()[0]
            hoje = db.execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1 AND app_data = ?", [hoje_brt]).fetchone()[0]
            sem = db.execute("SELECT COUNT(*) FROM gspn_os o LEFT JOIN gspn_trabalho tr ON tr.so_nro=o.so_nro WHERE o.ativa=1 AND tr.responsavel_id IS NULL").fetchone()[0]
            linhas = [f"{venc} OS com atendimento vencido", f"{hoje} OS vencem hoje", f"{sem} OS sem responsável"]
            try:
                graves = db.execute("SELECT titulo FROM ia_alertas_vigia WHERE estado='aberto' ORDER BY (gravidade='grave') DESC, id DESC LIMIT 3").fetchall()
                linhas += ["Alerta: " + g["titulo"] for g in graves]
            except Exception:
                pass
            return {"ok": True, "resposta": "Para hoje:", "linhas": linhas}
    except Exception:
        return None
    return None


def _inteligencia(db, t, perfil, usuario_id, hoje_brt, setor_sql):
    """Perguntas de análise: sem responsável, mais antigas, por status, carga por pessoa, minhas OS."""
    import datetime as _dt
    if not _tem(t, "responsavel", "dono", "mais antiga", "mais velha", "por status", "por situacao", "distribuicao", "quem tem mais",
                "carga", "ranking", "minhas os", "minha fila", "o que tenho", "quanto tenho"):
        return None
    if perfil not in PERFIS_OS:
        return _negado("as ordens de serviço")
    try:
        setor = next((slug for chave, slug in SETOR_PALAVRAS if chave in t), None)
        filtro_setor, args = (f" AND {setor_sql}=?", [setor]) if setor else ("", [])
        nome_setor = f" na fila {SETORES_NOME[setor]}" if setor else ""
        base = f"FROM gspn_os o LEFT JOIN gspn_trabalho tr ON tr.so_nro=o.so_nro WHERE o.ativa=1{filtro_setor}"

        if _tem(t, "sem responsavel", "sem dono", "sem ninguem", "nao tem responsavel", "sem atribu"):
            n = db.execute(f"SELECT COUNT(*) {base} AND tr.responsavel_id IS NULL", args).fetchone()[0]
            rows = db.execute(f"SELECT o.so_nro, o.cliente, o.modelo, o.status, o.app_data {base} AND tr.responsavel_id IS NULL ORDER BY (o.app_data IS NULL), o.app_data LIMIT 8", args).fetchall()
            txt = f"{n} OS{nome_setor} estão sem responsável." if n else f"Nenhuma OS{nome_setor} sem responsável. O rodízio deu conta de tudo."
            return {"ok": True, "resposta": txt + (" Mostrando as 8 de prazo mais curto." if n > 8 else ""), "itens": _itens(rows)}

        if _tem(t, "mais antiga", "mais velha"):
            rows = db.execute(f"SELECT o.so_nro, o.cliente, o.modelo, o.status, o.app_data, o.criado {base} AND o.criado IS NOT NULL ORDER BY o.criado LIMIT 5", args).fetchall()
            if not rows:
                return {"ok": True, "resposta": f"Não achei OS com data de abertura{nome_setor}."}
            def dias(c):
                try:
                    return (_dt.date.fromisoformat(hoje_brt) - _dt.date.fromisoformat(str(c)[:10])).days
                except Exception:
                    return None
            d = dias(rows[0]["criado"])
            txt = f"A OS mais antiga{nome_setor} é a {rows[0]['so_nro']}, aberta em {str(rows[0]['criado'])[:10]}" + (f" ({d} dias)." if d is not None else ".")
            return {"ok": True, "resposta": txt + " Estas são as 5 mais antigas:", "itens": _itens(rows)}

        if _tem(t, "por status", "por situacao", "distribuicao"):
            rows = db.execute(f"SELECT COALESCE(o.status,'—') s, COUNT(*) n {base} GROUP BY o.status ORDER BY n DESC", args).fetchall()
            tot = sum(r["n"] for r in rows)
            return {"ok": True, "resposta": f"{tot} OS ativas{nome_setor}, por status:", "linhas": [f"{r['s']}: {r['n']}" for r in rows]}

        if _tem(t, "quem tem mais", "carga", "ranking"):
            if perfil != "admin":
                return _negado("a carga de trabalho da equipe")
            rows = db.execute(f"SELECT COALESCE(u.nome,'Sem responsável') nome, COUNT(*) n {base.replace('LEFT JOIN gspn_trabalho tr ON tr.so_nro=o.so_nro', 'LEFT JOIN gspn_trabalho tr ON tr.so_nro=o.so_nro LEFT JOIN usuarios u ON u.id=tr.responsavel_id')} GROUP BY u.id ORDER BY n DESC LIMIT 10", args).fetchall()
            return {"ok": True, "resposta": f"Carga de OS por pessoa{nome_setor}:", "linhas": [f"{r['nome']}: {r['n']}" for r in rows]}

        if _tem(t, "minhas os", "minha fila", "o que tenho", "quanto tenho"):
            n = db.execute(f"SELECT COUNT(*) {base} AND tr.responsavel_id=?", args + [usuario_id]).fetchone()[0]
            atr = db.execute(f"SELECT COUNT(*) {base} AND tr.responsavel_id=? AND o.app_data IS NOT NULL AND o.app_data < ?", args + [usuario_id, hoje_brt]).fetchone()[0]
            return {"ok": True, "resposta": f"Você tem {n} OS{nome_setor} no seu nome, {atr} com atendimento vencido." if n else f"Nenhuma OS{nome_setor} no seu nome agora."}
    except Exception:
        return None
    return None


def responder(db, texto, perfil, usuario_id, hoje_brt, hoje_iso, sem_gspn_const, setor_sql="o.area_auto", buscar_web=None):
    t = _corrigir(_norm(texto))
    if len(t) < 3:
        return {"ok": False, "resposta": "Escreva uma pergunta, por exemplo: " + SUGESTOES[0]}

    # Sugestões e elogios: ela agradece e guarda para o gerente ler
    if _tem(t, *SUGESTAO) and "?" not in texto:
        registrar_retorno(db, usuario_id, perfil, "sugestao", texto)
        return {"ok": True, "tipo": "retorno", "resposta": "Obrigada pela sugestão! Já guardei para o gerente avaliar. Se virar regra ou melhoria, passo a usar."}
    if _tem(t, *ELOGIOS) and "?" not in texto and len(t) < 90:
        registrar_retorno(db, usuario_id, perfil, "elogio", texto)
        return {"ok": True, "tipo": "retorno", "resposta": "Que bom saber disso, obrigada! Continuo por aqui. Se tiver uma ideia para eu ajudar melhor, é só escrever \"sugestão: ...\"."}

    # Cor do aparelho: vem do código completo da OS; só diz a cor se um gerente já ensinou
    if _tem(t, "cor ", "cor do", "qual cor", "que cor") and perfil in PERFIS_OS:
        import conhecimento
        cod = None
        m = re.search(r"\b(\d{6,})\b", t)
        if m:
            r = db.execute("SELECT modelo FROM gspn_os WHERE so_nro=? AND ativa=1", [m.group(1)]).fetchone()
            cod = r["modelo"] if r else None
            if not r:
                return {"ok": True, "resposta": f"Não achei a OS {m.group(1)} entre as pendentes do GSPN."}
        else:
            m = re.search(r"sm-?[a-z]\d{3}[a-z0-9]{7,8}", t)
            cod = m.group(0).upper() if m else None
        if cod:
            p = conhecimento.separar_codigo(cod)
            if not p:
                return {"ok": True, "resposta": f"O modelo {cod} não tem o código completo com a cor, então não consigo dizer."}
            achada = cor_ensinada(db, cod)
            if achada:
                cor, origem = achada
                return {"ok": True, "tipo": "conhecimento", "resposta": f"{cod}: cor {cor} (final {p['cor']} no código).",
                        "fonte": {"nome": f"Cor registrada a partir de: {origem}", "link": conhecimento.link_google(f"Samsung SM-{p['modelo']} cor {p['cor']}"), "consulta": f"SM-{p['modelo']} cor {p['cor']}", "rotulo": "Conferir no Google"}}
            return {"ok": True, "tipo": "conhecimento", "resposta": f"No código {cod}, a cor é indicada por {p['cor']}, mas ninguém me ensinou o que {p['cor']} significa no SM-{p['modelo']}. Não vou chutar. Um gerente pode me ensinar em Memória da Morgana.",
                    "fonte": {"nome": "Pesquisa sugerida", "link": conhecimento.link_google(f"Samsung SM-{p['modelo']} {p['cor']} cor"), "consulta": f"SM-{p['modelo']} {p['cor']} cor", "rotulo": "Pesquisar no Google"}}

    # Modelos Samsung: nome comercial <-> código interno (base curada + confirmação nas OS do sistema)
    import conhecimento
    # Código completo: "o que é SM-S911BZKRZTO" -> modelo, cor e região
    mc = re.search(r"sm-?[a-z]\d{3}[a-z]{3,4}[a-z0-9]{1,2}[a-z]{2,3}", t)
    if mc:
        d = conhecimento.decodificar(mc.group(0).upper())
        if d:
            achado = conhecimento.achar_codigo(d["prefixo"].lower())
            nome = achado[0] if achado else None
            cor = f"cor {d['cor']} (pelo padrão do código; confira no aparelho)" if d["cor"] else f"cor não identificada (código {d['cor_codigo']}); não vou chutar"
            return {"ok": True, "tipo": "conhecimento", "resposta": f"{mc.group(0).upper()}: {nome or 'modelo ' + d['prefixo']}, {cor}" + (", versão Brasil (ZTO)." if d["brasil"] else "."),
                    "fonte": {"nome": conhecimento.FONTE, "link": conhecimento.link_google("Samsung " + mc.group(0).upper()), "consulta": "Samsung " + mc.group(0).upper(), "rotulo": "Conferir no Google"}}
    # Cor + modelo: "quantas OS de S23 preto"
    cor_pedida = conhecimento.cor_no_texto(t)
    if cor_pedida and _tem(t, "os", "ordem", "ordens", "quantas", "quantos", "aparelho", "tem"):
        achado = conhecimento.achar_nome(t)
        if achado:
            if perfil not in PERFIS_OS:
                return _negado("as ordens de serviço")
            nome, cod = achado
            n = db.execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1 AND modelo LIKE ?", [cod + "_Z" + conhecimento.LETRA_POR_COR[cor_pedida] + "%"]).fetchone()[0]
            tot = db.execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1 AND modelo LIKE ?", [cod + "%"]).fetchone()[0]
            return {"ok": True, "tipo": "conhecimento",
                    "resposta": f"{n} OS ativa(s) de {nome} {cor_pedida} (de {tot} do modelo). A cor foi lida do código do aparelho; OS sem cor no código não entram na conta.",
                    "fonte": {"nome": "Códigos das OS do próprio sistema + padrão de cores Samsung", "link": conhecimento.link_google(f"Samsung {nome} cor {cor_pedida} código do modelo"), "consulta": f"{nome} {cor_pedida}", "rotulo": "Conferir no Google"}}
    if _tem(t, "modelo", "codigo", "interno", "sm-", "sm "):
        achado = conhecimento.achar_nome(t)
        if achado:
            nome, cod = achado
            n = db.execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1 AND modelo LIKE ?", [cod + "%"]).fetchone()[0] if perfil in PERFIS_OS else None
            conf = f" Há {n} OS ativa(s) com esse código no sistema." if n else ""
            return {"ok": True, "tipo": "conhecimento",
                    "resposta": f"O {nome} usa o código {cod}. A letra depois do número indica a região (no Brasil costuma ser B, como em {cod}B).{conf} Confira no GSPN antes de pedir peça.",
                    "fonte": {"nome": conhecimento.FONTE, "link": conhecimento.link_google(f"Samsung {nome} código do modelo {cod}"), "consulta": f"Samsung {nome} código do modelo", "rotulo": "Conferir no Google"}}
        rev = conhecimento.achar_codigo(t)
        if rev:
            nome, cod = rev
            return {"ok": True, "tipo": "conhecimento", "resposta": f"{cod} é o {nome}.",
                    "fonte": {"nome": conhecimento.FONTE, "link": conhecimento.link_google(f"Samsung {cod}"), "consulta": f"Samsung {cod}", "rotulo": "Conferir no Google"}}
        if _tem(t, "galaxy", "samsung", " s2", " a1", " a3", " a5", " z flip", " z fold", "sm-"):
            q = re.sub(r"\s+", " ", re.sub(r"\b(qual|e|o|a|do|da|de|que|me|diz|fala)\b", " ", t)).strip()
            if not re.search(r"\d{6,}|@", q):
                return {"ok": True, "tipo": "conhecimento", "resposta": "Esse modelo ainda não está na minha lista, e não vou chutar o código. Posso abrir a pesquisa pronta no Google; depois um gerente pode me ensinar a resposta certa.",
                        "fonte": {"nome": "Google (pesquisa sugerida)", "link": conhecimento.link_google("Samsung " + q + " código do modelo SM"), "consulta": "Samsung " + q + " código do modelo SM", "rotulo": "Pesquisar no Google"}}

    # Pesquisa na internet (Google), só quando pedirem, sempre com a fonte
    import web
    if web.pede_web(t):
        q = web.limpar_consulta(t)
        if q is None:
            return {"ok": False, "resposta": "Não pesquiso na internet com número de OS, e-mail, CPF ou dados de cliente. Reescreva só com o assunto."}
        if len(q) < 3:
            return {"ok": False, "resposta": "O que você quer que eu pesquise? Ex.: pesquise no Google código de erro E-12 máquina de lavar."}
        r = (buscar_web or web.pesquisar)(q)
        fonte = {"nome": "Google", "link": r["link"], "consulta": q}
        if r["ok"]:
            return {"ok": True, "tipo": "web", "resposta": f"Pesquisei no Google por \"{q}\". Isto veio de fora do sistema; confira a fonte antes de usar.",
                    "fontes": r["resultados"], "fonte": fonte}
        motivo = "A pesquisa direta ainda não está ligada neste servidor." if r.get("motivo") == "sem_chave" else "Não consegui consultar o Google agora."
        return {"ok": True, "tipo": "web", "resposta": f"{motivo} Abra a busca pronta no Google:", "fontes": [], "fonte": fonte}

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

    if _tem(t, "sem gspn", "nao abriu", "ainda nao abri", "entrada no gspn"):
        if perfil not in ("admin", "balcao"):
            return _negado("a fila do Balcão")
        base = """FROM ssam_os WHERE aberta=1 AND situacao<>?
            AND date(COALESCE(substr(entrada,1,10), substr(primeira_leitura,1,10))) >= date(?, '-30 days')"""
        n = db.execute("SELECT COUNT(*) " + base + " AND gspn_checagem='ausente'", [sem_gspn_const, hoje_brt]).fetchone()[0]
        nv = db.execute("SELECT COUNT(*) " + base + " AND COALESCE(gspn_checagem,'')<>'ausente'", [sem_gspn_const, hoje_brt]).fetchone()[0]
        return {"ok": True, "resposta": f"{n} OS do SSAM (até 30 dias) foram conferidas no GSPN e realmente não têm entrada. Outras {nv} não apareceram na leitura do GSPN, mas ainda não foram conferidas uma a uma, então não dá para afirmar que faltam. A lista está em Entrada no GSPN (Balcão)."}

    try:
        import casos as _casos
        _r = _casos.responder(db, t) if perfil in PERFIS_OS else None
    except Exception:
        _r = None
    if _r:
        return _r
    _r = _por_pessoa_e_dia(db, t, perfil, hoje_brt)
    if _r:
        return _r
    _r = _inteligencia(db, t, perfil, usuario_id, hoje_brt, setor_sql)
    if _r:
        return _r

    # Consulta de uma OS pelo número (6+ dígitos)
    m = re.search(r"\b(\d{6,})\b", t)
    if m:
        if perfil not in PERFIS_OS:
            return _negado("as ordens de serviço")
        r = db.execute(f"SELECT o.so_nro, o.cliente, o.modelo, o.status, o.motivo, o.app_data, o.criado, o.tipo_servico, {setor_sql} AS setor FROM gspn_os o WHERE o.so_nro = ? AND o.ativa=1", [m.group(1)]).fetchone()
        if not r:
            return {"ok": True, "resposta": f"Não achei a OS {m.group(1)} entre as pendentes do GSPN. Ela pode já ter sido concluída ou ainda não ter sido lida."}
        nome = SETORES_NOME.get(r["setor"], r["setor"])
        txt = f"OS {r['so_nro']}: {r['cliente'] or '—'}, {r['modelo'] or '—'}. Fila: {nome}. Status {r['status'] or '—'}" + (f" ({r['motivo']})" if r["motivo"] else "") + f". Atendimento previsto: {r['app_data'] or 'sem data'}." + (lambda a: f" Cor: {a[0]}." if a else "")(cor_ensinada(db, r["modelo"]))
        try:
            import cerebro
            txt += " Próximo passo: " + cerebro.proximo_passo(r["status"], r["motivo"], r["setor"], r["tipo_servico"])
        except Exception:
            pass
        return {"ok": True, "resposta": txt}

    # OS pelo nome do cliente ou modelo: "OS da Maria", "cliente João", "modelo S911"
    m = re.search(r"(?:\bos (?:do|da|de|dos|das) |\bcliente |\bmodelo |\bnome )([a-z0-9][a-z0-9 \-]{2,40})$", t)
    if m:
        if perfil not in PERFIS_OS:
            return _negado("as ordens de serviço")
        import busca
        achados = busca.buscar(db, m.group(1).strip(), perfil, setor_sql)
        if not achados:
            return {"ok": True, "resposta": f"Não achei OS com \"{m.group(1).strip()}\"."}
        return {"ok": True, "resposta": f"Achei {len(achados)} OS com \"{m.group(1).strip()}\"." + (" Mostrando as primeiras." if len(achados) >= 12 else ""),
                "linhas": [f"{a['numero']} · {a['cliente']} · {a['modelo']} ({a['origem']})" for a in achados[:8]]}

    # Fila + situação juntas: "OS vencidas no MX", "o que vence hoje no balcão"
    for chave, slug in SETOR_PALAVRAS:
        if chave in t and _tem(t, "vencid", "atrasad", "hoje", "vence") and not _tem(t, "quantas", "quantos"):
            if perfil not in PERFIS_OS:
                return _negado("as filas de OS")
            cond, args = ("o.app_data < ?", [hoje_brt]) if _tem(t, "vencid", "atrasad") else ("o.app_data = ?", [hoje_brt])
            rows = db.execute(f"SELECT o.so_nro, o.cliente, o.modelo, o.status, o.app_data FROM gspn_os o WHERE o.ativa=1 AND {setor_sql}=? AND o.app_data IS NOT NULL AND {cond} ORDER BY o.app_data LIMIT 8", [slug] + args).fetchall()
            n = db.execute(f"SELECT COUNT(*) FROM gspn_os o WHERE o.ativa=1 AND {setor_sql}=? AND o.app_data IS NOT NULL AND {cond}", [slug] + args).fetchone()[0]
            qual = "vencidas" if "<" in cond else "para hoje"
            return {"ok": True, "resposta": f"Fila {SETORES_NOME[slug]}: {n} OS {qual}." + (" Mostrando as 8 primeiras." if n > 8 else ""), "itens": _itens(rows)}

    # Quantas OS por fila/setor
    if _tem(t, "quantas", "quantos", "total") and (_tem(t, " os", "ordem", "ordens", "aparelho", "fila") or True):
        for chave, slug in SETOR_PALAVRAS:
            if chave in t:
                if perfil not in PERFIS_OS:
                    return _negado("as filas de OS")
                n = db.execute(f"SELECT COUNT(*) FROM gspn_os o WHERE o.ativa=1 AND {setor_sql}=?", [slug]).fetchone()[0]
                atr = db.execute(f"SELECT COUNT(*) FROM gspn_os o WHERE o.ativa=1 AND {setor_sql}=? AND o.app_data IS NOT NULL AND o.app_data < ?", [slug, hoje_brt]).fetchone()[0]
                return {"ok": True, "resposta": f"Fila {SETORES_NOME[slug]}: {n} OS ativas, {atr} com atendimento vencido."}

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

    try:
        import cerebro
        kb, sug = cerebro.responder_conhecimento(texto)
        if kb:
            return kb
        if sug:
            return {"ok": False, "resposta": "Ainda não entendi essa pergunta.", "quis_dizer": sug}
    except Exception:
        pass
    return {"ok": False, "resposta": "Ainda não entendi essa pergunta. Tente algo como: " + "; ".join(SUGESTOES[:3]) + ". Se for assunto de fora do sistema, escreva \"pesquise no Google ...\"."}


# ───────────────────────── Memória validada e métricas ─────────────────────────
TABELAS = """
CREATE TABLE IF NOT EXISTS ia_perguntas (
    id INTEGER PRIMARY KEY AUTOINCREMENT, usuario_id INTEGER, perfil TEXT, texto TEXT,
    entendeu INTEGER, via_regra INTEGER DEFAULT 0, util INTEGER, em TEXT DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS ia_regras (
    id INTEGER PRIMARY KEY AUTOINCREMENT, pergunta TEXT NOT NULL, pergunta_norm TEXT NOT NULL, resposta TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pendente',   -- pendente | aprovada | rejeitada | desativada | substituida
    versao INTEGER NOT NULL DEFAULT 1, proposta_por INTEGER, proposta_em TEXT DEFAULT (datetime('now')),
    decidido_por INTEGER, decidido_em TEXT, usos INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS ia_retornos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, usuario_id INTEGER, perfil TEXT, tipo TEXT NOT NULL,  -- elogio | sugestao
    texto TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'novo', em TEXT DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS ia_cores (
    id INTEGER PRIMARY KEY AUTOINCREMENT, modelo TEXT NOT NULL, sufixo TEXT NOT NULL, cor TEXT NOT NULL,
    ensinada_por INTEGER, fonte TEXT, em TEXT DEFAULT (datetime('now')), UNIQUE (modelo, sufixo));
CREATE INDEX IF NOT EXISTS ix_ia_regras_norm ON ia_regras (pergunta_norm, status);
"""


def garantir_tabelas(db):
    db.executescript(TABELAS)


def regra_aprovada(db, texto):
    """Só regras APROVADAS por um gerente respondem; correspondência exata da pergunta normalizada."""
    r = db.execute("SELECT id, resposta FROM ia_regras WHERE status='aprovada' AND pergunta_norm=? ORDER BY versao DESC LIMIT 1", [_norm(texto)]).fetchone()
    if r:
        db.execute("UPDATE ia_regras SET usos = usos + 1 WHERE id=?", [r["id"]])
    return r


def registrar_pergunta(db, usuario_id, perfil, texto, entendeu, via_regra):
    cur = db.execute("INSERT INTO ia_perguntas (usuario_id, perfil, texto, entendeu, via_regra) VALUES (?,?,?,?,?)",
                     [usuario_id, perfil, texto[:300], 1 if entendeu else 0, 1 if via_regra else 0])
    return cur.lastrowid


def propor_regra(db, usuario_id, pergunta, resposta):
    pergunta, resposta = (pergunta or "").strip()[:300], (resposta or "").strip()[:800]
    if len(_norm(pergunta)) < 3 or len(resposta) < 3:
        return None
    cur = db.execute("INSERT INTO ia_regras (pergunta, pergunta_norm, resposta, proposta_por) VALUES (?,?,?,?)",
                     [pergunta, _norm(pergunta), resposta, usuario_id])
    return cur.lastrowid


def decidir_regra(db, regra_id, acao, admin_id):
    r = db.execute("SELECT * FROM ia_regras WHERE id=?", [regra_id]).fetchone()
    if not r:
        return None
    novo = {"aprovar": "aprovada", "rejeitar": "rejeitada", "desativar": "desativada"}.get(acao)
    if not novo:
        return None
    versao = r["versao"]
    if novo == "aprovada":
        ant = db.execute("SELECT MAX(versao) FROM ia_regras WHERE pergunta_norm=? AND status IN ('aprovada','substituida')", [r["pergunta_norm"]]).fetchone()[0] or 0
        versao = ant + 1
        db.execute("UPDATE ia_regras SET status='substituida' WHERE pergunta_norm=? AND status='aprovada'", [r["pergunta_norm"]])
    db.execute("UPDATE ia_regras SET status=?, versao=?, decidido_por=?, decidido_em=datetime('now') WHERE id=?", [novo, versao, admin_id, regra_id])
    return novo


def metricas(db):
    tot = db.execute("SELECT COUNT(*) FROM ia_perguntas").fetchone()[0]
    ent = db.execute("SELECT COUNT(*) FROM ia_perguntas WHERE entendeu=1").fetchone()[0]
    av = db.execute("SELECT COUNT(*) FROM ia_perguntas WHERE util IS NOT NULL").fetchone()[0]
    ut = db.execute("SELECT COUNT(*) FROM ia_perguntas WHERE util=1").fetchone()[0]
    nao = db.execute("SELECT texto, COUNT(*) n FROM ia_perguntas WHERE entendeu=0 GROUP BY texto ORDER BY n DESC, MAX(id) DESC LIMIT 8").fetchall()
    return {"perguntas": tot, "entendidas": ent, "pct_entendidas": round(ent * 100 / tot) if tot else None,
            "avaliadas": av, "uteis": ut, "pct_uteis": round(ut * 100 / av) if av else None,
            "regras_pendentes": db.execute("SELECT COUNT(*) FROM ia_regras WHERE status='pendente'").fetchone()[0],
            "regras_aprovadas": db.execute("SELECT COUNT(*) FROM ia_regras WHERE status='aprovada'").fetchone()[0],
            "mais_nao_entendidas": [{"texto": r["texto"], "vezes": r["n"]} for r in nao]}
