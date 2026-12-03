"""O cérebro da Morgana: entende perguntas pelo sentido (não só pelas palavras exatas), faz contas e datas,
diagnostica o sistema sozinha e dá o próximo passo de cada OS. Sem IA paga: tudo é regra, índice e matemática.
"""
import ast
import datetime as dt
import math
import operator
import re
import unicodedata

import cerebro_base

STOP = set("a o as os um uma uns umas de do da dos das em no na nos nas por para pra com sem e ou que qual quais como me te se eu voce vc meu minha meus minhas "
           "isso isto esse essa esses essas ele ela eles elas ao aos mais muito muita ja so tambem foi ser sao esta estao tem ter ha vai vou pode posso fazer faco "
           "sobre quando onde porque por que ainda tipo quero queria gostaria saber diz fala explica".split())
# palavras que dizem a mesma coisa viram uma só
SINON = {
    "consumidor": "cliente", "comprador": "cliente", "freguês": "cliente", "fregues": "cliente",
    "componente": "peca", "pecas": "peca", "item": "peca", "pedido": "pedido", "pedidos": "pedido",
    "atrasada": "vencida", "atrasado": "vencida", "atrasadas": "vencida", "vencidas": "vencida", "vencido": "vencida", "vencidos": "vencida", "expirada": "vencida", "estourada": "vencida", "estourou": "vencida", "passou": "vencida",
    "mudar": "trocar", "alterar": "trocar", "modificar": "trocar", "muda": "trocar", "troco": "trocar", "mudo": "trocar",
    "senha": "senha", "password": "senha", "login": "senha", "acesso": "senha",
    "erro": "problema", "bug": "problema", "falha": "problema", "defeito": "problema", "travou": "problema", "quebrou": "problema",
    "aparelho": "aparelho", "celular": "aparelho", "telefone": "aparelho", "smartphone": "aparelho", "produto": "aparelho", "tv": "tv", "televisao": "tv",
    "garantia": "garantia", "lp": "lp", "ow": "ow", "orcamento": "orcamento", "orcamentos": "orcamento",
    "reclamando": "reclamar", "reclama": "reclamar", "reclamacao": "reclamar", "irritado": "reclamar", "nervoso": "reclamar", "bravo": "reclamar", "cobrando": "reclamar",
    "demora": "demora", "demorando": "demora", "lento": "demora", "devagar": "demora", "demorado": "demora",
    "sumiu": "ausente", "desapareceu": "ausente", "nao-aparece": "ausente", "apareceu": "aparece",
    "cancelar": "cancelar", "desistir": "cancelar", "desistiu": "cancelar", "cancelamento": "cancelar",
    "devolver": "devolver", "devolucao": "devolver", "reenviar": "devolver",
    "molhado": "liquido", "agua": "liquido", "liquido": "liquido", "caiu": "queda", "queda": "queda", "quebrada": "quebrada", "trincada": "quebrada", "rachada": "quebrada",
    "responsavel": "responsavel", "dono": "responsavel", "atribuir": "responsavel",
    "entrega": "entregar", "entregue": "entregar", "entregar": "entregar", "retirar": "retirar", "retirou": "retirar", "buscar": "retirar",
}


def _n(t):
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s\-]", " ", t)).strip()


def _stem(w):
    for suf in ("mente", "coes", "oes", "ais", "eis", "ndo", "ado", "ido", "res", "es", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _n2(t):
    """Normaliza mantendo números, % e operadores (para contas e datas)."""
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s%/\.\+\-\*\^\(\),]", " ", t)).strip()


def _tokens(t):
    out = []
    for w in _n(t).split():
        if w in STOP or len(w) < 2:
            continue
        w = SINON.get(w, w)
        out.append(SINON.get(_stem(w), _stem(w)))
    return out


_INDICE = None


def _indice():
    global _INDICE
    if _INDICE is not None:
        return _INDICE
    itens = []
    for i, (perguntas, resposta) in enumerate(cerebro_base.BASE):
        for p in perguntas:
            itens.append((i, p, set(_tokens(p))))
    df = {}
    for _, _, ts in itens:
        for w in ts:
            df[w] = df.get(w, 0) + 1
    n = len(itens)
    idf = {w: math.log((n + 1) / (c + 0.5)) + 0.4 for w, c in df.items()}
    idf['__max__'] = math.log((n + 1) / 0.5) + 0.4
    _INDICE = (itens, idf)
    return _INDICE


def buscar_conhecimento(texto, limite=3):
    """Devolve [(pontuação 0..1, índice, pergunta)] das melhores respostas da base, de acordo com o sentido da pergunta."""
    itens, idf = _indice()
    q = set(_tokens(texto))
    if not q:
        return []
    melhores = {}
    for i, perg, ts in itens:
        comuns = q & ts
        if not comuns:
            continue
        pc = sum(idf[w] for w in comuns)
        pq = sum(idf.get(w, idf['__max__']) for w in q)
        pt = sum(idf[w] for w in ts)
        dice = 2 * pc / (pq + pt)
        cobertura = pc / pq          # quanto do que a pessoa disse foi entendido
        s = 0.55 * dice + 0.45 * cobertura
        # frase quase igual vale mais
        if _n(perg) in _n(texto) or _n(texto) in _n(perg):
            s = max(s, 0.9)
        if i not in melhores or s > melhores[i][0]:
            melhores[i] = (s, i, perg)
    return sorted(melhores.values(), reverse=True)[:limite]


def responder_conhecimento(texto):
    """Resposta da base se tiver certeza; senão sugere perguntas parecidas. Devolve (resposta|None, sugestoes)."""
    r = buscar_conhecimento(texto)
    if not r:
        return None, []
    s1, i1, p1 = r[0]
    s2 = r[1][0] if len(r) > 1 else 0
    if s1 >= 0.58 and (s1 - s2 >= 0.06 or s1 >= 0.8):
        return {"ok": True, "tipo": "conhecimento_interno", "resposta": cerebro_base.BASE[i1][1]}, []
    sug = [cerebro_base.BASE[i][0][0].capitalize() + "?" for s, i, _ in r if s >= 0.42]
    return None, sug[:3]


# ───────────── Cálculos e datas ─────────────
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg, ast.Mod: operator.mod}


def _calc(no):
    if isinstance(no, ast.Expression):
        return _calc(no.body)
    if isinstance(no, ast.Constant) and isinstance(no.value, (int, float)):
        return no.value
    if isinstance(no, ast.BinOp) and type(no.op) in _OPS:
        a, b = _calc(no.left), _calc(no.right)
        if isinstance(no.op, ast.Pow) and (abs(b) > 12 or abs(a) > 1e6):
            raise ValueError("grande demais")
        return _OPS[type(no.op)](a, b)
    if isinstance(no, ast.UnaryOp) and type(no.op) in _OPS:
        return _OPS[type(no.op)](_calc(no.operand))
    raise ValueError("expressão não permitida")


def _fmt(x):
    if isinstance(x, float) and x.is_integer():
        x = int(x)
    s = f"{x:,.2f}" if isinstance(x, float) else f"{x:,}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def conta(texto):
    """'quanto é 15% de 230', '1200 / 4', 'qual 8% de 1500'. Só números e + - * / ^ %."""
    t = _n2(texto).replace(",", ".")
    m = re.search(r"(\d+(?:\.\d+)?)\s*%\s*de\s*(\d+(?:\.\d+)?)", t)
    if m:
        v = float(m.group(1)) * float(m.group(2)) / 100
        return {"ok": True, "tipo": "conta", "resposta": f"{m.group(1).replace('.', ',')}% de {_fmt(float(m.group(2)))} = {_fmt(round(v, 2))}."}
    m = re.search(r"(?:quanto e|quanto da|calcul[ea]|conta)\s+([\d\s\.\+\-\*/\^\(\)x]+)$", t) or re.fullmatch(r"([\d\s\.\+\-\*/\^\(\)x]{3,})", t)
    if m:
        expr = m.group(1).replace("^", "**").replace("x", "*").strip()
        if re.search(r"\d\s*[\+\-\*/]|\*\*", expr):
            try:
                v = _calc(ast.parse(expr, mode="eval"))
                return {"ok": True, "tipo": "conta", "resposta": f"{m.group(1).strip()} = {_fmt(round(v, 4) if isinstance(v, float) else v)}."}
            except Exception:
                return None
    return None


def _dias_uteis(inicio, n, feriados=()):
    d, c = inicio, 0
    while c < n:
        d += dt.timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in feriados:
            c += 1
    return d


def datas(texto, hoje_iso):
    """'quando vence uma OS LP aberta hoje', 'daqui a 7 dias', 'quantos dias entre 01/12 e 25/12'."""
    t = _n2(texto)
    try:
        hoje = dt.date.fromisoformat(hoje_iso)
    except Exception:
        return None
    br = lambda d: d.strftime("%d/%m/%Y")
    sem = ["segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo"]
    if re.search(r"\b(lp|garantia)\b", t) and re.search(r"(vence|venc|prazo|limite|quando)", t) and re.search(r"(hoje|abert|entrada|abrir|abri)", t):
        d = hoje + dt.timedelta(days=3)
        return {"ok": True, "tipo": "conta", "resposta": f"Uma OS LP aberta hoje ({br(hoje)}) tem limite de 3 dias: {br(d)} ({sem[d.weekday()]}). O dia 2 ({br(hoje + dt.timedelta(days=2))}) já é urgente. Contei 3 dias corridos; confira no GSPN se a regra da OS é diferente."}
    if re.search(r"\b(ow|orcamento)\b", t) and re.search(r"(vence|venc|prazo|limite|quando|aprov)", t) and re.search(r"(hoje|abert|enviei|apresent|abrir|abri)", t):
        d = hoje + dt.timedelta(days=7)
        return {"ok": True, "tipo": "conta", "resposta": f"Um orçamento OW apresentado hoje ({br(hoje)}) pode ser aprovado pelo cliente até {br(d)} ({sem[d.weekday()]}): são 7 dias."}
    m = re.search(r"(?:daqui a|dentro de|em)\s+(\d{1,3})\s+dias?\s*(uteis)?", t)
    if m:
        n = int(m.group(1))
        d = _dias_uteis(hoje, n) if m.group(2) else hoje + dt.timedelta(days=n)
        return {"ok": True, "tipo": "conta", "resposta": f"{n} dia(s){' úteis' if m.group(2) else ''} a partir de hoje ({br(hoje)}) é {br(d)} ({sem[d.weekday()]})."}
    m = re.search(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\s*(?:e|ate|a)\s*(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", t)
    if m and re.search(r"(dias|quantos|entre|diferenca)", t):
        def mk(d, mo, a):
            a = int(a) if a else hoje.year
            return dt.date(a + 2000 if a < 100 else a, int(mo), int(d))
        try:
            a, b = mk(m.group(1), m.group(2), m.group(3)), mk(m.group(4), m.group(5), m.group(6))
            return {"ok": True, "tipo": "conta", "resposta": f"De {br(a)} a {br(b)} são {abs((b - a).days)} dias."}
        except ValueError:
            return None
    m = re.search(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", t)
    if m and re.search(r"(quantos dias|faz quanto tempo|ha quantos dias|desde)", t):
        try:
            a = int(m.group(3)) if m.group(3) else hoje.year
            d = dt.date(a + 2000 if a < 100 else a, int(m.group(2)), int(m.group(1)))
            return {"ok": True, "tipo": "conta", "resposta": f"De {br(d)} até hoje ({br(hoje)}) são {(hoje - d).days} dias."}
        except ValueError:
            return None
    if re.search(r"(que dia da semana|dia da semana e hoje|hoje e que dia)", t):
        return {"ok": True, "tipo": "conta", "resposta": f"Hoje é {sem[hoje.weekday()]}, {br(hoje)}."}
    return None


# ───────────── Próximo passo de cada OS ─────────────
def proximo_passo(status, motivo="", setor="", tipo=""):
    s, m = _n(status), _n(motivo)
    if "reparo completo" in s:
        return "Produto pronto: avise o cliente, entregue e registre a entrega no GSPN."
    if "reconhecimento" in s or "designado p" in s:
        return "Reconheça a OS no GSPN (tarefa do balcão) para ela seguir o fluxo."
    if "peca" in m or "peca" in s or setor == "pecas_chegada":
        return "Confira o pedido da peça (Peças pendentes) e marque a Situação como Aguardando peça."
    if "cliente" in m or "aprov" in m or "orcamento" in m:
        return "Dependente do cliente: registre o contato e respeite o prazo de 7 dias do orçamento."
    if "tecnico designado" in s:
        return "Já tem técnico: acompanhe o atendimento e atualize a Situação."
    if "pendente" in s:
        return "Dê andamento: veja a tarefa sugerida na fila e atualize a Situação."
    return "Abra a OS no GSPN, veja o que a trava e atualize a Situação aqui."


# ───────────── Diagnóstico do sistema ─────────────
def diagnostico(db, hoje_brt, setor_sql, perfil):
    """A Morgana confere sozinha se algo está estranho nos dados e diz o que fazer."""
    ok, alerta = [], []

    def q(sql, *a):
        try:
            return db.execute(sql, a).fetchone()[0]
        except Exception:
            return None
    ult = None
    try:
        r = db.execute("SELECT concluida_em FROM gspn_execucoes WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
        ult = r[0] if r else None
    except Exception:
        pass
    if ult:
        try:
            h = (dt.datetime.utcnow() - dt.timedelta(hours=3) - dt.datetime.fromisoformat(str(ult).replace(" ", "T"))).total_seconds() / 3600
            (alerta if h > 30 else ok).append(f"Leitura do GSPN: a última foi há {int(h)}h" + (". Confira se o computador estava ligado." if h > 30 else ", dentro do esperado."))
        except Exception:
            pass
    else:
        alerta.append("Ainda não há leitura do GSPN registrada.")
    n_ativas = q("SELECT COUNT(*) FROM gspn_os WHERE ativa=1")
    if n_ativas is not None:
        ok.append(f"{n_ativas} OS abertas no painel (compare com o Monitoramento do GSPN).")
    semresp = q("SELECT COUNT(*) FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro WHERE o.ativa=1 AND t.responsavel_id IS NULL")
    if semresp:
        (alerta if semresp > 20 else ok).append(f"{semresp} OS sem responsável" + (": o rodízio ainda não rodou ou faltam pessoas no setor." if semresp > 20 else "."))
    outros = q(f"SELECT COUNT(*) FROM gspn_os o WHERE o.ativa=1 AND {setor_sql}='outros'")
    if outros:
        alerta.append(f"{outros} OS caíram em Outros (revisar): a classificação não soube o setor.")
    venc = q("SELECT COUNT(*) FROM gspn_os WHERE ativa=1 AND app_data IS NOT NULL AND app_data < ?", hoje_brt)
    if venc:
        (alerta if venc > 30 else ok).append(f"{venc} OS com atendimento vencido.")
    taf = q("SELECT COUNT(*) FROM tarefas WHERE status!='Concluído' AND data_vencimento < ?", hoje_brt)
    if taf:
        alerta.append(f"{taf} tarefa(s) atrasada(s).")
    if perfil == "admin":
        sem_custo = q("SELECT COUNT(*) FROM pecas p WHERE NOT EXISTS (SELECT 1 FROM pecas_custo c WHERE c.codigo=p.codigo)")
        if sem_custo:
            alerta.append(f"{sem_custo} peça(s) do estoque ainda sem custo real pago (a rotina das 09:52 completa aos poucos).")
    linhas = [f"Atenção: {x}" for x in alerta] + [f"Ok: {x}" for x in ok]
    resp = "Conferi o sistema agora. " + (f"Achei {len(alerta)} ponto(s) de atenção." if alerta else "Está tudo certo, não encontrei nada estranho.")
    return {"ok": True, "tipo": "diagnostico", "resposta": resp, "linhas": linhas}


GATILHOS_DIAGNOSTICO = ("diagnostico", "diagnóstico", "esta tudo certo", "está tudo certo", "tem algo estranho", "algo errado", "saude do sistema", "saúde do sistema",
                        "confere o sistema", "confira o sistema", "tudo funcionando", "o sistema esta ok", "o sistema está ok", "esta tudo bem com os dados")
