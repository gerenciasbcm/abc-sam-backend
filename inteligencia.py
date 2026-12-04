"""Inteligência operacional da Morgana: vigia no servidor, conformidade das OS com a Samsung, achados e painel.

- Vigia: roda no servidor (não depende de página aberta). Enquanto há gente usando o painel, roda no máximo a cada
  INTERVALO_MIN minutos; sem ninguém online, roda na tarefa agendada diária (rodar_ciclo.py).
- Conformidade: cada OS ativa é conferida contra as regras lidas nos informativos (prazo, status, preenchimento).
  Estados: conforme | pendente (faltou dado para aplicar a regra) | divergencia.
- Achados: "O que identifiquei / Por que importa / O que recomendo / Evidências". Uma chave por assunto (sem repetir);
  quando o problema some dos dados, o achado fecha sozinho.
- Nada é alterado em OS, GSPN ou financeiro: ela só lê e sugere. Sem IA paga: tudo aqui é regra e consulta ao banco.
"""
import datetime as dt
import json
import sqlite3
import threading
import time

INTERVALO_MIN = 10
TABELAS = """
CREATE TABLE IF NOT EXISTS ia_conformidade (
    so_nro TEXT PRIMARY KEY, estado TEXT NOT NULL, itens TEXT, setor TEXT, analisada_em TEXT);
CREATE TABLE IF NOT EXISTS ia_alertas_vigia (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chave TEXT UNIQUE NOT NULL, tipo TEXT, gravidade TEXT NOT NULL DEFAULT 'atencao',
    identifiquei TEXT, importa TEXT, recomendo TEXT, evidencias TEXT, confianca TEXT, fonte TEXT,
    estado TEXT NOT NULL DEFAULT 'aberto',   -- aberto | aceito | descartado | resolvido
    vezes INTEGER NOT NULL DEFAULT 1, criado_em TEXT, visto_em TEXT, resolvido_em TEXT, decidido_por INTEGER);
CREATE TABLE IF NOT EXISTS ia_vigia (
    id INTEGER PRIMARY KEY AUTOINCREMENT, inicio TEXT, fim TEXT, origem TEXT, online INTEGER, os_analisadas INTEGER,
    divergencias INTEGER, achados_novos INTEGER, achados_resolvidos INTEGER, ms INTEGER, erro TEXT);
CREATE TABLE IF NOT EXISTS ia_cobrancas (usuario_id INTEGER, dia TEXT, total INTEGER, assinatura TEXT, dias_iguais INTEGER DEFAULT 0, PRIMARY KEY (usuario_id, dia));
CREATE TABLE IF NOT EXISTS ia_resumos (dia TEXT PRIMARY KEY, enviado_em TEXT);
CREATE TABLE IF NOT EXISTS ia_conf_hist (dia TEXT PRIMARY KEY, conforme INTEGER, pendente INTEGER, divergencia INTEGER);
CREATE TABLE IF NOT EXISTS ia_aprendizados (id INTEGER PRIMARY KEY AUTOINCREMENT, em TEXT, origem TEXT, texto TEXT, confianca TEXT);
CREATE TABLE IF NOT EXISTS sis_erros (id INTEGER PRIMARY KEY AUTOINCREMENT, em TEXT, origem TEXT, onde TEXT, tipo TEXT, mensagem TEXT, detalhe TEXT, usuario_id INTEGER);
CREATE TABLE IF NOT EXISTS ia_autoavaliacao (dia TEXT PRIMARY KEY, dados TEXT, atualizado_em TEXT);
CREATE TABLE IF NOT EXISTS ia_resp_bib (pergunta_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS ia_rotinas_dia (dia TEXT, rotina TEXT, ok INTEGER, erro TEXT, ms INTEGER, em TEXT, PRIMARY KEY (dia, rotina));
CREATE TABLE IF NOT EXISTS ia_investigacoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, indicador TEXT NOT NULL, aberta_em TEXT, valor_antes REAL, valor_piora REAL, causas TEXT, proposta TEXT,
    estado TEXT NOT NULL DEFAULT 'acompanhando',   -- acompanhando | melhorou | sem_efeito
    verificar_em TEXT, valor_depois REAL, fechada_em TEXT, tentativas INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS ia_tempos (id INTEGER PRIMARY KEY AUTOINCREMENT, em TEXT, ms INTEGER, ok INTEGER);
"""
_trava = threading.Lock()
_ultima_checagem = 0.0


def agora():
    return (dt.datetime.utcnow() - dt.timedelta(hours=3))


def _s(d):
    return d.strftime("%Y-%m-%d %H:%M:%S")


def garantir(db):
    db.executescript(TABELAS)
    for col in ("n_atual INTEGER", "n_decisao INTEGER", "decidido_em TEXT"):
        try:
            db.execute("ALTER TABLE ia_alertas_vigia ADD COLUMN " + col)
        except Exception:
            pass


def registrar_erro(db, origem, onde, exc=None, mensagem=None, detalhe=None, usuario_id=None):
    """Nada de falha silenciosa: todo erro inesperado fica guardado e aparece no painel Inteligência."""
    try:
        import traceback
        det = detalhe or ("".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[-1500:] if exc else None)
        db.execute("INSERT INTO sis_erros (em, origem, onde, tipo, mensagem, detalhe, usuario_id) VALUES (?,?,?,?,?,?,?)",
                   (_s(agora()), origem, (onde or "")[:200], type(exc).__name__ if exc else "aviso", (mensagem or str(exc) or "")[:400], det, usuario_id))
        db.commit()
    except Exception:
        pass


def marcar_resposta_biblioteca(db, pergunta_id):
    if pergunta_id:
        garantir(db); db.execute("INSERT OR IGNORE INTO ia_resp_bib (pergunta_id) VALUES (?)", (pergunta_id,))


def aprendi(db, origem, texto, confianca="alta"):
    db.execute("INSERT INTO ia_aprendizados (em, origem, texto, confianca) VALUES (?,?,?,?)", (_s(agora()), origem, texto, confianca))


def _q(db, sql, *a):
    try:
        return db.execute(sql, a).fetchall()
    except Exception:
        return []


def online(db):
    lim = _s(agora() - dt.timedelta(minutes=5))
    r = _q(db, "SELECT COUNT(*) n FROM ia_atividade WHERE ultima >= ?", lim)
    return r[0]["n"] if r else 0


# ---------- conformidade das OS ----------
def conferir_os(db, hoje):
    import sync_gspn
    ow = {x["so_nro"]: dict(x) for x in _q(db, "SELECT * FROM gspn_ow")}
    rows = _q(db, f"""SELECT o.so_nro, o.cliente, o.modelo, o.serie, o.tipo_servico, o.status, o.motivo, o.criado, o.garantia,
                      {sync_gspn.SETOR_SQL} AS setor,
                      (SELECT t.responsavel_id FROM gspn_trabalho t WHERE t.so_nro=o.so_nro) AS responsavel_id FROM gspn_os o WHERE o.ativa=1""")
    ts = _s(agora()); rel = sync_gspn.relogio(db)
    db.execute("DELETE FROM ia_conformidade")
    out = {"total": 0, "conforme": 0, "pendente": 0, "divergencia": 0, "tipos": {}, "por_pessoa": {}, "sem_dono": 0}
    for r in rows:
        r = dict(r)
        itens = []
        try:
            p = sync_gspn._prazos(r, ow.get(r["so_nro"]), hoje, rel)
        except Exception:
            p = {"sugestoes": [], "conferir": ["Não consegui calcular o prazo desta OS"]}
        for s in p.get("sugestoes") or []:
            if s.startswith(sync_gspn.SAMSUNG):
                t = s[len(sync_gspn.SAMSUNG):]
                tipo = ("horas_estourou" if "passou do limite" in t else "tecnico3" if "pelo técnico" in t else "descarte60" if "60 dias" in t else "entrega7" if "sem entrega" in t else "fora_prazo" if "fora do prazo" in t else
                        "pendente_sem_motivo" if "sem motivo" in t else "orcamento5" if "orçamento" in t else "horas")
                if tipo == "horas":
                    continue   # lembrete de regra em horas: o painel não mede horas, então não conta como divergência
                itens.append({"tipo": tipo, "texto": t, "fonte": "Guia do STCM / ESI 20240019"})
        falta = [n for n, v in (("modelo", r["modelo"]), ("número de série", r["serie"]), ("cliente", r["cliente"])) if not (v or "").strip()]
        if falta:
            itens.append({"tipo": "incompleta", "texto": "Informação ausente na OS: " + ", ".join(falta) + ". O ESI 20240019 exige dados completos do cliente e do produto.", "fonte": "ESI 20240019"})
        pend = list(p.get("conferir") or [])
        estado = "divergencia" if itens else ("pendente" if pend else "conforme")
        if estado == "pendente":
            itens = [{"tipo": "sem_dado", "texto": "Não consegui validar: " + "; ".join(pend) + ".", "fonte": "painel"}]
        db.execute("INSERT OR REPLACE INTO ia_conformidade (so_nro, estado, itens, setor, analisada_em) VALUES (?,?,?,?,?)",
                   (r["so_nro"], estado, json.dumps(itens, ensure_ascii=False), r["setor"], ts))
        out["total"] += 1; out[estado] += 1
        for i in itens:
            out["tipos"].setdefault(i["tipo"], []).append(r["so_nro"])
            if estado == "divergencia" and r.get("responsavel_id"):
                out["por_pessoa"].setdefault(r["responsavel_id"], {}).setdefault(i["tipo"], []).append(r["so_nro"])
        if estado == "divergencia" and not r.get("responsavel_id"):
            out["sem_dono"] += 1
    return out


# ---------- achados ----------
def _achado(db, vistos, chave, tipo, gravidade, identifiquei, importa, recomendo, evidencias, confianca, fonte, n=None):
    ts = _s(agora()); vistos.add(chave)
    if n is None:
        n = (evidencias or {}).get("total")
    ev = json.dumps(evidencias, ensure_ascii=False)
    a = db.execute("SELECT id, estado, n_decisao FROM ia_alertas_vigia WHERE chave=?", (chave,)).fetchone()
    if a:
        db.execute("UPDATE ia_alertas_vigia SET n_atual=? WHERE id=?", (n, a["id"]))
        if a["estado"] == "descartado" and n and a["n_decisao"] and n >= a["n_decisao"] * 1.5 and n - a["n_decisao"] >= 3:
            # você disse que não era problema, mas cresceu muito: trago de volta uma vez, explicando
            db.execute("UPDATE ia_alertas_vigia SET estado='aberto', vezes=vezes+1, identifiquei=?, evidencias=?, confianca=?, visto_em=?, n_decisao=NULL WHERE id=?",
                       (identifiquei + f" (você marcou que não era problema quando eram {a['n_decisao']}; cresceu, por isso trouxe de volta)", ev, confianca, ts, a["id"]))
            return 1
        if a["estado"] == "resolvido":   # o problema voltou
            db.execute("UPDATE ia_alertas_vigia SET estado='aberto', resolvido_em=NULL, vezes=vezes+1, identifiquei=?, evidencias=?, confianca=?, visto_em=?, gravidade=? WHERE id=?",
                       (identifiquei, ev, confianca, ts, gravidade, a["id"]))
            return 1
        db.execute("UPDATE ia_alertas_vigia SET identifiquei=?, evidencias=?, confianca=?, visto_em=?, gravidade=? WHERE id=?", (identifiquei, ev, confianca, ts, gravidade, a["id"]))
        return 0
    db.execute("""INSERT INTO ia_alertas_vigia (chave, tipo, gravidade, identifiquei, importa, recomendo, evidencias, confianca, fonte, criado_em, visto_em, n_atual)
                  VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (chave, tipo, gravidade, identifiquei, importa, recomendo, ev, confianca, fonte, ts, ts, n))
    return 1


TEXTOS = {
    "descarte60": ("grave", "{n} OS estão em Reparo Completo há mais de 60 dias",
                   "Pela Samsung, produto parado acima de 60 dias sem retirada segue o fluxo de descarte. Ficar parado ocupa espaço e vira anormalidade no STCM.",
                   "Fazer o último contato com o cliente, registrar e seguir o fluxo de descarte para as que não responderem."),
    "entrega7": ("grave", "{n} OS têm reparo concluído e produto não entregue há mais de 7 dias",
                 "Para a Samsung, reparo completo sem entrega por mais de 7 dias é anormalidade e pesa nos indicadores da loja.",
                 "Chamar os clientes para retirada (mensagem e ligação), registrar cada tentativa e dar baixa no GSPN quando entregar."),
    "fora_prazo": ("atencao", "{n} OS abertas estão fora do prazo total da Samsung (Balcão/Correios 3 dias, Domicílio 7)",
                   "Atendimento fora do prazo entra nas regras gerais de anormalidade mesmo sem outro problema.",
                   "Ver em cada uma o que trava (peça, cliente, SAW) e deixar status e motivo corretos no GSPN."),
    "pendente_sem_motivo": ("atencao", "{n} OS estão com status pendente sem motivo",
                            "A Samsung exige motivo em todo status pendente e contato regular com o cliente.",
                            "Preencher o motivo no GSPN e registrar o contato."),
    "orcamento5": ("atencao", "{n} orçamentos estão sem resposta do cliente há mais de 5 dias",
                   "Para a Samsung já é anormalidade depois de 5 dias; o painel só alerta em 7.",
                   "Cobrar o cliente hoje. Se quiser, mudo o alerta do painel de 7 para 5 dias: é só me autorizar."),
    "horas_estourou": ("grave", "{n} OS passaram dos prazos em horas da Samsung (SAW, peça entregue ou OQC) e seguem paradas desde a leitura anterior",
                       "São as etapas que a Samsung mede em horas. Paradas de um dia para o outro, já viraram anormalidade no STCM.",
                       "Resolver hoje: abrir o SAW, iniciar o reparo da peça que chegou ou concluir o OQC."),
    "tecnico3": ("atencao", "{n} OS aguardam diagnóstico ou reparo do técnico há mais de 3 dias no mesmo status",
                 "Para a Samsung, mais de 3 dias pendente com o técnico é anormalidade.",
                 "Ver com o técnico responsável o que trava e redistribuir se ele estiver sobrecarregado."),
    "incompleta": ("atencao", "{n} OS estão com informação ausente (modelo, série ou cliente)",
                   "Dados incompletos impedem conferir garantia e pedir peça, e o ESI 20240019 exige o cadastro completo.",
                   "Completar os dados na OS do GSPN."),
}


def _num(txt, n):
    """Concordância quando é uma só: '1 OS está', não '1 OS estão'."""
    if n != 1:
        return txt
    for a, b in ((" OS estão ", " OS está "), (" OS têm ", " OS tem "), (" OS passaram ", " OS passou "), (" seguem paradas", " segue parada"), (" OS aguardam ", " OS aguarda "),
                 (" OS abertas estão ", " OS aberta está "), (" orçamentos estão ", " orçamento está ")):
        txt = txt.replace(a, b)
    return txt


def _detectar(db, conf, hoje):
    vistos, novos = set(), 0
    ult = _q(db, "SELECT concluida_em FROM gspn_execucoes WHERE status='ok' ORDER BY id DESC LIMIT 1")
    lido = (ult[0]["concluida_em"] if ult else None) or ""
    velho = bool(lido) and lido[:10] < (hoje - dt.timedelta(days=2)).isoformat()
    confi = "baixa: a última leitura do GSPN é de " + lido[:10] if velho else ("alta: dados da leitura do GSPN de " + lido[:10] if lido else "média: não achei a data da última leitura do GSPN")
    for tipo, sos in conf["tipos"].items():
        if tipo not in TEXTOS:
            continue
        g, ident, imp, rec = TEXTOS[tipo]
        novos += _achado(db, vistos, "conf_" + tipo, "conformidade", g, _num(ident.format(n=len(sos)), len(sos)), imp, rec,
                         {"os": sos[:8], "total": len(sos)}, confi, "OS do GSPN no painel x Guia do STCM / ESI 20240019")
    try:   # radar de cobranças da Samsung (aprende com o grupo do WhatsApp e avisa antes da próxima cobrança)
        import cobrancas
        novos += cobrancas.detectar(db, hoje, vistos, _achado)
    except Exception as e:
        registrar_erro(db, "vigia", "radar de cobranças", e)
    # indicador piorando: vencidas hoje x uma semana atrás
    m = _q(db, "SELECT data, valor FROM ia_metricas WHERE chave='vencidas' ORDER BY data DESC LIMIT 8")
    if len(m) >= 4 and m[-1]["valor"] and m[0]["valor"] > m[-1]["valor"] * 1.1:
        novos += _achado(db, vistos, "piora_vencidas", "indicador", "atencao",
                         f"As OS vencidas subiram de {int(m[-1]['valor'])} para {int(m[0]['valor'])} desde {m[-1]['data'][8:10]}/{m[-1]['data'][5:7]}",
                         "A fila vencida está crescendo mais rápido do que a equipe resolve.", "Ver em Dashboard > Equipe quem está sobrecarregado e redistribuir.",
                         {"leituras": [f"{x['data']}: {int(x['valor'])}" for x in m]}, "alta: números das minhas leituras diárias", "ia_metricas", n=int(m[0]["valor"]))
    # avisos meus no chat sem ninguém dizer que resolveu
    lim = _s(agora() - dt.timedelta(days=1))
    av = _q(db, "SELECT a.id, a.chave, c.nome, a.criado_em FROM chat_avisos a JOIN chat_conversas c ON c.id=a.conversa_id WHERE a.estado='aberto' AND a.criado_em < datetime(?, '+3 hours')", lim)
    if av:
        novos += _achado(db, vistos, "chat_sem_retorno", "pendencia", "atencao", f"{len(av)} aviso(s) meus no Chat Interno estão há mais de um dia sem ninguém dizer que resolveu",
                         "Pendência comentada no chat e esquecida costuma virar atraso.", "Abrir a conversa e responder se foi resolvido (basta escrever: resolvido).",
                         {"conversas": sorted({(a["nome"] or "conversa direta") for a in av})[:6]}, "alta", "Chat Interno", n=len(av))
    # lacuna de conhecimento: perguntas que não soube responder
    nr = _q(db, "SELECT texto FROM ia_perguntas WHERE entendeu=0 AND em >= datetime('now','-7 days') ORDER BY id DESC LIMIT 40")
    if len(nr) >= 3:
        novos += _achado(db, vistos, "lacuna_perguntas", "conhecimento", "info", f"Não soube responder {len(nr)} pergunta(s) nos últimos 7 dias",
                         "Cada pergunta sem resposta é alguém que ficou sem ajuda.", "Me ensinar as mais comuns (escreva: ensine: pergunta = resposta) ou anexar o informativo na Biblioteca.",
                         {"perguntas": [x["texto"][:90] for x in nr[:6]]}, "alta", "registro de perguntas", n=len(nr))
    # peças paradas há muito tempo
    pp = _q(db, "SELECT COUNT(*) n FROM pecas WHERE date(data_entrada) <= date(?, '-90 days')", hoje.isoformat())
    if pp and pp[0]["n"] >= 5:
        novos += _achado(db, vistos, "pecas_90", "estoque", "atencao", f"{pp[0]['n']} peça(s) estão no estoque há mais de 90 dias",
                         "Peça parada é dinheiro parado e pode perder o prazo de devolução.", "Conferir em Estoque quais podem ser devolvidas (Sales Return) ou usadas.",
                         {"total": pp[0]["n"]}, "alta", "estoque do painel")
    resolvidos = 0
    for a in _q(db, "SELECT id, chave, estado, identifiquei, n_decisao FROM ia_alertas_vigia WHERE estado IN ('aberto','aceito')"):
        if a["chave"] not in vistos:
            db.execute("UPDATE ia_alertas_vigia SET estado='resolvido', resolvido_em=?, n_atual=0 WHERE id=?", (_s(agora()), a["id"])); resolvidos += 1
            if a["estado"] == "aceito":
                aprendi(db, "resultado medido", f"Alerta que você mandou resolver zerou: “{a['identifiquei'][:110]}”. A ação funcionou.")
    return novos, resolvidos


ROTULO = {"descarte60": "em Reparo Completo há mais de 60 dias (fluxo de descarte)", "entrega7": "com reparo concluído há mais de 7 dias sem entrega",
          "fora_prazo": "fora do prazo da Samsung", "pendente_sem_motivo": "pendentes sem motivo", "orcamento5": "com orçamento sem resposta há mais de 5 dias",
          "incompleta": "com dado faltando (modelo, série ou cliente)", "horas_estourou": "paradas além do prazo em horas (SAW, peça ou OQC)",
          "tecnico3": "aguardando técnico há mais de 3 dias"}


def _silenciados(db):
    return {r["chave"][5:] for r in _q(db, "SELECT chave FROM ia_alertas_vigia WHERE estado='descartado' AND chave LIKE 'conf_%'")}


def _avisar_pessoas(db, conf, hoje):
    """Cada pessoa recebe, no máximo uma vez por dia, o que as OS DELA têm fora da regra. Se nada mudou desde ontem, a cobrança diz isso."""
    import chat
    dia = hoje.isoformat(); sil = _silenciados(db); enviados = 0
    nomes = {r["id"]: r["nome"] for r in _q(db, "SELECT id, nome FROM usuarios WHERE ativo=1")}
    for uid, tipos in conf["por_pessoa"].items():
        tipos = {t: sos for t, sos in tipos.items() if t in ROTULO and t not in sil}
        if uid not in nomes or not tipos:
            continue
        if db.execute("SELECT 1 FROM ia_cobrancas WHERE usuario_id=? AND dia=?", (uid, dia)).fetchone():
            continue
        total = len({so for sos in tipos.values() for so in sos})
        assin = "|".join(f"{t}:{len(sos)}" for t, sos in sorted(tipos.items()))
        ant = db.execute("SELECT total, assinatura, dias_iguais FROM ia_cobrancas WHERE usuario_id=? ORDER BY dia DESC LIMIT 1", (uid,)).fetchone()
        iguais = (ant["dias_iguais"] + 1) if ant and ant["assinatura"] == assin else 0
        nome = nomes[uid].split()[0]
        linhas = [f"• {len(sos)} {ROTULO[t]}: {', '.join(sos[:4])}" + (f" e mais {len(sos) - 4}" if len(sos) > 4 else "") for t, sos in sorted(tipos.items(), key=lambda x: -len(x[1]))]
        if ant and iguais:
            abre = f"{nome}, suas OS continuam iguais a ontem ({total} fora da regra da Samsung, {iguais + 1}º dia). O que está travando? Se precisar de ajuda, me responda aqui."
        elif ant and total < ant["total"]:
            abre = f"Boa, {nome}! Caiu de {ant['total']} para {total} OS fora da regra da Samsung. Faltam estas:"
        else:
            abre = f"{nome}, conferi as suas OS com as regras da Samsung. {total} precisam de atenção:"
        chat.mensagem_da_morgana(db, uid, abre + "\n" + "\n".join(linhas) + "\nAbra a sua fila para ver uma a uma. Quando resolver no GSPN, o número cai sozinho na próxima leitura.")
        db.execute("INSERT INTO ia_cobrancas (usuario_id, dia, total, assinatura, dias_iguais) VALUES (?,?,?,?,?)", (uid, dia, total, assin, iguais))
        enviados += 1
    return enviados


def _resumo_gerente(db, conf, hoje):
    """Uma vez por dia, cada administrador recebe o resumo da Morgana na conversa com ela."""
    import chat
    dia = hoje.isoformat()
    db.execute("INSERT INTO ia_conf_hist (dia, conforme, pendente, divergencia) VALUES (?,?,?,?) ON CONFLICT(dia) DO UPDATE SET conforme=excluded.conforme, pendente=excluded.pendente, divergencia=excluded.divergencia",
               (dia, conf["conforme"], conf["pendente"], conf["divergencia"]))
    if db.execute("SELECT 1 FROM ia_resumos WHERE dia=?", (dia,)).fetchone():
        return 0
    tot = conf["total"] or 1
    ont = db.execute("SELECT * FROM ia_conf_hist WHERE dia<? ORDER BY dia DESC LIMIT 1", (dia,)).fetchone()
    L = [f"Resumo de hoje ({dia[8:10]}/{dia[5:7]}). Analisei {conf['total']} OS: {round(conf['conforme'] * 100 / tot)}% conformes com a Samsung, {conf['divergencia']} com possível divergência, {conf['pendente']} que não consegui validar."]
    if ont:
        d = conf["divergencia"] - ont["divergencia"]
        L.append(f"Comparado com {ont['dia'][8:10]}/{ont['dia'][5:7]}: " + ("divergências iguais." if d == 0 else f"{abs(d)} divergência(s) a {'mais (piorou)' if d > 0 else 'menos (melhorou)'}."))
    ab = _q(db, "SELECT identifiquei FROM ia_alertas_vigia WHERE estado='aberto' ORDER BY CASE gravidade WHEN 'grave' THEN 0 WHEN 'atencao' THEN 1 ELSE 2 END, id LIMIT 3")
    if ab:
        L.append("O mais urgente:\n" + "\n".join(f"{i + 1}. {a['identifiquei']}" for i, a in enumerate(ab)))
    nomes = {r["id"]: r["nome"].split()[0] for r in _q(db, "SELECT id, nome FROM usuarios WHERE ativo=1")}
    carga = sorted(((len({so for sos in t.values() for so in sos}), nomes.get(u)) for u, t in conf["por_pessoa"].items() if nomes.get(u)), reverse=True)[:3]
    if carga:
        L.append("Quem tem mais OS fora da regra: " + ", ".join(f"{n} ({q})" for q, n in carga) + ". Já avisei cada um.")
    if conf["sem_dono"]:
        L.append(f"{conf['sem_dono']} OS com divergência não têm responsável: ninguém foi avisado delas. Vale distribuir.")
    par = _q(db, "SELECT c.usuario_id, c.dias_iguais FROM ia_cobrancas c WHERE c.dia=(SELECT MAX(dia) FROM ia_cobrancas x WHERE x.usuario_id=c.usuario_id) AND c.dias_iguais>=2")
    if par:
        L.append("Sem avanço há 3 dias ou mais, mesmo com meu aviso: " + ", ".join(f"{nomes.get(p['usuario_id'], '?')}" for p in par) + ". Talvez precisem de ajuda.")
    ac = _q(db, "SELECT identifiquei, n_decisao, n_atual FROM ia_alertas_vigia WHERE estado='aceito' AND n_decisao IS NOT NULL")
    for a in ac[:3]:
        L.append(f"Do que você mandou resolver: “{a['identifiquei'][:70]}” eram {a['n_decisao']}, agora {a['n_atual']}.")
    for i in _q(db, "SELECT * FROM ia_investigacoes WHERE estado='acompanhando' ORDER BY id DESC LIMIT 2"):
        L.append(f"Estou investigando: {INDICADORES.get(i['indicador'], (i['indicador'],))[0]} piorou de {i['valor_antes']:g} para {i['valor_piora']:g}. Proposta: {i['proposta']}")
    L.append("Os detalhes e as evidências estão em Morgana > Inteligência.")
    n = 0
    for a in _q(db, "SELECT u.id FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE p.slug='admin' AND u.ativo=1"):
        chat.mensagem_da_morgana(db, a["id"], "\n\n".join(L)); n += 1
    db.execute("INSERT INTO ia_resumos (dia, enviado_em) VALUES (?,?)", (dia, _s(agora())))
    return n


def autoavaliar(db, hoje):
    """Uma linha por dia com números reais do meu trabalho. É com isso que se prova (ou não) que eu evoluí."""
    dia = hoje.isoformat()
    um = lambda sql, *a: (_q(db, sql, *a) or [{"n": 0}])[0]["n"] or 0
    perg = um("SELECT COUNT(*) n FROM ia_perguntas WHERE date(em,'-3 hours')=?", dia)
    ent = um("SELECT COUNT(*) n FROM ia_perguntas WHERE date(em,'-3 hours')=? AND entendeu=1", dia)
    ruim = um("SELECT COUNT(*) n FROM ia_perguntas WHERE date(em,'-3 hours')=? AND util=0", dia)
    tm = _q(db, "SELECT AVG(ms) m FROM ia_tempos WHERE em >= ?", dia)
    c = {r["estado"]: r["n"] for r in _q(db, "SELECT estado, COUNT(*) n FROM ia_conformidade GROUP BY estado")}
    tot = sum(c.values()) or 1
    tipos = {}
    for r in _q(db, "SELECT itens FROM ia_conformidade WHERE estado='divergencia'"):
        for i in json.loads(r["itens"] or "[]"):
            tipos[i.get("tipo")] = tipos.get(i.get("tipo"), 0) + 1
    lei = _q(db, "SELECT concluida_em FROM gspn_execucoes WHERE status='ok' ORDER BY id DESC LIMIT 1")
    leitura = (lei[0]["concluida_em"] or "")[:10] if lei else None
    cob = _q(db, "SELECT usuario_id, total FROM ia_cobrancas WHERE dia=?", dia)
    melhor = 0
    for x in cob:
        ant = _q(db, "SELECT total FROM ia_cobrancas WHERE usuario_id=? AND dia<? ORDER BY dia DESC LIMIT 1", x["usuario_id"], dia)
        if ant and x["total"] < ant[0]["total"]:
            melhor += 1
    d = {"perguntas": perg, "respondidas_pct": round(ent * 100 / perg) if perg else None, "nao_ajudou": ruim,
         "tempo_ms": int(tm[0]["m"]) if tm and tm[0]["m"] else None,
         "os": tot if c else 0, "conformes_pct": round(c.get("conforme", 0) * 100 / tot) if c else None, "divergencias": c.get("divergencia", 0),
         "alertas_abertos": um("SELECT COUNT(*) n FROM ia_alertas_vigia WHERE estado='aberto'"),
         "alertas_resolvidos": um("SELECT COUNT(*) n FROM ia_alertas_vigia WHERE estado='resolvido'"),
         "ajudou": um("SELECT COUNT(*) n FROM ia_perguntas WHERE date(em,'-3 hours')=? AND util=1", dia),
         "tipos": tipos, "leitura_gspn": leitura, "leitura_do_dia": leitura == dia,
         "vigias": um("SELECT COUNT(*) n FROM ia_vigia WHERE inicio >= ? AND fim IS NOT NULL", dia),
         "vigias_sem_usuario": um("SELECT COUNT(*) n FROM ia_vigia WHERE inicio >= ? AND fim IS NOT NULL AND erro IS NULL AND COALESCE(online,0)=0", dia),
         "falhas": um("SELECT COUNT(*) n FROM ia_vigia WHERE inicio >= ? AND erro IS NOT NULL", dia), "erros_sistema": um("SELECT COUNT(*) n FROM sis_erros WHERE em >= ?", dia),
         "pessoas_avisadas": len(cob), "pessoas_que_melhoraram": melhor,
         "documentos": um("SELECT COUNT(*) n FROM bib_docs WHERE ativo=1"), "regras": um("SELECT COUNT(*) n FROM ia_regras WHERE status='aprovada'"),
         "aprendizados": um("SELECT COUNT(*) n FROM ia_aprendizados"), "ia_externa": 0}
    try:
        import notificacoes
        d["ia_externa"] = int(notificacoes.get(db, "llm_n") or 0) if (notificacoes.get(db, "llm_dia") or "") == dia else 0
    except Exception:
        pass
    db.execute("INSERT INTO ia_autoavaliacao (dia, dados, atualizado_em) VALUES (?,?,?) ON CONFLICT(dia) DO UPDATE SET dados=excluded.dados, atualizado_em=excluded.atualizado_em",
               (dia, json.dumps(d, ensure_ascii=False), _s(agora())))
    return d


INDICADORES = {   # nome, maior é melhor?, piora mínima para investigar
    "respondidas_pct": ("perguntas que entendi", True, 10), "conformes_pct": ("OS conformes com a Samsung", True, 5),
    "tempo_ms": ("tempo de resposta", False, 800), "erros_sistema": ("erros do sistema", False, 1),
}


def _causas(db, ind, hoje, d, ant):
    dia = hoje.isoformat()
    if ind == "respondidas_pct":
        qs = [r["texto"][:80] for r in _q(db, "SELECT texto FROM ia_perguntas WHERE date(em,'-3 hours')=? AND entendeu=0 ORDER BY id DESC LIMIT 5", dia)]
        return (["Perguntas de hoje que não entendi: " + " | ".join(qs)] if qs else ["Não achei as perguntas de hoje no registro."],
                "Me ensinar as respostas dessas perguntas (ensine: pergunta = resposta) ou anexar o informativo que trata do assunto.")
    if ind == "conformes_pct":
        ta, tb = (ant.get("tipos") or {}), (d.get("tipos") or {})
        sub = sorted(((tb.get(k, 0) - ta.get(k, 0), k) for k in set(ta) | set(tb)), reverse=True)
        c = [f"{ROTULO.get(k, k)}: +{n}" for n, k in sub if n > 0][:3]
        if not d.get("leitura_do_dia"):
            c.append(f"A última leitura do GSPN é de {d.get('leitura_gspn') or 'data desconhecida'}: parte da piora pode ser só o tempo passando sem leitura nova.")
        return (c or ["Nenhum tipo de divergência cresceu isolado; a piora é espalhada."], "Atacar primeiro o tipo que mais cresceu; os responsáveis já foram avisados no chat.")
    if ind == "erros_sistema":
        g = [f"{r['onde'] or r['origem']}: {r['n']}x ({r['mensagem'][:60]})" for r in _q(db, "SELECT origem, onde, mensagem, COUNT(*) n FROM sis_erros WHERE em >= ? GROUP BY origem, onde, mensagem ORDER BY n DESC LIMIT 4", dia)]
        return (g or ["Erros sem detalhe."], "Erro de sistema só se corrige no código: precisa de uma sessão de desenvolvimento. Os detalhes estão no quadro de erros.")
    return ([f"Tempo médio hoje: {d.get('tempo_ms')} ms; antes: {ant.get('tempo_ms')} ms."], "Se continuar alto, investigar no desenvolvimento qual tipo de pergunta está lenta.")


def investigar(db, hoje):
    """Indicador piorou? Abro investigação com causa provável e proposta, e volto em 2 dias para ver se resolveu. Registrar não é concluir."""
    dia = hoje.isoformat(); abertas = 0
    av = [(r["dia"], json.loads(r["dados"])) for r in _q(db, "SELECT dia, dados FROM ia_autoavaliacao WHERE dia<=? ORDER BY dia DESC LIMIT 4", dia)]
    if not av or av[0][0] != dia:
        return 0
    d = av[0][1]
    # 1) acompanhar as que venceram
    for inv in _q(db, "SELECT * FROM ia_investigacoes WHERE estado='acompanhando' AND verificar_em<=?", dia):
        nome, maior, _m = INDICADORES[inv["indicador"]]
        v = d.get(inv["indicador"])
        if v is None:
            continue
        voltou = (v >= inv["valor_antes"]) if maior else (v <= inv["valor_antes"])
        if voltou:
            db.execute("UPDATE ia_investigacoes SET estado='melhorou', valor_depois=?, fechada_em=? WHERE id=?", (v, dia, inv["id"]))
            aprendi(db, "resultado medido", f"{nome}: tinha piorado de {inv['valor_antes']:g} para {inv['valor_piora']:g} e voltou para {v:g}. O que foi feito funcionou: {inv['proposta'][:120]}")
        elif inv["tentativas"] >= 3:
            db.execute("UPDATE ia_investigacoes SET estado='sem_efeito', valor_depois=?, fechada_em=? WHERE id=?", (v, dia, inv["id"]))
            aprendi(db, "resultado medido", f"{nome}: piorou e não voltou em 3 verificações ({inv['valor_antes']:g} → {v:g}). Minha proposta não bastou; precisa de decisão do gerente.", "média")
        else:
            db.execute("UPDATE ia_investigacoes SET tentativas=tentativas+1, valor_depois=?, verificar_em=? WHERE id=?", (v, (hoje + dt.timedelta(days=2)).isoformat(), inv["id"]))
    # 2) abrir novas
    if len(av) < 2:
        return 0
    ant = av[1][1]
    for ind, (nome, maior, minimo) in INDICADORES.items():
        a, b = ant.get(ind), d.get(ind)
        if a is None or b is None:
            continue
        piora = (a - b) if maior else (b - a)
        if piora < minimo or db.execute("SELECT 1 FROM ia_investigacoes WHERE indicador=? AND estado='acompanhando'", (ind,)).fetchone():
            continue
        causas, proposta = _causas(db, ind, hoje, d, ant)
        db.execute("INSERT INTO ia_investigacoes (indicador, aberta_em, valor_antes, valor_piora, causas, proposta, verificar_em) VALUES (?,?,?,?,?,?,?)",
                   (ind, dia, a, b, json.dumps(causas, ensure_ascii=False), proposta, (hoje + dt.timedelta(days=2)).isoformat()))
        abertas += 1
    return abertas


def rotinas_do_dia(db, hoje):
    """Os ciclos antigos (reflexões, diário/objetivos, aprendizado das conversas) passam a rodar todo dia pela vigia,
    uma vez cada, e cada falha fica registrada. Antes só rodavam em dia de leitura do GSPN ou quando o gerente abria a tela."""
    dia = hoje.isoformat(); feitas = 0

    def _reflexoes():
        import reflexao
        reflexao.rotina(db, dia)

    def _diario():
        import vida
        vida.ciclo(db, dia, "vigia")   # já inclui o aprendizado das conversas (evolucao) quando está atrasado

    for nome, fn in (("reflexoes", _reflexoes), ("diario", _diario)):
        if db.execute("SELECT 1 FROM ia_rotinas_dia WHERE dia=? AND rotina=? AND ok=1", (dia, nome)).fetchone():
            continue
        t0 = time.time(); erro = None
        try:
            fn(); db.commit()
        except Exception as e:
            db.rollback(); erro = str(e)[:300]; registrar_erro(db, "vigia", "rotina " + nome, e)
        db.execute("INSERT OR REPLACE INTO ia_rotinas_dia (dia, rotina, ok, erro, ms, em) VALUES (?,?,?,?,?,?)", (dia, nome, 0 if erro else 1, erro, int((time.time() - t0) * 1000), _s(agora())))
        db.commit(); feitas += 1
    return feitas


def escada(db):
    """Dez níveis. Cada um exige uma capacidade funcionando com efeito medido; juntar dias ou registros não sobe nível."""
    import os
    um = lambda sql, *a: (_q(db, sql, *a) or [{"n": 0}])[0]["n"] or 0
    raiz = os.path.dirname(os.path.abspath(__file__))
    usos = um("SELECT COALESCE(SUM(usos),0) n FROM ia_regras WHERE status='aprovada'")
    base = os.path.exists(os.path.join(raiz, "docs", "BASE_DE_CONHECIMENTO.md"))
    retomou = um("SELECT COUNT(*) n FROM ia_cobrancas c WHERE EXISTS (SELECT 1 FROM ia_cobrancas x WHERE x.usuario_id=c.usuario_id AND x.dia<c.dia)")
    docs = um("SELECT COUNT(*) n FROM bib_docs WHERE ativo=1")
    bib_uteis = um("SELECT COUNT(*) n FROM ia_resp_bib b JOIN ia_perguntas p ON p.id=b.pergunta_id WHERE p.util=1")
    medidos = um("SELECT COUNT(*) n FROM ia_alertas_vigia WHERE estado='resolvido' AND decidido_por IS NOT NULL")
    melhoraram = sum((json.loads(r["dados"]).get("pessoas_que_melhoraram") or 0) for r in _q(db, "SELECT dados FROM ia_autoavaliacao"))
    sozinha = um("SELECT COUNT(*) n FROM ia_vigia WHERE fim IS NOT NULL AND erro IS NULL AND COALESCE(online,0)=0")
    falhas7 = um("SELECT COUNT(*) n FROM ia_vigia WHERE erro IS NOT NULL AND inicio >= ?", _s(agora() - dt.timedelta(days=7)))
    rot_falhas = um("SELECT COUNT(*) n FROM ia_rotinas_dia WHERE ok=0 AND dia >= ?", (agora() - dt.timedelta(days=7)).strftime("%Y-%m-%d"))
    inv_total = um("SELECT COUNT(*) n FROM ia_investigacoes"); inv_ok = um("SELECT COUNT(*) n FROM ia_investigacoes WHERE estado='melhorou'")
    lab_ok = False; lab_n = 0
    try:
        h = json.load(open(os.path.join(raiz, "lab", "historico.json"), encoding="utf-8")); lab_n = len(h)
        soma = lambda x: sum(x["resumo"].get(k, 0) for k in ("fora_da_tela", "contraste", "alvo_pequeno", "rolagem_lateral", "cortados"))
        lab_ok = lab_n >= 4 and soma(h[-1]) <= soma(h[0])
    except Exception:
        pass
    av = [json.loads(r["dados"]) for r in _q(db, "SELECT dados FROM ia_autoavaliacao ORDER BY dia")]
    melhoras = 0
    if len(av) >= 30:
        a, b = av[0], av[-1]
        melhoras = sum(1 for k, (_n, maior, _m) in INDICADORES.items() if a.get(k) is not None and b.get(k) is not None and ((b[k] > a[k]) if maior else (b[k] < a[k])))
    N = lambda n, nome, ok, criterio, hoje: {"nivel": n, "nome": nome, "atingido": bool(ok), "criterio": criterio, "hoje": hoje}
    return [
        N(1, "Memória", usos >= 1 and base, "Usar de verdade o que aprendeu: pelo menos 1 resposta dada com regra ensinada, e a base de conhecimento escrita", f"{usos} uso(s) de regra ensinada; base {'escrita' if base else 'ausente'}"),
        N(2, "Continuidade", retomou >= 1, "Retomar o mesmo assunto com a mesma pessoa em outro dia (comparar com a véspera)", f"{retomou} retomada(s)"),
        N(3, "Pesquisa", docs >= 10 and bib_uteis >= 3, "10 informativos lidos e 3 respostas tiradas deles avaliadas como úteis pela equipe", f"{docs} documentos; {bib_uteis} resposta(s) útil(eis)"),
        N(4, "Aprendizado", medidos >= 3, "3 alertas que o gerente mandou resolver e que zeraram de fato", f"{medidos} resolvido(s) com efeito medido"),
        N(5, "Proatividade", melhoraram >= 3, "3 vezes em que alguém reduziu as OS fora da regra depois do meu aviso", f"{melhoraram} melhora(s) após aviso"),
        N(6, "Autonomia operacional", sozinha >= 5 and falhas7 == 0 and rot_falhas == 0, "5 verificações completas sem ninguém usando o painel e nenhuma falha em 7 dias", f"{sozinha} sozinha(s); {falhas7 + rot_falhas} falha(s) em 7 dias"),
        N(7, "Especialização", lab_ok, "Laboratório rodado 4 vezes sem aumentar os defeitos visuais", f"{lab_n} rodada(s)"),
        N(8, "Autoavaliação", inv_total >= 1, "Perceber sozinha a piora de um indicador e abrir investigação com causa e proposta", f"{inv_total} investigação(ões) aberta(s)"),
        N(9, "Evolução contínua", inv_ok >= 2 and melhoras >= 3, "2 investigações que terminaram em melhora medida e 3 de 4 indicadores melhores em 30 dias", f"{inv_ok} com melhora; {melhoras} indicador(es) melhor(es)"),
        N(10, "Inteligência integrada", False, "Cruzar operação, financeiro e validação técnica numa mesma análise", "financeiro e defeito/diagnóstico ainda não chegam a este servidor"),
    ]


def vigiar(db, origem="manual"):
    garantir(db)
    t0 = time.time(); ini = _s(agora()); hoje = agora().date()
    vid = db.execute("INSERT INTO ia_vigia (inicio, origem, online) VALUES (?,?,?)", (ini, origem, online(db))).lastrowid
    db.commit()
    try:
        conf = conferir_os(db, hoje)
        novos, resolvidos = _detectar(db, conf, hoje)
        avisos = resumos = 0
        if origem == "manual" or (8 <= agora().hour < 18 and agora().weekday() < 6):   # não incomoda fora do expediente
            try:
                avisos = _avisar_pessoas(db, conf, hoje); resumos = _resumo_gerente(db, conf, hoje)
            except Exception as e:
                registrar_erro(db, "vigia", "avisos e resumo", e)
        try:
            rotinas_do_dia(db, hoje)
        except Exception as e:
            registrar_erro(db, "vigia", "rotinas do dia", e)
        try:
            autoavaliar(db, hoje); investigar(db, hoje)
        except Exception as e:
            registrar_erro(db, "vigia", "autoavaliação", e)
        lim = _s(agora() - dt.timedelta(days=30))
        db.execute("DELETE FROM ia_vigia WHERE inicio < ?", (_s(agora() - dt.timedelta(days=14)),))
        db.execute("DELETE FROM ia_tempos WHERE em < ?", (lim,)); db.execute("DELETE FROM sis_erros WHERE em < ?", (_s(agora() - dt.timedelta(days=60)),))
        db.execute("UPDATE ia_vigia SET fim=?, os_analisadas=?, divergencias=?, achados_novos=?, achados_resolvidos=?, ms=? WHERE id=?",
                   (_s(agora()), conf["total"], conf["divergencia"], novos, resolvidos, int((time.time() - t0) * 1000), vid))
        db.commit()
        return {"ok": True, "os_analisadas": conf["total"], "divergencias": conf["divergencia"], "achados_novos": novos, "resolvidos": resolvidos, "pessoas_avisadas": avisos, "resumos": resumos}
    except Exception as e:
        db.rollback()
        db.execute("UPDATE ia_vigia SET fim=?, erro=?, ms=? WHERE id=?", (_s(agora()), str(e)[:300], int((time.time() - t0) * 1000), vid)); db.commit()
        registrar_erro(db, "vigia", "vigiar", e)
        return {"ok": False, "erro": str(e)}


def talvez(db_path, origem="automatico (há usuário online)"):
    """Chamado a cada uso do painel (ou pelo despertador externo): se a última vigia tem mais de INTERVALO_MIN, roda em segundo plano."""
    global _ultima_checagem
    if time.time() - _ultima_checagem < 60:
        return
    _ultima_checagem = time.time()

    def _rodar():
        if not _trava.acquire(blocking=False):
            return
        try:
            db = sqlite3.connect(db_path, timeout=20); db.row_factory = sqlite3.Row
            garantir(db)
            u = db.execute("SELECT inicio FROM ia_vigia ORDER BY id DESC LIMIT 1").fetchone()
            if u and u["inicio"] and u["inicio"] > _s(agora() - dt.timedelta(minutes=INTERVALO_MIN)):
                return
            vigiar(db, origem)
            db.close()
        except Exception:
            pass
        finally:
            _trava.release()
    threading.Thread(target=_rodar, daemon=True).start()


def painel(db):
    garantir(db)
    hoje = agora().strftime("%Y-%m-%d")
    um = lambda sql, *a: (_q(db, sql, *a) or [{"n": 0}])[0]["n"] or 0
    ult = _q(db, "SELECT * FROM ia_vigia ORDER BY id DESC LIMIT 1")
    ult = dict(ult[0]) if ult else None
    minutos = None
    if ult and ult["inicio"]:
        minutos = int((agora() - dt.datetime.strptime(ult["inicio"], "%Y-%m-%d %H:%M:%S")).total_seconds() // 60)
    on = online(db)
    status = "ativa" if (minutos is not None and minutos <= INTERVALO_MIN + 5) else ("em espera (ninguém online)" if not on else "atrasada")
    conf = {r["estado"]: r["n"] for r in _q(db, "SELECT estado, COUNT(*) n FROM ia_conformidade GROUP BY estado")}
    achados = []
    for a in _q(db, "SELECT * FROM ia_alertas_vigia WHERE estado IN ('aberto','aceito') ORDER BY CASE gravidade WHEN 'grave' THEN 0 WHEN 'atencao' THEN 1 ELSE 2 END, id"):
        d = dict(a); d["evidencias"] = json.loads(a["evidencias"] or "{}"); achados.append(d)
    tempos = _q(db, "SELECT AVG(ms) m, COUNT(*) n FROM ia_tempos WHERE em >= datetime('now','-3 hours','-7 days')")
    llm_n = 0
    try:
        import notificacoes
        llm_n = int(notificacoes.get(db, "llm_n") or 0) if (notificacoes.get(db, "llm_dia") or "") == hoje else 0
    except Exception:
        pass
    return {
        "status": status, "ultima_atividade": ult["inicio"] if ult else None, "minutos_desde": minutos, "intervalo_min": INTERVALO_MIN, "online": on,
        "vigias_hoje": um("SELECT COUNT(*) n FROM ia_vigia WHERE inicio >= ?", hoje), "vigias_total": um("SELECT COUNT(*) n FROM ia_vigia"),
        "online_chat": um("SELECT COUNT(*) n FROM chat_presenca WHERE visto_em >= ?", _s(agora() - dt.timedelta(seconds=90))),
        "falhas": um("SELECT COUNT(*) n FROM ia_vigia WHERE erro IS NOT NULL"),
        "os_analisadas": (ult or {}).get("os_analisadas") or 0, "conformidade": {"conforme": conf.get("conforme", 0), "pendente": conf.get("pendente", 0), "divergencia": conf.get("divergencia", 0)},
        "achados": achados, "achados_abertos": sum(1 for a in achados if a["estado"] == "aberto"),
        "achados_aceitos": um("SELECT COUNT(*) n FROM ia_alertas_vigia WHERE estado='aceito' OR (estado='resolvido' AND decidido_por IS NOT NULL)"),
        "achados_resolvidos": um("SELECT COUNT(*) n FROM ia_alertas_vigia WHERE estado='resolvido'"),
        "achados_descartados": um("SELECT COUNT(*) n FROM ia_alertas_vigia WHERE estado='descartado'"),
        "chat_intervencoes": um("SELECT COUNT(*) n FROM chat_avisos"),
        "perguntas_7d": um("SELECT COUNT(*) n FROM ia_perguntas WHERE em >= datetime('now','-7 days')"),
        "nao_soube_7d": um("SELECT COUNT(*) n FROM ia_perguntas WHERE entendeu=0 AND em >= datetime('now','-7 days')"),
        "nao_soube": [r["texto"] for r in _q(db, "SELECT texto FROM ia_perguntas WHERE entendeu=0 ORDER BY id DESC LIMIT 8")],
        "conhecimento": {"regras_aprendidas": um("SELECT COUNT(*) n FROM ia_regras WHERE status='aprovada'"), "documentos": um("SELECT COUNT(*) n FROM bib_docs WHERE ativo=1"),
                         "reflexoes": um("SELECT COUNT(*) n FROM ia_reflexoes")},
        "tempo_medio_ms": int(tempos[0]["m"]) if tempos and tempos[0]["m"] else None, "respostas_medidas": tempos[0]["n"] if tempos else 0,
        "pessoas_avisadas_hoje": um("SELECT COUNT(*) n FROM ia_cobrancas WHERE dia=?", hoje),
        "historico": [dict(r) for r in _q(db, "SELECT dia, conforme, pendente, divergencia FROM ia_conf_hist ORDER BY dia DESC LIMIT 14")][::-1],
        "aprendizados": sorted([dict(r) for r in _q(db, "SELECT em, origem, texto, confianca FROM ia_aprendizados ORDER BY id DESC LIMIT 12")] +
                               [dict(r) for r in _q(db, "SELECT decidido_em AS em, 'ensinada pelo gerente' AS origem, 'Pergunta: ' || pergunta || ' → ' || substr(resposta,1,120) AS texto, 'alta' AS confianca FROM ia_regras WHERE status='aprovada' AND decidido_em IS NOT NULL ORDER BY id DESC LIMIT 8")],
                               key=lambda x: x["em"] or "", reverse=True)[:15],
        "erros_7d": um("SELECT COUNT(*) n FROM sis_erros WHERE em >= ?", _s(agora() - dt.timedelta(days=7))),
        "erros": [dict(r) for r in _q(db, "SELECT em, origem, onde, tipo, mensagem FROM sis_erros ORDER BY id DESC LIMIT 8")],
        "origens_hoje": {r["origem"]: r["n"] for r in _q(db, "SELECT origem, COUNT(*) n FROM ia_vigia WHERE inicio >= ? GROUP BY origem", hoje)},
        "autoavaliacao": [{"dia": r["dia"], **json.loads(r["dados"])} for r in _q(db, "SELECT dia, dados FROM ia_autoavaliacao ORDER BY dia DESC LIMIT 14")][::-1],
        "escada": escada(db),
        "investigacoes": [{**dict(r), "causas": json.loads(r["causas"] or "[]"), "nome": INDICADORES.get(r["indicador"], (r["indicador"],))[0]} for r in _q(db, "SELECT * FROM ia_investigacoes ORDER BY id DESC LIMIT 10")],
        "rotinas_hoje": [dict(r) for r in _q(db, "SELECT rotina, ok, erro, ms, em FROM ia_rotinas_dia WHERE dia=?", hoje)],
        "cobrancas": _cobrancas_painel(db, hoje),
        "ia_externa_hoje": llm_n, "custo": "R$ 0,00: as análises são regras e consultas ao banco; a IA gratuita só entra em pergunta que eu não entendi.",
        "limites": ["Validação técnica (defeito x diagnóstico x IT do modelo): ainda não consigo. O painel recebe do GSPN só status, motivo, modelo, série e datas; não recebe o defeito relatado, o diagnóstico nem o reparo feito.",
                    "A Biblioteca tem poucos documentos e nenhum IT de reparo por modelo. Sem o IT anexado eu digo que não validei, não invento.",
                    "Relógio por status: sei desde qual leitura do GSPN cada OS está no status atual. A precisão é a frequência das leituras: com uma leitura por dia eu pego o que virou o dia parado, não o que passou de 4 horas no mesmo dia.",
                    "Fechamento financeiro fica em outro banco (Supabase), que este servidor não alcança: divergência financeira eu só aponto no chat, como método."],
    }


def _cobrancas_painel(db, hoje):
    try:
        import cobrancas
        return cobrancas.resumo(db, dt.date.fromisoformat(hoje))
    except Exception as e:
        registrar_erro(db, "painel", "radar de cobranças", e)
        return {"importado": False, "licoes": []}


def registrar(app, get_db, requer_auth, db_path):
    from flask import g, jsonify, request

    @app.route("/api/morgana/inteligencia", methods=["GET"])
    @requer_auth("admin")
    def intel_painel():
        return jsonify(painel(get_db()))

    @app.route("/api/morgana/inteligencia/rodar", methods=["POST"])
    @requer_auth("admin")
    def intel_rodar():
        db = get_db(); r = vigiar(db, "manual"); return jsonify({**r, "painel": painel(db)})

    @app.route("/api/morgana/vigia/alertas/<int:aid>", methods=["POST"])
    @requer_auth("admin")
    def intel_decidir(aid):
        db = get_db(); garantir(db)
        acao = (request.get_json(silent=True) or {}).get("acao")
        if acao not in ("aceitar", "descartar", "reabrir"):
            return jsonify({"erro": "Ação inválida"}), 400
        a = db.execute("SELECT * FROM ia_alertas_vigia WHERE id=?", (aid,)).fetchone()
        if not a:
            return jsonify({"erro": "Não encontrado"}), 404
        db.execute("UPDATE ia_alertas_vigia SET estado=?, decidido_por=?, n_decisao=n_atual, decidido_em=? WHERE id=?",
                   ({"aceitar": "aceito", "descartar": "descartado", "reabrir": "aberto"}[acao], g.usuario_id, _s(agora()), aid))
        if acao == "descartar":
            aprendi(db, "decisão do gerente", f"Não é problema para a loja: “{a['identifiquei'][:110]}”. Paro de alertar e de cobrar a equipe sobre isso, a não ser que cresça muito.")
        elif acao == "aceitar":
            aprendi(db, "decisão do gerente", f"É prioridade: “{a['identifiquei'][:110]}”. Vou acompanhar se o número cai e contar no resumo diário.")
        db.commit()
        return jsonify({"ok": True})

    @app.route("/api/morgana/conformidade", methods=["GET"])
    @requer_auth("admin")
    def intel_conf():
        db = get_db(); garantir(db)
        est = request.args.get("estado") or "divergencia"
        rows = db.execute("""SELECT c.so_nro, c.estado, c.itens, c.setor, o.cliente, o.modelo, o.status, o.criado FROM ia_conformidade c
                             LEFT JOIN gspn_os o ON o.so_nro=c.so_nro WHERE c.estado=? ORDER BY o.criado LIMIT 300""", (est,)).fetchall()
        return jsonify({"itens": [{**dict(r), "itens": json.loads(r["itens"] or "[]")} for r in rows]})

    @app.route("/api/vigia/tick", methods=["GET", "POST"])
    def intel_tick():
        """Despertador externo (sem login, sem dados): só acorda a vigia se já passou o intervalo. Não devolve nenhuma informação."""
        talvez(db_path, "despertador externo")
        return jsonify({"ok": True})

    @app.route("/api/erro-cliente", methods=["POST"])
    @requer_auth()
    def intel_erro_cliente():
        b = request.get_json(silent=True) or {}
        db = get_db(); garantir(db)
        if (_q(db, "SELECT COUNT(*) n FROM sis_erros WHERE origem='tela' AND em >= ?", _s(agora() - dt.timedelta(minutes=10))) or [{"n": 0}])[0]["n"] < 20:
            registrar_erro(db, "tela", str(b.get("onde") or "")[:200], mensagem=str(b.get("mensagem") or "")[:400], detalhe=str(b.get("detalhe") or "")[:1500], usuario_id=g.usuario_id)
        return jsonify({"ok": True})

    @app.errorhandler(Exception)
    def _intel_erro(e):
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            return e
        try:
            db = sqlite3.connect(db_path, timeout=10)
            registrar_erro(db, "servidor", f"{request.method} {request.path}", e, usuario_id=getattr(g, "usuario_id", None)); db.close()
        except Exception:
            pass
        return jsonify({"erro": "Erro interno. Já ficou registrado para correção."}), 500

    @app.before_request
    def _intel_t0():
        g._t0 = time.time()

    @app.after_request
    def _intel_tempo(resp):
        try:
            if request.path == "/api/pergunta" and request.method == "POST":
                db = get_db(); garantir(db)
                db.execute("INSERT INTO ia_tempos (em, ms, ok) VALUES (?,?,?)", (_s(agora()), int((time.time() - g._t0) * 1000), 1 if resp.status_code == 200 else 0)); db.commit()
            elif request.path.startswith("/api/") and request.headers.get("Authorization"):
                talvez(db_path)
        except Exception:
            pass
        return resp
