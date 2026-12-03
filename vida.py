"""Vida digital da Morgana: um ciclo com finalidade (observar, refletir, aprender, planejar, agir, avaliar, evoluir),
diário persistente, objetivos de longo prazo e memória de experiências.

Este módulo NÃO substitui nada: ele junta o que já existe (reflexao, saber, evolucao, iniciativa, biblioteca) num ciclo só
e acrescenta o que faltava. Regras que ela segue aqui:
- Só roda um ciclo quando algo mudou ou quando virou o dia. Nada de atividade só para parecer ocupada.
- Ela observa, anota, planeja e SUGERE. Regra, conhecimento, permissão e objetivo novo só valem com aprovação do gerente.
- Não finge emoção nem inventa necessidade: cada achado traz o número que o justifica, o benefício e o risco.
"""
import datetime as dt
import difflib
import hashlib
import json

DDL = """
CREATE TABLE IF NOT EXISTS ia_vida_ciclos (id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, inicio TEXT DEFAULT (datetime('now','-3 hours')),
  fim TEXT, origem TEXT, tipo TEXT, assinatura TEXT, estado TEXT, resumo TEXT);
CREATE TABLE IF NOT EXISTS ia_diario (id INTEGER PRIMARY KEY AUTOINCREMENT, ciclo_id INTEGER, data TEXT, etapa TEXT, texto TEXT,
  criado_em TEXT DEFAULT (datetime('now','-3 hours')));
CREATE TABLE IF NOT EXISTS ia_achados (id INTEGER PRIMARY KEY AUTOINCREMENT, chave TEXT UNIQUE, titulo TEXT, detalhe TEXT, gravidade INTEGER,
  opcoes TEXT, escolhida INTEGER DEFAULT 0, motivo TEXT, status TEXT DEFAULT 'aberto', dias_vistos INTEGER DEFAULT 1, trocas INTEGER DEFAULT 0,
  primeira TEXT, ultima TEXT, resolvido_em TEXT, silenciar_ate TEXT);
CREATE TABLE IF NOT EXISTS ia_experiencias (id INTEGER PRIMARY KEY AUTOINCREMENT, chave TEXT UNIQUE, tipo TEXT, licao TEXT, n INTEGER DEFAULT 0,
  ok INTEGER DEFAULT 0, atualizado_em TEXT);
CREATE TABLE IF NOT EXISTS ia_objetivos (id INTEGER PRIMARY KEY AUTOINCREMENT, titulo TEXT NOT NULL, descricao TEXT, metrica TEXT, alvo INTEGER,
  inicial INTEGER, atual INTEGER, prazo TEXT, origem TEXT DEFAULT 'gerente', status TEXT DEFAULT 'ativo', motivo TEXT, risco TEXT,
  criado_em TEXT, decidido_em TEXT, decidido_por INTEGER, concluido_em TEXT);
CREATE TABLE IF NOT EXISTS ia_objetivo_hist (objetivo_id INTEGER, data TEXT, valor INTEGER, PRIMARY KEY (objetivo_id, data));
"""
PERMISSOES = [
    ("ciclo_vida", "sozinha", "Observar, refletir, anotar no diário, planejar e avaliar os próprios resultados"),
    ("sugerir_objetivo", "sozinha", "Sugerir objetivos e melhorias, sempre com benefício e risco"),
    ("definir_objetivo", "aprovacao", "Um objetivo sugerido por ela só passa a valer depois de um gerente aprovar"),
    ("mudar_personalidade", "proibida", "Mudar a própria personalidade, regras fundamentais ou permissões"),
]
ETAPAS = [("observar", "Observei"), ("refletir", "Refleti"), ("aprender", "Aprendi"), ("planejar", "Planejei"),
          ("agir", "Agi"), ("avaliar", "Avaliei"), ("evoluir", "Evoluí")]
# métrica: (nome, sentido, de quem)
METRICAS = {"vencidas": ("OS vencidas", "baixar", "loja"), "sem_resp": ("OS sem responsável", "baixar", "loja"),
            "paradas": ("OS paradas", "baixar", "loja"), "sobrecarga": ("pessoas sobrecarregadas", "baixar", "loja"),
            "pct_entendidas": ("perguntas que eu entendo (%)", "subir", "eu"), "pct_uteis": ("respostas que ajudam (%)", "subir", "eu"),
            "duvidas_pendentes": ("dúvidas minhas esperando resposta", "baixar", "eu")}
MAX_CICLOS_DIA = 8


def garantir(db):
    db.executescript(DDL)
    try:
        import evolucao
        evolucao.garantir(db)
        for acao, nivel, desc in PERMISSOES:
            db.execute("INSERT OR IGNORE INTO ia_permissoes (acao, nivel, descricao) VALUES (?,?,?)", (acao, nivel, desc))
    except Exception:
        pass


def _d(s):
    return dt.date.fromisoformat((s or "")[:10])


def _um(db, sql, *a):
    try:
        r = db.execute(sql, a).fetchone()
        return (r[0] if r else 0) or 0
    except Exception:
        return 0


def _br(iso):
    return f"{iso[8:10]}/{iso[5:7]}" if iso and len(iso) >= 10 else ""


# ── 1) Observar ─────────────────────────────────────────────────────────────
def observar(db, hoje):
    """Fotografia do que ela consegue ver agora. Só leitura."""
    e = {}
    try:
        import reflexao
        reflexao.garantir(db); e.update(reflexao.medir(db, hoje))
    except Exception:
        pass
    try:
        import assistente
        assistente.garantir_tabelas(db); m = assistente.metricas(db)
        e.update(perguntas=m["perguntas"], avaliadas=m["avaliadas"], pct_entendidas=m["pct_entendidas"], pct_uteis=m["pct_uteis"],
                 regras_aprovadas=m["regras_aprovadas"], regras_pendentes=m["regras_pendentes"])
    except Exception:
        pass
    try:
        import saber
        saber.garantir(db)
    except Exception:
        pass
    e["duvidas_pendentes"] = _um(db, "SELECT COUNT(*) FROM ia_duvidas WHERE status='pendente'")
    e["duvidas_velhas"] = _um(db, "SELECT COUNT(*) FROM ia_duvidas WHERE status='pendente' AND date(criada_em) <= date(?, '-3 days')", hoje)
    e["propostas_abertas"] = _um(db, "SELECT COUNT(*) FROM ia_propostas WHERE estado IN ('nova','reaberta')")
    e["propostas_velhas"] = _um(db, "SELECT COUNT(*) FROM ia_propostas WHERE estado IN ('nova','reaberta') AND date(criada_em) <= date(?, '-7 days')", hoje)
    e["reflexoes_novas"] = _um(db, "SELECT COUNT(*) FROM ia_reflexoes WHERE status='nova'")
    e["bib_docs"] = _um(db, "SELECT COUNT(*) FROM bib_docs WHERE ativo=1 AND oficial=1")
    e["bib_revisar"] = _um(db, "SELECT COUNT(*) FROM bib_docs WHERE ativo=1 AND oficial=1 AND revisar=1")
    e["bib_sem_texto"] = _um(db, "SELECT COUNT(*) FROM bib_docs WHERE ativo=1 AND oficial=1 AND sem_texto=1")
    e["bib_antigos"] = _um(db, "SELECT COUNT(*) FROM bib_docs WHERE ativo=1 AND oficial=1 AND date(enviado_em) <= date(?, '-365 days')", hoje)
    ult = None
    try:
        r = db.execute("SELECT MAX(COALESCE(concluida_em, iniciada_em)) FROM gspn_execucoes WHERE status='ok'").fetchone()
        ult = r[0] if r else None
    except Exception:
        pass
    try:
        import tarefas
        e["rotinas_problema"] = tarefas.problemas(db, dt.datetime.utcnow() - dt.timedelta(hours=3))
    except Exception:
        e["rotinas_problema"] = 0
    e["ultima_leitura"] = (ult or "")[:10] or None
    e["dias_sem_leitura"] = (_d(hoje) - _d(ult)).days if ult else None
    try:
        import llm
        e["ia_apoio"] = bool(llm.estado(db)["configurado"])
    except Exception:
        e["ia_apoio"] = False
    return e


SO_EFEITO = ("reflexoes_novas", "propostas_abertas", "propostas_velhas")   # criados pelo próprio ciclo: não contam como "mudou"


def _assinatura(e):
    base = {k: x for k, x in e.items() if k not in SO_EFEITO}
    return hashlib.sha1(json.dumps(base, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _mudancas(e, ant):
    """O que mudou desde o ciclo anterior, em frases curtas com número."""
    if not ant:
        return []
    nomes = {"vencidas": "OS vencidas", "sem_resp": "OS sem responsável", "paradas": "OS paradas", "sobrecarga": "pessoas sobrecarregadas",
             "perguntas": "perguntas recebidas", "duvidas_pendentes": "dúvidas minhas pendentes", "propostas_abertas": "propostas abertas",
             "bib_docs": "informativos na biblioteca", "regras_aprovadas": "respostas ensinadas", "pct_entendidas": "% de perguntas entendidas",
             "pct_uteis": "% de respostas úteis"}
    out = []
    for k, nome in nomes.items():
        a, b = ant.get(k), e.get(k)
        if a is None or b is None or a == b:
            continue
        out.append(f"{nome}: {a} → {b}")
    return out


# ── 2) Refletir: achados com opções comparadas ──────────────────────────────
def _op(acao, beneficio, risco, esforco, passos, b=3, r=1):
    return {"acao": acao, "beneficio": beneficio, "risco": risco, "esforco": esforco, "passos": passos, "nota": b * 2 - r - esforco}


def _contradicoes(db):
    rs = db.execute("SELECT id, pergunta, pergunta_norm, resposta FROM ia_regras WHERE status='aprovada' ORDER BY id DESC LIMIT 250").fetchall()
    out = []
    for i, a in enumerate(rs):
        for b in rs[i + 1:]:
            if abs(len(a["pergunta_norm"]) - len(b["pergunta_norm"])) > 12:
                continue
            if difflib.SequenceMatcher(None, a["pergunta_norm"], b["pergunta_norm"]).ratio() >= 0.86 and \
               difflib.SequenceMatcher(None, a["resposta"][:300], b["resposta"][:300]).ratio() < 0.55:
                out.append((a["pergunta"], b["pergunta"]))
                if len(out) >= 3:
                    return out
    return out


def refletir(db, hoje, e):
    """Devolve os achados de agora. Cada um: o problema, o número que prova, e opções com benefício, risco e esforço."""
    A = []

    def ach(chave, titulo, detalhe, gravidade, opcoes):
        A.append({"chave": chave, "titulo": titulo, "detalhe": detalhe, "gravidade": gravidade, "opcoes": opcoes})

    try:   # as 5 automações: atraso, falha, resultado fora do normal (quem decide é o gerente)
        import tarefas
        for a_ in tarefas.achados(db, dt.datetime.utcnow() - dt.timedelta(hours=3)):
            ach(a_["chave"], a_["titulo"], a_["detalhe"], a_["gravidade"], a_["opcoes"])
    except Exception:
        pass
    dsl = e.get("dias_sem_leitura")
    if dsl is not None and dsl >= 2 and _d(hoje).weekday() < 5:
        ach("sem_leitura", f"Estou há {dsl} dias sem ler o GSPN", f"A última leitura foi em {_br(e['ultima_leitura'])}. Sem ela eu fico cega: avisos, prazos e radar ficam com dado velho.", 5, [
            _op("Conferir a tarefa agendada das 09:40 no computador da loja", "Volto a enxergar as OS todo dia", "Nenhum", 1,
                ["Ver se o computador estava ligado às 09:40", "Abrir o Claude e conferir se a tarefa rodou", "Rodar a leitura manualmente hoje"], b=5, r=0),
            _op("Fazer só a leitura manual de hoje", "Resolve hoje", "O problema volta amanhã se a tarefa estiver quebrada", 1, ["Pedir a leitura do GSPN agora"], b=3, r=2)])
    if (e.get("perguntas") or 0) >= 20 and (e.get("pct_entendidas") or 100) < 70:
        ach("nao_entendo", f"Só entendo {e['pct_entendidas']}% das perguntas", f"De {e['perguntas']} perguntas, muitas ficaram sem resposta. Cada uma é alguém da equipe que saiu sem ajuda.", 4, [
            _op("Você me ensina as mais repetidas em Dúvidas", "Resposta certa, com a sua palavra, e vale para sempre", "Nenhum", 2,
                ["Abrir Dúvidas", "Responder as 3 perguntas mais repetidas", "Eu confiro em 3 dias se o número subiu"], b=5, r=0),
            _op("Ligar a IA gratuita de apoio", "Respondo mais coisas sem você precisar ensinar", "Depende de serviço de fora; a resposta pode vir menos precisa", 1,
                ["Criar a chave gratuita", "Colar em Configurações da Morgana"], b=4, r=2)])
    if (e.get("avaliadas") or 0) >= 10 and (e.get("pct_uteis") or 100) < 60:
        ach("nao_ajudo", f"Só {e['pct_uteis']}% das minhas respostas avaliadas ajudaram", "A equipe marcou várias respostas como 'não ajudou'. Entender a pergunta não basta se a resposta não serve.", 4, [
            _op("Revisar comigo as respostas mal avaliadas", "Corrige a causa", "Nenhum", 2, ["Abrir as propostas de revisão", "Corrigir ou desativar a resposta ruim"], b=5, r=0)])
    if e.get("duvidas_velhas", 0) >= 3:
        ach("duvidas_paradas", f"Tenho {e['duvidas_velhas']} perguntas esperando você há mais de 3 dias", "São coisas que eu não sei e que só o gerente pode me dizer. Enquanto isso, respondo 'não sei' para a equipe.", 3, [
            _op("Responder 3 por dia", "Em poucos dias eu zero a fila", "Nenhum", 1, ["Abrir Dúvidas", "Responder ou marcar 'não se aplica'"], b=4, r=0),
            _op("Eu passo a perguntar menos", "Menos fila para você", "Eu aprendo mais devagar", 1, ["Você me diz e eu reduzo"], b=2, r=2)])
    if e.get("propostas_velhas", 0) >= 5:
        ach("propostas_paradas", f"{e['propostas_velhas']} propostas minhas estão sem decisão há mais de uma semana", "Proposta parada não melhora nada. Aprovar ou recusar me ensina o que vale a pena sugerir.", 2, [
            _op("Decidir as 5 de maior prioridade", "Eu aprendo seu estilo e paro de sugerir o que você recusa", "Nenhum", 1, ["Abrir Evolução da IA", "Aprovar ou recusar"], b=3, r=0)])
    if e.get("bib_revisar", 0):
        ach("bib_revisar", f"{e['bib_revisar']} informativo(s) da biblioteca sem código", "Sem o código do IT/ESI eu não sei qual é a versão mais nova e não uso o documento nas respostas.", 3, [
            _op("Corrigir o código na Biblioteca", "O documento passa a valer nas respostas", "Nenhum", 1, ["Abrir Biblioteca", "Clicar em Corrigir e preencher tipo, código e versão"], b=4, r=0)])
    if e.get("bib_sem_texto", 0):
        ach("bib_sem_texto", f"{e['bib_sem_texto']} informativo(s) que eu não consigo ler", "São PDFs escaneados (só imagem). Eu guardo o arquivo, mas não respondo por ele.", 2, [
            _op("Baixar de novo no GSPN em PDF com texto", "Eu passo a responder por ele", "Nenhum", 2, ["Baixar o original no GSPN", "Anexar de novo na Biblioteca"], b=4, r=0)])
    if e.get("bib_antigos", 0):
        ach("bib_antigo", f"{e['bib_antigos']} informativo(s) com mais de um ano", "Pode ter saído versão nova no GSPN. Eu respondo pela última que recebi, que pode estar velha.", 2, [
            _op("Conferir no GSPN se saiu versão nova", "Evita orientar a equipe com regra antiga", "Nenhum", 2, ["Abrir Biblioteca", "Conferir os mais antigos no GSPN", "Anexar a versão nova se houver"], b=3, r=0)])
    try:
        cs = _contradicoes(db)
        if cs:
            ach("contradicao", f"Tenho respostas diferentes para perguntas quase iguais ({len(cs)})", "Exemplo: “" + cs[0][0][:70] + "” e “" + cs[0][1][:70] + "”. Uma das duas pode estar errada ou velha.", 4, [
                _op("Você me diz qual das duas vale", "Eu paro de me contradizer", "Nenhum", 1, ["Abrir as respostas ensinadas", "Desativar a que está errada"], b=5, r=0)])
    except Exception:
        pass
    velhas = _um(db, "SELECT COUNT(*) FROM ia_regras WHERE status='aprovada' AND COALESCE(usos,0)=0 AND date(decidido_em) <= date(?, '-120 days')", hoje)
    if velhas >= 5:
        ach("regra_velha", f"{velhas} respostas que aprendi nunca foram usadas em 4 meses", "Conhecimento que ninguém usa pode estar desatualizado ou escrito de um jeito que ninguém pergunta.", 1, [
            _op("Revisar e desativar o que não serve mais", "Memória limpa erra menos", "Nenhum", 2, ["Abrir as respostas ensinadas", "Desativar as antigas sem uso"], b=2, r=0)])
    try:
        import saber
        for t in saber.taxa_destrave(db):
            if t["n"] >= 5 and t["pct"] < 30:
                ach("cobranca_fraca:" + t["status"], f"Minhas cobranças em “{t['status']}” quase não destravam ({t['pct']}%)", f"De {t['n']} cobranças nesse status, poucas fizeram a OS andar. Cobrar a pessoa talvez não seja o caminho aqui.", 3, [
                    _op("Avisar o gerente em vez de cobrar a pessoa", "Chega em quem pode destravar (peça, cliente, Samsung)", "Mais avisos para você", 1, ["Você aprova e eu mudo o destino desse aviso"], b=4, r=1),
                    _op("Mudar o tom da cobrança", "Pode melhorar a resposta", "Pode não mudar nada", 1, ["Abrir Reflexões", "Editar o tom da cobrança"], b=2, r=1)])
                break
    except Exception:
        pass
    for o in objetivos(db, hoje)["ativos"]:
        if o.get("ritmo") == "atrasado":
            ach(f"objetivo:{o['id']}", f"O objetivo “{o['titulo']}” está fora do ritmo", f"Começou em {o['inicial']}, está em {o['atual']} e o alvo é {o['alvo']} até {_br(o['prazo'])}. No ritmo atual não chega.", 3, [
                _op("Atacar a causa principal esta semana", "Volta para o ritmo", "Tira tempo de outra coisa", 2, ["Abrir Reflexões e ver a sugestão ligada a esse número", "Escolher um responsável", "Eu confiro em 3 dias"], b=4, r=1),
                _op("Rever o prazo ou o alvo", "Objetivo realista motiva mais", "Pode virar costume adiar", 1, ["Abrir Diário", "Ajustar o objetivo"], b=2, r=2)])
    return sorted(A, key=lambda x: -x["gravidade"])


# ── 3) Aprender: experiências que ficam ─────────────────────────────────────
def _exp(db, chave, tipo, licao, n, ok, hoje):
    r = db.execute("SELECT licao, n, ok FROM ia_experiencias WHERE chave=?", (chave,)).fetchone()
    if r and r["licao"] == licao and r["n"] == n and r["ok"] == ok:
        return False
    db.execute("""INSERT INTO ia_experiencias (chave, tipo, licao, n, ok, atualizado_em) VALUES (?,?,?,?,?,?)
                  ON CONFLICT(chave) DO UPDATE SET tipo=excluded.tipo, licao=excluded.licao, n=excluded.n, ok=excluded.ok, atualizado_em=excluded.atualizado_em""",
               (chave, tipo, licao, n, ok, hoje))
    return True


def aprender(db, hoje):
    """Tira lições do que já aconteceu de verdade (resultados medidos), não de palpite."""
    novas = []
    try:
        import iniciativa
        for r in db.execute("""SELECT tipo, SUM(resultado='melhorou') ok, COUNT(*) n FROM ia_reflexoes
                               WHERE status='aceita' AND resultado IS NOT NULL GROUP BY tipo HAVING n>=2""").fetchall():
            nome = iniciativa.TIPOS.get(r["tipo"], r["tipo"]); ok = r["ok"] or 0
            lic = f"Quando sugiro agir em {nome}, melhora {ok} de {r['n']} vezes." + (" Vale insistir." if ok * 2 >= r["n"] else " Preciso de outra abordagem.")
            if _exp(db, "reflexao:" + r["tipo"], "funcionou" if ok * 2 >= r["n"] else "nao_funcionou", lic, r["n"], ok, hoje):
                novas.append(lic)
    except Exception:
        pass
    try:
        import saber
        for t in saber.taxa_destrave(db):
            lic = f"Cobrar OS em “{t['status']}” destrava {t['pct']}% das vezes ({t['n']} cobranças)."
            if _exp(db, "cobranca:" + t["status"], "funcionou" if t["pct"] >= 50 else "nao_funcionou", lic, t["n"], round(t["n"] * t["pct"] / 100), hoje):
                novas.append(lic)
    except Exception:
        pass
    reab = _um(db, "SELECT COUNT(*) FROM ia_propostas WHERE estado='reaberta'")
    resol = _um(db, "SELECT COUNT(*) FROM ia_propostas WHERE estado='resolvida'")
    if reab + resol >= 2:
        lic = f"De {reab + resol} correções aprovadas em mim, {resol} seguraram e {reab} voltaram a dar erro."
        if _exp(db, "correcoes", "correcao", lic, reab + resol, resol, hoje):
            novas.append(lic)
    corr = _um(db, "SELECT COUNT(*) FROM ia_regras WHERE status='substituida'")
    if corr:
        lic = f"Fui corrigida {corr} vez(es) em respostas que eu dava. Uso sempre a versão mais nova e guardo a antiga só como histórico."
        if _exp(db, "corrigida", "correcao", lic, corr, corr, hoje):
            novas.append(lic)
    resp = _um(db, "SELECT COUNT(*) FROM ia_duvidas WHERE status='respondida'")
    if resp:
        lic = f"Aprendi {resp} coisa(s) perguntando direto ao gerente. Perguntar funciona melhor que adivinhar."
        if _exp(db, "perguntar", "funcionou", lic, resp, resp, hoje):
            novas.append(lic)
    return novas


# ── 4/5/6) Planejar, agir e avaliar ─────────────────────────────────────────
def _escolher(ops, anterior=None, trocar=False):
    ordem = sorted(range(len(ops)), key=lambda i: -ops[i]["nota"])
    if trocar and anterior is not None and len(ops) > 1:
        ordem = [i for i in ordem if i != anterior] or ordem
    return ordem[0]


def planejar_e_agir(db, hoje, achados, ciclo_id):
    """Grava os achados, escolhe a melhor opção (ou revê a escolha se não resolveu) e leva os graves para Reflexões."""
    vistos, plano, revistas, levados = set(), [], [], 0
    for a in achados:
        vistos.add(a["chave"])
        r = db.execute("SELECT * FROM ia_achados WHERE chave=?", (a["chave"],)).fetchone()
        if r and r["status"] == "ignorado" and (r["silenciar_ate"] or "") >= hoje:
            continue
        if r and r["status"] == "aberto":
            dias = r["dias_vistos"] + (1 if r["ultima"] != hoje else 0)
            trocar = dias >= 4 and r["ultima"] != hoje and (dias - 1) % 3 == 0 and len(a["opcoes"]) > 1
            esc = _escolher(a["opcoes"], r["escolhida"], trocar) if trocar else min(r["escolhida"], len(a["opcoes"]) - 1)
            motivo = r["motivo"]
            if trocar and esc != r["escolhida"]:
                motivo = f"Revi minha decisão: sugeri “{a['opcoes'][r['escolhida'] if r['escolhida'] < len(a['opcoes']) else 0]['acao']}” por {dias - 1} dias e não resolveu."
                revistas.append(a["titulo"])
            db.execute("UPDATE ia_achados SET titulo=?, detalhe=?, gravidade=?, opcoes=?, escolhida=?, motivo=?, dias_vistos=?, trocas=trocas+?, ultima=? WHERE id=?",
                       (a["titulo"], a["detalhe"], a["gravidade"], json.dumps(a["opcoes"], ensure_ascii=False), esc, motivo, dias, 1 if motivo != r["motivo"] else 0, hoje, r["id"]))
        else:
            esc = _escolher(a["opcoes"])
            o = a["opcoes"][esc]
            motivo = "Escolhi a opção de maior benefício com menor risco e esforço." if len(a["opcoes"]) > 1 else "Só vejo um caminho seguro."
            db.execute("""INSERT INTO ia_achados (chave, titulo, detalhe, gravidade, opcoes, escolhida, motivo, status, dias_vistos, primeira, ultima)
                          VALUES (?,?,?,?,?,?,?, 'aberto', 1, ?, ?)
                          ON CONFLICT(chave) DO UPDATE SET titulo=excluded.titulo, detalhe=excluded.detalhe, gravidade=excluded.gravidade, opcoes=excluded.opcoes,
                            escolhida=excluded.escolhida, motivo=excluded.motivo, status='aberto', dias_vistos=1, trocas=0, primeira=excluded.primeira,
                            ultima=excluded.ultima, resolvido_em=NULL, silenciar_ate=NULL""",
                       (a["chave"], a["titulo"], a["detalhe"], a["gravidade"], json.dumps(a["opcoes"], ensure_ascii=False), esc, motivo, hoje, hoje))
            if a["gravidade"] >= 3:   # iniciativa: o que é importante chega no gerente sem ele perguntar (Reflexões)
                try:
                    import reflexao
                    tipo = "vida_" + a["chave"].split(":")[0]
                    d = db.execute("SELECT SUM(status='aceita') a, SUM(status='descartada') d FROM ia_reflexoes WHERE tipo=?", (tipo,)).fetchone()
                    parei = ((d["a"] or 0) + (d["d"] or 0)) >= 3 and (d["a"] or 0) / ((d["a"] or 0) + (d["d"] or 0)) < 0.2   # o gerente costuma descartar: não insisto
                    if not parei and not reflexao._recente(db, tipo, hoje, 7):
                        db.execute("INSERT INTO ia_reflexoes (data, tipo, titulo, observacao, hipotese, sugestao) VALUES (?,?,?,?,?,?)",
                                   (hoje, tipo, a["titulo"], a["detalhe"], f"Benefício: {o['beneficio']}. Risco: {o['risco']}.", o["acao"] + "."))
                        levados += 1
                except Exception:
                    pass
        plano.append((a, esc))
    # avaliar: o que estava aberto e não apareceu mais foi resolvido
    resolvidos = []
    for r in db.execute("SELECT * FROM ia_achados WHERE status='aberto'").fetchall():
        if r["chave"] in vistos:
            continue
        db.execute("UPDATE ia_achados SET status='resolvido', resolvido_em=? WHERE id=?", (hoje, r["id"]))
        try:
            ops = json.loads(r["opcoes"] or "[]"); acao = ops[min(r["escolhida"], len(ops) - 1)]["acao"] if ops else ""
        except Exception:
            acao = ""
        dias = (_d(hoje) - _d(r["primeira"])).days
        base = r["chave"].split(":")[0]
        e = db.execute("SELECT n, ok FROM ia_experiencias WHERE chave=?", ("achado:" + base,)).fetchone()
        n, ok = ((e["n"] if e else 0) + 1), ((e["ok"] if e else 0) + 1)
        _exp(db, "achado:" + base, "funcionou", f"“{r['titulo']}” se resolveu em {dias} dia(s)" + (f" depois de eu sugerir: {acao}." if acao else "."), n, ok, hoje)
        resolvidos.append(r["titulo"])
    return plano, revistas, resolvidos, levados


# ── Objetivos de longo prazo ────────────────────────────────────────────────
def _valor(e, metrica):
    v = e.get(metrica)
    return int(v) if v is not None else None


def objetivos(db, hoje, e=None):
    garantir(db)
    out = {"ativos": [], "propostos": [], "concluidos": []}
    for r in db.execute("SELECT * FROM ia_objetivos WHERE status IN ('ativo','proposto','pausado') OR (status='concluido' AND date(concluido_em) >= date(?, '-30 days')) ORDER BY id DESC", (hoje,)).fetchall():
        o = dict(r)
        o["metrica_nome"] = METRICAS.get(o["metrica"] or "", ("", "", ""))[0]
        if o["metrica"] and o["inicial"] is not None and o["alvo"] is not None and o["atual"] is not None:
            tot = o["inicial"] - o["alvo"]
            o["pct"] = 100 if tot == 0 else max(0, min(100, round(100 * (o["inicial"] - o["atual"]) / tot)))
            prox = next((p for p in (25, 50, 75, 100) if p > o["pct"]), 100)
            o["marco"] = round(o["inicial"] - tot * prox / 100)
            o["ritmo"] = "sem prazo"
            if o["prazo"] and o["status"] == "ativo":
                total_d = max(1, (_d(o["prazo"]) - _d(o["criado_em"])).days); passou = (_d(hoje) - _d(o["criado_em"])).days
                esperado = min(100, round(100 * passou / total_d))
                o["esperado"] = esperado
                o["ritmo"] = "no ritmo" if o["pct"] >= esperado - 15 else ("atrasado" if passou >= 5 else "começando")
        (out["ativos"] if o["status"] in ("ativo", "pausado") else out["propostos"] if o["status"] == "proposto" else out["concluidos"]).append(o)
    return out


def criar_objetivo(db, hoje, titulo, metrica=None, alvo=None, prazo=None, descricao=None, origem="gerente", motivo=None, risco=None, uid=None, e=None):
    titulo = (titulo or "").strip()[:160]
    if len(titulo) < 4:
        return None
    if metrica and metrica not in METRICAS:
        return None
    try:
        alvo = int(alvo) if metrica else None
        if prazo:
            _d(prazo)
    except Exception:
        return None
    atual = _valor(e or observar(db, hoje), metrica) if metrica else None
    if metrica and atual is not None and ((METRICAS[metrica][1] == "baixar" and atual <= alvo) or (METRICAS[metrica][1] == "subir" and atual >= alvo)):
        return None   # já está no alvo: não é objetivo, é só manter
    cur = db.execute("""INSERT INTO ia_objetivos (titulo, descricao, metrica, alvo, inicial, atual, prazo, origem, status, motivo, risco, criado_em, decidido_em, decidido_por)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (titulo, (descricao or "")[:400], metrica or None, alvo, atual, atual, prazo or None, origem,
                      "ativo" if origem == "gerente" else "proposto", motivo, risco, hoje, hoje if origem == "gerente" else None, uid))
    return cur.lastrowid


def decidir_objetivo(db, oid, acao, uid, hoje):
    r = db.execute("SELECT * FROM ia_objetivos WHERE id=?", (oid,)).fetchone()
    novo = {"aprovar": "ativo", "recusar": "recusado", "pausar": "pausado", "retomar": "ativo", "concluir": "concluido", "arquivar": "arquivado"}.get(acao)
    if not r or not novo:
        return False
    if acao == "aprovar" and r["status"] != "proposto":
        return False
    db.execute("UPDATE ia_objetivos SET status=?, decidido_em=?, decidido_por=?, concluido_em=CASE WHEN ?='concluido' THEN ? ELSE concluido_em END, criado_em=CASE WHEN ?='aprovar' THEN ? ELSE criado_em END WHERE id=?",
               (novo, hoje, uid, novo, hoje, acao, hoje, oid))
    return True


def _acompanhar_objetivos(db, hoje, e):
    """Atualiza o número de cada objetivo, conclui os que chegaram e sugere novos (que só valem se aprovados)."""
    notas = []
    for r in db.execute("SELECT * FROM ia_objetivos WHERE status='ativo' AND metrica IS NOT NULL").fetchall():
        v = _valor(e, r["metrica"])
        if v is None:
            continue
        db.execute("INSERT OR REPLACE INTO ia_objetivo_hist (objetivo_id, data, valor) VALUES (?,?,?)", (r["id"], hoje, v))
        db.execute("UPDATE ia_objetivos SET atual=?, inicial=COALESCE(inicial, ?) WHERE id=?", (v, v, r["id"]))
        sentido = METRICAS[r["metrica"]][1]
        if r["alvo"] is not None and ((sentido == "baixar" and v <= r["alvo"]) or (sentido == "subir" and v >= r["alvo"])):
            db.execute("UPDATE ia_objetivos SET status='concluido', concluido_em=? WHERE id=?", (hoje, r["id"]))
            dias = (_d(hoje) - _d(r["criado_em"])).days
            _exp(db, f"objetivo:{r['id']}", "funcionou", f"Objetivo cumprido: “{r['titulo']}” em {dias} dia(s).", 1, 1, hoje)
            notas.append(f"Objetivo cumprido: “{r['titulo']}” ({v}).")
    # sugerir: número ruim por vários dias e ninguém cuidando dele
    def livre(m):
        return not db.execute("SELECT 1 FROM ia_objetivos WHERE metrica=? AND (status IN ('ativo','proposto','pausado') OR (status='recusado' AND date(decidido_em) >= date(?, '-30 days')))", (m, hoje)).fetchone()
    try:
        de = (_d(hoje) - dt.timedelta(days=7)).isoformat()
        for m in db.execute("SELECT chave, alvo FROM ia_metas").fetchall():
            k = m["chave"]
            if k not in METRICAS or not livre(k):
                continue
            ds = [x["valor"] for x in db.execute("SELECT valor FROM ia_metricas WHERE chave=? AND data>=? ORDER BY data", (k, de)).fetchall()]
            atual = _valor(e, k)
            if len(ds) >= 5 and atual and sum(1 for x in ds if x > m["alvo"]) >= 5 and atual > m["alvo"]:
                alvo = max(m["alvo"], round(atual * 0.7))
                if alvo < atual:
                    criar_objetivo(db, hoje, f"Baixar {METRICAS[k][0]} de {atual} para {alvo}", k, alvo, (_d(hoje) + dt.timedelta(days=30)).isoformat(),
                                   origem="morgana", motivo=f"Esse número ficou acima da sua meta ({m['alvo']}) em {sum(1 for x in ds if x > m['alvo'])} dos últimos {len(ds)} dias.",
                                   risco="Nenhum para o sistema. Exige atenção da equipe por 30 dias.", e=e)
                    notas.append(f"Sugeri um objetivo: baixar {METRICAS[k][0]} de {atual} para {alvo}.")
    except Exception:
        pass
    if (e.get("perguntas") or 0) >= 30 and (e.get("pct_entendidas") or 100) < 80 and livre("pct_entendidas"):
        criar_objetivo(db, hoje, f"Entender 85% das perguntas da equipe (hoje {e['pct_entendidas']}%)", "pct_entendidas", 85, (_d(hoje) + dt.timedelta(days=45)).isoformat(),
                       origem="morgana", motivo="Cada pergunta sem resposta é alguém que saiu sem ajuda. Com você me ensinando as mais repetidas eu chego lá.",
                       risco="Nenhum. Depende de respostas suas em Dúvidas.", e=e)
        notas.append("Sugeri um objetivo meu: entender 85% das perguntas.")
    return notas


# ── 7) Evoluir: desempenho próprio e limitações ─────────────────────────────
def limitacoes(db, e):
    L = ["Não fico acordada o tempo todo: eu acordo a cada leitura do GSPN, quando alguém abre o painel e quando você pede.",
         "Só enxergo o GSPN e o SSAM pela leitura da manhã feita no computador da loja. Se ela não roda, eu trabalho com dado velho.",
         "Não mudo regra, conhecimento, permissão nem minha personalidade sozinha. Eu proponho e você decide.",
         "Não pesquiso na internet por conta própria: só quando alguém pede, e sempre mostro a fonte."]
    if not e.get("ia_apoio"):
        L.append("A IA de apoio está desligada: eu só respondo o que está nos dados, na biblioteca ou o que me ensinaram.")
    if e.get("bib_sem_texto"):
        L.append("Não leio PDF escaneado (só imagem).")
    return L


def evoluir(db, hoje, e):
    """Compara meu desempenho com o de uma semana atrás e, se houver motivo, registra UMA proposta de melhoria para mim."""
    notas = []
    r = db.execute("SELECT estado FROM ia_vida_ciclos WHERE data <= date(?, '-7 days') AND estado IS NOT NULL ORDER BY id DESC LIMIT 1", (hoje,)).fetchone()
    ant = json.loads(r["estado"]) if r else {}
    for k, nome in (("pct_entendidas", "entendimento"), ("pct_uteis", "utilidade")):
        a, b = ant.get(k), e.get(k)
        if a is not None and b is not None and a != b:
            notas.append(f"Meu {nome} foi de {a}% para {b}% em uma semana.")
    try:
        import evolucao
        ok = False
        a, b = ant.get("pct_entendidas"), e.get("pct_entendidas")
        if a is not None and b is not None and b <= a - 10:
            ok = evolucao._propor(db, f"vida:queda_entender:{hoje[:7]}", "melhoria_morgana", "Rever por que passei a entender menos perguntas",
                                  f"Caí de {a}% para {b}% em uma semana. Benefício: recuperar a confiança da equipe. Risco: nenhum; é só revisar as perguntas novas sem resposta.", impacto=4, esforco=2, risco=1)
        elif e.get("bib_sem_texto"):
            ok = evolucao._propor(db, "vida:ler_escaneado", "melhoria_morgana", "Aprender a ler PDF escaneado",
                                  "Hoje eu guardo, mas não leio informativo que é só imagem. Benefício: responder por todos os informativos. Risco e custo: precisa de um leitor de imagem (OCR), que é uma mudança no programa feita por pessoa.", impacto=3, esforco=4, risco=1)
        elif not e.get("ia_apoio") and (e.get("perguntas") or 0) >= 30 and (e.get("pct_entendidas") or 100) < 75:
            ok = evolucao._propor(db, "vida:ligar_apoio", "melhoria_morgana", "Ligar a IA gratuita de apoio",
                                  "Benefício: responder perguntas que hoje ficam sem resposta. Risco: depende de serviço externo gratuito, com limite diário; as perguntas saem sem dado pessoal.", impacto=3, esforco=1, risco=2)
        if ok:
            notas.append("Registrei uma proposta de melhoria para mim, para você decidir.")
    except Exception:
        pass
    return notas


# ── O ciclo ─────────────────────────────────────────────────────────────────
def _nota(db, ciclo_id, hoje, etapa, texto):
    if texto:
        db.execute("INSERT INTO ia_diario (ciclo_id, data, etapa, texto) VALUES (?,?,?,?)", (ciclo_id, hoje, etapa, texto[:900]))


def ciclo(db, hoje, origem="automatico", forcar=False):
    """Roda um ciclo se houver motivo: algo mudou, virou o dia ou o gerente pediu. Devolve o resumo ou None (nada a fazer)."""
    garantir(db)
    e = observar(db, hoje)
    ass = _assinatura(e)
    ult = db.execute("SELECT * FROM ia_vida_ciclos WHERE fim IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    hoje_n = _um(db, "SELECT COUNT(*) FROM ia_vida_ciclos WHERE data=?", hoje)
    if not forcar and ult and ((ult["assinatura"] == ass and ult["data"] == hoje) or hoje_n >= MAX_CICLOS_DIA):
        return None
    ant = json.loads(ult["estado"]) if ult and ult["estado"] else None
    leve = bool(ult and ult["assinatura"] == ass and not forcar)
    cid = db.execute("INSERT INTO ia_vida_ciclos (data, origem, tipo, assinatura, estado) VALUES (?,?,?,?,?)",
                     (hoje, origem, "leve" if leve else "completo", ass, json.dumps(e, ensure_ascii=False, default=str))).lastrowid
    res = {"ciclo_id": cid, "tipo": "leve" if leve else "completo", "achados": 0, "resolvidos": 0, "licoes": 0}

    def passo(fn):
        try:
            return fn()
        except Exception as ex:  # noqa: BLE001 - um passo com erro não derruba o ciclo
            res.setdefault("falhas", []).append(str(ex)[:120])
            return None

    mud = _mudancas(e, ant)
    if leve:
        _nota(db, cid, hoje, "observar", "Olhei tudo de novo e nada mudou desde o último ciclo. Não inventei tarefa: só revi o que sei e meus objetivos.")
    else:
        _nota(db, cid, hoje, "observar", ("Desde a última vez: " + "; ".join(mud[:6]) + ".") if mud else
              (f"Primeira fotografia: {e.get('vencidas', 0)} OS vencidas, {e.get('paradas', 0)} paradas, {e.get('perguntas', 0)} perguntas recebidas, {e.get('bib_docs', 0)} informativos na biblioteca." if not ant
               else "Os números principais estão iguais, mas alguma coisa de fundo mudou; conferi tudo."))
    achados = passo(lambda: refletir(db, hoje, e)) or []
    res["achados"] = len(achados)
    _nota(db, cid, hoje, "refletir", ("Encontrei " + str(len(achados)) + " ponto(s) que merecem atenção. O mais sério: " + achados[0]["titulo"] + ".") if achados
          else "Não achei problema novo no que eu consigo ver.")
    try:   # aprendizado com as conversas (ciclo que já existia): só se estiver atrasado
        import evolucao
        passo(lambda: evolucao.rodar_se_atrasado(db))
    except Exception:
        pass
    lic = passo(lambda: aprender(db, hoje)) or []
    res["licoes"] = len(lic)
    _nota(db, cid, hoje, "aprender", (" ".join(lic[:3])) if lic else ("" if leve else "Nenhum resultado novo para tirar lição hoje."))
    pl = passo(lambda: planejar_e_agir(db, hoje, achados, cid)) or ([], [], [], 0)
    plano, revistas, resolvidos, levados = pl
    res["resolvidos"] = len(resolvidos)
    if plano:
        txt = "Prioridades: " + " ".join(f"{i + 1}) {a['titulo']}: {a['opcoes'][esc]['acao']}." for i, (a, esc) in enumerate(plano[:3]))
        ja = db.execute("SELECT texto FROM ia_diario WHERE etapa='planejar' AND ciclo_id<? AND texto LIKE 'Prioridades:%' ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
        _nota(db, cid, hoje, "planejar", f"As {len(plano[:3])} prioridades continuam as mesmas do ciclo anterior." if ja and ja["texto"] == txt[:900] else txt)
    if revistas:
        _nota(db, cid, hoje, "planejar", "Revi decisões que não estavam resolvendo: " + "; ".join(revistas[:3]) + ". Troquei a sugestão.")
    obj = passo(lambda: _acompanhar_objetivos(db, hoje, e)) or []
    agi = ([f"Levei {levados} ponto(s) importante(s) para Reflexões, com benefício e risco."] if levados else []) + obj
    _nota(db, cid, hoje, "agir", " ".join(agi) if agi else ("" if leve else "Nada que eu possa fazer sozinha agora. O que depende de você está em Prioridades."))
    _nota(db, cid, hoje, "avaliar", ("Deixou de ser problema desde a última vez: " + "; ".join(resolvidos[:4]) + ".") if resolvidos else
          ("" if leve or not ant else "Nenhum ponto antigo foi resolvido ainda; sigo acompanhando."))
    ev = passo(lambda: evoluir(db, hoje, e)) or []
    _nota(db, cid, hoje, "evoluir", " ".join(ev))
    db.execute("UPDATE ia_vida_ciclos SET fim=datetime('now','-3 hours'), resumo=? WHERE id=?", (json.dumps(res, ensure_ascii=False), cid))
    db.commit()
    return res


# ── Identidade: a história dela, tirada dos registros ───────────────────────
def historia(db, hoje):
    nasc = None
    for sql in ("SELECT MIN(date(em,'-3 hours')) FROM ia_perguntas", "SELECT MIN(date(inicio,'-3 hours')) FROM ia_ciclos", "SELECT MIN(data) FROM ia_metricas", "SELECT MIN(data) FROM ia_vida_ciclos"):
        try:
            v = db.execute(sql).fetchone()[0]
            if v and (not nasc or v < nasc):
                nasc = v
        except Exception:
            pass
    marcos = []

    def marco(data, texto):
        if data:
            marcos.append({"data": data[:10], "texto": texto})
    marco(nasc, "Meu primeiro registro: comecei a trabalhar no painel.")
    for n in (100, 500, 1000, 5000):
        try:
            r = db.execute("SELECT date(em,'-3 hours') FROM ia_perguntas ORDER BY id LIMIT 1 OFFSET ?", (n - 1,)).fetchone()
            marco(r[0] if r else None, f"Respondi minha pergunta número {n}.")
        except Exception:
            pass
    for sql, txt in (("SELECT MIN(date(decidido_em,'-3 hours')) FROM ia_regras WHERE status='aprovada'", "Primeira resposta que o gerente me ensinou."),
                     ("SELECT MIN(data) FROM ia_reflexoes", "Primeira vez que refleti sozinha sobre os números da loja."),
                     ("SELECT MIN(date(respondida_em)) FROM ia_duvidas WHERE status='respondida'", "Primeira dúvida minha respondida pelo gerente."),
                     ("SELECT MIN(date(enviado_em)) FROM bib_docs", "Primeiro informativo Samsung na minha biblioteca."),
                     ("SELECT MIN(data) FROM ia_vida_ciclos", "Comecei meu diário e meu ciclo de vida digital."),
                     ("SELECT MIN(concluido_em) FROM ia_objetivos WHERE status='concluido'", "Primeiro objetivo cumprido.")):
        try:
            marco(db.execute(sql).fetchone()[0], txt)
        except Exception:
            pass
    marcos.sort(key=lambda m: m["data"])
    return {"nascimento": nasc, "dias": (_d(hoje) - _d(nasc)).days if nasc else 0, "marcos": marcos}


def painel(db, hoje):
    garantir(db)
    ult = db.execute("SELECT * FROM ia_vida_ciclos WHERE fim IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    e = json.loads(ult["estado"]) if ult and ult["estado"] else observar(db, hoje)
    ciclos = []
    for c in db.execute("SELECT id, data, substr(inicio, 12, 5) hora, origem, tipo FROM ia_vida_ciclos WHERE fim IS NOT NULL ORDER BY id DESC LIMIT 6").fetchall():
        ns = [dict(n) for n in db.execute("SELECT etapa, texto FROM ia_diario WHERE ciclo_id=? ORDER BY id", (c["id"],)).fetchall()]
        ciclos.append({**dict(c), "notas": ns})
    ach = []
    for r in db.execute("SELECT * FROM ia_achados WHERE status='aberto' ORDER BY gravidade DESC, primeira LIMIT 8").fetchall():
        a = dict(r)
        try:
            a["opcoes"] = json.loads(a["opcoes"] or "[]")
        except Exception:
            a["opcoes"] = []
        ach.append(a)
    h = historia(db, hoje)
    return {"historia": h, "ciclos": ciclos, "total_ciclos": _um(db, "SELECT COUNT(*) FROM ia_vida_ciclos"), "achados": ach,
            "resolvidos": [dict(r) for r in db.execute("SELECT titulo, resolvido_em FROM ia_achados WHERE status='resolvido' ORDER BY resolvido_em DESC LIMIT 5").fetchall()],
            "objetivos": objetivos(db, hoje), "licoes": [dict(r) for r in db.execute("SELECT tipo, licao, n, ok, atualizado_em FROM ia_experiencias ORDER BY atualizado_em DESC, id DESC LIMIT 12").fetchall()],
            "limitacoes": limitacoes(db, e), "etapas": ETAPAS,
            "regras": [dict(r) for r in db.execute("SELECT acao, nivel, descricao FROM ia_permissoes ORDER BY CASE nivel WHEN 'sozinha' THEN 0 WHEN 'aprovacao' THEN 1 ELSE 2 END, acao").fetchall()],
            "metricas": [{"chave": k, "nome": v[0], "sentido": v[1], "atual": e.get(k)} for k, v in METRICAS.items()]}


def silenciar_achado(db, aid, hoje, dias=30):
    r = db.execute("SELECT id FROM ia_achados WHERE id=? AND status='aberto'", (aid,)).fetchone()
    if not r:
        return False
    db.execute("UPDATE ia_achados SET status='ignorado', silenciar_ate=? WHERE id=?", ((_d(hoje) + dt.timedelta(days=dias)).isoformat(), aid))
    return True


# ── Conversa: ela conta do próprio histórico ────────────────────────────────
def responder(db, texto, perfil, hoje):
    import re
    import assistente
    t = assistente._norm(texto)
    adm = perfil == "admin"
    V = r"(voce|vc|tu|morgana)"
    if re.search(rf"\b(o que|oq) {V} (fez|andou fazendo|tem feito|esta fazendo|ta fazendo|anda fazendo)\b|\bseu diario\b|\bno que {V} (esta |ta |anda )?pensa", t):
        garantir(db)
        c = db.execute("SELECT id, data, substr(inicio,12,5) hora FROM ia_vida_ciclos WHERE fim IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
        if not c:
            return {"ok": True, "tipo": "vida", "resposta": "Ainda não tenho anotações no meu diário. Elas começam na próxima leitura do GSPN."}
        nomes = dict(ETAPAS)
        ns = db.execute("SELECT etapa, texto FROM ia_diario WHERE ciclo_id=? ORDER BY id", (c["id"],)).fetchall()
        if not adm:
            ns = [n for n in ns if n["etapa"] in ("observar", "aprender", "evoluir")]
        return {"ok": True, "tipo": "vida", "resposta": f"Meu último ciclo foi em {_br(c['data'])} às {c['hora']}. Resumo:",
                "linhas": [f"{nomes.get(n['etapa'], n['etapa'])}: {n['texto']}" for n in ns][:7] or ["Nada de novo para contar."]}
    if re.search(rf"\b(o que|oq) {V} (ja )?aprendeu\b|\bsuas licoes\b|\bsuas experiencias\b", t):
        garantir(db)
        ls = [r["licao"] for r in db.execute("SELECT licao FROM ia_experiencias ORDER BY atualizado_em DESC, id DESC LIMIT 6").fetchall()]
        return {"ok": True, "tipo": "vida", "resposta": "O que a experiência já me ensinou:" if ls else "Ainda não tenho resultado medido suficiente para chamar de lição. Eu só anoto o que os números confirmam.", "linhas": ls}
    if re.search(r"\b(seus|teus|quais sao seus|quais os seus) objetivos\b|\bobjetivos da morgana\b|\bobjetivos de longo prazo\b", t):
        o = objetivos(db, hoje)
        if not adm:
            return {"ok": True, "tipo": "vida", "resposta": f"Tenho {len(o['ativos'])} objetivo(s) em andamento, definidos com o gerente. Os detalhes ficam com ele."}
        ls = [f"{x['titulo']}" + (f" ({x['pct']}% do caminho, {x['ritmo']})" if x.get("pct") is not None else "") for x in o["ativos"]] + [f"Sugestão minha, esperando você: {x['titulo']}" for x in o["propostos"]]
        return {"ok": True, "tipo": "vida", "resposta": "Meus objetivos hoje:" if ls else "Ainda não temos objetivos de longo prazo. Você pode criar um em Diário, e eu acompanho todo dia.", "linhas": ls}
    if re.search(rf"\bsuas limitacoes\b|\bo que {V} nao (sabe|consegue|pode)( fazer)?\b", t):
        return {"ok": True, "tipo": "vida", "resposta": "Minhas limitações, sem enrolar:", "linhas": limitacoes(db, observar(db, hoje))}
    if re.search(rf"\b(sua historia|sua idade|quantos anos {V} tem|quando {V} nasceu|ha quanto tempo {V} existe)\b", t):
        h = historia(db, hoje)
        if not h["nascimento"]:
            return None
        return {"ok": True, "tipo": "vida", "resposta": f"Meu primeiro registro é de {_br(h['nascimento'])}/{h['nascimento'][:4]}: estou há {h['dias']} dias no painel. Não tenho idade de gente, mas tenho história:",
                "linhas": [f"{_br(m['data'])}/{m['data'][:4]}: {m['texto']}" for m in h["marcos"]][-6:]}
    return None
