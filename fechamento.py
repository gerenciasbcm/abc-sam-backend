"""
Fechamento no banco de dados do ABC SAM (fonte oficial).
- Lançamentos (OS/vendas) e itens (despesas, taxas, MO Samsung, pendências) ficam no SQLite.
- Toda criação/edição/exclusão grava histórico (quem, quando, o que mudou). Nada é apagado de verdade.
- Resumos são CALCULADOS a partir dos lançamentos (sem cópia paralela que possa ficar velha).
- Acesso: somente admin (dados financeiros).
- A planilha antiga só é lida na importação (somente leitura); depois dela, tudo nasce aqui.
"""
import json
import re
import hashlib
from datetime import datetime
from flask import request, jsonify, g

PERFIS = ("admin",)
MESES_NOME = {"JANEIRO": 1, "FEVEREIRO": 2, "MARCO": 3, "MARÇO": 3, "ABRIL": 4, "MAIO": 5, "JUNHO": 6, "JULHO": 7,
              "AGOSTO": 8, "SETEMBRO": 9, "OUTUBRO": 10, "NOVEMBRO": 11, "DEZEMBRO": 12}
MESES_ROTULO = ["", "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto", "Setembro",
                "Outubro", "Novembro", "Dezembro"]
BLOCOS = {"mo_samsung": "Mão de obra Samsung – garantia", "despesa": "Despesa da loja", "taxa_cartao": "Taxa de cartão",
          "saida_nao_despesa": "Saída de caixa que não é despesa", "samsung_sem_destino": "Pagamento à Samsung sem destino",
          "pendencia": "Pendência / para decidir"}
CAMPOS_LANC = ["data", "numero", "tipo", "cliente", "situacao", "pecas", "custo_pecas", "cartao", "dinheiro", "pix",
               "pix_maquina", "total_recebido", "lucro_os", "so_gspn", "status_gspn", "garantia_gspn",
               "conferencia_gspn", "fonte_custo", "cortesia", "motivo_cortesia", "obs_pagamento"]
NUM_LANC = {"custo_pecas", "cartao", "dinheiro", "pix", "pix_maquina", "total_recebido", "lucro_os", "cortesia"}
CAMPOS_ITEM = ["bloco", "descricao", "data", "valor", "valor_texto", "situacao", "observacao", "extra"]


def agora():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def money(s):
    """'R$ 1.234,56' / '-R$ 45,00' / '' -> float (None se vazio ou texto como A CONFERIR)."""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    t = str(s).strip()
    if t in ("", "—", "-"):
        return None
    neg = t.startswith("-") or t.startswith("−") or t.startswith("(")
    t = re.sub(r"[^\d,.\-]", "", t.replace("R$", ""))
    t = t.replace("-", "")
    if not t or not re.search(r"\d", t):
        return None
    t = t.replace(".", "").replace(",", ".")
    try:
        v = float(t)
    except ValueError:
        return None
    return -v if neg else v


def data_iso(s):
    m = re.match(r"^\s*(\d{2})/(\d{2})/(\d{4})\s*$", str(s or ""))
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    if re.match(r"^\d{4}-\d{2}-\d{2}$", str(s or "").strip()):
        return str(s).strip()
    return None


def data_br(iso):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", iso or "")
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}" if m else (iso or "")


def brl(v):
    if v is None:
        return ""
    s = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if v < 0 else "") + "R$ " + s


def mes_da_aba(nome, titulo=""):
    m = re.search(r"CUSTO OPERACIONAL\s+([A-ZÇÃ]+)", (nome or "").upper())
    if not m or m.group(1) not in MESES_NOME:
        return None
    ano = re.search(r"(20\d{2})", titulo or "")
    return f"{ano.group(1) if ano else '2026'}-{MESES_NOME[m.group(1)]:02d}"


# ───────────────────────── Tabelas ─────────────────────────
def init_tabelas(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS fech_meses (
        mes TEXT PRIMARY KEY, rotulo TEXT, titulo TEXT, observacao TEXT, fonte TEXT,
        importado_em TEXT, atualizado_em TEXT);
    CREATE TABLE IF NOT EXISTS fech_lancamentos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, mes TEXT NOT NULL, secao TEXT NOT NULL DEFAULT 'entra',
        data TEXT, numero TEXT, tipo TEXT, cliente TEXT, situacao TEXT, pecas TEXT,
        custo_pecas REAL DEFAULT 0, cartao REAL DEFAULT 0, dinheiro REAL DEFAULT 0, pix REAL DEFAULT 0,
        pix_maquina REAL DEFAULT 0, total_recebido REAL DEFAULT 0, lucro_os REAL,
        so_gspn TEXT, status_gspn TEXT, garantia_gspn TEXT, conferencia_gspn TEXT, fonte_custo TEXT,
        cortesia REAL, motivo_cortesia TEXT, obs_pagamento TEXT,
        origem TEXT DEFAULT 'manual', ativo INTEGER DEFAULT 1,
        criado_por INTEGER, criado_em TEXT, atualizado_por INTEGER, atualizado_em TEXT);
    CREATE UNIQUE INDEX IF NOT EXISTS ux_fech_lanc ON fech_lancamentos (mes, secao, numero, data) WHERE ativo = 1;
    CREATE INDEX IF NOT EXISTS ix_fech_lanc_mes ON fech_lancamentos (mes, secao, ativo);
    CREATE TABLE IF NOT EXISTS fech_itens (
        id INTEGER PRIMARY KEY AUTOINCREMENT, mes TEXT NOT NULL, bloco TEXT NOT NULL, ordem INTEGER DEFAULT 0,
        descricao TEXT, data TEXT, valor REAL, valor_texto TEXT, situacao TEXT, observacao TEXT, extra TEXT,
        origem TEXT DEFAULT 'manual', ativo INTEGER DEFAULT 1,
        criado_por INTEGER, criado_em TEXT, atualizado_por INTEGER, atualizado_em TEXT);
    CREATE INDEX IF NOT EXISTS ix_fech_itens_mes ON fech_itens (mes, bloco, ativo);
    CREATE TABLE IF NOT EXISTS fech_historico (
        id INTEGER PRIMARY KEY AUTOINCREMENT, quando TEXT, usuario_id INTEGER, usuario_nome TEXT,
        entidade TEXT, registro_id INTEGER, mes TEXT, acao TEXT, antes TEXT, depois TEXT, detalhe TEXT);
    CREATE INDEX IF NOT EXISTS ix_fech_hist ON fech_historico (entidade, registro_id);
    CREATE INDEX IF NOT EXISTS ix_fech_hist_mes ON fech_historico (mes, quando);
    CREATE TABLE IF NOT EXISTS fech_config (chave TEXT PRIMARY KEY, valor TEXT, atualizado_em TEXT, atualizado_por INTEGER);
    CREATE TABLE IF NOT EXISTS fech_arquivo (
        aba TEXT PRIMARY KEY, mes TEXT, linhas INTEGER, valores TEXT, importado_em TEXT, importado_por INTEGER);
    CREATE TABLE IF NOT EXISTS fech_legado (
        mes TEXT PRIMARY KEY, resumo TEXT, observacao TEXT, importado_em TEXT);
    CREATE TABLE IF NOT EXISTS fech_chaves (hash TEXT PRIMARY KEY, criada_em TEXT, ativa INTEGER DEFAULT 1);
    """)


# ───────────────────────── Leitura da aba (parser) ─────────────────────────
_HDR = {  # nome na planilha (normalizado) -> campo
    "data": "data", "no os / vd": "numero", "nº os / vd": "numero", "tipo": "tipo", "cliente": "cliente",
    "situacao": "situacao", "situação": "situacao", "pecas usadas (codigo)": "pecas", "peças usadas (código)": "pecas",
    "custo das pecas": "custo_pecas", "custo das peças": "custo_pecas", "cartao": "cartao", "cartão": "cartao",
    "dinheiro": "dinheiro", "pix": "pix", "pix maquina": "pix_maquina", "pix máquina": "pix_maquina",
    "total recebido": "total_recebido", "lucro da os": "lucro_os", "so no gspn": "so_gspn",
    "status no gspn": "status_gspn", "garantia no gspn": "garantia_gspn", "conferencia gspn": "conferencia_gspn",
    "conferência gspn": "conferencia_gspn", "fonte do custo das pecas": "fonte_custo",
    "fonte do custo das peças": "fonte_custo", "cortesia (valor fora do custo)": "cortesia",
    "motivo da cortesia": "motivo_cortesia", "observacao de pagamento": "obs_pagamento",
    "observação de pagamento": "obs_pagamento"}


def _c(r, i):
    return (str(r[i]).strip() if r is not None and i < len(r) and r[i] is not None else "")


def _secoes(values):
    ini = []
    for i, r in enumerate(values):
        t = _c(r, 0)
        m = re.match(r"^(\d+)\.\s", t)
        if m and len(r) <= 2:
            ini.append((int(m.group(1)), i))
    return ini


def parse_aba(nome_aba, values):
    """Transforma os valores crus da aba mensal em lançamentos + itens + totais da planilha (para conferência)."""
    titulo = _c(values[0], 0) if values else ""
    mes = mes_da_aba(nome_aba, titulo)
    if not mes:
        raise ValueError(f"Aba '{nome_aba}' não é uma aba CUSTO OPERACIONAL <MÊS>")
    sec = _secoes(values)
    fim = {n: (sec[k + 1][1] if k + 1 < len(sec) else len(values)) for k, (n, _) in enumerate(sec)}
    ini = dict(sec)
    out = {"mes": mes, "rotulo": f"{MESES_ROTULO[int(mes[5:])]} {mes[:4]}", "titulo": titulo,
           "observacao": _c(values[1], 0) if len(values) > 1 else "", "lancamentos": [], "itens": [],
           "totais_planilha": {}, "avisos": []}

    def lanc_secao(num, nome):
        if num not in ini:
            return
        a, b = ini[num], fim[num]
        hdr_i = next((i for i in range(a + 1, b) if _c(values[i], 0).lower() == "data"), None)
        if hdr_i is None:
            out["avisos"].append(f"Seção {num}: cabeçalho não encontrado")
            return
        mapa = {}
        for j, h in enumerate(values[hdr_i]):
            k = _HDR.get(str(h).strip().lower())
            if k and k not in mapa.values():
                mapa[j] = k
        for r in values[hdr_i + 1:b]:
            if not r or not _c(r, 0):
                continue
            if _c(r, 0).upper() == "TOTAL":
                cols = {mapa[j]: money(_c(r, j)) for j in mapa if mapa[j] in NUM_LANC and money(_c(r, j)) is not None}
                out["totais_planilha"][nome] = {"qtd_texto": _c(r, 1), **cols}
                break
            d = data_iso(_c(r, 0))
            if not d:
                continue
            l = {k: None for k in CAMPOS_LANC}
            for j, k in mapa.items():
                v = _c(r, j)
                l[k] = (money(v) if k in NUM_LANC else (v or None))
            l["data"] = d
            l["secao"] = nome
            if nome == "entra" and not d.startswith(mes):
                # OS paga em outro mês: a receita já está no mês da data; aqui fica só o custo (como a planilha soma)
                orig = sum((money(_c(r, j)) or 0) for j in mapa if mapa[j] == "total_recebido")
                l["obs_pagamento"] = ((l.get("obs_pagamento") or "") + f" [Receita de {brl(orig)} contada em {d[:7]}; neste mês fica só o custo]").strip()
                for k in ("cartao", "dinheiro", "pix", "pix_maquina", "total_recebido"):
                    l[k] = 0.0
                l["lucro_os"] = round(-(l.get("custo_pecas") or 0), 2)
                l["fora_do_mes"] = True
            for k in NUM_LANC:
                if l[k] is None and k != "lucro_os" and k != "cortesia":
                    l[k] = 0.0
            out["lancamentos"].append(l)

    lanc_secao(1, "entra")
    lanc_secao(2, "fora")

    def tabela(num, bloco, col_valor=6, col_obs=7, col_desc=0, col_data=None, parar=("total",)):
        if num not in ini:
            return
        a, b = ini[num], fim[num]
        ordem = 0
        for i in range(a + 2, b):  # +1 = cabeçalho
            r = values[i]
            if not r or not any(str(x).strip() for x in r):
                continue
            d0 = _c(r, col_desc)
            if any(d0.lower().startswith(p) for p in parar):
                out["totais_planilha"][bloco] = {"valor": money(_c(r, col_valor))}
                if d0.lower().startswith("total de despesas") or d0.upper() == "TOTAL":
                    break
                continue
            v = _c(r, col_valor)
            ordem += 1
            out["itens"].append({
                "bloco": bloco, "ordem": ordem, "descricao": d0 if col_data is None else _c(r, 1),
                "data": data_iso(_c(r, col_data)) if col_data is not None else None,
                "valor": money(v), "valor_texto": v or None, "observacao": _c(r, col_obs) or None,
                "situacao": _situacao(v, _c(r, col_obs)), "extra": None})

    tabela(4, "despesa", parar=("total de despesas",))
    tabela(5, "taxa_cartao", parar=("total de taxas",))
    tabela(6, "saida_nao_despesa", parar=("total",))
    tabela(7, "samsung_sem_destino", col_data=0, parar=("total",))

    if 3 in ini:  # MO Samsung (tabela própria)
        a, b = ini[3], fim[3]
        hdr = next((i for i in range(a + 1, b) if _c(values[i], 0).lower().startswith("data do fechamento")), None)
        if hdr is not None:
            h = [str(x).strip() for x in values[hdr]]
            ordem = 0
            for r in values[hdr + 1:b]:
                if not r or not _c(r, 0):
                    continue
                if _c(r, 0).upper() == "TOTAL":
                    out["totais_planilha"]["mo_samsung"] = {"valor": money(_c(r, h.index("Total NF (receita)")) if "Total NF (receita)" in h else None)}
                    break
                if _c(r, 0).upper().startswith("A CONFERIR") and not money(_c(r, 4)):
                    continue
                ordem += 1
                ex = {h[j]: _c(r, j) for j in range(len(h)) if h[j]}
                out["itens"].append({"bloco": "mo_samsung", "ordem": ordem, "descricao": f"Fechamento {_c(r,0)} – doc {_c(r,1)}",
                                     "data": data_iso(_c(r, 0)), "valor": money(_c(r, h.index("Total NF (receita)"))) if "Total NF (receita)" in h else None,
                                     "valor_texto": None, "observacao": None, "situacao": "pago" if money(_c(r, 7)) else "em aberto",
                                     "extra": json.dumps(ex, ensure_ascii=False)})

    if 10 in ini:  # pendências (texto livre)
        for k, i in enumerate(range(ini[10] + 1, fim[10]), 1):
            t = _c(values[i], 0)
            if t:
                out["itens"].append({"bloco": "pendencia", "ordem": k, "descricao": t, "data": None, "valor": None,
                                     "valor_texto": None, "observacao": None, "situacao": "aberta", "extra": None})
    return out


def _situacao(valor_txt, obs):
    t = (valor_txt or "").upper() + " " + (obs or "").upper()
    if "A CONFERIR" in t:
        return "a conferir"
    if "ESTIMADO" in t:
        return "estimado"
    return "pago"


# ───────────────────────── Cálculo (sempre do banco) ─────────────────────────
def resumo_mes(db, mes):
    r = db.execute("""SELECT COUNT(*) n, COALESCE(SUM(custo_pecas),0) custo, COALESCE(SUM(cartao),0) cartao,
        COALESCE(SUM(dinheiro),0) dinheiro, COALESCE(SUM(pix),0) pix, COALESCE(SUM(pix_maquina),0) pix_maquina,
        COALESCE(SUM(total_recebido),0) total FROM fech_lancamentos WHERE mes=? AND secao='entra' AND ativo=1""", (mes,)).fetchone()
    fora = db.execute("SELECT COUNT(*) n, COALESCE(SUM(total_recebido),0) t FROM fech_lancamentos WHERE mes=? AND secao='fora' AND ativo=1", (mes,)).fetchone()

    def soma(bloco):
        return db.execute("SELECT COALESCE(SUM(valor),0) FROM fech_itens WHERE mes=? AND bloco=? AND ativo=1", (mes, bloco)).fetchone()[0]
    if r["n"] == 0:
        lg = db.execute("SELECT resumo FROM fech_legado WHERE mes=?", (mes,)).fetchone()
        if lg:
            d = json.loads(lg["resumo"])
            base = {"mes": mes, "qtd_os": 0, "qtd_fora": 0, "total_fora": 0, "pix_maquina": 0, "mo_samsung": 0, "taxas_cartao": 0,
                    "parcelas_divida": 0, "lucro_bruto": None, "legado": True}
            base.update(d)
            return base
    mo = soma("mo_samsung")
    desp, taxas, nao_desp = soma("despesa"), soma("taxa_cartao"), soma("saida_nao_despesa")
    receita = r["total"] + mo
    lucro_bruto = receita - r["custo"] - taxas
    liquido = lucro_bruto - desp
    pend = db.execute("SELECT COUNT(*) FROM fech_itens WHERE mes=? AND ativo=1 AND (situacao='a conferir' OR bloco='pendencia')", (mes,)).fetchone()[0]
    return {"mes": mes, "qtd_os": r["n"], "qtd_fora": fora["n"], "total_fora": round(fora["t"], 2),
            "cartao": round(r["cartao"], 2), "dinheiro": round(r["dinheiro"], 2), "pix": round(r["pix"], 2),
            "pix_maquina": round(r["pix_maquina"], 2), "mo_samsung": round(mo, 2), "receita_total": round(receita, 2),
            "custo_pecas": round(r["custo"], 2), "taxas_cartao": round(taxas, 2), "lucro_bruto": round(lucro_bruto, 2),
            "despesas": round(desp, 2), "lucro_liquido": round(liquido, 2), "parcelas_divida": round(nao_desp, 2),
            "resultado_caixa": round(liquido - nao_desp, 2), "itens_a_identificar": pend}


def consistencia(db, mes=None):
    """Inconsistências que o sistema acusa: pagamento != soma das formas, lucro != recebido - custo, OS repetida entre meses."""
    w, p = ("AND mes=?", (mes,)) if mes else ("", ())
    prob = []
    for r in db.execute(f"""SELECT id, mes, numero, data, total_recebido, cartao, dinheiro, pix, pix_maquina FROM fech_lancamentos
        WHERE ativo=1 AND secao='entra' {w}""", p):
        s = round((r["cartao"] or 0) + (r["dinheiro"] or 0) + (r["pix"] or 0) + (r["pix_maquina"] or 0), 2)
        if abs(s - round(r["total_recebido"] or 0, 2)) > 0.01:
            prob.append({"tipo": "total_diferente_das_formas", "id": r["id"], "mes": r["mes"], "numero": r["numero"],
                         "detalhe": f"total {brl(r['total_recebido'])} × soma das formas {brl(s)}"})
    for r in db.execute(f"""SELECT numero, secao, GROUP_CONCAT(mes) meses, COUNT(*) n FROM fech_lancamentos WHERE ativo=1 AND secao='entra'
        AND numero IS NOT NULL AND numero<>'' {w} GROUP BY numero HAVING n>1 AND COUNT(DISTINCT mes)>1""", p):
        prob.append({"tipo": "numero_em_mais_de_um_mes", "numero": r["numero"], "detalhe": f"em {r['meses']} (confirme se é saldo/parcela)"})
    return prob


# ───────────────────────── Histórico ─────────────────────────
def _nome_usuario(db):
    r = db.execute("SELECT nome FROM usuarios WHERE id=?", (g.get("usuario_id"),)).fetchone() if g.get("usuario_id") else None
    return r["nome"] if r else "sistema"


def hist(db, entidade, rid, mes, acao, antes=None, depois=None, detalhe=None):
    db.execute("INSERT INTO fech_historico (quando, usuario_id, usuario_nome, entidade, registro_id, mes, acao, antes, depois, detalhe) "
               "VALUES (?,?,?,?,?,?,?,?,?,?)",
               (agora(), g.get("usuario_id"), _nome_usuario(db), entidade, rid, mes, acao,
                json.dumps(antes, ensure_ascii=False) if antes is not None else None,
                json.dumps(depois, ensure_ascii=False) if depois is not None else None, detalhe))


def _diff(antes, depois):
    return {k: depois[k] for k in depois if antes.get(k) != depois[k]}, {k: antes.get(k) for k in depois if antes.get(k) != depois[k]}


# ───────────────────────── Gravação ─────────────────────────
def _norm_lanc(d, base=None):
    """Normaliza e recalcula o que é derivado (total e lucro) para evitar inconsistência."""
    l = dict(base or {})
    for k in CAMPOS_LANC:
        if k in d:
            l[k] = d[k]
    if "data" in d:
        l["data"] = data_iso(d["data"]) or d["data"]
    for k in NUM_LANC:
        if k in l and l[k] not in (None, ""):
            l[k] = money(l[k]) if isinstance(l[k], str) else float(l[k])
        elif k in l:
            l[k] = None
    for k in ("custo_pecas", "cartao", "dinheiro", "pix", "pix_maquina"):
        l[k] = l.get(k) or 0.0
    if not l.get("total_recebido") and ("total_recebido" not in d):
        l["total_recebido"] = round(l["cartao"] + l["dinheiro"] + l["pix"] + l["pix_maquina"], 2)
    l["total_recebido"] = l.get("total_recebido") or 0.0
    if l.get("lucro_os") is None:
        l["lucro_os"] = round(l["total_recebido"] - l["custo_pecas"], 2)
    return l


def inserir_lancamento(db, mes, secao, d, origem="manual"):
    l = _norm_lanc(d)
    if not l.get("data") or not data_iso(l["data"]):
        raise ValueError("data inválida (use DD/MM/AAAA)")
    if not str(l.get("numero") or "").strip():
        raise ValueError("informe o nº da OS/venda")
    if not l["data"].startswith(mes) and origem == "manual":
        raise ValueError(f"a data {data_br(l['data'])} não pertence ao mês {mes}")
    dup = db.execute("SELECT id FROM fech_lancamentos WHERE mes=? AND secao=? AND numero=? AND data=? AND ativo=1",
                     (mes, secao, str(l["numero"]), l["data"])).fetchone()
    if dup:
        raise ValueError(f"já existe lançamento da OS/venda {l['numero']} em {data_br(l['data'])} (id {dup['id']})")
    cols = [k for k in CAMPOS_LANC if k in l]
    vals = [str(l[k]) if k == "numero" else l[k] for k in cols]
    cur = db.execute(f"INSERT INTO fech_lancamentos (mes, secao, origem, criado_por, criado_em, atualizado_em, {','.join(cols)}) "
                     f"VALUES (?,?,?,?,?,?,{','.join('?' * len(cols))})",
                     (mes, secao, origem, g.get("usuario_id"), agora(), agora(), *vals))
    return cur.lastrowid, l


def registrar(app, get_db, requer_auth, rows_to_list):
    # O banco oficial do fechamento agora é o Supabase. Estes endpoints antigos (SQLite) ficam desligados
    # para não existir uma segunda fonte de dados em paralelo.
    @app.before_request
    def _fech_desligado():
        if request.path.startswith("/api/fechamento"):
            return jsonify({"erro": "O fechamento agora usa o banco Supabase. Esta rota foi desativada."}), 410

    with app.app_context():
        pass

    def _body():
        return g.get("_corpo") or request.get_json(silent=True) or {}

    @app.route("/api/fechamento/meses", methods=["GET"])
    @requer_auth(*PERFIS)
    def fech_meses():
        db = get_db()
        meses = [r["mes"] for r in db.execute(
            "SELECT mes FROM fech_meses UNION SELECT mes FROM fech_lancamentos ORDER BY mes DESC")]
        out = []
        for m in meses:
            info = db.execute("SELECT * FROM fech_meses WHERE mes=?", (m,)).fetchone()
            out.append({**(dict(info) if info else {"mes": m, "rotulo": m}), "resumo": resumo_mes(db, m)})
        cfg = {r["chave"]: r["valor"] for r in db.execute("SELECT chave, valor FROM fech_config")}
        return jsonify({"meses": out, "config": cfg})

    @app.route("/api/fechamento/mes/<mes>", methods=["GET"])
    @requer_auth(*PERFIS)
    def fech_mes(mes):
        db = get_db()
        lanc = rows_to_list(db.execute("SELECT * FROM fech_lancamentos WHERE mes=? AND ativo=1 ORDER BY data, id", (mes,)).fetchall())
        itens = rows_to_list(db.execute("SELECT * FROM fech_itens WHERE mes=? AND ativo=1 ORDER BY bloco, ordem, id", (mes,)).fetchall())
        info = db.execute("SELECT * FROM fech_meses WHERE mes=?", (mes,)).fetchone()
        return jsonify({"mes": mes, "info": dict(info) if info else None, "lancamentos": lanc, "itens": itens,
                        "resumo": resumo_mes(db, mes), "inconsistencias": consistencia(db, mes)})

    @app.route("/api/fechamento/resumo-geral", methods=["GET"])
    @requer_auth(*PERFIS)
    def fech_resumo_geral():
        db = get_db()
        meses = [r["mes"] for r in db.execute("SELECT mes FROM fech_meses UNION SELECT mes FROM fech_lancamentos ORDER BY mes")]
        linhas = []
        for m in meses:
            info = db.execute("SELECT rotulo, observacao FROM fech_meses WHERE mes=?", (m,)).fetchone()
            linhas.append({**resumo_mes(db, m), "rotulo": info["rotulo"] if info else m})
        tot = {k: round(sum(l[k] for l in linhas), 2) for k in
               ("cartao", "dinheiro", "pix", "pix_maquina", "mo_samsung", "receita_total", "custo_pecas", "taxas_cartao",
                "despesas", "lucro_liquido", "parcelas_divida", "resultado_caixa", "qtd_os")}
        return jsonify({"linhas": linhas, "total": tot})

    # ── Lançamentos (OS/vendas)
    @app.route("/api/fechamento/lancamentos", methods=["POST"])
    @requer_auth(*PERFIS)
    def fech_lanc_criar():
        db, d = get_db(), _body()
        mes, secao = d.get("mes"), d.get("secao") or "entra"
        if not re.match(r"^\d{4}-\d{2}$", mes or ""):
            return jsonify({"erro": "mês inválido (AAAA-MM)"}), 400
        try:
            rid, l = inserir_lancamento(db, mes, secao, d)
        except (ValueError, Exception) as e:
            db.rollback()
            return jsonify({"erro": str(e)}), 409 if "já existe" in str(e) else 400
        db.execute("INSERT OR IGNORE INTO fech_meses (mes, rotulo, atualizado_em) VALUES (?,?,?)",
                   (mes, f"{MESES_ROTULO[int(mes[5:])]} {mes[:4]}", agora()))
        hist(db, "lancamento", rid, mes, "criar", None, l)
        db.commit()
        return jsonify({"id": rid, "resumo": resumo_mes(db, mes)}), 201

    @app.route("/api/fechamento/lancamentos/<int:rid>", methods=["PATCH", "DELETE"])
    @requer_auth(*PERFIS)
    def fech_lanc_alterar(rid):
        db = get_db()
        ant = db.execute("SELECT * FROM fech_lancamentos WHERE id=? AND ativo=1", (rid,)).fetchone()
        if not ant:
            return jsonify({"erro": "lançamento não encontrado"}), 404
        ant = dict(ant)
        if request.method == "DELETE":
            db.execute("UPDATE fech_lancamentos SET ativo=0, atualizado_por=?, atualizado_em=? WHERE id=?", (g.usuario_id, agora(), rid))
            hist(db, "lancamento", rid, ant["mes"], "excluir", ant, None, (_body().get("motivo") or None))
            db.commit()
            return jsonify({"ok": True, "resumo": resumo_mes(db, ant["mes"])})
        d = _body()
        base = {k: ant[k] for k in CAMPOS_LANC}
        if any(k in d for k in ("cartao", "dinheiro", "pix", "pix_maquina")) and "total_recebido" not in d:
            d["total_recebido"] = None  # recalcula
            base["total_recebido"] = None
        if "custo_pecas" in d or "total_recebido" in d or any(k in d for k in ("cartao", "dinheiro", "pix", "pix_maquina")):
            if "lucro_os" not in d:
                base["lucro_os"] = None
        try:
            l = _norm_lanc({**d, **({} if "total_recebido" in d and d["total_recebido"] is not None else {})}, base)
            if "total_recebido" in d and d["total_recebido"] is None:
                l["total_recebido"] = round(l["cartao"] + l["dinheiro"] + l["pix"] + l["pix_maquina"], 2)
                if "lucro_os" not in d:
                    l["lucro_os"] = round(l["total_recebido"] - l["custo_pecas"], 2)
            if l.get("data") and not l["data"].startswith(ant["mes"]):
                return jsonify({"erro": "a data precisa continuar dentro do mês do lançamento"}), 400
            alt = {k: l[k] for k in CAMPOS_LANC if k in l and l[k] != ant.get(k)}
            if not alt:
                return jsonify({"ok": True, "sem_mudancas": True})
            sets = ", ".join(f"{k}=?" for k in alt)
            db.execute(f"UPDATE fech_lancamentos SET {sets}, atualizado_por=?, atualizado_em=? WHERE id=?",
                       (*[str(v) if k == "numero" else v for k, v in alt.items()], g.usuario_id, agora(), rid))
        except Exception as e:
            db.rollback()
            msg = "já existe outro lançamento com esse nº e data" if "UNIQUE" in str(e) else str(e)
            return jsonify({"erro": msg}), 409
        hist(db, "lancamento", rid, ant["mes"], "editar", {k: ant.get(k) for k in alt}, alt, (d.get("motivo") or None))
        db.commit()
        return jsonify({"ok": True, "alterado": list(alt), "resumo": resumo_mes(db, ant["mes"])})

    # ── Itens (despesas, taxas, MO, pendências)
    @app.route("/api/fechamento/itens", methods=["POST"])
    @requer_auth(*PERFIS)
    def fech_item_criar():
        db, d = get_db(), _body()
        mes, bloco = d.get("mes"), d.get("bloco")
        if not re.match(r"^\d{4}-\d{2}$", mes or "") or bloco not in BLOCOS:
            return jsonify({"erro": "mês ou bloco inválido"}), 400
        valor = money(d.get("valor")) if isinstance(d.get("valor"), str) else d.get("valor")
        it = {"descricao": d.get("descricao"), "data": data_iso(d.get("data")), "valor": valor,
              "valor_texto": d.get("valor_texto"), "situacao": d.get("situacao") or ("a conferir" if valor is None else "pago"),
              "observacao": d.get("observacao")}
        if not (it["descricao"] or "").strip():
            return jsonify({"erro": "informe a descrição"}), 400
        ordem = db.execute("SELECT COALESCE(MAX(ordem),0)+1 FROM fech_itens WHERE mes=? AND bloco=?", (mes, bloco)).fetchone()[0]
        cur = db.execute("INSERT INTO fech_itens (mes, bloco, ordem, descricao, data, valor, valor_texto, situacao, observacao, origem, "
                         "criado_por, criado_em, atualizado_em) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (mes, bloco, ordem, it["descricao"], it["data"], it["valor"], it["valor_texto"], it["situacao"],
                          it["observacao"], "manual", g.usuario_id, agora(), agora()))
        hist(db, "item", cur.lastrowid, mes, "criar", None, {"bloco": bloco, **it})
        db.commit()
        return jsonify({"id": cur.lastrowid, "resumo": resumo_mes(db, mes)}), 201

    @app.route("/api/fechamento/itens/<int:rid>", methods=["PATCH", "DELETE"])
    @requer_auth(*PERFIS)
    def fech_item_alterar(rid):
        db = get_db()
        ant = db.execute("SELECT * FROM fech_itens WHERE id=? AND ativo=1", (rid,)).fetchone()
        if not ant:
            return jsonify({"erro": "item não encontrado"}), 404
        ant = dict(ant)
        if request.method == "DELETE":
            db.execute("UPDATE fech_itens SET ativo=0, atualizado_por=?, atualizado_em=? WHERE id=?", (g.usuario_id, agora(), rid))
            hist(db, "item", rid, ant["mes"], "excluir", ant, None, (_body().get("motivo") or None))
            db.commit()
            return jsonify({"ok": True, "resumo": resumo_mes(db, ant["mes"])})
        d, alt = _body(), {}
        for k in ("descricao", "data", "valor", "valor_texto", "situacao", "observacao"):
            if k in d:
                v = d[k]
                if k == "valor" and isinstance(v, str):
                    v = money(v)
                if k == "data":
                    v = data_iso(v)
                if v != ant.get(k):
                    alt[k] = v
        if not alt:
            return jsonify({"ok": True, "sem_mudancas": True})
        db.execute(f"UPDATE fech_itens SET {', '.join(k + '=?' for k in alt)}, atualizado_por=?, atualizado_em=? WHERE id=?",
                   (*alt.values(), g.usuario_id, agora(), rid))
        hist(db, "item", rid, ant["mes"], "editar", {k: ant.get(k) for k in alt}, alt, (d.get("motivo") or None))
        db.commit()
        return jsonify({"ok": True, "alterado": list(alt), "resumo": resumo_mes(db, ant["mes"])})

    # ── Histórico / auditoria
    @app.route("/api/fechamento/historico", methods=["GET"])
    @requer_auth(*PERFIS)
    def fech_historico():
        db = get_db()
        w, p = [], []
        for campo, arg in (("mes", "mes"), ("entidade", "entidade"), ("registro_id", "registro_id"), ("acao", "acao")):
            if request.args.get(arg):
                w.append(f"{campo}=?")
                p.append(request.args[arg])
        lim = min(int(request.args.get("limite", 200)), 1000)
        rows = db.execute(f"SELECT * FROM fech_historico {'WHERE ' + ' AND '.join(w) if w else ''} ORDER BY id DESC LIMIT ?", (*p, lim)).fetchall()
        return jsonify({"historico": rows_to_list(rows)})

    @app.route("/api/fechamento/auditoria", methods=["GET"])
    @requer_auth(*PERFIS)
    def fech_auditoria():
        db = get_db()
        return jsonify({"inconsistencias": consistencia(db, request.args.get("mes"))})

    # ── Configuração de virada (data de corte)
    @app.route("/api/fechamento/config", methods=["GET", "PUT"])
    @requer_auth(*PERFIS)
    def fech_config():
        db = get_db()
        if request.method == "PUT":
            d = _body()
            for k in ("data_corte", "planilha_somente_leitura", "observacao_virada"):
                if k in d:
                    ant = db.execute("SELECT valor FROM fech_config WHERE chave=?", (k,)).fetchone()
                    db.execute("INSERT INTO fech_config (chave, valor, atualizado_em, atualizado_por) VALUES (?,?,?,?) "
                               "ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor, atualizado_em=excluded.atualizado_em, atualizado_por=excluded.atualizado_por",
                               (k, str(d[k]) if d[k] is not None else "", agora(), g.usuario_id))
                    hist(db, "config", None, None, "editar", {k: ant["valor"] if ant else None}, {k: d[k]})
            db.commit()
        return jsonify({r["chave"]: r["valor"] for r in db.execute("SELECT chave, valor FROM fech_config")})

    # ── Importação (planilha antiga -> banco). Só lê o que o navegador enviou; nunca fala com a planilha.
    @app.route("/api/fechamento/importar", methods=["POST"])
    @requer_auth(*PERFIS)
    def fech_importar():
        db, d = get_db(), _body()
        modo = d.get("modo", "validar")  # validar = só confere, gravar = grava
        try:
            p = parse_aba(d.get("aba", ""), d.get("values") or [])
        except ValueError as e:
            return jsonify({"erro": str(e)}), 400
        mes = p["mes"]
        # conferência: soma do que foi lido × linha TOTAL da própria planilha
        conf = []
        for secao in ("entra", "fora"):
            ls = [l for l in p["lancamentos"] if l["secao"] == secao]
            tp = p["totais_planilha"].get(secao)
            if tp is None:
                continue
            for campo in ("custo_pecas", "cartao", "dinheiro", "pix", "pix_maquina", "total_recebido"):
                if campo in tp:
                    lido = round(sum(l[campo] or 0 for l in ls), 2)
                    conf.append({"secao": secao, "campo": campo, "planilha": tp[campo], "lido": lido,
                                 "ok": abs(lido - tp[campo]) <= 0.01})
            m = re.match(r"(\d+)", tp.get("qtd_texto", ""))
            if m:
                conf.append({"secao": secao, "campo": "quantidade", "planilha": int(m.group(1)), "lido": len(ls),
                             "ok": int(m.group(1)) == len(ls)})
        for bloco, tp in p["totais_planilha"].items():
            if bloco in ("entra", "fora") or tp.get("valor") is None:
                continue
            lido = round(sum(i["valor"] or 0 for i in p["itens"] if i["bloco"] == bloco), 2)
            conf.append({"secao": bloco, "campo": "valor", "planilha": tp["valor"], "lido": lido, "ok": abs(lido - tp["valor"]) <= 0.01})
        # duplicatas dentro da própria planilha
        vistos, dups = {}, []
        for l in p["lancamentos"]:
            k = (l["secao"], str(l["numero"]), l["data"])
            if k in vistos:
                dups.append({"numero": l["numero"], "data": data_br(l["data"]), "secao": l["secao"]})
            vistos[k] = 1
        ja = db.execute("SELECT COUNT(*) FROM fech_lancamentos WHERE mes=? AND ativo=1", (mes,)).fetchone()[0]
        res = {"mes": mes, "rotulo": p["rotulo"], "lancamentos_lidos": len(p["lancamentos"]), "itens_lidos": len(p["itens"]),
               "conferencia": conf, "conferencia_ok": all(c["ok"] for c in conf) if conf else False,
               "duplicados_na_planilha": dups, "avisos": p["avisos"], "ja_no_banco": ja, "modo": modo}
        if modo != "gravar":
            return jsonify(res)
        if ja and not d.get("substituir"):
            return jsonify({**res, "erro": f"{mes} já tem {ja} lançamentos no banco. Para reimportar, envie substituir=true (os atuais ficam no histórico)."}), 409
        if not res["conferencia_ok"] and not d.get("aceitar_divergencia"):
            return jsonify({**res, "erro": "a conferência de totais divergiu; revise ou envie aceitar_divergencia=true"}), 422
        if ja:  # substituição: desativa os atuais (ficam preservados) antes de inserir
            db.execute("UPDATE fech_lancamentos SET ativo=0, atualizado_em=? WHERE mes=? AND ativo=1", (agora(), mes))
            db.execute("UPDATE fech_itens SET ativo=0, atualizado_em=? WHERE mes=? AND ativo=1", (agora(), mes))
        gravados, pulados = 0, []
        for l in p["lancamentos"]:
            try:
                rid, ln = inserir_lancamento(db, mes, l["secao"], l, origem="importacao")
                gravados += 1
            except ValueError as e:
                pulados.append({"numero": l.get("numero"), "motivo": str(e)})
        for it in p["itens"]:
            db.execute("INSERT INTO fech_itens (mes, bloco, ordem, descricao, data, valor, valor_texto, situacao, observacao, extra, origem, "
                       "criado_por, criado_em, atualizado_em) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (mes, it["bloco"], it["ordem"], it["descricao"], it["data"], it["valor"], it["valor_texto"], it["situacao"],
                        it["observacao"], it["extra"], "importacao", g.usuario_id, agora(), agora()))
        db.execute("INSERT INTO fech_meses (mes, rotulo, titulo, observacao, fonte, importado_em, atualizado_em) VALUES (?,?,?,?,?,?,?) "
                   "ON CONFLICT(mes) DO UPDATE SET rotulo=excluded.rotulo, titulo=excluded.titulo, observacao=excluded.observacao, "
                   "fonte=excluded.fonte, importado_em=excluded.importado_em, atualizado_em=excluded.atualizado_em",
                   (mes, p["rotulo"], p["titulo"], p["observacao"], "Planilha FECHAMENTOS - ABC SAM (aba " + d.get("aba", "") + ")", agora(), agora()))
        hist(db, "mes", None, mes, "importar", None, {"lancamentos": gravados, "itens": len(p["itens"]), "pulados": len(pulados)},
             f"aba {d.get('aba')}; substituiu={bool(ja)}")
        db.commit()
        return jsonify({**res, "gravados": gravados, "pulados": pulados, "resumo": resumo_mes(db, mes)}), 201

    def _resumo_legado(resumo_vals, rotulo_ini):
        hi = next((i for i, r in enumerate(resumo_vals) if r and str(r[0]).strip() == "Mês"), None)
        if hi is None:
            return None
        h = [str(x).strip() for x in resumo_vals[hi]]
        for r in resumo_vals[hi + 1:]:
            if r and str(r[0]).lower().startswith(rotulo_ini):
                g = lambda nome: money(r[h.index(nome)]) if nome in h and h.index(nome) < len(r) else None
                return {"cartao": g("Cartão") or 0, "dinheiro": g("Dinheiro") or 0, "pix": g("PIX") or 0,
                        "receita_total": g("Total entradas") or 0, "custo_pecas": g("Custo das peças") or 0,
                        "despesas": g("Outras saídas (despesas, boletos, estornos)") or 0,
                        "lucro_liquido": g("Resultado (entradas - saídas)") or 0, "resultado_caixa": g("Resultado (entradas - saídas)") or 0,
                        "itens_a_identificar": int(money(r[h.index("Itens a identificar")]) or 0) if "Itens a identificar" in h and h.index("Itens a identificar") < len(r) else 0}
        return None

    @app.route("/api/fechamento/importar-tudo", methods=["POST"])
    @requer_auth(*PERFIS)
    def fech_importar_tudo():
        db, d = get_db(), _body()
        abas, modo = d.get("abas") or {}, d.get("modo", "validar")
        relatorio = []
        # 1) preserva TODAS as abas como arquivo (nada se perde, mesmo o que o leitor não entende)
        if modo == "gravar":
            for nome, vals in abas.items():
                m = mes_da_aba(nome, (vals[0][0] if vals and vals[0] else ""))
                db.execute("INSERT INTO fech_arquivo (aba, mes, linhas, valores, importado_em, importado_por) VALUES (?,?,?,?,?,?) "
                           "ON CONFLICT(aba) DO UPDATE SET valores=excluded.valores, linhas=excluded.linhas, importado_em=excluded.importado_em, importado_por=excluded.importado_por",
                           (nome, m, len(vals), json.dumps(vals, ensure_ascii=False), agora(), g.usuario_id))
        resumo_vals = abas.get("RESUMO GERAL") or []
        for nome in sorted([a for a in abas if a.startswith("CUSTO OPERACIONAL")], key=lambda a: mes_da_aba(a, abas[a][0][0] if abas[a] and abas[a][0] else "") or ""):
            vals = abas[nome]
            titulo = vals[0][0] if vals and vals[0] else ""
            mes = mes_da_aba(nome, titulo)
            rot = nome.replace("CUSTO OPERACIONAL ", "").lower()
            rel = {"aba": nome, "mes": mes}
            tem_tabela = any(r and str(r[0]).startswith("1. ORDENS") for r in vals)
            if not tem_tabela:  # layout antigo (abril/maio): fica no arquivo + resumo oficial da planilha
                lg = _resumo_legado(resumo_vals, rot)
                rel.update({"tipo": "legado", "resumo": lg, "conferencia_ok": lg is not None,
                            "obs": "layout antigo sem tabela por OS: aba preservada integralmente no arquivo e resumo oficial gravado"})
                if modo == "gravar" and lg is not None:
                    db.execute("INSERT INTO fech_legado (mes, resumo, observacao, importado_em) VALUES (?,?,?,?) "
                               "ON CONFLICT(mes) DO UPDATE SET resumo=excluded.resumo, importado_em=excluded.importado_em",
                               (mes, json.dumps(lg), "layout antigo", agora()))
                    db.execute("INSERT INTO fech_meses (mes, rotulo, titulo, fonte, importado_em, atualizado_em) VALUES (?,?,?,?,?,?) "
                               "ON CONFLICT(mes) DO UPDATE SET importado_em=excluded.importado_em",
                               (mes, f"{MESES_ROTULO[int(mes[5:])]} {mes[:4]}", titulo, "Planilha FECHAMENTOS - ABC SAM (arquivo)", agora(), agora()))
                    hist(db, "mes", None, mes, "importar", None, {"legado": True}, f"aba {nome}")
                relatorio.append(rel)
                continue
            body = {"aba": nome, "values": vals, "modo": modo, "substituir": True, "aceitar_divergencia": bool(d.get("aceitar_divergencia"))}
            g._corpo = body
            resp = fech_importar.__wrapped__()
            r, code = (resp if isinstance(resp, tuple) else (resp, 200))
            j = r.get_json()
            rel.update({"tipo": "detalhado", "lancamentos": j.get("lancamentos_lidos"), "itens": j.get("itens_lidos"),
                        "conferencia_ok": j.get("conferencia_ok"), "divergencias": [c for c in j.get("conferencia", []) if not c["ok"]],
                        "checagens": len(j.get("conferencia", [])), "gravados": j.get("gravados"), "erro": j.get("erro"),
                        "duplicados": j.get("duplicados_na_planilha"), "pulados": j.get("pulados")})
            relatorio.append(rel)
        g._corpo = None
        if modo == "gravar":
            db.commit()
        return jsonify({"modo": modo, "relatorio": relatorio, "tudo_ok": all(x.get("conferencia_ok") for x in relatorio)})

    @app.route("/api/fechamento/arquivo", methods=["GET"])
    @requer_auth(*PERFIS)
    def fech_arquivo_lista():
        db = get_db()
        return jsonify({"abas": rows_to_list(db.execute("SELECT aba, mes, linhas, importado_em FROM fech_arquivo ORDER BY aba").fetchall())})

    @app.route("/api/fechamento/arquivo/<path:aba>", methods=["GET"])
    @requer_auth(*PERFIS)
    def fech_arquivo_aba(aba):
        db = get_db()
        r = db.execute("SELECT * FROM fech_arquivo WHERE aba=?", (aba,)).fetchone()
        if not r:
            return jsonify({"erro": "aba não arquivada"}), 404
        return jsonify({"aba": r["aba"], "linhas": r["linhas"], "valores": json.loads(r["valores"])})

    # ── Entrada pela rotina da manhã (chave própria, igual ao GSPN): novos fechamentos vão direto ao banco
    def _chave_ok(db, chave):
        return bool(chave) and db.execute("SELECT 1 FROM fech_chaves WHERE hash=? AND ativa=1", (hashlib.sha256(chave.encode()).hexdigest(),)).fetchone() is not None

    @app.route("/api/fechamento/chave", methods=["POST"])
    @requer_auth("admin")
    def fech_nova_chave():
        import secrets
        db = get_db()
        k = secrets.token_urlsafe(24)
        db.execute("UPDATE fech_chaves SET ativa=0")
        db.execute("INSERT INTO fech_chaves (hash, criada_em, ativa) VALUES (?,?,1)", (hashlib.sha256(k.encode()).hexdigest(), agora()))
        db.commit()
        return jsonify({"chave": k})

    @app.route("/api/fechamento/ingest-form", methods=["POST"])
    def fech_ingest_form():
        db = get_db()
        if not _chave_ok(db, request.form.get("chave", "")):
            return "chave invalida", 403
        try:
            corpo = json.loads(request.form.get("payload", "") or "{}")
        except ValueError:
            return "payload invalido", 400
        adm = db.execute("SELECT u.id FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE p.slug='admin' AND u.ativo=1 ORDER BY u.id LIMIT 1").fetchone()
        g.usuario_id = adm["id"]
        novos, atual, erros = 0, 0, []
        for l in corpo.get("lancamentos", []):
            mes = (data_iso(l.get("data")) or "")[:7]
            try:
                ex = db.execute("SELECT id FROM fech_lancamentos WHERE mes=? AND secao=? AND numero=? AND data=? AND ativo=1",
                                (mes, l.get("secao") or "entra", str(l.get("numero")), data_iso(l.get("data")))).fetchone()
                if ex:
                    atual += 0  # já existe: não duplica; edições são feitas no sistema (com histórico)
                    continue
                rid, ln = inserir_lancamento(db, mes, l.get("secao") or "entra", l, origem="rotina")
                db.execute("INSERT OR IGNORE INTO fech_meses (mes, rotulo, atualizado_em) VALUES (?,?,?)",
                           (mes, f"{MESES_ROTULO[int(mes[5:])]} {mes[:4]}", agora()))
                hist(db, "lancamento", rid, mes, "criar", None, ln, "rotina")
                novos += 1
            except ValueError as e:
                erros.append({"numero": l.get("numero"), "erro": str(e)})
        db.commit()
        return jsonify({"novos": novos, "ja_existiam": len(corpo.get("lancamentos", [])) - novos - len(erros), "erros": erros}), 201
