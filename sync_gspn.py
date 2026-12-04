"""
Sincronização GSPN -> ABC SAM (SOMENTE LEITURA no GSPN).
Este módulo só RECEBE e guarda dados que já foram lidos do GSPN; nunca fala com o GSPN.
Tudo é identificado por chave única (nº da SO; pedido+item da peça) para não duplicar,
e cada consulta fica no histórico (nada é apagado).
"""
import json
import re
import hashlib
import secrets
from datetime import date, datetime, timedelta, timezone
from flask import request, jsonify, g

BRT = timezone(timedelta(hours=-3))

# Tipo de serviço do GSPN -> setor que cuida da OS (só organização interna do ABC SAM)
SETORES = {"balcao": "Balcão", "inhome": "In-Home", "troca": "Trocas (Return Handling)",
           "dtv": "DTV — TV, Monitor, Soundbar, Projetor", "mx": "MX — Celular, Relógio, Tablet, Notebook",
           "estoque": "Estoque — peças e pedidos", "dtv_inhome": "DTV In-Home — acompanhamento",
           "pecas_chegada": "Peças aguardando chegada", "tradeup": "Trade Up (manuseio de serviços)",
           "descarte": "Descarte (+60 dias)", "outros": "Outros (revisar)"}
# Setor automático: 1) escolha manual do gerente; 2) regra DTV/MX/In-Home/Estoque calculada no ingest (area_auto);
# 3) tipo de serviço do GSPN (regra antiga).
SETOR_SQL = ("COALESCE((SELECT x.setor_manual FROM gspn_trabalho x WHERE x.so_nro = o.so_nro AND x.setor_manual IS NOT NULL), "
             "o.area_auto, "
             "CASE o.tipo_servico WHEN 'Balcão' THEN 'balcao' WHEN 'Em Domicílio' THEN 'inhome' "
             "WHEN 'Return Handling' THEN 'troca' ELSE 'outros' END)")
CONFERIR = "NECESSÁRIO CONFERIR MANUALMENTE"


def _categoria(modelo):
    """DTV x MX pelo código do modelo (o GSPN trouxe só o modelo). Desconhecido => None (conferir)."""
    m = (modelo or "").upper().strip()
    if re.match(r"^(SM-|NP\d|NT\d|XE\d)", m):
        return "MX"
    if re.match(r"^(UN\d|QN\d|UE\d|QE\d|UA\d|QA\d|LH\d|TU\d|LS\d|LC\d|HW-|SP-|S\d\d[A-Z]|F\d\d[A-Z]|M\d\d[A-Z])", m):
        return "DTV"
    return None


def _classificar(r):
    """Distribuição automática (regras do gerente). Devolve (categoria, area, motivo, grupo_dtv_inhome)."""
    cat = _categoria(r["modelo"])
    tipo = (r["tipo_servico"] or "")
    txt = f'{r["status"] or ""} {r["motivo"] or ""}'.lower()
    if "peça disponível no armazém" in txt:   # pedido já feito: ninguém recebe tarefa, só fica visível como "aguardando chegada"
        return cat, "pecas_chegada", "Peça já pedida (GSPN: Peça Disponível no Armazém) — aguardando chegada", None
    if "service handling" in tipo.lower():   # "manuseio de serviços" = Trade Up; com 60 dias ou mais vai para o Descarte
        ab = _d(r.get("criado") if hasattr(r, "get") else r["criado"])
        dias = (datetime.now(BRT).date() - ab).days if ab else 0
        if dias >= 60:
            return cat, "descarte", f"Descarte — Service Handling aberta há {dias} dias (60 dias ou mais)", None
        return cat, "tradeup", "Trade Up (Service Handling)", None
    pede_peca = "peça indisponível (asc)" in txt or "aguardando pedido da peça" in txt
    st = (r["status"] or "").lower() if not hasattr(r, "get") else (r.get("status") or "").lower()
    if tipo != "Return Handling" and not pede_peca:
        # OS abertas em outros status do GSPN: o que fazer depende do status (nunca ficam sem destino)
        inh = tipo == "Em Domicílio"
        if "reparo completo" in st:
            return cat, ("inhome" if inh else "balcao"), "Reparo completo — produto pronto: avisar o cliente, entregar e registrar a entrega", None
        if "reconhecimento" in st or "designado p/ centro" in st:
            return cat, "balcao", "Aguardando reconhecimento da OS no GSPN (status: " + (r["status"] or "") + ")", None
    if tipo == "Return Handling":
        return cat, None, "Troca (Return Handling)" + ("" if cat else f" · categoria: {CONFERIR}"), None
    if cat is None:
        return None, None, f"Categoria DTV/MX: {CONFERIR} (modelo {r['modelo'] or '—'})", None
    inhome = tipo == "Em Domicílio" and cat == "DTV"
    if pede_peca:   # prioridade 1: pedido de peça -> ESTOQUE (nunca para o técnico)
        return cat, "estoque", "Aguardando pedido da peça (GSPN: " + (r["motivo"] or "") + ")", "estoque" if inhome else None
    if not inhome:
        return cat, ("dtv" if cat == "DTV" else "mx"), "", None
    # DTV In-Home
    if r["agenda_data"]:    # prioridade 2: agendamento confirmado -> técnico DTV
        h = f' às {r["agenda_hora"]}' if r["agenda_hora"] else ""
        return cat, "dtv", f'Atendimento agendado ({r["agenda_data"]}{h})', "agendada"
    if "aguardando atendimento" in txt:   # prioridade 4: fila de acompanhamento
        return cat, "dtv_inhome", "Aguardando atendimento — em acompanhamento", "acompanhamento"
    if r["agenda_hora"] is None and r["agenda_data"] is None and not r["agenda_lida"]:
        return cat, "inhome", f"Agendamento: {CONFERIR} (o GSPN ainda não trouxe a agenda desta OS)", "conferir"
    return cat, "inhome", f'Sem agendamento e fora de "Aguardando atendimento" (status: {r["status"] or "—"})', "inhome"


def _subcat(modelo):
    """Subcategoria MX pelo código do modelo: celular, relogio, tablet, notebook. Desconhecido => None."""
    m = (modelo or "").upper().strip()
    if re.match(r"^(NP|NT|XE)\d", m):
        return "notebook"
    if re.match(r"^SM-R\d", m):
        return "relogio"
    if re.match(r"^SM-(T|X|P)\d", m):
        return "tablet"
    if m.startswith("SM-"):
        return "celular"
    return None


def _reclassificar(db):
    n = 0
    for o in db.execute("SELECT * FROM gspn_os WHERE ativa=1").fetchall():
        d = dict(o)
        d["agenda_lida"] = d.get("agenda_lida")
        cat, area, mot, grp = _classificar({**d, "agenda_lida": bool(d.get("agenda_lida"))})
        db.execute("UPDATE gspn_os SET categoria=?, area_auto=?, area_motivo=?, dtv_inhome=? WHERE so_nro=?",
                   (cat, area, mot or None, grp, d["so_nro"]))
        n += 1
    # peça já pedida: ninguém é responsável (só informação de "aguardando chegada")
    db.execute("""UPDATE gspn_trabalho SET responsavel_id=NULL WHERE setor_manual IS NULL AND responsavel_id IS NOT NULL AND so_nro IN
                  (SELECT so_nro FROM gspn_os WHERE area_auto='pecas_chegada')""")
    return n

SITUACOES = ["A fazer", "Em andamento", "Aguardando peça", "Aguardando cliente", "Feito (conferir no GSPN)"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS gspn_execucoes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    iniciada_em TEXT NOT NULL, concluida_em TEXT,
    origem TEXT NOT NULL DEFAULT 'agendada',
    status TEXT NOT NULL DEFAULT 'ok',          -- ok | falha
    mensagem TEXT,
    total_os INTEGER DEFAULT 0, novas_os INTEGER DEFAULT 0, os_atualizadas INTEGER DEFAULT 0,
    os_saidas_pendentes INTEGER DEFAULT 0, os_atrasadas INTEGER DEFAULT 0,
    novas_pendencias INTEGER DEFAULT 0, pecas_atualizadas INTEGER DEFAULT 0,
    devolucoes_atencao INTEGER DEFAULT 0, usuario_id INTEGER
);
CREATE TABLE IF NOT EXISTS gspn_os (
    so_nro TEXT PRIMARY KEY, asc_job TEXT, criado TEXT, modelo TEXT, serie TEXT,
    cliente TEXT, cidade TEXT, tipo_servico TEXT, status TEXT, motivo TEXT, app_data TEXT,
    primeira_execucao INTEGER, ultima_execucao INTEGER, ativa INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS gspn_os_hist (
    id INTEGER PRIMARY KEY AUTOINCREMENT, execucao_id INTEGER NOT NULL, so_nro TEXT NOT NULL,
    status TEXT, motivo TEXT, app_data TEXT
);
CREATE TABLE IF NOT EXISTS gspn_pecas (
    chave TEXT PRIMARY KEY, pedido TEXT, item TEXT, codigo TEXT, descricao TEXT,
    quantidade REAL, status TEXT, previsao TEXT,
    primeira_execucao INTEGER, ultima_execucao INTEGER
);
CREATE TABLE IF NOT EXISTS gspn_eventos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, execucao_id INTEGER NOT NULL, tipo TEXT NOT NULL,
    referencia TEXT, detalhe TEXT, criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_gspn_ev_exec ON gspn_eventos (execucao_id);
CREATE TABLE IF NOT EXISTS gspn_trabalho (
    so_nro TEXT PRIMARY KEY, situacao TEXT NOT NULL DEFAULT 'A fazer', obs TEXT,
    atualizado_por INTEGER, atualizado_em TEXT
);
CREATE TABLE IF NOT EXISTS gspn_chaves (
    id INTEGER PRIMARY KEY AUTOINCREMENT, hash TEXT NOT NULL, criada_em TEXT, ativa INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS gspn_entradas (
    so_nro TEXT PRIMARY KEY, asc_job TEXT, chave TEXT, criado TEXT, status TEXT, lida_em TEXT,
    cliente TEXT, modelo TEXT, serie TEXT
);
CREATE INDEX IF NOT EXISTS ix_gspn_ent_chave ON gspn_entradas (chave);
CREATE TABLE IF NOT EXISTS ssam_os (
    numero TEXT PRIMARY KEY, chave TEXT NOT NULL, cliente TEXT, modelo TEXT, entrada TEXT, status_ssam TEXT,
    primeira_leitura TEXT, ultima_leitura TEXT, aberta INTEGER NOT NULL DEFAULT 1,
    situacao TEXT NOT NULL DEFAULT 'A fazer', so_gspn TEXT, no_gspn_em TEXT, obs TEXT,
    atualizado_por INTEGER, atualizado_em TEXT
);
CREATE INDEX IF NOT EXISTS ix_ssam_chave ON ssam_os (chave);
CREATE TABLE IF NOT EXISTS ssam_eventos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, numero TEXT NOT NULL, tipo TEXT NOT NULL, detalhe TEXT,
    usuario_id INTEGER, criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS ssam_leituras (
    id INTEGER PRIMARY KEY AUTOINCREMENT, em TEXT NOT NULL, total INTEGER, novas INTEGER, saidas INTEGER,
    sem_gspn INTEGER, escopo_completo INTEGER, usuario_id INTEGER
);
CREATE TABLE IF NOT EXISTS gspn_contatos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, so_nro TEXT NOT NULL, usuario_id INTEGER, resultado TEXT NOT NULL,
    obs TEXT, criado_em TEXT NOT NULL DEFAULT (datetime('now','-3 hours'))
);
CREATE INDEX IF NOT EXISTS ix_gspn_contatos_so ON gspn_contatos (so_nro, id);
CREATE TABLE IF NOT EXISTS feriados_extra (
    data TEXT PRIMARY KEY, descricao TEXT NOT NULL, criado_por INTEGER,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
"""



# ---- LP (garantia) x OW (orçamento): prazos, prioridades, tarefas e sugestões -------------------------------
PRIO_PESO = {"exltp": 5, "emergencia": 5, "maxima": 4, "urgente": 3, "normal": 1, None: 0}
OW_CAMPOS = ("analise_em", "apresentado_em", "valor", "resultado", "visita_em", "pecas_pedidas_em",
             "msg_enviada_em", "concluido_em", "entregue_em")


def _garantia(wty):
    t = (wty or "").lower()
    if "fora" in t or t.strip() in ("ow", "oow"):
        return "OW"
    if "garantia" in t or t.strip() in ("lp", "iw"):
        return "LP"
    return None


def _data_gspn(v):
    """Data do GSPN (mm.dd.yyyy) para yyyy-mm-dd; vazio/00.00.0000 -> None."""
    t = str(v or "").strip()
    m = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})", t)
    if m and m.group(3) != "0000" and m.group(1) != "00":
        return f"{m.group(3)}-{m.group(1)}-{m.group(2)}"
    return t if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t) else None


def _d(v):
    try:
        return date.fromisoformat(str(v)[:10])
    except Exception:
        return None


SAMSUNG = "Samsung (informativos): "
_REL_CACHE = {"ex": None, "mapa": {}}


def relogio(db):
    """Relógio por status: desde qual leitura do GSPN cada OS está no status atual.
    'certo' = eu vi a OS mudar para este status (sei a data); senão, ela já estava assim na primeira leitura (é 'pelo menos desde')."""
    try:
        ex = db.execute("SELECT MAX(id) FROM gspn_execucoes").fetchone()[0]
        if ex == _REL_CACHE["ex"] and _REL_CACHE["mapa"]:
            return _REL_CACHE["mapa"]
        rows = db.execute("""SELECT h.so_nro, h.status, substr(COALESCE(e.concluida_em, e.iniciada_em),1,10) AS dia FROM gspn_os_hist h
                             JOIN gspn_execucoes e ON e.id=h.execucao_id JOIN gspn_os o ON o.so_nro=h.so_nro AND o.ativa=1
                             ORDER BY h.so_nro, h.execucao_id DESC""").fetchall()
    except Exception:
        return {}
    mapa, fechado = {}, set()
    for r in rows:
        so = r["so_nro"]
        if so in fechado:
            continue
        m = mapa.get(so)
        if m is None:
            mapa[so] = {"status": r["status"], "desde": r["dia"], "dias_vistos": {r["dia"]}, "certo": False}
        elif (r["status"] or "") == (m["status"] or ""):
            m["desde"] = r["dia"]; m["dias_vistos"].add(r["dia"])
        else:
            m["certo"] = True; fechado.add(so)
    for m in mapa.values():
        m["leituras"] = len(m.pop("dias_vistos"))
    _REL_CACHE.update(ex=ex, mapa=mapa)
    return mapa


def _conferencia_samsung(r, ow, hoje, out):
    """Confere a OS contra as regras que a Morgana leu nos informativos (Guia do STCM e ESI 20240019). Só sugere; nada muda sozinho."""
    ow = ow or {}
    sug = []
    if (r.get("tipo_servico") or "") == "Return Handling":
        return sug
    st = (r.get("status") or "").lower(); motivo = (r.get("motivo") or "").strip()
    ab = _d(r.get("criado")); dias = (hoje - ab).days if ab else None
    inhome = (r.get("tipo_servico") or "") == "Em Domicílio"
    rel = r.get("_rel") or {}
    desde = _d(rel.get("desde")) if (rel.get("status") or "").lower() == st else None
    dst = (hoje - desde).days if desde else None
    certo = bool(rel.get("certo")) and desde is not None
    quando = (f"desde {desde.strftime('%d/%m')}" if certo else f"pelo menos desde {desde.strftime('%d/%m')}") if desde else ""
    if "reparo completo" in st and dias is not None:
        if dst is not None and dst >= 60:
            sug.append(SAMSUNG + f"em Reparo Completo {quando} ({dst} dias). Produto parado acima de 60 dias sem retirada segue o fluxo de descarte.")
        elif dst is not None and dst > 7:
            sug.append(SAMSUNG + f"reparo concluído sem entrega {quando} ({dst} dias; o limite é 7). Avisar o cliente hoje e registrar a tentativa de contato.")
        elif certo:
            pass   # vi o reparo terminar há 7 dias ou menos: dentro do prazo
        elif dias >= 60:
            sug.append(SAMSUNG + f"OS aberta há {dias} dias e ainda em Reparo Completo. Produto parado acima de 60 dias sem retirada segue o fluxo de descarte.")
        elif dias > 7:
            sug.append(SAMSUNG + "reparo concluído sem entrega por mais de 7 dias vira anormalidade (contado da abertura: não vi quando o reparo terminou). Avisar o cliente hoje e registrar a tentativa de contato.")
    elif dias is not None and not _d(ow.get("entregue_em")):
        lim = 7 if inhome else 3
        if dias > lim:
            sug.append(SAMSUNG + f"atendimento fora do prazo ({'Domicílio 7' if inhome else 'Balcão/Correios 3'} dias; esta OS tem {dias}). Conferir se o status e o motivo no GSPN mostram o que realmente trava.")
    if "pendente" in st and not motivo:
        sug.append(SAMSUNG + "status pendente precisa ter motivo e contato regular com o cliente. Esta OS está pendente sem motivo.")
    apres = _d(ow.get("apresentado_em"))
    if r.get("garantia") == "OW" and apres and not (ow.get("resultado") or "") and not _d(ow.get("entregue_em")):
        dd = (hoje - apres).days
        if 5 < dd <= 7:
            sug.append(SAMSUNG + f"orçamento sem resposta há {dd} dias. Para a Samsung já é anormalidade depois de 5 dias (o painel usa 7). Cobrar o cliente hoje.")
    ml = motivo.lower()
    virou = dst is not None and dst >= 1 and (rel.get("leituras") or 0) >= 2   # visto no mesmo status em leituras de dias diferentes
    if "saw" in ml or "saw" in st:
        sug.append(SAMSUNG + (f"pendência de SAW parada {quando}: passou do limite de 4 horas para criar o SAW. Abrir hoje." if virou else "pendência de SAW: o SAW deve ser criado em até 4 horas depois do status. Conferir se já foi aberto."))
    if "peça" in ml and ("entreg" in ml or "recebid" in ml):
        sug.append(SAMSUNG + (f"peça entregue e OS parada {quando}: passou do limite de 3 horas para iniciar o reparo." if virou else "peça entregue: confirmar o recebimento no sistema em até 2 horas e iniciar o reparo em até 3 horas."))
    if "oqc" in st or "controle de qualidade" in st:
        sug.append(SAMSUNG + (f"OQC parado {quando}: passou do limite de 4 horas. Concluir o controle de qualidade hoje." if virou else "OQC parado por mais de 4 horas vira anormalidade. Concluir o controle de qualidade hoje."))
    if ("diagn" in st or "técnico designado" in st or "tecnico designado" in st) and dst is not None and dst > 3:
        sug.append(SAMSUNG + f"aguardando diagnóstico/reparo pelo técnico {quando} ({dst} dias; o limite é 3).")
    return sug


def _prazos(r, ow, hoje, rel=None):
    out = _prazos_base(r, ow, hoje)
    try:
        if rel is not None:
            r = {**r, "_rel": rel.get(r.get("so_nro"))}
            x = r["_rel"]
            if x and x.get("desde"):
                out["status_desde"] = x["desde"]; out["status_desde_certo"] = bool(x.get("certo"))
        out["sugestoes"] = list(out.get("sugestoes") or []) + _conferencia_samsung(r, ow, hoje, out)
    except Exception:
        pass
    return out


def _prazos_base(r, ow, hoje):
    """Calcula fase, prioridade, tarefas e sugestões de uma OS. Nada é inventado: sem data => conferir."""
    ow = ow or {}
    tipo = r.get("garantia")
    out = {"tipo": tipo, "dia": None, "prio": None, "fase": None, "alertas": [], "tarefas": [], "sugestoes": [],
           "conferir": [], "contagem": "dias corridos desde a abertura (dia 1 = dia da abertura)"}
    if (r.get("tipo_servico") or "") == "Return Handling":
        # Troca de produto (Return Handling): não tem prazo de LP (EXLTP) nem de OW — fica fora da contagem de atraso
        out["fase"] = "Troca (Return Handling): fora dos prazos de LP/EXLTP e OW"
        out["etapa"] = "troca"
        return out
    st = (r.get("status") or "").lower()
    if "reparo completo" in st:
        # reparo já concluído: o prazo de LTP/EXLTP já foi cumprido; falta entregar o produto ao cliente
        out["fase"] = "Reparo completo: produto pronto, aguardando entrega ao cliente"
        out["etapa"] = "pronto"
        out["prio"] = "normal"
        out["tarefas"].append({"destino": r.get("setor"), "texto": f"OS {r.get('so_nro')}: produto pronto. Avisar o cliente, entregar e registrar a entrega no GSPN (a OS só sai da lista quando o GSPN mostrar Produto Entregue).", "diaria": False})
        return out
    if "reconhecimento" in st or "designado p/ centro" in st:
        out["tarefas"].append({"destino": "balcao", "texto": f"OS {r.get('so_nro')}: reconhecer a OS no GSPN (status {r.get('status')}) para o atendimento seguir.", "diaria": False})
    if tipo not in ("LP", "OW"):
        out["fase"] = "LP/OW: " + CONFERIR
        out["conferir"].append("Tipo de garantia não informado pelo GSPN")
        return out
    ab = _d(r.get("criado"))
    dia = (hoje - ab).days + 1 if ab else None
    out["dia"] = dia
    inhome = (r.get("tipo_servico") or "") == "Em Domicílio"
    setor = r.get("setor")
    motivo = (r.get("motivo") or "").lower()
    so = r.get("so_nro")
    if dia is None:
        out["fase"] = "Data de abertura: " + CONFERIR
        out["conferir"].append("Data de abertura ausente")
        return out

    def tar(dest, txt, diaria=False):
        out["tarefas"].append({"destino": dest, "texto": txt, "diaria": diaria})

    if tipo == "LP":
        lim = 7 if inhome else 3
        if inhome:
            if dia <= 1: out["fase"], out["prio"] = "LP In-Home · Dia 1: analisar a garantia e definir providências", "normal"
            elif dia < 7: out["fase"], out["prio"] = f"LP In-Home · Dia {dia}: acompanhar execução e pendências", "normal"
            elif dia == 7: out["fase"], out["prio"] = "LP In-Home · Dia 7: PRAZO MÁXIMO", "maxima"
            else: out["fase"], out["prio"] = f"LP In-Home · {dia - 7} dia(s) após o limite de 7: PRAZO ESTOURADO", "exltp"
        else:
            if dia <= 1: out["fase"], out["prio"] = "LP · Dia 1: prazo normal", "normal"
            elif dia == 2: out["fase"], out["prio"] = "LP · Dia 2: URGENTE", "urgente"
            elif dia == 3: out["fase"], out["prio"] = "LP · Dia 3: LIMITE MÁXIMO (prioridade máxima)", "maxima"
            else: out["fase"], out["prio"] = f"LP · EXLTP: {dia - 3} dia(s) além do limite de 3", "exltp"
        p = out["prio"]
        if p in ("urgente", "maxima", "exltp"):
            out["alertas"].append(out["fase"])
        if p == "urgente":
            tar(setor, f"OS {so} (LP) chegou ao dia 2: priorizar análise e providências.")
        if p == "maxima":
            tar(setor, f"OS {so} (LP) está no dia {lim}, limite máximo: finalizar hoje.", True)
        if p == "exltp":
            tar(setor, f"OS {so} (LP) estourou o prazo de {lim} dias: ação imediata e justificativa.", True)
            out["sugestoes"].append(f"Prazo estourado ({dia} dias): ver hoje o que trava a OS (peça, aprovação da Samsung, cliente) e anotar o motivo.")
        if "indispon" in motivo and "asc" in motivo:
            out["sugestoes"].append("Garantia aguardando pedido de peça: o estoque deve pedir no mesmo dia da análise.")
        if dia >= 2 and p == "normal" and inhome:
            out["sugestoes"].append(f"Faltam {lim - dia} dia(s) para o limite de 7 dias.")
        return out

    # ---------------- OW ----------------
    entregue = _d(ow.get("entregue_em"))
    res = (ow.get("resultado") or "").lower() or None
    if not res:
        if "reprovad" in motivo: res = "recusado"
        elif "custo do reparo confirmado" in motivo: res = "aprovado"
    apres = _d(ow.get("apresentado_em"))
    visita = _d(ow.get("visita_em"))
    concl = _d(ow.get("concluido_em"))
    if entregue:
        out["fase"] = f"Produto ENTREGUE em {entregue.strftime('%d/%m/%Y')}"
        out["etapa"] = "entregue"
        return out
    if res == "recusado":
        out["fase"], out["prio"] = "OW recusada: finalizar como ORÇAMENTO RECUSADO e pedir a retirada", "emergencia"
        out["etapa"] = "recusada"
        if not concl:
            tar("administrativo", f"OS {so}: finalizar como ORÇAMENTO RECUSADO (procedimento autorizado, manual no GSPN).", True)
        if not ow.get("msg_enviada_em"):
            tar("administrativo", f"OS {so}: enviar mensagem ao cliente pedindo a retirada do produto (lembrete diário até registrar o envio).", True)
            out["alertas"].append("Mensagem de retirada ainda não enviada")
        else:
            out["fase"] = "OW recusada: aguardando retirada pelo cliente"
            out["etapa"] = "retirada"
            out["prio"] = "urgente"
            tar("administrativo", f"OS {so}: produto aguardando retirada (mensagem enviada em {ow['msg_enviada_em']}). Cobrar o cliente.", True)
    elif res == "aprovado":
        if not ow.get("pecas_pedidas_em"):
            out["fase"], out["prio"] = "OW aprovada: aguardando pedido de peças", "urgente"
            out["etapa"] = "aprov_pecas"
            tar("estoque", f"OS {so}: pedir as peças do orçamento aprovado (manual no GSPN) e registrar a data do pedido.", True)
        elif not concl:
            out["fase"], out["prio"] = "OW aprovada: peças pedidas, acompanhando reparo", "normal"
            out["etapa"] = "acomp"
        else:
            out["fase"], out["prio"] = "OW: serviço concluído, aguardando entrega ao cliente", "urgente"
            out["etapa"] = "acomp"
    elif inhome and not visita:
        if dia <= 5:
            out["fase"], out["prio"] = f"OW In-Home · Dia {dia}: aguardando visita técnica (até o dia 5)", "normal"
            out["etapa"] = "visita"
            tar("inhome", f"OS {so}: realizar a visita e registrar resultado e data efetiva.")
        else:
            out["fase"], out["prio"] = f"OW In-Home · Dia {dia}: VISITA FORA DO PRAZO (limite dia 5)", "urgente"
            out["etapa"] = "visita"
            out["alertas"].append("Visita In-Home fora do prazo")
            tar("inhome", f"OS {so}: visita ainda não registrada (limite era o dia 5).", True)
    elif not apres:
        if dia <= 2 and not visita:
            out["fase"], out["prio"] = f"OW · Dia {dia}: aguardando análise do orçamento", "normal"
            out["etapa"] = "analise"
        else:
            out["fase"], out["prio"] = "OW: aguardando apresentação do orçamento ao cliente", "urgente" if dia > 2 else "normal"
            out["etapa"] = "apresentar"
            tar("administrativo", f"OS {so}: apresentar o orçamento ao cliente ({r.get('cliente') or '—'}; valor: {ow.get('valor') or CONFERIR}) e registrar a data de apresentação.", dia > 2)
            if "custo" in motivo:
                out["conferir"].append("GSPN indica custo aguardando confirmação, mas a data de apresentação não vem do GSPN: " + CONFERIR)
        if inhome and visita and dia >= 6:
            out["prio"] = "urgente"
            out["alertas"].append("Dia 6–7 sem definição do cliente")
    else:
        dd = (hoje - apres).days
        falta = 7 - dd
        if falta < 0:
            out["fase"], out["prio"] = f"OW EMERGÊNCIA: {dd} dias sem aprovação (limite 7)", "emergencia"
            out["etapa"] = "venc7"
            out["alertas"].append(out["fase"])
            if not concl:
                tar("administrativo", f"OS {so}: finalizar como ORÇAMENTO RECUSADO (procedimento autorizado).", True)
            if not ow.get("msg_enviada_em"):
                tar("administrativo", f"OS {so}: enviar mensagem ao cliente pedindo a retirada (lembrete diário até registrar o envio).", True)
        elif falta <= 2:
            out["fase"], out["prio"] = f"OW próxima do vencimento: faltam {falta} dia(s) para os 7 de aprovação", "urgente"
            out["etapa"] = "proximo"
            tar("administrativo", f"OS {so}: cliente ainda não respondeu; faltam {falta} dia(s). Entrar em contato.", True)
        else:
            out["fase"], out["prio"] = f"OW aguardando aprovação: faltam {falta} dia(s)", "normal"
            out["etapa"] = "aprovacao"
            tar("administrativo", f"OS {so}: acompanhar aprovação ({falta} dia(s) restantes).")
    if concl and not entregue:
        out["sugestoes"].append(f"Serviço concluído há {(hoje - concl).days} dia(s) e produto ainda não entregue: avisar o cliente e registrar a entrega.")
        tar(setor, f"OS {so}: produto ainda não entregue (concluído em {ow.get('concluido_em')}).", True)
    out["sugestoes"].append("A OW só sai do acompanhamento quando a entrega for registrada.")
    return out


def _pascoa(ano):
    a = ano % 19; b = ano // 100; c = ano % 100
    d = b // 4; e = b % 4; f = (b + 8) // 25; gg = (b - f + 1) // 3
    h = (19 * a + b - d - gg + 15) % 30
    i = c // 4; k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = (h + l - 7 * m + 114) % 31 + 1
    return date(ano, mes, dia)


def feriados_nacionais(ano):
    """Feriados nacionais fixos + Sexta-feira Santa. Ponto facultativo (Carnaval, Corpus Christi) NÃO entra:
    o administrador pode cadastrar como dia sem expediente."""
    fixos = [(1, 1, "Confraternização Universal"), (4, 21, "Tiradentes"), (5, 1, "Dia do Trabalho"),
             (9, 7, "Independência do Brasil"), (10, 12, "Nossa Senhora Aparecida"), (11, 2, "Finados"),
             (11, 15, "Proclamação da República"), (11, 20, "Dia da Consciência Negra"), (12, 25, "Natal")]
    lista = [(date(ano, m, d).isoformat(), nome) for m, d, nome in fixos]
    lista.append(((_pascoa(ano) - timedelta(days=2)).isoformat(), "Sexta-feira Santa"))
    return sorted(lista)


def _executa_hoje(db, dia=None):
    dia = dia or datetime.now(BRT).date()
    if dia.weekday() >= 5:
        return False, "Fim de semana"
    iso = dia.isoformat()
    for d, nome in feriados_nacionais(dia.year):
        if d == iso:
            return False, f"Feriado nacional: {nome}"
    r = db.execute("SELECT descricao FROM feriados_extra WHERE data=?", (iso,)).fetchone()
    if r:
        return False, f"Sem expediente: {r['descricao']}"
    return True, "Dia útil"


def _txt(v):
    return None if v is None else str(v).strip()


SSAM_SITUACOES = ["A fazer", "Em andamento", "Aguardando cliente", "Entrada feita (aguardando o GSPN confirmar)"]
SSAM_NO_GSPN = "No GSPN"


def _chave_job(v):
    """Chave de comparação do nº da OS do SSAM com o ASC Job do GSPN: só dígitos, sem zeros à esquerda."""
    d = re.sub(r"\D", "", str(v or ""))
    return d.lstrip("0")


def _norm_nome(v):
    import unicodedata
    t = unicodedata.normalize("NFKD", str(v or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9]+", " ", t).strip()


def _modelo_compativel(a, b):
    a, b = re.sub(r"[^A-Z0-9]", "", str(a or "").upper()), re.sub(r"[^A-Z0-9]", "", str(b or "").upper())
    if len(a) < 6 or len(b) < 6:
        return False
    return a[:8] == b[:8]


def _dias_entre(d1, d2):
    try:
        return abs((datetime.strptime(str(d1)[:10], "%Y-%m-%d") - datetime.strptime(str(d2)[:10], "%Y-%m-%d")).days)
    except ValueError:
        return None


def _cruzar_por_cliente(db, quando, usuario_id=None):
    """Segunda chance para OS do SSAM que não bateram pelo ASC Job (ex.: In-Home sem ASC Job no GSPN).
    Só confirma quando o nome do cliente é igual E há exatamente UMA OS candidata no GSPN, e o modelo é
    compatível ou a data de entrada é de até 5 dias de diferença. Na dúvida, não confirma."""
    cands = {}
    for r in db.execute("SELECT so_nro, cliente, modelo, criado FROM gspn_entradas WHERE cliente IS NOT NULL AND cliente<>''").fetchall():
        cands.setdefault(_norm_nome(r["cliente"]), {})[r["so_nro"]] = (r["modelo"], r["criado"])
    for r in db.execute("SELECT so_nro, cliente, modelo, criado FROM gspn_os WHERE cliente IS NOT NULL AND cliente<>''").fetchall():
        cands.setdefault(_norm_nome(r["cliente"]), {}).setdefault(r["so_nro"], (r["modelo"], r["criado"]))
    n = 0
    for r in db.execute("SELECT numero, cliente, modelo, entrada FROM ssam_os WHERE situacao <> ? AND cliente IS NOT NULL AND cliente<>''",
                        (SSAM_NO_GSPN,)).fetchall():
        c = cands.get(_norm_nome(r["cliente"]))
        if not c:
            continue
        ok = []
        for so, (mod, cri) in c.items():
            d = _dias_entre(r["entrada"], cri)
            if _modelo_compativel(r["modelo"], mod) or (d is not None and d <= 5):
                ok.append(so)
        if len(ok) != 1:
            continue
        so = ok[0]
        db.execute("""UPDATE ssam_os SET situacao=?, so_gspn=?, no_gspn_em=?, atualizado_em=?,
                      gspn_checagem='encontrada', gspn_checada_em=? WHERE numero=?""",
                   (SSAM_NO_GSPN, so, quando, quando, quando, r["numero"]))
        db.execute("INSERT INTO ssam_eventos (numero, tipo, detalhe, usuario_id) VALUES (?,?,?,?)",
                   (r["numero"], "no_gspn", json.dumps({"so_gspn": so, "por": "cliente+modelo/data"}, ensure_ascii=False), usuario_id))
        n += 1
    return n


def _ssam_cruzar(db, quando, usuario_id=None):
    """Marca como 'No GSPN' toda OS do SSAM cujo número aparece como ASC Job no GSPN (ativas ou já finalizadas).
    Idempotente: pode rodar depois de qualquer leitura (SSAM ou GSPN). Retorna quantas OS foram confirmadas agora."""
    jobs = {}
    for r in db.execute("SELECT so_nro, asc_job FROM gspn_os WHERE asc_job IS NOT NULL AND TRIM(asc_job) <> ''").fetchall():
        k = _chave_job(r["asc_job"])
        if k:
            jobs.setdefault(k, r["so_nro"])
    for r in db.execute("SELECT so_nro, chave FROM gspn_entradas WHERE chave IS NOT NULL AND chave<>''").fetchall():
        jobs.setdefault(r["chave"], r["so_nro"])
    n = 0
    for r in db.execute("SELECT numero, chave FROM ssam_os WHERE situacao <> ?", (SSAM_NO_GSPN,)).fetchall():
        so = jobs.get(r["chave"])
        if so:
            db.execute("""UPDATE ssam_os SET situacao=?, so_gspn=?, no_gspn_em=?, atualizado_em=?,
                          gspn_checagem='encontrada', gspn_checada_em=? WHERE numero=?""",
                       (SSAM_NO_GSPN, so, quando, quando, quando, r["numero"]))
            db.execute("INSERT INTO ssam_eventos (numero, tipo, detalhe, usuario_id) VALUES (?,?,?,?)",
                       (r["numero"], "no_gspn", json.dumps({"so_gspn": so}, ensure_ascii=False), usuario_id))
            n += 1
    n += _cruzar_por_cliente(db, quando, usuario_id)
    return n


def registrar(app, get_db, requer_auth, rows_to_list):
    def agora():
        return datetime.now(BRT).strftime("%Y-%m-%d %H:%M:%S")

    @app.route("/api/sync/hoje", methods=["GET"])
    @requer_auth("admin")
    def sync_hoje():
        ok, motivo = _executa_hoje(get_db())
        return jsonify({"executa": ok, "motivo": motivo, "agora_brt": agora()})

    def _pecas_gravar(db, pecas_in, ex, body, evento):
        """Grava as peças pendentes lidas do GSPN (usado pela leitura da manhã e pelo coletor). Devolve quantas mudaram."""
        pecas_atual = 0
        pecas_vistas = set()
        for p in pecas_in:
            pedido, item = _txt(p.get("pedido")), _txt(p.get("item"))
            if not pedido or not item:
                continue
            chave = f"{pedido}|{item}"
            pecas_vistas.add(chave)
            pn = {k: _txt(p.get(k)) for k in ("codigo", "descricao", "status", "previsao", "status_pecas")}
            dped = _data_gspn(p.get("data_pedido"))
            pend = p.get("pendente")
            dias_g = p.get("dias")
            dias_g = int(dias_g) if str(dias_g or "").strip().isdigit() else None
            qtd = p.get("quantidade")
            old = db.execute("SELECT * FROM gspn_pecas WHERE chave=?", (chave,)).fetchone()
            if not old:
                pecas_atual += 1
                db.execute("""INSERT INTO gspn_pecas (chave, pedido, item, codigo, descricao, quantidade, status, previsao,
                              primeira_execucao, ultima_execucao, data_pedido, pendente, status_pecas, ativa, dias_gspn, lida_em)
                              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                           (chave, pedido, item, pn["codigo"], pn["descricao"], qtd, pn["status"], pn["previsao"], ex, ex,
                            dped, pend, pn["status_pecas"], dias_g, agora()))
                evento("peca_nova", chave, {"codigo": pn["codigo"], "status": pn["status"], "previsao": pn["previsao"]})
            else:
                if (old["status"] or "") != (pn["status"] or ""):
                    pecas_atual += 1
                    s_ = (pn["status"] or "").lower()
                    evento("peca_recebida" if ("receb" in s_ or "entreg" in s_ or "deliver" in s_) else "peca_status",
                           chave, {"de": old["status"], "para": pn["status"]})
                if (old["previsao"] or "") != (pn["previsao"] or ""):
                    evento("peca_prazo", chave, {"de": old["previsao"], "para": pn["previsao"]})
                db.execute("""UPDATE gspn_pecas SET codigo=?, descricao=?, quantidade=?, status=?, previsao=?, ultima_execucao=?,
                              data_pedido=COALESCE(?, data_pedido), pendente=COALESCE(?, pendente), status_pecas=COALESCE(?, status_pecas),
                              ativa=1, dias_gspn=COALESCE(?, dias_gspn), lida_em=? WHERE chave=?""",
                           (pn["codigo"], pn["descricao"], qtd, pn["status"], pn["previsao"], ex, dped, pend, pn["status_pecas"],
                            dias_g, agora(), chave))
        if body.get("pecas_escopo_completo") and pecas_vistas:
            # só afirma "saiu dos pendentes" quando a leitura cobriu TODO o período e trouxe ao menos uma peça
            for row in db.execute("SELECT chave FROM gspn_pecas WHERE ativa=1").fetchall():
                if row["chave"] not in pecas_vistas:
                    db.execute("UPDATE gspn_pecas SET ativa=0 WHERE chave=?", (row["chave"],))
        if body.get("pecas_janela_de"):
            db.execute("INSERT INTO gspn_meta (chave, valor, atualizado_em) VALUES ('pecas_janela_de',?,?) "
                       "ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor, atualizado_em=excluded.atualizado_em",
                       (_txt(body.get("pecas_janela_de")), agora()))
        return pecas_atual

    @app.route("/api/sync/ingest", methods=["POST"])
    @requer_auth("admin")
    def sync_ingest():
        """Recebe o que foi LIDO do GSPN. Escopo das OS = lista de OS pendentes (campo os_escopo)."""
        db = get_db()
        body = getattr(g, "_corpo", None) or request.get_json(silent=True) or {}
        os_in = body.get("os") or []
        pecas_in = body.get("pecas") or []
        if not isinstance(os_in, list) or not isinstance(pecas_in, list) or not (os_in or pecas_in):
            return jsonify({"erro": "Envie 'os' e/ou 'pecas' com os registros lidos do GSPN."}), 400
        if body.get("os_escopo_completo") and not os_in:
            return jsonify({"erro": "Lista de OS vazia não pode ser tratada como completa."}), 400

        cur = db.execute("INSERT INTO gspn_execucoes (iniciada_em, origem, status, usuario_id, janela_de) VALUES (?,?,?,?,?)",
                         (agora(), body.get("origem") or "agendada", "ok", g.usuario_id,
                          (_txt(body.get("janela_criacao_de")) or None)))
        ex = cur.lastrowid
        hoje_iso = datetime.now(BRT).date().isoformat()
        ev = []
        novas = atual = atrasadas = novas_pend = 0
        vistos = set()

        def evento(tipo, ref, det=None):
            ev.append((ex, tipo, ref, json.dumps(det, ensure_ascii=False) if det else None))

        for r in os_in:
            so = _txt(r.get("so_nro"))
            if not so:
                continue
            vistos.add(so)
            novo = {k: _txt(r.get(k)) for k in
                    ("asc_job", "criado", "modelo", "serie", "cliente", "cidade", "tipo_servico", "status", "motivo", "app_data")}
            old = db.execute("SELECT * FROM gspn_os WHERE so_nro=?", (so,)).fetchone()
            if not old:
                novas += 1
                novas_pend += 1
                db.execute("""INSERT INTO gspn_os (so_nro, asc_job, criado, modelo, serie, cliente, cidade, tipo_servico,
                              status, motivo, app_data, primeira_execucao, ultima_execucao, ativa)
                              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
                           (so, novo["asc_job"], novo["criado"], novo["modelo"], novo["serie"], novo["cliente"],
                            novo["cidade"], novo["tipo_servico"], novo["status"], novo["motivo"], novo["app_data"], ex, ex))
                evento("os_nova", so, {"status": novo["status"], "motivo": novo["motivo"], "cliente": novo["cliente"]})
            else:
                mudou = False
                if (old["status"] or "") != (novo["status"] or ""):
                    mudou = True
                    evento("os_status", so, {"de": old["status"], "para": novo["status"]})
                if (old["motivo"] or "") != (novo["motivo"] or ""):
                    mudou = True
                    evento("os_motivo", so, {"de": old["motivo"], "para": novo["motivo"]})
                if (old["app_data"] or "") != (novo["app_data"] or ""):
                    mudou = True
                    evento("os_prazo", so, {"de": old["app_data"], "para": novo["app_data"]})
                if not mudou:
                    evento("os_continua_aberta", so)
                else:
                    atual += 1
                if not old["ativa"]:
                    evento("os_reaberta", so)
                db.execute("""UPDATE gspn_os SET asc_job=?, criado=?, modelo=?, serie=?, cliente=?, cidade=?, tipo_servico=?,
                              status=?, motivo=?, app_data=?, ultima_execucao=?, ativa=1 WHERE so_nro=?""",
                           (novo["asc_job"], novo["criado"], novo["modelo"], novo["serie"], novo["cliente"], novo["cidade"],
                            novo["tipo_servico"], novo["status"], novo["motivo"], novo["app_data"], ex, so))
            db.execute("INSERT INTO gspn_os_hist (execucao_id, so_nro, status, motivo, app_data) VALUES (?,?,?,?,?)",
                       (ex, so, novo["status"], novo["motivo"], novo["app_data"]))
            ad = (novo["app_data"] or "")[:10]
            if ad and ad < hoje_iso:
                atrasadas += 1
                if not old or (old["app_data"] or "")[:10] >= hoje_iso:
                    evento("os_atrasada", so, {"app_data": novo["app_data"]})

        saidas = 0
        if body.get("os_escopo_completo"):
            # OS que estavam na lista de pendentes e não vieram mais: saíram da lista (pode ser finalizada/mudou de status).
            # Marcamos como "saiu da lista"; NÃO afirmamos que foi finalizada sem confirmar no GSPN.
            for row in db.execute("SELECT so_nro FROM gspn_os WHERE ativa=1").fetchall():
                if row["so_nro"] not in vistos:
                    saidas += 1
                    db.execute("UPDATE gspn_os SET ativa=0, ultima_execucao=? WHERE so_nro=?", (ex, row["so_nro"]))
                    evento("os_saiu_pendentes", row["so_nro"])

        pecas_atual = _pecas_gravar(db, pecas_in, ex, body, evento)

        db.executemany("INSERT INTO gspn_eventos (execucao_id, tipo, referencia, detalhe) VALUES (?,?,?,?)", ev)
        total_os = db.execute("SELECT COUNT(*) c FROM gspn_os WHERE ativa=1").fetchone()["c"]
        for r in os_in:   # tipo de garantia (LP/OW) lido do GSPN (wty_type)
            gar = _garantia(r.get("garantia") or r.get("wty_type"))
            if gar:
                db.execute("UPDATE gspn_os SET garantia=? WHERE so_nro=?", (gar, _txt(r.get("so_nro"))))
        for r in os_in:   # agenda lida do GSPN (se a rotina enviou)
            if "agenda_data" in r or "agenda_hora" in r:
                db.execute("UPDATE gspn_os SET agenda_data=?, agenda_hora=?, agenda_lida=1 WHERE so_nro=?",
                           (_txt(r.get("agenda_data")) or None, _txt(r.get("agenda_hora")) or None, _txt(r.get("so_nro"))))
        _reclassificar(db)
        for _st in SETORES:   # OS sem dono são repartidas em rodízio entre os funcionários do setor (se houver)
            _distribuir_setor(db, _st, g.usuario_id)
        _ssam_cruzar(db, agora(), g.usuario_id)
        db.execute("""UPDATE gspn_execucoes SET concluida_em=?, total_os=?, novas_os=?, os_atualizadas=?, os_saidas_pendentes=?,
                      os_atrasadas=?, novas_pendencias=?, pecas_atualizadas=?, devolucoes_atencao=?, mensagem=? WHERE id=?""",
                   (agora(), len(os_in), novas, atual, saidas, atrasadas, novas_pend, pecas_atual,
                    int(body.get("devolucoes_atencao") or 0), body.get("mensagem"), ex))
        db.commit()
        try:   # resumo da manhã no Teams (se o gerente configurou); nunca atrapalha a leitura
            import notificacoes
            notificacoes.enviar_resumo_diario(db, datetime.now(BRT).strftime("%Y-%m-%d"), SETOR_SQL)
            notificacoes.enviar_pessoais_todos(db, datetime.now(BRT).strftime("%Y-%m-%d"), SETOR_SQL)
        except Exception:
            pass
        try:   # a Morgana reflete sobre os números, confere sugestões antigas e levanta novas (só sugere)
            import reflexao
            reflexao.rotina(db, datetime.now(BRT).strftime("%Y-%m-%d")); db.commit()
        except Exception:
            pass
        try:   # ciclo de vida da Morgana: observa o que mudou, planeja, anota no diário (só sugere)
            import vida
            vida.ciclo(db, datetime.now(BRT).strftime("%Y-%m-%d"), "leitura")
        except Exception:
            pass
        return jsonify({"execucao_id": ex, "total_os_consultadas": len(os_in), "novas_os": novas, "os_atualizadas": atual,
                        "os_saidas_pendentes": saidas, "os_atrasadas": atrasadas, "pecas_atualizadas": pecas_atual,
                        "os_ativas_no_abc_sam": total_os}), 201

    def _ssam_ingest(corpo):
        """Recebe as OS ABERTAS lidas do SSAM (só leitura). Idempotente: o nº da OS é a chave única."""
        db = get_db()
        lista = corpo.get("os") or []
        if not isinstance(lista, list) or not lista:
            return {"erro": "Envie 'os' com as OS abertas lidas do SSAM (lista vazia não é aceita)."}, 400
        quando = agora()
        novas = 0
        vistos = set()
        for r in lista:
            num = _txt(r.get("numero"))
            chave = _chave_job(num)
            if not num or not chave:
                continue
            vistos.add(num)
            ent = _txt(r.get("entrada")) or None
            old = db.execute("SELECT numero FROM ssam_os WHERE numero=?", (num,)).fetchone()
            if not old:
                novas += 1
                db.execute("""INSERT INTO ssam_os (numero, chave, cliente, modelo, entrada, status_ssam, primeira_leitura, ultima_leitura, aberta)
                              VALUES (?,?,?,?,?,?,?,?,1)""",
                           (num, chave, _txt(r.get("cliente")), _txt(r.get("modelo")), ent, _txt(r.get("status")), quando, quando))
                db.execute("INSERT INTO ssam_eventos (numero, tipo, detalhe, usuario_id) VALUES (?,?,?,?)",
                           (num, "ssam_nova", json.dumps({"cliente": _txt(r.get("cliente"))}, ensure_ascii=False), g.usuario_id))
            else:
                db.execute("""UPDATE ssam_os SET cliente=?, modelo=?, entrada=COALESCE(?, entrada), status_ssam=?, ultima_leitura=?, aberta=1
                              WHERE numero=?""", (_txt(r.get("cliente")), _txt(r.get("modelo")), ent, _txt(r.get("status")), quando, num))
        saidas = 0
        if corpo.get("escopo_completo"):
            for row in db.execute("SELECT numero FROM ssam_os WHERE aberta=1").fetchall():
                if row["numero"] not in vistos:
                    saidas += 1
                    db.execute("UPDATE ssam_os SET aberta=0, ultima_leitura=? WHERE numero=?", (quando, row["numero"]))
                    db.execute("INSERT INTO ssam_eventos (numero, tipo, detalhe, usuario_id) VALUES (?,?,?,?)",
                               (row["numero"], "ssam_fechada", None, g.usuario_id))
        confirmadas = _ssam_cruzar(db, quando, g.usuario_id)
        sem_gspn = db.execute("SELECT COUNT(*) c FROM ssam_os WHERE aberta=1 AND situacao<>?", (SSAM_NO_GSPN,)).fetchone()["c"]
        db.execute("INSERT INTO ssam_leituras (em, total, novas, saidas, sem_gspn, escopo_completo, usuario_id) VALUES (?,?,?,?,?,?,?)",
                   (quando, len(vistos), novas, saidas, sem_gspn, 1 if corpo.get("escopo_completo") else 0, g.usuario_id))
        db.commit()
        return {"os_lidas": len(vistos), "novas": novas, "fechadas_no_ssam": saidas, "confirmadas_no_gspn": confirmadas,
                "aguardando_entrada_no_gspn": sem_gspn}, 201

    def _entradas_ingest(corpo):
        """Índice de OS de QUALQUER status lido do GSPN (só para saber se a OS tem entrada).
        Não cria tarefas nem mexe nas filas: as filas continuam vindo só da leitura das OS pendentes."""
        db = get_db()
        lista = corpo.get("os") or []
        if not isinstance(lista, list) or not lista:
            return {"erro": "Envie 'os' com as OS lidas do GSPN (lista vazia não é aceita)."}, 400
        quando = agora()
        n = 0
        for r in lista:
            so = _txt(r.get("so_nro"))
            job = _txt(r.get("asc_job"))
            if not so:
                continue
            db.execute("""INSERT INTO gspn_entradas (so_nro, asc_job, chave, criado, status, lida_em, cliente, modelo, serie)
                          VALUES (?,?,?,?,?,?,?,?,?)
                          ON CONFLICT(so_nro) DO UPDATE SET asc_job=excluded.asc_job, chave=excluded.chave,
                          criado=COALESCE(excluded.criado, criado), status=excluded.status, lida_em=excluded.lida_em,
                          cliente=COALESCE(excluded.cliente, cliente), modelo=COALESCE(excluded.modelo, modelo),
                          serie=COALESCE(excluded.serie, serie)""",
                       (so, job, _chave_job(job) or None, _txt(r.get("criado")), _txt(r.get("status")), quando,
                        _txt(r.get("cliente")), _txt(r.get("modelo")), _txt(r.get("serie"))))
            n += 1
        confirmadas = _ssam_cruzar(db, quando, g.usuario_id)
        db.commit()
        return {"os_indexadas": n, "confirmadas_no_gspn": confirmadas}, 201

    def _verificar_entradas(corpo):
        """Recebe a conferência feita DIRETO no GSPN, OS por OS (só leitura).
        - encontrada: a OS tem entrada (nº da SO obrigatório) -> vira 'No GSPN'.
        - ausente: SÓ vale se a consulta foi completa (campo 'completa': true) e descreve onde buscou ('escopo').
        - falha: a consulta não aconteceu ou veio incompleta -> NÃO muda a classificação."""
        db = get_db()
        lista = corpo.get("consultas") or []
        if not isinstance(lista, list) or not lista:
            return {"erro": "Envie 'consultas' com o resultado de cada OS conferida no GSPN."}, 400
        quando = agora()
        cont = {"encontrada": 0, "ausente": 0, "falha": 0, "ignorada": 0}
        for c in lista:
            num = _txt(c.get("numero"))
            row = db.execute("SELECT numero, situacao, gspn_checagem FROM ssam_os WHERE numero=?", (num,)).fetchone() if num else None
            res = _txt(c.get("resultado"))
            if not row or res not in ("encontrada", "ausente", "falha"):
                cont["ignorada"] += 1
                continue
            escopo = (_txt(c.get("escopo")) or "")[:300]
            if res == "encontrada":
                so = _txt(c.get("so_nro"))
                if not so:
                    cont["ignorada"] += 1
                    continue
                db.execute("""UPDATE ssam_os SET situacao=?, so_gspn=?, no_gspn_em=COALESCE(?, no_gspn_em, ?), atualizado_em=?,
                              gspn_checagem='encontrada', gspn_checada_em=?, gspn_checagem_obs=? WHERE numero=?""",
                           (SSAM_NO_GSPN, so, _txt(c.get("entrada_gspn")), quando, quando, quando, escopo or None, num))
                db.execute("INSERT INTO ssam_eventos (numero, tipo, detalhe, usuario_id) VALUES (?,?,?,?)",
                           (num, "gspn_verificada_encontrada",
                            json.dumps({"so_gspn": so, "entrada_gspn": _txt(c.get("entrada_gspn")), "antes": row["gspn_checagem"] or "nao_verificada"}, ensure_ascii=False), g.usuario_id))
            elif res == "ausente":
                if c.get("completa") is not True or not escopo:
                    cont["ignorada"] += 1   # consulta sem comprovação de que foi completa não prova ausência
                    continue
                if row["situacao"] == SSAM_NO_GSPN:
                    cont["ignorada"] += 1   # já confirmada como existente: ausência não sobrescreve
                    continue
                db.execute("UPDATE ssam_os SET gspn_checagem='ausente', gspn_checada_em=?, gspn_checagem_obs=? WHERE numero=?",
                           (quando, escopo, num))
                db.execute("INSERT INTO ssam_eventos (numero, tipo, detalhe, usuario_id) VALUES (?,?,?,?)",
                           (num, "gspn_verificada_ausente", json.dumps({"escopo": escopo}, ensure_ascii=False), g.usuario_id))
            else:
                db.execute("INSERT INTO ssam_eventos (numero, tipo, detalhe, usuario_id) VALUES (?,?,?,?)",
                           (num, "gspn_verificacao_falhou", json.dumps({"erro": (_txt(c.get("erro")) or "")[:300]}, ensure_ascii=False), g.usuario_id))
            cont[res] += 1
        db.commit()
        return cont, 201

    def _a_verificar(limite=200):
        """OS abertas no SSAM (até 30 dias) que ainda não têm entrada confirmada e não foram conferidas direto no GSPN."""
        db = get_db()
        hoje = datetime.now(BRT).date().isoformat()
        rows = db.execute("""SELECT numero, entrada, cliente, modelo, gspn_checagem, gspn_checada_em FROM ssam_os
                             WHERE aberta=1 AND situacao<>? AND COALESCE(gspn_checagem,'')<>'ausente'
                               AND date(COALESCE(substr(entrada,1,10), substr(primeira_leitura,1,10))) >= date(?, '-30 days')
                             ORDER BY COALESCE(entrada, primeira_leitura) DESC LIMIT ?""", (SSAM_NO_GSPN, hoje, limite)).fetchall()
        return {"total": len(rows), "os": rows_to_list(rows)}

    @app.route("/api/sync/verificar-entradas", methods=["POST"])
    @requer_auth("admin")
    def sync_verificar_entradas():
        r, cod = _verificar_entradas(request.get_json(silent=True) or {})
        return jsonify(r), cod

    @app.route("/api/sync/entradas", methods=["POST"])
    @requer_auth("admin")
    def sync_entradas():
        r, cod = _entradas_ingest(request.get_json(silent=True) or {})
        return jsonify(r), cod

    @app.route("/api/sync/a-verificar", methods=["GET"])
    @requer_auth("admin")
    def sync_a_verificar():
        return jsonify(_a_verificar())

    @app.route("/api/sync/ingest-ssam", methods=["POST"])
    @requer_auth("admin")
    def sync_ingest_ssam():
        r, cod = _ssam_ingest(request.get_json(silent=True) or {})
        return jsonify(r), cod

    @app.route("/api/ssam/balcao", methods=["GET"])
    @requer_auth("admin", "balcao")
    def ssam_balcao():
        """OS abertas no SSAM que NÃO existem no GSPN: o Balcão precisa dar a entrada no GSPN."""
        db = get_db()
        hoje = datetime.now(BRT).date()
        itens = []
        for r in db.execute("""SELECT * FROM ssam_os WHERE aberta=1 AND situacao<>? ORDER BY COALESCE(entrada, primeira_leitura), numero""",
                            (SSAM_NO_GSPN,)).fetchall():
            d = dict(r)
            d["estado_entrada"] = "confirmada_sem_entrada" if d.get("gspn_checagem") == "ausente" else "nao_verificada"
            try:
                base = (d["entrada"] or d["primeira_leitura"] or "")[:10]
                d["dias"] = (hoje - date.fromisoformat(base)).days
            except ValueError:
                d["dias"] = None
            itens.append(d)
        total_aberto = len(itens)
        # Só as OS com até 30 dias: as mais antigas provavelmente já foram resolvidas e não precisam de entrada
        itens = [d for d in itens if d["dias"] is not None and d["dias"] <= 30]
        # Dica: mesmo cliente + mesmo modelo no GSPN (pode ser a mesma OS com outro/nenhum ASC Job)
        def _nm(v):
            return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]", " ", str(v or "").upper())).strip()
        def _md(v):
            return re.sub(r"[^A-Z0-9]", "", str(v or "").upper())[:8]
        idx = {}
        for r in db.execute("SELECT so_nro, cliente, modelo FROM gspn_os WHERE ativa=1").fetchall():
            idx.setdefault(_nm(r["cliente"]), []).append((r["so_nro"], _md(r["modelo"])))
        for d in itens:
            d["possivel_so"] = None
            c = _nm(d.get("cliente"))
            if c and c in idx:
                for so, m in idx[c]:
                    if m and m == _md(d.get("modelo")):
                        d["possivel_so"] = so
                        break
        feitas = rows_to_list(db.execute("""SELECT numero, cliente, modelo, so_gspn, no_gspn_em FROM ssam_os
                                            WHERE situacao=? ORDER BY no_gspn_em DESC LIMIT 20""", (SSAM_NO_GSPN,)).fetchall())
        ult = db.execute("SELECT * FROM ssam_leituras ORDER BY id DESC LIMIT 1").fetchone()
        conf = sum(1 for d in itens if d["estado_entrada"] == "confirmada_sem_entrada")
        return jsonify({"itens": itens, "confirmadas_recentes": feitas, "situacoes": SSAM_SITUACOES,
                        "confirmadas_sem_entrada": conf, "nao_verificadas": len(itens) - conf,
                        "ultima_leitura": dict(ult) if ult else None, "total_aberto": total_aberto})

    @app.route("/api/ssam/balcao/<path:numero>", methods=["PATCH"])
    @requer_auth("admin", "balcao")
    def ssam_balcao_atualizar(numero):
        db = get_db()
        b = request.get_json(silent=True) or {}
        row = db.execute("SELECT * FROM ssam_os WHERE numero=?", (numero,)).fetchone()
        if not row:
            return jsonify({"erro": "OS não encontrada"}), 404
        sit = b.get("situacao", row["situacao"])
        if sit not in SSAM_SITUACOES and sit != SSAM_NO_GSPN:
            return jsonify({"erro": "Situação inválida"}), 400
        if sit == SSAM_NO_GSPN and row["situacao"] != SSAM_NO_GSPN:
            return jsonify({"erro": "A confirmação 'No GSPN' é automática: acontece quando a OS aparece na leitura do GSPN."}), 400
        obs = (b.get("obs", row["obs"]) or "")[:500] or None
        db.execute("UPDATE ssam_os SET situacao=?, obs=?, atualizado_por=?, atualizado_em=? WHERE numero=?",
                   (sit, obs, g.usuario_id, agora(), numero))
        db.execute("INSERT INTO ssam_eventos (numero, tipo, detalhe, usuario_id) VALUES (?,?,?,?)",
                   (numero, "balcao_atualizou", json.dumps({"situacao": sit, "obs": obs}, ensure_ascii=False), g.usuario_id))
        db.commit()
        return jsonify({"ok": True})

    # ── Entrada por formulário com chave própria (a rotina da manhã envia o que leu do GSPN sem expor o login do gerente)
    def _chave_ok(db, chave):
        if not chave:
            return False
        h = hashlib.sha256(chave.encode()).hexdigest()
        return db.execute("SELECT 1 FROM gspn_chaves WHERE hash=? AND ativa=1", (h,)).fetchone() is not None

    @app.route("/api/sync/chave", methods=["POST"])
    @requer_auth("admin")
    def sync_nova_chave():
        """Gera uma chave que SÓ serve para enviar leituras do GSPN. A anterior deixa de valer."""
        db = get_db()
        k = secrets.token_urlsafe(24)
        db.execute("UPDATE gspn_chaves SET ativa=0")
        db.execute("INSERT INTO gspn_chaves (hash, criada_em, ativa) VALUES (?,?,1)", (hashlib.sha256(k.encode()).hexdigest(), agora()))
        db.commit()
        return jsonify({"chave": k})

    @app.route("/api/sync/ingest-form", methods=["POST"])
    def sync_ingest_form():
        db = get_db()
        if not _chave_ok(db, request.form.get("chave", "")):
            return "chave invalida", 403
        try:
            corpo = json.loads(request.form.get("payload", "") or "{}")
        except ValueError:
            return "payload invalido", 400
        adm = db.execute("SELECT u.id FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE p.slug='admin' AND u.ativo=1 ORDER BY u.id LIMIT 1").fetchone()
        g.usuario_id, g.perfil = adm["id"], "admin"
        tipo = request.form.get("tipo", "ingest")
        g._corpo = corpo
        if tipo == "ingest":
            r = sync_ingest.__wrapped__()
        elif tipo == "estoque":
            r = app.view_functions["importar_pecas_gspn"].__wrapped__()
        elif tipo == "tecnicos":
            r = app.view_functions["importar_estoque_tecnico"].__wrapped__()
        elif tipo == "custos":
            r = app.view_functions["importar_custos_pecas"].__wrapped__()
        elif tipo == "entradas":
            r = _entradas_ingest(corpo)
            return json.dumps(r[0], ensure_ascii=False), r[1], {"Content-Type": "text/plain; charset=utf-8"}
        elif tipo == "verificar":
            r = _verificar_entradas(corpo)
            return json.dumps(r[0], ensure_ascii=False), r[1], {"Content-Type": "text/plain; charset=utf-8"}
        elif tipo == "a_verificar":
            return json.dumps(_a_verificar(), ensure_ascii=False), 200, {"Content-Type": "text/plain; charset=utf-8"}
        elif tipo == "ssam":
            r = _ssam_ingest(corpo)
            return json.dumps(r[0], ensure_ascii=False), r[1], {"Content-Type": "text/plain; charset=utf-8"}
        else:
            return "tipo invalido", 400
        resp = r[0] if isinstance(r, tuple) else r
        return resp.get_data(as_text=True), (r[1] if isinstance(r, tuple) else 200), {"Content-Type": "text/plain; charset=utf-8"}

    @app.route("/api/sync/falha", methods=["POST"])
    @requer_auth("admin")
    def sync_falha():
        """Registra consulta que não aconteceu (sessão expirada, GSPN fora, PC desligado...)."""
        db = get_db()
        b = request.get_json(silent=True) or {}
        msg = (b.get("mensagem") or "Falha não detalhada").strip()[:500]
        cur = db.execute("INSERT INTO gspn_execucoes (iniciada_em, concluida_em, origem, status, mensagem, usuario_id) VALUES (?,?,?,?,?,?)",
                         (agora(), agora(), b.get("origem") or "agendada", "falha", msg, g.usuario_id))
        db.commit()
        return jsonify({"execucao_id": cur.lastrowid}), 201

    @app.route("/api/sync/frescor", methods=["GET"])
    @requer_auth("admin", "balcao", "inhome", "estoque", "dtv", "mx", "administrativo")
    def sync_frescor():
        """Só a data da última leitura bem-sucedida, para avisar quando os dados estão velhos."""
        db = get_db()
        ult = db.execute("SELECT concluida_em FROM gspn_execucoes WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
        return jsonify({"ultima_leitura": ult["concluida_em"] if ult else None})

    @app.route("/api/sync/execucoes", methods=["GET"])
    @requer_auth("admin")
    def sync_execucoes():
        db = get_db()
        lista = rows_to_list(db.execute("SELECT * FROM gspn_execucoes ORDER BY id DESC LIMIT 30").fetchall())
        ult = db.execute("SELECT concluida_em FROM gspn_execucoes WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
        ok, motivo = _executa_hoje(db)
        return jsonify({"ultima_bem_sucedida": ult["concluida_em"] if ult else None,
                        "hoje_executa": ok, "hoje_motivo": motivo, "execucoes": lista})

    @app.route("/api/sync/relatorio", methods=["GET"])
    @requer_auth("admin")
    def sync_relatorio():
        db = get_db()
        eid = request.args.get("execucao_id", type=int)
        row = (db.execute("SELECT * FROM gspn_execucoes WHERE id=?", (eid,)) if eid else
               db.execute("SELECT * FROM gspn_execucoes WHERE status='ok' ORDER BY id DESC LIMIT 1")).fetchone()
        if not row:
            return jsonify({"execucao": None, "eventos": []})
        evs = rows_to_list(db.execute("SELECT tipo, referencia, detalhe FROM gspn_eventos WHERE execucao_id=? ORDER BY id", (row["id"],)).fetchall())
        resumo = {}
        for e in evs:
            resumo[e["tipo"]] = resumo.get(e["tipo"], 0) + 1
            e["detalhe"] = json.loads(e["detalhe"]) if e["detalhe"] else None
        return jsonify({"execucao": dict(row), "resumo": resumo, "eventos": evs})

    @app.route("/api/feriados", methods=["GET"])
    @requer_auth("admin")
    def feriados_listar():
        ano = request.args.get("ano", type=int) or datetime.now(BRT).year
        extras = rows_to_list(get_db().execute("SELECT data, descricao FROM feriados_extra ORDER BY data").fetchall())
        return jsonify({"ano": ano, "nacionais": [{"data": d, "descricao": n} for d, n in feriados_nacionais(ano)], "extras": extras})

    @app.route("/api/feriados", methods=["POST"])
    @requer_auth("admin")
    def feriados_criar():
        b = request.get_json(silent=True) or {}
        data, desc = (b.get("data") or "").strip(), (b.get("descricao") or "").strip()
        try:
            date.fromisoformat(data)
        except ValueError:
            return jsonify({"erro": "Data inválida (use AAAA-MM-DD)."}), 400
        if not desc:
            return jsonify({"erro": "Informe a descrição."}), 400
        db = get_db()
        db.execute("INSERT OR REPLACE INTO feriados_extra (data, descricao, criado_por) VALUES (?,?,?)", (data, desc[:120], g.usuario_id))
        db.commit()
        return jsonify({"ok": True}), 201

    @app.route("/api/feriados/<data>", methods=["DELETE"])
    @requer_auth("admin")
    def feriados_remover(data):
        db = get_db()
        db.execute("DELETE FROM feriados_extra WHERE data=?", (data,))
        db.commit()
        return jsonify({"ok": True})


    # ── Fila de trabalho por setor (organiza as OS lidas do GSPN; nada é gravado no GSPN) ──
    def _setores_do_perfil(perfil):
        if perfil == "admin":
            return list(SETORES)
        return {"balcao": ["balcao", "troca", "tradeup", "descarte"], "inhome": ["inhome", "dtv_inhome"], "dtv": ["dtv", "dtv_inhome"], "mx": ["mx"],
                "estoque": ["estoque", "pecas_chegada"]}.get(perfil, [])

    PERFIS_DO_SETOR = {"balcao": ["balcao"], "troca": ["balcao"], "inhome": ["inhome"], "dtv": ["dtv"], "mx": ["mx"],
                       "estoque": ["estoque"], "pecas_chegada": [], "dtv_inhome": ["inhome", "dtv"],
                       "tradeup": ["balcao"], "descarte": ["balcao"], "outros": ["admin"], "administrativo": ["administrativo"]}

    def _elegiveis(db, setor, subcat=None):
        perfis = PERFIS_DO_SETOR.get(setor, ["admin"])
        if not perfis:
            return []
        marc = ",".join("?" * len(perfis))
        lista = rows_to_list(db.execute(
            f"SELECT u.id, u.nome, u.usuario, u.categorias FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE u.ativo=1 AND p.slug IN ({marc}) ORDER BY u.nome",
            perfis).fetchall())
        if subcat:   # quem tem categorias definidas só recebe as dela; sem categorias = recebe todas
            ok = [p for p in lista if not p["categorias"] or subcat in p["categorias"].split(",")]
            return ok or lista
        return lista

    def _distribuir_setor(db, setor, usuario_id):
        """Rodízio das OS do setor sem responsável entre os funcionários elegíveis. Devolve quantas distribuiu."""
        if setor == "pecas_chegada" or not _elegiveis(db, setor):
            return 0
        rows = rows_to_list(db.execute(f"""SELECT o.so_nro, o.modelo FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro
              WHERE o.ativa=1 AND {SETOR_SQL}=? AND t.responsavel_id IS NULL ORDER BY (o.app_data IS NULL), o.app_data, o.so_nro""", (setor,)).fetchall())
        cont = {}
        for r in rows:
            sc = _subcat(r["modelo"]) if setor == "mx" else None
            grupo = _elegiveis(db, setor, sc)
            if not grupo:
                continue
            k = tuple(p["id"] for p in grupo)
            n = cont.get(k, 0)
            cont[k] = n + 1
            quem = grupo[n % len(grupo)]["id"]
            db.execute("""INSERT INTO gspn_trabalho (so_nro, responsavel_id, atualizado_por, atualizado_em) VALUES (?,?,?,?)
                          ON CONFLICT(so_nro) DO UPDATE SET responsavel_id=excluded.responsavel_id""",
                       (r["so_nro"], quem, usuario_id, agora()))
        return len(rows)

    @app.route("/api/gspn/distribuir", methods=["POST"])
    @requer_auth("admin")
    def gspn_distribuir():
        """Reparte, em rodízio, as OS do setor que ainda não têm responsável entre os funcionários do setor."""
        b = request.get_json(silent=True) or {}
        setor = b.get("setor")
        if setor not in SETORES:
            return jsonify({"erro": "Setor inválido"}), 400
        if setor == "pecas_chegada":
            return jsonify({"erro": "Peças aguardando chegada não são atribuídas a ninguém"}), 400
        db = get_db()
        pessoas = _elegiveis(db, setor)
        if not pessoas:
            return jsonify({"erro": "Não há funcionários ativos neste setor"}), 400
        n = _distribuir_setor(db, setor, g.usuario_id)
        db.commit()
        return jsonify({"ok": True, "distribuidas": n, "entre": len(pessoas)})

    @app.route("/api/gspn/descarte", methods=["GET"])
    @requer_auth("admin")
    def gspn_descarte():
        """Descarte = OS de qualquer setor com 60 dias ou mais no sistema (desde a abertura no GSPN), exceto trocas (Return Handling)."""
        db = get_db()
        hoje_d = datetime.now(BRT).date()
        itens, chegando = [], 0
        for r in rows_to_list(db.execute(f"""SELECT o.so_nro, o.cliente, o.cidade, o.modelo, o.tipo_servico, o.status, o.motivo, o.criado,
                {SETOR_SQL} AS setor FROM gspn_os o WHERE o.ativa=1""").fetchall()):
            ab = _d(r["criado"])
            if not ab or r["setor"] == "troca" or (r["tipo_servico"] or "") == "Return Handling":   # troca é a única exceção
                continue
            dias = (hoje_d - ab).days
            if dias >= 60:
                r["dias"] = dias
                itens.append(r)
            elif dias >= 50:
                chegando += 1
        itens.sort(key=lambda x: -x["dias"])
        # Cobertura da leitura: a lista só é completa se a última leitura bem-sucedida alcançou OS abertas há 60 dias ou mais
        ex = db.execute("SELECT iniciada_em, janela_de FROM gspn_execucoes WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
        mais_antiga = db.execute("SELECT MIN(criado) m FROM gspn_os WHERE ativa=1 AND criado IS NOT NULL AND criado<>''").fetchone()["m"]
        jan = _d(ex["janela_de"]) if ex and ex["janela_de"] else None
        completa = bool(jan and (hoje_d - jan).days >= 60)
        cobertura = {"completa": completa, "janela_de": ex["janela_de"] if ex else None,
                     "ultima_leitura": ex["iniciada_em"] if ex else None, "mais_antiga_lida": mais_antiga,
                     "dias_mais_antiga": (hoje_d - _d(mais_antiga)).days if _d(mais_antiga) else None}
        return jsonify({"itens": itens, "chegando": chegando, "hoje": hoje_d.isoformat(), "cobertura": cobertura})

    @app.route("/api/gspn/pecas-antigas", methods=["GET"])
    @requer_auth("admin", "estoque")
    def gspn_pecas_antigas():
        """Peças pedidas ao GSPN e ainda pendentes há 10 dias ou mais (contados desde a data do pedido); o painel filtra por atenção."""
        db = get_db()
        hoje_d = datetime.now(BRT).date()
        itens, chegando = [], 0
        for r in rows_to_list(db.execute("SELECT * FROM gspn_pecas WHERE ativa=1 AND data_pedido IS NOT NULL").fetchall()):
            dp = _d(r["data_pedido"])
            if not dp:
                continue
            dias = (hoje_d - dp).days
            if dias < 10:
                continue
            if dias < 60:
                chegando += 1
            est = db.execute("SELECT SUM(quantidade) q, MAX(status) s FROM pecas WHERE codigo=?", (r["codigo"],)).fetchone()
            r["dias"] = dias
            m_os = re.match(r"^(41\d{8})", r["pedido"] or "")
            r["os_relacionada"] = m_os.group(1) if m_os else None   # pedidos de OS levam o nº da SO no nome (ex.: 4177139868A)
            suf = ((r["pedido"] or "")[10:] if m_os else "").strip().upper()
            # aparece na lista de atenção: pedido sem OS no nome, ou com marcador no final (ex.: 41…MA, 41…MIGU)
            r["atencao"] = ("Pedido sem OS informada" if not m_os else
                            (f"Pedido de OS com final {suf}" if len(suf) >= 2 and suf.isalpha() else None))
            r["estoque"] = ({"quantidade": est["q"], "status": est["s"]} if est and est["q"] is not None else None)
            itens.append(r)
        itens.sort(key=lambda x: -x["dias"])
        meta = db.execute("SELECT valor, atualizado_em FROM gspn_meta WHERE chave='pecas_janela_de'").fetchone()
        ult = db.execute("SELECT MAX(lida_em) m FROM gspn_pecas").fetchone()["m"]
        jan = _d(meta["valor"]) if meta else None
        cobertura = {"completa": bool(jan and (hoje_d - jan).days >= 60), "janela_de": meta["valor"] if meta else None,
                     "ultima_leitura": ult}
        return jsonify({"itens": itens, "chegando": chegando, "cobertura": cobertura})

    @app.route("/api/gspn/reclassificar", methods=["POST"])
    @requer_auth("admin")
    def gspn_reclassificar():
        """Reaplica as regras de setor a todas as OS ativas (ex.: depois de criar Trade Up/Descarte)."""
        db = get_db()
        n = _reclassificar(db)
        db.commit()
        return jsonify({"ok": True, "os": n})

    @app.route("/api/gspn/fila", methods=["GET"])
    @requer_auth()
    def gspn_fila():
        permitidos = _setores_do_perfil(g.perfil)
        pedido = request.args.get("setor", "")
        setor = pedido if pedido in permitidos else None
        if pedido and not setor:
            return jsonify({"erro": "Sem acesso a este setor"}), 403
        db = get_db()
        brt = (datetime.now(BRT)).strftime("%Y-%m-%d")
        rows = db.execute(f"""
            SELECT o.so_nro, o.cliente, o.cidade, o.modelo, o.tipo_servico, o.status, o.motivo,
                   o.app_data, o.criado, o.garantia, o.categoria, o.area_motivo, o.dtv_inhome, o.agenda_data, o.agenda_hora, {SETOR_SQL} AS setor,
                   COALESCE(t.situacao,'A fazer') AS situacao, t.obs, t.atualizado_em, u.nome AS atualizado_por,
                   t.responsavel_id, ur.nome AS responsavel_nome, ur.usuario AS responsavel_login, t.setor_manual
            FROM gspn_os o
            LEFT JOIN gspn_trabalho t ON t.so_nro = o.so_nro
            LEFT JOIN usuarios u ON u.id = t.atualizado_por
            LEFT JOIN usuarios ur ON ur.id = t.responsavel_id
            WHERE o.ativa = 1
            ORDER BY (o.app_data IS NULL), o.app_data, o.so_nro""").fetchall()
        hoje_d = datetime.now(BRT).date()
        ow_map = {x["so_nro"]: x for x in rows_to_list(db.execute("SELECT * FROM gspn_ow").fetchall())}
        cu = db.execute("SELECT categorias FROM usuarios WHERE id=?", (g.usuario_id,)).fetchone()
        minhas_cat = (cu["categorias"] or "").split(",") if (cu and cu["categorias"] and g.perfil != "admin") else []
        itens, resumo = [], {k: {"slug": k, "nome": SETORES[k], "total": 0, "atrasadas": 0, "a_fazer": 0} for k in permitidos}
        for r in rows_to_list(rows):
            if r["setor"] not in resumo:
                continue
            r["atrasada"] = bool(r["app_data"] and r["app_data"] < brt)
            r["prazo"] = _prazos(r, ow_map.get(r["so_nro"]), hoje_d, relogio(db))
            r["ow"] = ow_map.get(r["so_nro"])
            r["subcat"] = _subcat(r["modelo"]) if r["setor"] == "mx" else None
            if minhas_cat and r["subcat"] and r["subcat"] not in minhas_cat:
                continue   # laboratório MX por categoria: cada pessoa só vê o que é da sua categoria
            m = resumo[r["setor"]]
            m["total"] += 1
            m["atrasadas"] += 1 if r["atrasada"] else 0
            m["a_fazer"] += 1 if r["situacao"] == "A fazer" else 0
            if not setor or r["setor"] == setor:
                itens.append(r)
        try:
            cont = {}
            for c in db.execute("SELECT so_nro, resultado, criado_em FROM gspn_contatos ORDER BY id").fetchall():
                d = cont.setdefault(c["so_nro"], {"n": 0, "seguidas": 0, "ultimo": None, "resultado": None})
                d["n"] += 1; d["ultimo"] = c["criado_em"]; d["resultado"] = c["resultado"]
                d["seguidas"] = d["seguidas"] + 1 if c["resultado"] == "sem_resposta" else 0
            for r in itens:
                r["contatos"] = cont.get(r["so_nro"])
        except Exception:
            pass
        ult = db.execute("SELECT concluida_em FROM gspn_execucoes WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
        for k, m in resumo.items():
            m["minhas"] = sum(1 for r in itens if r["setor"] == k and r["responsavel_id"] == g.usuario_id) if not setor else 0
        resp = {k: _elegiveis(db, k) for k in permitidos}
        return jsonify({"setores": list(resumo.values()), "itens": itens, "situacoes": SITUACOES,
                        "responsaveis": resp, "eu": g.usuario_id,
                        "ultima_consulta": ult["concluida_em"] if ult else None})

    @app.route("/api/gspn/prazos")
    @requer_auth()
    def gspn_prazos():
        """LP x OW: todas as OS com prazo/fase/tarefas; cada login vê as do seu setor e as tarefas destinadas a ele."""
        db = get_db()
        hoje_d = datetime.now(BRT).date()
        ow_map = {x["so_nro"]: x for x in rows_to_list(db.execute("SELECT * FROM gspn_ow").fetchall())}
        meus = _setores_do_perfil(g.perfil)
        rows = db.execute(f"""SELECT o.so_nro, o.cliente, o.cidade, o.modelo, o.tipo_servico, o.status, o.motivo, o.criado, o.garantia, o.categoria,
                   {SETOR_SQL} AS setor FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro WHERE o.ativa=1""").fetchall()
        itens = []
        for r in rows_to_list(rows):
            r["prazo"] = _prazos(r, ow_map.get(r["so_nro"]), hoje_d, relogio(db))
            r["ow"] = ow_map.get(r["so_nro"])
            tars = [t for t in r["prazo"]["tarefas"] if g.perfil == "admin" or t["destino"] == g.perfil or t["destino"] in meus]
            if g.perfil == "admin" or r["setor"] in meus or tars:
                r["prazo"]["tarefas"] = tars if g.perfil != "admin" else r["prazo"]["tarefas"]
                itens.append(r)
        itens.sort(key=lambda x: (-PRIO_PESO.get(x["prazo"]["prio"], 0), -(x["prazo"]["dia"] or 0)))
        return jsonify({"itens": itens, "perfil": g.perfil, "hoje": hoje_d.isoformat()})

    @app.route("/api/gspn/ow/<so_nro>", methods=["PATCH"])
    @requer_auth("admin", "balcao", "inhome", "dtv", "mx", "estoque", "administrativo")
    def gspn_ow_registrar(so_nro):
        db = get_db()
        o = db.execute("SELECT garantia FROM gspn_os WHERE so_nro=?", (so_nro,)).fetchone()
        if not o:
            return jsonify({"erro": "OS não encontrada"}), 404
        b = request.get_json(silent=True) or {}
        atual = db.execute("SELECT * FROM gspn_ow WHERE so_nro=?", (so_nro,)).fetchone()
        v = {k: (atual[k] if atual else None) for k in OW_CAMPOS}
        for k in OW_CAMPOS:
            if k in b:
                x = (str(b[k]).strip()[:60] if b[k] not in (None, "") else None)
                if k == "resultado" and x not in (None, "aprovado", "recusado"):
                    return jsonify({"erro": "Resultado inválido"}), 400
                if k.endswith("_em") and x and not _d(x):
                    return jsonify({"erro": f"Data inválida em {k}"}), 400
                v[k] = x
        db.execute("""INSERT INTO gspn_ow (so_nro, analise_em, apresentado_em, valor, resultado, visita_em, pecas_pedidas_em, msg_enviada_em,
                      concluido_em, entregue_em, atualizado_por, atualizado_em) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                      ON CONFLICT(so_nro) DO UPDATE SET analise_em=excluded.analise_em, apresentado_em=excluded.apresentado_em, valor=excluded.valor,
                      resultado=excluded.resultado, visita_em=excluded.visita_em, pecas_pedidas_em=excluded.pecas_pedidas_em,
                      msg_enviada_em=excluded.msg_enviada_em, concluido_em=excluded.concluido_em, entregue_em=excluded.entregue_em,
                      atualizado_por=excluded.atualizado_por, atualizado_em=excluded.atualizado_em""",
                   (so_nro, v["analise_em"], v["apresentado_em"], v["valor"], v["resultado"], v["visita_em"], v["pecas_pedidas_em"],
                    v["msg_enviada_em"], v["concluido_em"], v["entregue_em"], g.usuario_id, agora()))
        db.commit()
        return jsonify({"ok": True, "ow": v})

    # ── Mesa de orçamentos (In-Home): OS "Aguardando confirmação do custo de reparo" ─────────────────────────
    ORC_LIKE = "%confirma%custo%reparo%"   # não casa "Custo do reparo confirmado/reprovado"

    def _orc_sql():
        return f"""SELECT o.so_nro, o.cliente, o.cidade, o.modelo, o.tipo_servico, o.status, o.motivo, o.criado, o.garantia, o.categoria, o.app_data,
                   {SETOR_SQL} AS setor, COALESCE(t.situacao,'A fazer') AS situacao, t.obs, t.atualizado_em,
                   t.responsavel_id, ur.nome AS responsavel_nome
                   FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro LEFT JOIN usuarios ur ON ur.id=t.responsavel_id
                   WHERE o.ativa=1 AND o.motivo LIKE ?"""

    @app.route("/api/gspn/orcamentos", methods=["GET"])
    @requer_auth("admin", "administrativo")
    def gspn_orcamentos():
        db = get_db()
        hoje_d = datetime.now(BRT).date()
        ow_map = {x["so_nro"]: x for x in rows_to_list(db.execute("SELECT * FROM gspn_ow").fetchall())}
        itens = []
        for r in rows_to_list(db.execute(_orc_sql(), (ORC_LIKE,)).fetchall()):
            ow = ow_map.get(r["so_nro"]) or {}
            p = _prazos(r, ow or None, hoje_d, relogio(db))
            ab = _d(r.get("criado"))
            apres = _d(ow.get("apresentado_em"))
            r["dias"] = (hoje_d - ab).days + 1 if ab else None
            r["dias_apres"] = (hoje_d - apres).days if apres else None
            r["etapa"] = "resolvido" if ow.get("resultado") else ("aguardando" if apres else "apresentar")
            r["ow"] = {k: ow.get(k) for k in ("apresentado_em", "valor", "resultado")}
            r["fase"], r["prio"] = p.get("fase"), p.get("prio")
            itens.append(r)
        ordem = {"apresentar": 0, "aguardando": 1, "resolvido": 2}
        itens.sort(key=lambda x: (ordem[x["etapa"]], -(x["dias"] or 0)))
        equipe = [e for e in _elegiveis(db, "administrativo") if not e["usuario"].endswith("01")]
        return jsonify({"itens": itens, "equipe": equipe, "eu": g.usuario_id, "hoje": hoje_d.isoformat()})

    @app.route("/api/gspn/orcamentos/<so_nro>", methods=["PATCH"])
    @requer_auth("admin", "administrativo")
    def gspn_orcamento_atualizar(so_nro):
        db = get_db()
        o = db.execute("SELECT so_nro FROM gspn_os WHERE so_nro=?", (so_nro,)).fetchone()
        if not o:
            return jsonify({"erro": "OS não encontrada"}), 404
        b = request.get_json(silent=True) or {}
        # responsável / observação (guardados no mesmo lugar da fila)
        t = db.execute("SELECT situacao, obs, responsavel_id, setor_manual FROM gspn_trabalho WHERE so_nro=?", (so_nro,)).fetchone()
        situacao = t["situacao"] if t else "A fazer"
        obs = t["obs"] if t else None
        resp = t["responsavel_id"] if t else None
        setor_man = t["setor_manual"] if t else None
        if "obs" in b:
            obs = (b.get("obs") or "").strip()[:500] or None
        if "responsavel_id" in b:
            novo = b.get("responsavel_id") or None
            if g.perfil != "admin" and novo not in (None, g.usuario_id):
                return jsonify({"erro": "Você só pode pegar a OS para você ou devolvê-la"}), 403
            if novo is not None and novo not in [p["id"] for p in _elegiveis(db, "administrativo")] and g.perfil != "admin":
                return jsonify({"erro": "Pessoa fora do setor"}), 400
            resp = novo
        if "situacao" in b and b["situacao"] in SITUACOES:
            situacao = b["situacao"]
        db.execute("""INSERT INTO gspn_trabalho (so_nro, situacao, obs, responsavel_id, setor_manual, atualizado_por, atualizado_em) VALUES (?,?,?,?,?,?,?)
                      ON CONFLICT(so_nro) DO UPDATE SET situacao=excluded.situacao, obs=excluded.obs, responsavel_id=excluded.responsavel_id,
                      setor_manual=excluded.setor_manual, atualizado_por=excluded.atualizado_por, atualizado_em=excluded.atualizado_em""",
                   (so_nro, situacao, obs, resp, setor_man, g.usuario_id, agora()))
        # andamento do orçamento (apresentado em / valor / resultado)
        if any(k in b for k in ("apresentado_em", "valor", "resultado")):
            atual = db.execute("SELECT * FROM gspn_ow WHERE so_nro=?", (so_nro,)).fetchone()
            v = {k: (atual[k] if atual else None) for k in OW_CAMPOS}
            for k in ("apresentado_em", "valor", "resultado"):
                if k in b:
                    x = (str(b[k]).strip()[:60] if b[k] not in (None, "") else None)
                    if k == "resultado" and x not in (None, "aprovado", "recusado"):
                        return jsonify({"erro": "Resultado inválido"}), 400
                    if k == "apresentado_em" and x and not _d(x):
                        return jsonify({"erro": "Data inválida"}), 400
                    v[k] = x
            db.execute("""INSERT INTO gspn_ow (so_nro, analise_em, apresentado_em, valor, resultado, visita_em, pecas_pedidas_em, msg_enviada_em,
                          concluido_em, entregue_em, atualizado_por, atualizado_em) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                          ON CONFLICT(so_nro) DO UPDATE SET analise_em=excluded.analise_em, apresentado_em=excluded.apresentado_em, valor=excluded.valor,
                          resultado=excluded.resultado, visita_em=excluded.visita_em, pecas_pedidas_em=excluded.pecas_pedidas_em,
                          msg_enviada_em=excluded.msg_enviada_em, concluido_em=excluded.concluido_em, entregue_em=excluded.entregue_em,
                          atualizado_por=excluded.atualizado_por, atualizado_em=excluded.atualizado_em""",
                       (so_nro, v["analise_em"], v["apresentado_em"], v["valor"], v["resultado"], v["visita_em"], v["pecas_pedidas_em"],
                        v["msg_enviada_em"], v["concluido_em"], v["entregue_em"], g.usuario_id, agora()))
        db.commit()
        return jsonify({"ok": True})

    @app.route("/api/gspn/orcamentos/distribuir", methods=["POST"])
    @requer_auth("admin")
    def gspn_orcamentos_distribuir():
        """Reparte as OS sem responsável entre as pessoas escolhidas (mais antigas primeiro, sempre para quem tem menos)."""
        db = get_db()
        b = request.get_json(silent=True) or {}
        equipe = {e["id"]: e for e in _elegiveis(db, "administrativo")}
        pessoas = [int(x) for x in (b.get("pessoas") or []) if int(x) in equipe]
        if not pessoas:
            return jsonify({"erro": "Escolha ao menos uma pessoa do In-Home"}), 400
        rows = rows_to_list(db.execute(_orc_sql(), (ORC_LIKE,)).fetchall())
        ow_res = {x["so_nro"]: x["resultado"] for x in rows_to_list(db.execute("SELECT so_nro, resultado FROM gspn_ow").fetchall())}
        rows = [r for r in rows if not ow_res.get(r["so_nro"])]
        carga = {p: sum(1 for r in rows if r["responsavel_id"] == p) for p in pessoas}
        livres = sorted([r for r in rows if not r["responsavel_id"]], key=lambda r: (_d(r.get("criado")) or datetime(1970, 1, 1).date()))
        feitos = {p: 0 for p in pessoas}
        for r in livres:
            p = min(pessoas, key=lambda x: (carga[x], x))
            db.execute("""INSERT INTO gspn_trabalho (so_nro, situacao, responsavel_id, atualizado_por, atualizado_em) VALUES (?,?,?,?,?)
                          ON CONFLICT(so_nro) DO UPDATE SET responsavel_id=excluded.responsavel_id, atualizado_por=excluded.atualizado_por,
                          atualizado_em=excluded.atualizado_em""", (r["so_nro"], "A fazer", p, g.usuario_id, agora()))
            carga[p] += 1
            feitos[p] += 1
        db.commit()
        return jsonify({"ok": True, "distribuidas": len(livres), "por_pessoa": {equipe[p]["nome"]: n for p, n in feitos.items()}})

    @app.route("/api/gspn/garantia", methods=["POST"])
    @requer_auth("admin")
    def gspn_garantia_lote():
        """Carga única do tipo (LP/OW) por OS: {"lp": [so_nro,...], "padrao": "OW"}. Só rotulagem, nada vai ao GSPN."""
        db = get_db()
        b = request.get_json(silent=True) or {}
        lp = [str(x) for x in (b.get("lp") or [])]
        db.execute("UPDATE gspn_os SET garantia=? WHERE ativa=1", (b.get("padrao") if b.get("padrao") in ("OW", "LP") else "OW",))
        for so in lp:
            db.execute("UPDATE gspn_os SET garantia='LP' WHERE so_nro=?", (so,))
        db.commit()
        return jsonify({"lp": len(lp)})

    RESULTADOS_CONTATO = {"falei": "Falei com o cliente", "sem_resposta": "Sem resposta", "recado": "Deixei recado", "agendado": "Combinei data/retirada", "recusou": "Cliente recusou"}

    def _acesso_os(db, so_nro):
        o = db.execute(f"SELECT {SETOR_SQL} AS setor FROM gspn_os o WHERE so_nro=?", (so_nro,)).fetchone()
        if not o:
            return None, (jsonify({"erro": "OS não encontrada"}), 404)
        if o["setor"] not in _setores_do_perfil(g.perfil):
            return None, (jsonify({"erro": "Acesso negado para este setor"}), 403)
        return o, None

    @app.route("/api/gspn/os/<so_nro>/contato", methods=["POST"])
    @requer_auth()
    def gspn_contato_registrar(so_nro):
        """Registra uma tentativa de contato com o cliente (ligação, mensagem). Só anotação interna: nada vai ao GSPN."""
        db = get_db()
        _o, erro = _acesso_os(db, so_nro)
        if erro:
            return erro
        b = request.get_json(silent=True) or {}
        res = b.get("resultado")
        if res not in RESULTADOS_CONTATO:
            return jsonify({"erro": "Resultado inválido"}), 400
        obs = (b.get("obs") or "").strip()[:300] or None
        db.execute("INSERT INTO gspn_contatos (so_nro, usuario_id, resultado, obs) VALUES (?,?,?,?)", (so_nro, g.usuario_id, res, obs))
        # o contato conta como atualização da OS (tira da lista de "sem movimento")
        db.execute("""INSERT INTO gspn_trabalho (so_nro, atualizado_por, atualizado_em) VALUES (?,?,?)
                      ON CONFLICT(so_nro) DO UPDATE SET atualizado_por=excluded.atualizado_por, atualizado_em=excluded.atualizado_em""", (so_nro, g.usuario_id, agora()))
        db.commit()
        seg = 0
        for c in db.execute("SELECT resultado FROM gspn_contatos WHERE so_nro=? ORDER BY id DESC", (so_nro,)).fetchall():
            if c["resultado"] != "sem_resposta":
                break
            seg += 1
        return jsonify({"ok": True, "sem_resposta_seguidas": seg})

    @app.route("/api/gspn/os/<so_nro>/contatos", methods=["GET"])
    @requer_auth()
    def gspn_contato_listar(so_nro):
        db = get_db()
        _o, erro = _acesso_os(db, so_nro)
        if erro:
            return erro
        rows = db.execute("""SELECT c.id, c.resultado, c.obs, c.criado_em, u.nome FROM gspn_contatos c LEFT JOIN usuarios u ON u.id=c.usuario_id
                             WHERE c.so_nro=? ORDER BY c.id DESC LIMIT 30""", (so_nro,)).fetchall()
        return jsonify({"contatos": [dict(r, texto=RESULTADOS_CONTATO.get(r["resultado"], r["resultado"])) for r in rows]})

    @app.route("/api/gspn/fila/<so_nro>", methods=["PATCH"])
    @requer_auth()
    def gspn_fila_atualizar(so_nro):
        db = get_db()
        o = db.execute(f"SELECT {SETOR_SQL} AS setor FROM gspn_os o WHERE so_nro=?", (so_nro,)).fetchone()
        if not o:
            return jsonify({"erro": "OS não encontrada"}), 404
        if o["setor"] not in _setores_do_perfil(g.perfil):
            return jsonify({"erro": "Acesso negado para este setor"}), 403
        b = request.get_json(silent=True) or {}
        atual = db.execute("SELECT situacao, obs FROM gspn_trabalho WHERE so_nro=?", (so_nro,)).fetchone()
        situacao = b.get("situacao", atual["situacao"] if atual else "A fazer")
        if situacao not in SITUACOES:
            return jsonify({"erro": "Situação inválida"}), 400
        obs = (b.get("obs") if "obs" in b else (atual["obs"] if atual else None))
        obs = (obs or "").strip()[:500] or None
        resp_atual = db.execute("SELECT responsavel_id, setor_manual FROM gspn_trabalho WHERE so_nro=?", (so_nro,)).fetchone()
        resp_id = resp_atual["responsavel_id"] if resp_atual else None
        setor_man = resp_atual["setor_manual"] if resp_atual else None
        if "setor" in b:   # dúvida de classificação: só o gerente (admin) decide o setor
            if g.perfil != "admin":
                return jsonify({"erro": "Só o gerente pode mudar o setor da OS"}), 403
            if b["setor"] not in SETORES:
                return jsonify({"erro": "Setor inválido"}), 400
            setor_man = b["setor"]
            resp_id = None   # mudou de setor: o responsável anterior deixa de valer
        if "responsavel_id" in b:
            novo = b.get("responsavel_id") or None
            if g.perfil != "admin" and novo not in (None, g.usuario_id):
                return jsonify({"erro": "Você só pode pegar a OS para você ou devolvê-la"}), 403
            if novo is not None and novo not in [p["id"] for p in _elegiveis(db, o["setor"])] and g.perfil != "admin":
                return jsonify({"erro": "Pessoa fora do setor"}), 400
            resp_id = novo
        db.execute("""INSERT INTO gspn_trabalho (so_nro, situacao, obs, responsavel_id, setor_manual, atualizado_por, atualizado_em) VALUES (?,?,?,?,?,?,?)
                      ON CONFLICT(so_nro) DO UPDATE SET situacao=excluded.situacao, obs=excluded.obs, responsavel_id=excluded.responsavel_id,
                      setor_manual=excluded.setor_manual, atualizado_por=excluded.atualizado_por, atualizado_em=excluded.atualizado_em""",
                   (so_nro, situacao, obs, resp_id, setor_man, g.usuario_id, agora()))
        db.commit()
        return jsonify({"ok": True})

    # ── Coletor da Morgana: extensão no Chrome da loja lê o GSPN (só leitura) e envia de hora em hora ──────────────
    # Começa em modo SOMBRA: a leitura só é comparada com a oficial. Vira oficial quando o gerente aprovar, e só se
    # as últimas 3 leituras em sombra bateram com a oficial. A chave do coletor serve apenas para este envio.
    COLETOR_TABELAS = """
    CREATE TABLE IF NOT EXISTS coletor_chaves (id INTEGER PRIMARY KEY AUTOINCREMENT, hash TEXT NOT NULL, criada_em TEXT, criada_por INTEGER, revogada_em TEXT, ultimo_uso TEXT);
    CREATE TABLE IF NOT EXISTS coletor_pedidos_lidos (confirmacao TEXT PRIMARY KEY, pedido TEXT, lido_em TEXT);
    CREATE TABLE IF NOT EXISTS coletor_leituras (id INTEGER PRIMARY KEY AUTOINCREMENT, em TEXT, modo TEXT, n INTEGER, total_monitor INTEGER, aceita INTEGER DEFAULT 0,
        motivo TEXT, so_coletor INTEGER, so_oficial INTEGER, iguais INTEGER, status_diferentes INTEGER, exemplos TEXT, versao TEXT, erro TEXT);
    """
    COLETOR_TOLERANCIA = 2

    COLETOR_ROTINAS = {"os": "OS abertas", "estoque": "Estoque geral", "tecnicos": "Estoque dos técnicos", "pecas": "Peças pendentes", "entradas": "Entregues e canceladas", "custos": "Custo real das peças", "compat": "Compatibilidade de peças", "ssam": "OSs abertas do SSAM", "casos": "Peças trocadas nas OS entregues"}   # cada rotina tem o seu modo: sombra até o gerente aprovar

    def _col_garantir(db):
        db.executescript(COLETOR_TABELAS)
        try:
            db.execute("ALTER TABLE coletor_leituras ADD COLUMN tipo TEXT DEFAULT 'os'")
        except Exception:
            pass

    def _col_modo(db, tipo="os"):
        r = db.execute("SELECT valor FROM gspn_meta WHERE chave=?", ("coletor_modo" if tipo == "os" else "coletor_modo_" + tipo,)).fetchone()
        return (r["valor"] if r else None) or "sombra"

    def _col_comparar(db, os_in):
        of = {r["so_nro"]: (r["status"] or "") for r in db.execute("SELECT so_nro, status FROM gspn_os WHERE ativa=1").fetchall()}
        co = {str(o.get("so_nro") or "").strip(): str(o.get("status") or "") for o in os_in if str(o.get("so_nro") or "").strip()}
        so_c = sorted(set(co) - set(of)); so_o = sorted(set(of) - set(co)); com = set(co) & set(of)
        dif = sorted(k for k in com if co[k].strip().lower() != of[k].strip().lower())
        return {"so_coletor": len(so_c), "so_oficial": len(so_o), "iguais": len(com) - len(dif), "status_diferentes": len(dif),
                "exemplos": {"so_no_coletor": so_c[:8], "so_na_oficial": so_o[:8], "status": [f"{k}: oficial '{of[k]}' x coletor '{co[k]}'" for k in dif[:8]]}}

    def _col_estoque_ok(db, n=3, tipo="estoque"):
        """Estoque (geral ou dos técnicos): a leitura só é enviada se o que leu é igual ao 'Total Search' do GSPN. Três envios completos seguidos provam o caminho."""
        rows = db.execute("SELECT n, total_monitor, erro FROM coletor_leituras WHERE tipo=? AND modo='sombra' ORDER BY id DESC LIMIT ?", (tipo, n)).fetchall()
        return len(rows) == n and all((not r["erro"]) and r["total_monitor"] is not None and r["n"] == r["total_monitor"] and (r["n"] or tipo != "estoque") for r in rows)

    def _col_tecnicos(db, body, versao):
        """Estoque dos técnicos, lido de uma vez com '-- All --' (todos os técnicos). Como a leitura é completa (confere com o total
        do GSPN), em modo oficial substitui o estoque de todos: quem não veio ficou sem peça."""
        itens = body.get("itens"); modo = _col_modo(db, "tecnicos")
        tot = body.get("total") if isinstance(body.get("total"), int) else None
        if not isinstance(itens, list) or len(itens) > 20000 or (not itens and tot != 0):
            db.execute("INSERT INTO coletor_leituras (em, modo, n, erro, versao, tipo) VALUES (?,?,0,?,?, 'tecnicos')", (agora(), modo, "lista do estoque dos técnicos vazia ou inválida", versao)); db.commit()
            return jsonify({"erro": "lista do estoque dos técnicos vazia ou inválida"}), 400
        chave = lambda c, t: f"{str(c or '').strip()} com {str(t or '').strip()}"
        lido = {chave(i.get("codigo"), i.get("tecnico")) for i in itens if str(i.get("codigo") or "").strip()}
        atual = {chave(r["codigo"], r["tecnico"]) for r in db.execute("SELECT codigo, tecnico FROM pecas_tecnico_gspn WHERE quantidade > 0").fetchall()}
        novas, fora = sorted(lido - atual), sorted(atual - lido)
        aceita, motivo = 0, "modo sombra: só comparei, não alterei nada"
        if modo == "oficial":
            if tot is None or tot != len(itens):
                motivo = "recusada: a quantidade lida não bate com o total do GSPN"
            else:
                aceita, motivo = 1, "aceita como leitura oficial do estoque dos técnicos"
        cur = db.execute("""INSERT INTO coletor_leituras (em, modo, n, total_monitor, aceita, motivo, so_coletor, so_oficial, iguais, status_diferentes, exemplos, versao, tipo)
                            VALUES (?,?,?,?,?,?,?,?,?,0,?,?, 'tecnicos')""", (agora(), modo, len(itens), tot, aceita, motivo, len(novas), len(fora), len(lido & atual),
                                                                          json.dumps({"so_no_coletor": novas[:8], "so_na_oficial": fora[:8]}, ensure_ascii=False), versao))
        db.commit()
        if aceita:
            adm = db.execute("SELECT u.id FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE p.slug='admin' AND u.ativo=1 ORDER BY u.id LIMIT 1").fetchone()
            g.usuario_id, g.perfil = adm["id"], "admin"
            todos = {str(r["cod_tecnico"]) for r in db.execute("SELECT DISTINCT cod_tecnico FROM pecas_tecnico_gspn").fetchall()} | {str(i.get("cod_tec") or "").strip() for i in itens}
            g._corpo = {"itens": itens, "consultados": sorted(todos - {""}) or ["-"]}
            try:
                app.view_functions["importar_estoque_tecnico"].__wrapped__()
            except Exception as e:
                db.rollback()
                db.execute("UPDATE coletor_leituras SET aceita=0, motivo=?, erro=? WHERE id=?", ("falha ao gravar o estoque dos técnicos", str(e)[:300], cur.lastrowid)); db.commit()
        return jsonify({"ok": True, "modo": modo, "aceita": bool(aceita), "motivo": motivo})

    def _col_estoque(db, body, versao):
        itens = body.get("itens")
        modo = _col_modo(db, "estoque")
        if not isinstance(itens, list) or not itens or len(itens) > 20000:
            db.execute("INSERT INTO coletor_leituras (em, modo, n, erro, versao, tipo) VALUES (?,?,0,?,?, 'estoque')", (agora(), modo, "lista de peças vazia ou inválida", versao)); db.commit()
            return jsonify({"erro": "lista de peças vazia ou inválida"}), 400
        tot = body.get("total") if isinstance(body.get("total"), int) else None
        cod = {str(i.get("codigo") or "").strip() for i in itens if "JIG" not in str(i.get("descricao") or "").upper()} - {""}
        atual = {r["codigo"] for r in db.execute("SELECT codigo FROM pecas WHERE codigo IS NOT NULL").fetchall()}
        novas, fora = sorted(cod - atual), sorted(atual - cod)
        aceita, motivo = 0, "modo sombra: só comparei, não alterei nada"
        if modo == "oficial":
            if tot is None or tot != len(itens):
                motivo = "recusada: a quantidade lida não bate com o total do GSPN"
            else:
                aceita, motivo = 1, "aceita como leitura oficial do estoque"
        cur = db.execute("""INSERT INTO coletor_leituras (em, modo, n, total_monitor, aceita, motivo, so_coletor, so_oficial, iguais, status_diferentes, exemplos, versao, tipo)
                            VALUES (?,?,?,?,?,?,?,?,?,0,?,?, 'estoque')""", (agora(), modo, len(itens), tot, aceita, motivo, len(novas), len(fora), len(cod & atual),
                                                                         json.dumps({"so_no_coletor": novas[:8], "so_na_oficial": fora[:8]}, ensure_ascii=False), versao))
        db.commit()
        if aceita:
            adm = db.execute("SELECT u.id FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE p.slug='admin' AND u.ativo=1 ORDER BY u.id LIMIT 1").fetchone()
            g.usuario_id, g.perfil = adm["id"], "admin"; g._corpo = {"itens": itens, "escopo_completo": True}   # completa: confere com o total do GSPN
            try:
                r_imp = app.view_functions["importar_pecas_gspn"].__wrapped__().get_json() or {}
                if r_imp.get("saidas") or r_imp.get("saidas_bloqueadas"):
                    db.execute("UPDATE coletor_leituras SET motivo=? WHERE id=?", (motivo + ("; %d peça(s) saíram do estoque (não existem mais no GSPN)" % r_imp["saidas"] if r_imp.get("saidas") else
                               "; %d peças sumiriam de uma vez: não tirei nenhuma, confira" % r_imp["saidas_bloqueadas"]), cur.lastrowid)); db.commit()
            except Exception as e:
                db.rollback()
                db.execute("UPDATE coletor_leituras SET aceita=0, motivo=?, erro=? WHERE id=?", ("falha ao gravar o estoque", str(e)[:300], cur.lastrowid)); db.commit()
        return jsonify({"ok": True, "modo": modo, "aceita": bool(aceita), "motivo": motivo})

    def _col_registrar(db, tipo, modo, n, tot, aceita, motivo, novas, fora, iguais, versao):
        cur = db.execute("""INSERT INTO coletor_leituras (em, modo, n, total_monitor, aceita, motivo, so_coletor, so_oficial, iguais, status_diferentes, exemplos, versao, tipo)
                            VALUES (?,?,?,?,?,?,?,?,?,0,?,?,?)""", (agora(), modo, n, tot, aceita, motivo, len(novas), len(fora), iguais,
                                                                    json.dumps({"so_no_coletor": novas[:8], "so_na_oficial": fora[:8]}, ensure_ascii=False), versao, tipo))
        db.commit()
        return cur.lastrowid

    def _col_admin(db):
        adm = db.execute("SELECT u.id FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE p.slug='admin' AND u.ativo=1 ORDER BY u.id LIMIT 1").fetchone()
        g.usuario_id, g.perfil = adm["id"], "admin"

    def _col_pecas(db, body, versao):
        """Peças pendentes (Lista de pedidos pendentes do GSPN), lidas em janelas de 30 dias. 'janelas' = quantas janelas a extensão
        consultou e 'janelas_ok' = quantas responderam: só é leitura completa quando todas responderam. Zero peça pendente é resposta válida."""
        itens = body.get("itens"); modo = _col_modo(db, "pecas")
        jan, jok = body.get("janelas"), body.get("janelas_ok")
        if not isinstance(itens, list) or len(itens) > 20000 or not isinstance(jan, int) or not isinstance(jok, int) or jan < 1:
            db.execute("INSERT INTO coletor_leituras (em, modo, n, erro, versao, tipo) VALUES (?,?,0,?,?, 'pecas')", (agora(), modo, "lista de peças pendentes inválida", versao)); db.commit()
            return jsonify({"erro": "lista de peças pendentes inválida"}), 400
        lido = {f"{_txt(i.get('pedido'))}|{_txt(i.get('item'))}" for i in itens if _txt(i.get("pedido")) and _txt(i.get("item"))}
        atual = {r["chave"] for r in db.execute("SELECT chave FROM gspn_pecas WHERE ativa=1").fetchall()}
        aceita, motivo = 0, "modo sombra: só comparei, não alterei nada"
        if modo == "oficial":
            if jok != jan:
                motivo = f"recusada: só {jok} de {jan} janelas do GSPN responderam"
            else:
                aceita, motivo = 1, "aceita como leitura oficial das peças pendentes"
        lid = _col_registrar(db, "pecas", modo, len(itens), (len(itens) if jok == jan else None), aceita, motivo, sorted(lido - atual), sorted(atual - lido), len(lido & atual), versao)
        if aceita:
            _col_admin(db)
            try:
                ex = db.execute("SELECT MAX(id) FROM gspn_execucoes WHERE status='ok'").fetchone()[0]
                if not ex:
                    raise RuntimeError("ainda não existe leitura de OS para vincular as peças")
                ev = []
                _pecas_gravar(db, itens, ex, {"pecas_escopo_completo": True, "pecas_janela_de": body.get("janela_de")},
                              lambda t, ref, det=None: ev.append((ex, t, ref, json.dumps(det, ensure_ascii=False) if det else None)))
                db.executemany("INSERT INTO gspn_eventos (execucao_id, tipo, referencia, detalhe) VALUES (?,?,?,?)", ev)
                db.commit()
            except Exception as e:
                db.rollback()
                db.execute("UPDATE coletor_leituras SET aceita=0, motivo=?, erro=? WHERE id=?", ("falha ao gravar as peças pendentes", str(e)[:300], lid)); db.commit()
        return jsonify({"ok": True, "modo": modo, "aceita": bool(aceita), "motivo": motivo})

    def _col_custos(db, body, versao):
        """Custo real: preço lido DENTRO de cada pedido (Visualizar Pedido > nº de confirmação), com imposto. Só acrescenta: custo já gravado nunca muda.
        'lidos' = pedidos abertos nesta leitura; em modo oficial ficam marcados para não serem abertos de novo."""
        itens, lidos = body.get("itens"), body.get("lidos"); modo = _col_modo(db, "custos")
        if not isinstance(itens, list) or not isinstance(lidos, list) or len(itens) > 20000 or len(lidos) > 5000 or (itens and not lidos):
            db.execute("INSERT INTO coletor_leituras (em, modo, n, erro, versao, tipo) VALUES (?,?,0,?,?, 'custos')", (agora(), modo, "lista de custos inválida", versao)); db.commit()
            return jsonify({"erro": "lista de custos inválida"}), 400
        chave = lambda c, p_: f"{_txt(c)} no pedido {_txt(p_)}"
        lido = {chave(i.get("codigo"), i.get("pedido")) for i in itens if _txt(i.get("codigo")) and _txt(i.get("pedido"))}
        atual = {chave(r["codigo"], r["pedido"]) for r in db.execute("SELECT codigo, pedido FROM pecas_custo").fetchall()}
        aceita, motivo = (1, "aceita: custos novos gravados (os que já existiam não mudam)") if modo == "oficial" else (0, "modo sombra: só comparei, não alterei nada")
        lid = _col_registrar(db, "custos", modo, len(itens), len(itens), aceita, motivo, sorted(lido - atual), [], len(lido & atual), versao)
        if aceita:
            _col_admin(db)
            try:
                if itens:
                    g._corpo = {"itens": itens}
                    app.view_functions["importar_custos_pecas"].__wrapped__()
                for x in lidos:
                    if isinstance(x, dict) and _txt(x.get("confirmacao")):
                        db.execute("INSERT OR IGNORE INTO coletor_pedidos_lidos (confirmacao, pedido, lido_em) VALUES (?,?,?)", (_txt(x.get("confirmacao")), _txt(x.get("pedido")), agora()))
                db.commit()
            except Exception as e:
                db.rollback()
                db.execute("UPDATE coletor_leituras SET aceita=0, motivo=?, erro=? WHERE id=?", ("falha ao gravar os custos", str(e)[:300], lid)); db.commit()
        return jsonify({"ok": True, "modo": modo, "aceita": bool(aceita), "motivo": motivo})

    def _col_casos(db, body, versao):
        """Peças trocadas nas OS entregues. Sombra: só confere e lembra quais OS já abriu. Oficial: grava os casos (sem dados do cliente)."""
        import casos
        itens, lidos = body.get("itens"), body.get("lidos"); modo = _col_modo(db, "casos")
        if not isinstance(itens, list) or not isinstance(lidos, list) or len(itens) > 2000 or len(lidos) > 500:
            db.execute("INSERT INTO coletor_leituras (em, modo, n, erro, versao, tipo) VALUES (?,?,0,?,?, 'casos')", (agora(), modo, "lista de peças trocadas inválida", versao)); db.commit()
            return jsonify({"erro": "lista de peças trocadas inválida"}), 400
        validos = [i for i in itens if isinstance(i, dict) and _txt(i.get("so_nro")) and _txt(i.get("peca_codigo"))]
        so_antes = {r["so_nro"] for r in db.execute("SELECT DISTINCT so_nro FROM reparo_casos").fetchall()} if db.execute("SELECT name FROM sqlite_master WHERE name='reparo_casos'").fetchone() else set()
        novas = sorted({_txt(i["so_nro"]) for i in validos} - so_antes)
        aceita, motivo = (1, "aceita: peças trocadas gravadas (as que já existiam não mudam)") if modo == "oficial" else (0, "modo sombra: só conferi, não gravei os casos")
        _col_registrar(db, "casos", modo, len(validos), len(lidos), aceita, motivo, novas, [], len(lidos) - len(novas), versao)
        if aceita and validos:
            _col_admin(db)
            casos.importar(db, [{"so_nro": _txt(i["so_nro"]), "modelo": _txt(i.get("modelo")) or "?", "defeito": _txt(i.get("defeito")), "diagnostico": _txt(i.get("diagnostico")),
                                  "peca_codigo": _txt(i["peca_codigo"]), "peca_desc": _txt(i.get("peca_desc")), "concluida_em": _txt(i.get("concluida_em"))} for i in validos])
        if aceita:   # só marca a OS como "já lida" quando o caso foi gravado; em sombra ela relê, para nada se perder na aprovação
            r = db.execute("SELECT valor FROM gspn_meta WHERE chave='casos_lidos'").fetchone()
            todos = ([x for x in (r["valor"] or "").split(",") if x] if r else []) + [_txt(x) for x in lidos if _txt(x)]
            db.execute("INSERT INTO gspn_meta (chave, valor, atualizado_em) VALUES ('casos_lidos',?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor, atualizado_em=excluded.atualizado_em", (",".join(todos[-3000:]), agora()))
        db.commit()
        return jsonify({"ok": True, "modo": modo, "aceita": bool(aceita), "motivo": motivo})

    def _col_compat(db, body, versao):
        """Compatibilidade: em quais modelos e versões a peça aparece na lista de peças do GSPN. Uma peça por leitura, em partes
        (o GSPN exige uma consulta por versão); 'completa' só quando todas as versões de todos os modelos foram conferidas."""
        modo = _col_modo(db, "compat"); cod = (_txt(body.get("codigo")) or "").upper()
        mods, ver = body.get("modelos"), body.get("verificacoes")
        if body.get("nada_pendente"):
            _col_registrar(db, "compat", modo, 0, 0, 1 if modo == "oficial" else 0, "nenhuma peça do radar precisa de conferência agora", [], [], 0, versao)
            return jsonify({"ok": True, "modo": modo, "aceita": modo == "oficial", "motivo": "nada pendente"})
        if not cod or not isinstance(mods, list) or not isinstance(ver, list) or len(mods) > 2000 or len(ver) > 5000:
            db.execute("INSERT INTO coletor_leituras (em, modo, n, erro, versao, tipo) VALUES (?,?,0,?,?, 'compat')", (agora(), modo, "leitura de compatibilidade inválida", versao)); db.commit()
            return jsonify({"erro": "leitura de compatibilidade inválida"}), 400
        sim = sorted(f"{cod}: {_txt(v.get('modelo_cod'))} versão {_txt(v.get('versao'))}" for v in ver if isinstance(v, dict) and v.get("compativel"))
        aceita, motivo = (1, "aceita: conferência gravada" + (" (peça concluída)" if body.get("completa") else " (continua na próxima leitura)")) if modo == "oficial" else (0, "modo sombra: só comparei, não alterei nada")
        lid = _col_registrar(db, "compat", modo, len(ver), len(ver), aceita, motivo, sim, [], 0, versao)
        if aceita:
            try:
                import movimento
                movimento.gravar_compat(db, {"codigo": cod, "modelos": mods, "verificacoes": ver, "completa": bool(body.get("completa")), "nota": body.get("nota")})
                db.commit()
            except Exception as e:
                db.rollback()
                db.execute("UPDATE coletor_leituras SET aceita=0, motivo=?, erro=? WHERE id=?", ("falha ao gravar a compatibilidade", str(e)[:300], lid)); db.commit()
        return jsonify({"ok": True, "modo": modo, "aceita": bool(aceita), "motivo": motivo})

    def _col_ssam(db, body, versao):
        """OSs Abertas do SSAM (arquivo que o próprio SSAM exporta, lido de uma vez). Só vale como leitura completa quando a
        quantidade de linhas do arquivo é igual ao total que a tela do SSAM mostra."""
        os_in = body.get("os"); modo = _col_modo(db, "ssam")
        tot, linhas = body.get("total"), body.get("linhas")
        if not isinstance(os_in, list) or not os_in or len(os_in) > 50000 or not isinstance(tot, int) or not isinstance(linhas, int):
            db.execute("INSERT INTO coletor_leituras (em, modo, n, erro, versao, tipo) VALUES (?,?,0,?,?, 'ssam')", (agora(), modo, "lista do SSAM vazia ou inválida", versao)); db.commit()
            return jsonify({"erro": "lista do SSAM vazia ou inválida"}), 400
        lido = {_txt(o.get("numero")) for o in os_in if isinstance(o, dict)} - {"", None}
        atual = {r["numero"] for r in db.execute("SELECT numero FROM ssam_os WHERE aberta=1").fetchall()}
        aceita, motivo = 0, "modo sombra: só comparei, não alterei nada"
        if modo == "oficial":
            if linhas != tot:
                motivo = f"recusada: o arquivo trouxe {linhas} linhas e a tela do SSAM diz {tot}"
            else:
                aceita, motivo = 1, "aceita como leitura oficial do SSAM"
        lid = _col_registrar(db, "ssam", modo, linhas, tot, aceita, motivo, sorted(lido - atual), sorted(atual - lido), len(lido & atual), versao)
        if aceita:
            _col_admin(db)
            try:
                r = _ssam_ingest({"os": os_in, "escopo_completo": True})
                if r[1] not in (200, 201):
                    db.execute("UPDATE coletor_leituras SET aceita=0, motivo=? WHERE id=?", ("o painel recusou a leitura do SSAM", lid)); db.commit()
            except Exception as e:
                db.rollback()
                db.execute("UPDATE coletor_leituras SET aceita=0, motivo=?, erro=? WHERE id=?", ("falha ao gravar a leitura do SSAM", str(e)[:300], lid)); db.commit()
        return jsonify({"ok": True, "modo": modo, "aceita": bool(aceita), "motivo": motivo})

    def _col_entradas(db, body, versao):
        """OS entregues e canceladas dos últimos dias (índice de OS que têm entrada no GSPN). Só acrescenta/atualiza o índice; nunca apaga."""
        os_in = body.get("os"); modo = _col_modo(db, "entradas")
        jan, jok = body.get("janelas"), body.get("janelas_ok")
        if not isinstance(os_in, list) or len(os_in) > 20000 or not isinstance(jan, int) or not isinstance(jok, int) or jan < 1:
            db.execute("INSERT INTO coletor_leituras (em, modo, n, erro, versao, tipo) VALUES (?,?,0,?,?, 'entradas')", (agora(), modo, "lista de entregues/canceladas inválida", versao)); db.commit()
            return jsonify({"erro": "lista de entregues/canceladas inválida"}), 400
        lido = {_txt(o.get("so_nro")) for o in os_in} - {""}
        atual = {r["so_nro"] for r in db.execute("SELECT so_nro FROM gspn_entradas").fetchall()}
        aceita, motivo = 0, "modo sombra: só comparei, não alterei nada"
        if modo == "oficial":
            if jok != jan:
                motivo = f"recusada: só {jok} de {jan} consultas do GSPN responderam"
            elif not os_in:
                aceita, motivo = 1, "aceita: nenhuma OS entregue ou cancelada no período"
            else:
                aceita, motivo = 1, "aceita como leitura oficial de entregues e canceladas"
        lid = _col_registrar(db, "entradas", modo, len(os_in), (len(os_in) if jok == jan else None), aceita, motivo, sorted(lido - atual), [], len(lido & atual), versao)
        if aceita and os_in:
            _col_admin(db)
            try:
                r = _entradas_ingest({"os": os_in})
                if r[1] not in (200, 201):
                    db.execute("UPDATE coletor_leituras SET aceita=0, motivo=? WHERE id=?", ("o painel recusou a leitura", lid)); db.commit()
            except Exception as e:
                db.rollback()
                db.execute("UPDATE coletor_leituras SET aceita=0, motivo=?, erro=? WHERE id=?", ("falha ao gravar entregues/canceladas", str(e)[:300], lid)); db.commit()
        return jsonify({"ok": True, "modo": modo, "aceita": bool(aceita), "motivo": motivo})

    def _col_sombras_ok(db, n=3):
        """Prova de que o coletor lê certo: nas últimas 3 leituras, o que ele leu bate com o total que o próprio GSPN mostra
        no Monitoramento, lido no mesmo minuto. (Comparar com a leitura oficial não serve de prova: ela pode ter horas de idade.)"""
        rows = db.execute("SELECT n, total_monitor, erro FROM coletor_leituras WHERE COALESCE(tipo,'os')='os' AND modo='sombra' ORDER BY id DESC LIMIT ?", (n,)).fetchall()
        return len(rows) == n and all((not r["erro"]) and r["n"] and r["total_monitor"] is not None and abs(r["n"] - r["total_monitor"]) <= COLETOR_TOLERANCIA for r in rows)

    @app.route("/api/coletor/leitura", methods=["POST"])
    def coletor_leitura():
        db = get_db(); _col_garantir(db)
        chave = request.headers.get("X-Coletor-Chave", "")
        k = db.execute("SELECT id FROM coletor_chaves WHERE hash=? AND revogada_em IS NULL", (hashlib.sha256(chave.encode()).hexdigest(),)).fetchone() if chave else None
        if not k:
            return jsonify({"erro": "chave do coletor inválida ou cancelada"}), 403
        db.execute("UPDATE coletor_chaves SET ultimo_uso=? WHERE id=?", (agora(), k["id"]))
        body = request.get_json(silent=True) or {}
        tipo = body.get("tipo") if body.get("tipo") in COLETOR_ROTINAS else "os"
        modo = _col_modo(db, tipo); versao = str(body.get("versao") or "")[:20]
        if isinstance(body.get("direto"), dict):   # prova de conceito da consulta direta ao GSPN (sem aba): guarda as 20 últimas tentativas
            r0 = db.execute("SELECT valor FROM gspn_meta WHERE chave='direto_diag'").fetchone()
            try:
                hist = json.loads(r0["valor"]) if r0 and r0["valor"] else []
            except Exception:
                hist = []
            hist = (hist + [json.loads(json.dumps(body["direto"], ensure_ascii=False)[:3000])])[-20:] if len(json.dumps(body["direto"])) <= 3000 else hist
            db.execute("INSERT INTO gspn_meta (chave, valor, atualizado_em) VALUES ('direto_diag',?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor, atualizado_em=excluded.atualizado_em",
                       (json.dumps(hist, ensure_ascii=False), agora()))
        if body.get("ping"):   # a extensão confere se a chave vale, sem ler nada
            db.commit()
            return jsonify({"ok": True, "ping": True, "modos": {t: _col_modo(db, t) for t in COLETOR_ROTINAS}})
        if isinstance(body.get("diag"), dict):   # como a tela abre a OS e quais campos existem: serve para a Morgana aprender o caminho
            db.execute("INSERT INTO gspn_meta (chave, valor, atualizado_em) VALUES ('casos_diag',?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor, atualizado_em=excluded.atualizado_em",
                       (json.dumps(body["diag"], ensure_ascii=False)[:6000], agora()))
        if body.get("erro"):
            db.execute("INSERT INTO coletor_leituras (em, modo, n, erro, versao, tipo) VALUES (?,?,0,?,?,?)", (agora(), modo, str(body["erro"])[:300], versao, tipo)); db.commit()
            return jsonify({"ok": True, "registrado": "falha"})
        if tipo == "estoque":
            return _col_estoque(db, body, versao)
        if tipo == "tecnicos":
            return _col_tecnicos(db, body, versao)
        if body.get("consulta") == "custos_lidos":   # pedidos cujo custo ela já leu e gravou: não precisa abrir de novo
            db.commit()
            return jsonify({"ok": True, "lidos": [r["confirmacao"] for r in db.execute("SELECT confirmacao FROM coletor_pedidos_lidos ORDER BY lido_em DESC LIMIT 3000").fetchall()]})
        if body.get("consulta") == "casos_lidos":   # OS entregues cujas peças ela já leu (para não abrir de novo)
            db.commit()
            r = db.execute("SELECT valor FROM gspn_meta WHERE chave='casos_lidos'").fetchone()
            return jsonify({"ok": True, "lidos": ([x for x in (r["valor"] or "").split(",") if x][-3000:] if r else [])})
        if body.get("consulta") == "compat_pendente":   # a próxima peça do radar que ainda precisa da conferência de modelos (uma por leitura)
            import movimento
            db.commit()
            r = movimento.pendentes_compat(db, datetime.now(BRT).strftime("%Y-%m-%d"), 1)
            return jsonify({"ok": True, "total_pendentes": r["total_pendentes"], "peca": (r["pendentes"][0] if r["pendentes"] else None)})
        if tipo == "casos":
            return _col_casos(db, body, versao)
        if tipo == "compat":
            return _col_compat(db, body, versao)
        if tipo == "ssam":
            return _col_ssam(db, body, versao)
        if tipo == "custos":
            return _col_custos(db, body, versao)
        if tipo == "pecas":
            return _col_pecas(db, body, versao)
        if tipo == "entradas":
            return _col_entradas(db, body, versao)
        os_in = body.get("os")
        if not isinstance(os_in, list) or not os_in or len(os_in) > 5000:
            db.execute("INSERT INTO coletor_leituras (em, modo, n, erro, versao) VALUES (?,?,0,?,?)", (agora(), modo, "lista de OS vazia ou inválida", versao)); db.commit()
            return jsonify({"erro": "lista de OS vazia ou inválida"}), 400
        ult = db.execute("SELECT em FROM coletor_leituras WHERE erro IS NULL AND COALESCE(tipo,'os')='os' ORDER BY id DESC LIMIT 1").fetchone()
        if ult and ult["em"] and (datetime.now(BRT).replace(tzinfo=None) - datetime.strptime(ult["em"], "%Y-%m-%d %H:%M:%S")).total_seconds() < 240:
            return jsonify({"erro": "leitura muito próxima da anterior; aguarde 4 minutos"}), 429
        tm = body.get("total_monitor")
        tm = int(tm) if isinstance(tm, (int, float)) or (isinstance(tm, str) and tm.isdigit()) else None
        c = _col_comparar(db, os_in)
        n_of = db.execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1").fetchone()[0]
        aceita, motivo = 0, "modo sombra: só comparei, não alterei nada"
        if modo == "oficial":
            if tm is not None and abs(len(os_in) - tm) > COLETOR_TOLERANCIA:
                motivo = f"recusada: li {len(os_in)} OS e o Monitoramento do GSPN mostra {tm}"
            elif tm is None:
                motivo = "recusada: não consegui ler o total do Monitoramento do GSPN para conferir"
            else:
                aceita, motivo = 1, "aceita como leitura oficial"
        cur = db.execute("""INSERT INTO coletor_leituras (em, modo, n, total_monitor, aceita, motivo, so_coletor, so_oficial, iguais, status_diferentes, exemplos, versao)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (agora(), modo, len(os_in), tm, aceita, motivo, c["so_coletor"], c["so_oficial"], c["iguais"], c["status_diferentes"],
                                                              json.dumps(c["exemplos"], ensure_ascii=False), versao))
        db.commit()
        if aceita:
            adm = db.execute("SELECT u.id FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE p.slug='admin' AND u.ativo=1 ORDER BY u.id LIMIT 1").fetchone()
            g.usuario_id, g.perfil = adm["id"], "admin"
            g._corpo = {"os": os_in, "os_escopo_completo": True, "origem": "coletor"}
            try:
                r = sync_ingest.__wrapped__()
                st = r[1] if isinstance(r, tuple) else 200
                if st not in (200, 201):
                    db.execute("UPDATE coletor_leituras SET aceita=0, motivo=? WHERE id=?", ("o painel recusou a leitura (código %s)" % st, cur.lastrowid)); db.commit()
            except Exception as e:
                db.rollback()
                db.execute("UPDATE coletor_leituras SET aceita=0, motivo=?, erro=? WHERE id=?", ("falha ao gravar a leitura", str(e)[:300], cur.lastrowid)); db.commit()
        return jsonify({"ok": True, "modo": modo, "aceita": bool(aceita), "motivo": motivo, "comparacao": {k: v for k, v in c.items() if k != "exemplos"}})

    @app.route("/api/coletor/status", methods=["GET"])
    @requer_auth("admin")
    def coletor_status():
        db = get_db(); _col_garantir(db)
        k = db.execute("SELECT criada_em, ultimo_uso FROM coletor_chaves WHERE revogada_em IS NULL ORDER BY id DESC LIMIT 1").fetchone()
        L = [{**dict(r), "exemplos": json.loads(r["exemplos"] or "{}")} for r in db.execute("SELECT * FROM coletor_leituras ORDER BY id DESC LIMIT 24").fetchall()]
        return jsonify({"modo": _col_modo(db), "chave_ativa": bool(k), "chave_criada_em": k["criada_em"] if k else None, "ultimo_uso": k["ultimo_uso"] if k else None,
                        "leituras": L, "pode_virar_oficial": _col_sombras_ok(db), "tolerancia": COLETOR_TOLERANCIA,
                        "rotinas": [{"tipo": t, "nome": nome, "modo": _col_modo(db, t), "pode_aprovar": (_col_sombras_ok(db) if t == "os" else _col_estoque_ok(db, tipo=t)),
                                     "ultima": next(({"em": x["em"], "n": x["n"], "erro": x["erro"], "aceita": x["aceita"]} for x in L if (x.get("tipo") or "os") == t), None)} for t, nome in COLETOR_ROTINAS.items()],
                        "leituras_hoje": db.execute("SELECT COUNT(*) FROM coletor_leituras WHERE em >= ? AND erro IS NULL", (datetime.now(BRT).strftime("%Y-%m-%d"),)).fetchone()[0]})

    @app.route("/api/coletor/chave", methods=["POST"])
    @requer_auth("admin")
    def coletor_nova_chave():
        """Cria a chave do coletor (mostrada uma única vez). A anterior deixa de valer. Só serve para enviar leituras."""
        db = get_db(); _col_garantir(db)
        k = "col_" + secrets.token_urlsafe(32)
        db.execute("UPDATE coletor_chaves SET revogada_em=? WHERE revogada_em IS NULL", (agora(),))
        db.execute("INSERT INTO coletor_chaves (hash, criada_em, criada_por) VALUES (?,?,?)", (hashlib.sha256(k.encode()).hexdigest(), agora(), g.usuario_id))
        db.commit()
        return jsonify({"chave": k})

    @app.route("/api/coletor/chave/cancelar", methods=["POST"])
    @requer_auth("admin")
    def coletor_cancelar_chave():
        db = get_db(); _col_garantir(db)
        db.execute("UPDATE coletor_chaves SET revogada_em=? WHERE revogada_em IS NULL", (agora(),)); db.commit()
        return jsonify({"ok": True})

    @app.route("/api/coletor/modo", methods=["POST"])
    @requer_auth("admin")
    def coletor_modo():
        db = get_db(); _col_garantir(db)
        b = request.get_json(silent=True) or {}
        modo = b.get("modo"); tipo = b.get("tipo") if b.get("tipo") in COLETOR_ROTINAS else "os"
        if modo not in ("sombra", "oficial"):
            return jsonify({"erro": "Modo inválido"}), 400
        if tipo != "os":
            if modo == "oficial" and not _col_estoque_ok(db, tipo=tipo):
                return jsonify({"erro": "Ainda não dá: preciso de 3 leituras completas dessa rotina em sombra."}), 400
            db.execute("INSERT INTO gspn_meta (chave, valor, atualizado_em) VALUES ('coletor_modo_' || ?,?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor, atualizado_em=excluded.atualizado_em", (tipo, modo, agora()))
            db.commit()
            return jsonify({"ok": True, "modo": modo, "tipo": tipo})
        if modo == "oficial" and not _col_sombras_ok(db):
            return jsonify({"erro": "Ainda não dá: preciso de 3 leituras seguidas em sombra em que o que eu li bate com o total do Monitoramento do GSPN (diferença de até 2 OS)."}), 400
        db.execute("INSERT INTO gspn_meta (chave, valor, atualizado_em) VALUES ('coletor_modo',?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor, atualizado_em=excluded.atualizado_em", (modo, agora()))
        db.commit()
        return jsonify({"ok": True, "modo": modo})

    @app.route("/api/coletor/extensao", methods=["GET"])
    @requer_auth("admin")
    def coletor_extensao():
        """Entrega a extensão do coletor em .zip para instalar no Chrome da loja."""
        import io, os, zipfile
        from flask import send_file
        pasta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "coletor_extensao")
        mem = io.BytesIO()
        with zipfile.ZipFile(mem, "w", zipfile.ZIP_DEFLATED) as z:
            for nome in sorted(os.listdir(pasta)):
                z.write(os.path.join(pasta, nome), nome)   # arquivos na raiz: ao "Extrair tudo" no Windows a pasta já é a certa
        mem.seek(0)
        return send_file(mem, mimetype="application/zip", as_attachment=True, download_name="coletor-morgana.zip")
