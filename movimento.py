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
    return {"dias": dias, "aparelhos": ap, "total_entradas": tot, "pecas": pecas(db, hoje, dias)}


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
