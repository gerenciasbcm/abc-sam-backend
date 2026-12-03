"""Radar de movimento: aparelhos que mais entram e peças mais pedidas/usadas nos últimos meses."""
import datetime as dt
import re

RE_MODELO = re.compile(r"\bSM-[A-Z0-9]{4,9}\b")


def _modelo(m):
    return re.sub(r"\s+", " ", (m or "").strip().upper()).split("/")[0] or None


def aparelhos(db, hoje, dias=90, limite=50):
    de = (dt.date.fromisoformat(hoje) - dt.timedelta(days=dias)).isoformat()
    rows = db.execute("""SELECT modelo, criado FROM gspn_os WHERE criado IS NOT NULL AND substr(criado,1,10)>=? AND modelo IS NOT NULL AND modelo<>''""", (de,)).fetchall()
    cont, ult = {}, {}
    for r in rows:
        m = _modelo(r["modelo"])
        if m:
            cont[m] = cont.get(m, 0) + 1
            ult[m] = max(ult.get(m, ""), r["criado"][:10])
    tot = sum(cont.values())
    out = [{"modelo": m, "entradas": n, "pct": round(100 * n / tot, 1) if tot else 0, "ultima": ult[m]} for m, n in sorted(cont.items(), key=lambda kv: -kv[1])[:limite]]
    return out, tot


def pecas(db, hoje, dias=90, limite=50):
    de = (dt.date.fromisoformat(hoje) - dt.timedelta(days=dias)).isoformat()
    ag = {}

    def item(cod):
        return ag.setdefault(cod, {"codigo": cod, "descricao": "", "pedidas": 0, "pedidos": set(), "usadas": 0, "modelos": set()})
    vistos = set()
    for r in db.execute("""SELECT p.codigo, p.descricao, p.quantidade, p.pedido FROM gspn_pecas p
        LEFT JOIN gspn_execucoes e ON e.id=p.primeira_execucao WHERE p.codigo IS NOT NULL AND p.codigo<>'' AND (e.concluida_em IS NULL OR substr(e.concluida_em,1,10)>=?)""", (de,)):
        x = item(r["codigo"]); vistos.add((r["codigo"], r["pedido"]))
        x["descricao"] = x["descricao"] or (r["descricao"] or "")
        x["pedidas"] += int(r["quantidade"] or 1); x["pedidos"].add(r["pedido"])
    try:
        for r in db.execute("SELECT codigo, pedido, quantidade FROM pecas_custo WHERE data_pedido IS NOT NULL AND substr(data_pedido,1,10)>=?", (de,)):
            if (r["codigo"], r["pedido"]) in vistos:
                continue
            x = item(r["codigo"]); x["pedidas"] += int(r["quantidade"] or 1); x["pedidos"].add(r["pedido"])
    except Exception:
        pass
    for r in db.execute("""SELECT p.codigo, p.descricao, COALESCE(SUM(m.quantidade),COUNT(*)) n, MAX(o.produto) produto FROM pecas_mov m JOIN pecas p ON p.id=m.peca_id
        LEFT JOIN ordens o ON o.id=p.ordem_id WHERE m.acao='usada' AND substr(m.criado_em,1,10)>=? GROUP BY p.codigo""", (de,)):
        x = item(r["codigo"]); x["usadas"] += int(r["n"] or 0)
        x["descricao"] = x["descricao"] or (r["descricao"] or "")
        for t in RE_MODELO.findall((r["produto"] or "").upper()):
            x["modelos"].add(t)
    out = []
    for x in ag.values():
        for t in RE_MODELO.findall((x["descricao"] or "").upper()):
            x["modelos"].add(t)
        out.append({"codigo": x["codigo"], "descricao": x["descricao"], "pedidas": x["pedidas"], "pedidos": len(x["pedidos"]), "usadas": x["usadas"],
                    "modelos": sorted(x["modelos"])[:4]})
    out.sort(key=lambda x: (-(x["pedidas"] + x["usadas"]), x["codigo"]))
    return out[:limite]


def painel(db, hoje, dias=90):
    dias = max(7, min(dias, 365))
    ap, tot = aparelhos(db, hoje, dias)
    pc = pecas(db, hoje, dias)
    try:
        cp = compat_de(db, [p["codigo"] for p in pc])
        for p in pc:
            p["compat"] = cp.get(p["codigo"])
    except Exception:
        pass
    return {"dias": dias, "aparelhos": ap, "total_entradas": tot, "pecas": pc}


def responder(db, texto, hoje):
    import assistente
    t = assistente._norm(texto)
    if not (("aparelho" in t or "modelo" in t or "pecas" in t or "peca" in t) and any(k in t for k in ("mais entram", "mais entra", "mais usad", "mais pedid", "mais sai", "mais comuns", "mais comum", "top"))):
        return None
    p = painel(db, hoje)
    if "peca" in t:
        ls = [f"{x['codigo']} ({x['descricao'][:30] or 'sem descrição'}): {x['pedidas']} pedida(s), {x['usadas']} usada(s)" for x in p["pecas"][:5]]
        return {"ok": True, "resposta": f"Peças mais movimentadas nos últimos {p['dias']} dias: " + "; ".join(ls) + ". A lista de 50 está na página da Morgana." if ls else "Ainda não tenho pedidos de peça para somar."}
    ls = [f"{x['modelo']} ({x['entradas']})" for x in p["aparelhos"][:8]]
    return {"ok": True, "resposta": f"Aparelhos que mais entraram nos últimos {p['dias']} dias (de {p['total_entradas']} OS): " + ", ".join(ls) + ". A lista de 50 está na página da Morgana." if ls else "Ainda não tenho entradas suficientes nesse período."}

# ── Compatibilidade peça x modelo (lida do GSPN) ─────────────────────────────
DDL_COMPAT = """
CREATE TABLE IF NOT EXISTS peca_modelos (codigo TEXT NOT NULL, modelo_cod TEXT NOT NULL, modelo TEXT, lida_em TEXT DEFAULT (datetime('now')), PRIMARY KEY (codigo, modelo_cod));
CREATE TABLE IF NOT EXISTS peca_compat (codigo TEXT NOT NULL, modelo_cod TEXT NOT NULL, versao TEXT NOT NULL, compativel INTEGER NOT NULL, lida_em TEXT DEFAULT (datetime('now')), PRIMARY KEY (codigo, modelo_cod, versao));
CREATE TABLE IF NOT EXISTS peca_consulta (codigo TEXT PRIMARY KEY, completa INTEGER NOT NULL DEFAULT 0, lida_em TEXT DEFAULT (datetime('now')), nota TEXT);
"""


def garantir_compat(db):
    db.executescript(DDL_COMPAT)


def compat_de(db, codigos):
    """Por peça: modelos em que funciona (com versões compatíveis) e se a conferência está completa."""
    garantir_compat(db)
    out = {}
    for c in codigos:
        mods = db.execute("SELECT modelo_cod, modelo FROM peca_modelos WHERE codigo=? ORDER BY modelo_cod", (c,)).fetchall()
        cons = db.execute("SELECT completa, lida_em FROM peca_consulta WHERE codigo=?", (c,)).fetchone()
        if not mods and not cons:
            continue
        ver = {}
        for r in db.execute("SELECT modelo_cod, versao, compativel FROM peca_compat WHERE codigo=? ORDER BY versao", (c,)):
            ver.setdefault(r["modelo_cod"], []).append((r["versao"], r["compativel"]))
        lista = []
        for r in mods:
            vs = ver.get(r["modelo_cod"], [])
            lista.append({"modelo_cod": r["modelo_cod"], "modelo": r["modelo"] or r["modelo_cod"],
                          "versoes": [v for v, ok in vs if ok], "conferido": bool(vs)})
        out[c] = {"modelos": lista, "completa": bool(cons and cons["completa"]), "lida_em": (cons["lida_em"] if cons else None)}
    return out


def pendentes_compat(db, hoje, limite=5, dias=90):
    """Peças do top que ainda não têm a conferência completa (para a rotina diária). Vazio = nada a fazer hoje."""
    garantir_compat(db)
    out = []
    for p in pecas(db, hoje, dias):
        r = db.execute("SELECT completa FROM peca_consulta WHERE codigo=?", (p["codigo"],)).fetchone()
        if r and r["completa"]:
            continue
        conhecidos = [dict(x) for x in db.execute("SELECT modelo_cod, modelo FROM peca_modelos WHERE codigo=? ORDER BY modelo_cod", (p["codigo"],))]
        feitos = [{"modelo_cod": x["modelo_cod"], "versao": x["versao"]} for x in db.execute("SELECT modelo_cod, versao FROM peca_compat WHERE codigo=?", (p["codigo"],))]
        out.append({"codigo": p["codigo"], "descricao": p["descricao"], "modelos_conhecidos": conhecidos, "versoes_ja_conferidas": feitos})
    return {"total_pendentes": len(out), "pendentes": out[:max(1, min(limite, 20))]}


def gravar_compat(db, corpo):
    """Recebe a leitura do GSPN. 'modelos' = lista de {modelo_cod, modelo}; 'verificacoes' = lista de {modelo_cod, versao, compativel}."""
    garantir_compat(db)
    cod = (corpo.get("codigo") or "").strip().upper()
    if not cod:
        return None
    n_m = n_v = 0
    for m in corpo.get("modelos") or []:
        mc = (m.get("modelo_cod") or "").strip().upper()
        if mc:
            db.execute("INSERT INTO peca_modelos (codigo, modelo_cod, modelo) VALUES (?,?,?) ON CONFLICT(codigo, modelo_cod) DO UPDATE SET modelo=excluded.modelo, lida_em=datetime('now')",
                       (cod, mc, (m.get("modelo") or "").strip().upper() or None)); n_m += 1
    for v in corpo.get("verificacoes") or []:
        mc, ver = (v.get("modelo_cod") or "").strip().upper(), (v.get("versao") or "").strip().upper()
        if mc and ver:
            db.execute("INSERT INTO peca_compat (codigo, modelo_cod, versao, compativel) VALUES (?,?,?,?) ON CONFLICT(codigo, modelo_cod, versao) DO UPDATE SET compativel=excluded.compativel, lida_em=datetime('now')",
                       (cod, mc, ver, 1 if v.get("compativel") else 0)); n_v += 1
    db.execute("INSERT INTO peca_consulta (codigo, completa, nota) VALUES (?,?,?) ON CONFLICT(codigo) DO UPDATE SET completa=excluded.completa, nota=excluded.nota, lida_em=datetime('now')",
               (cod, 1 if corpo.get("completa") else 0, (corpo.get("nota") or "")[:300]))
    return {"codigo": cod, "modelos": n_m, "verificacoes": n_v, "completa": bool(corpo.get("completa"))}
