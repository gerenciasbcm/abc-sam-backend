"""Casos de reparo concluídos: modelo + defeito + peça usada. Base para a Morgana sugerir a peça de uma OS nova.

- Só guarda o que serve ao raciocínio: nº da OS, modelo, defeito, diagnóstico, peça usada e data. Nada do cliente.
- Só sugere com base suficiente (mínimo de casos iguais). Com pouca base ela diz que não tem base. Quem decide é o técnico/gerente.
- Os casos entram pela rota de importação (e, quando o coletor passar a ler a OS concluída, pelo coletor em modo sombra).
"""
import re
import unicodedata

MIN_CASOS = 3          # menos que isso não é base para sugerir
MIN_CONFIANCA = 0.5    # a peça mais usada precisa aparecer em pelo menos metade dos casos

TABELAS = """
CREATE TABLE IF NOT EXISTS reparo_casos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, so_nro TEXT NOT NULL, modelo TEXT NOT NULL, defeito TEXT, diagnostico TEXT,
    peca_codigo TEXT, peca_desc TEXT, concluida_em TEXT, criado_em TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (so_nro, peca_codigo));
CREATE INDEX IF NOT EXISTS ix_casos_mod ON reparo_casos (modelo);
"""


def garantir(db):
    db.executescript(TABELAS)


def _n(x):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", unicodedata.normalize("NFKD", x or "").encode("ascii", "ignore").decode().lower())).strip()


def importar(db, itens):
    """itens: lista de dicts {so_nro, modelo, defeito, diagnostico, peca_codigo, peca_desc, concluida_em}. Devolve quantos casos novos."""
    garantir(db)
    novos = 0
    for i in itens or []:
        so, mod = str(i.get("so_nro") or "").strip(), str(i.get("modelo") or "").strip()
        if not so or not mod:
            continue
        cur = db.execute("INSERT OR IGNORE INTO reparo_casos (so_nro, modelo, defeito, diagnostico, peca_codigo, peca_desc, concluida_em) VALUES (?,?,?,?,?,?,?)",
                         (so, mod, (i.get("defeito") or "")[:200] or None, (i.get("diagnostico") or "")[:300] or None, (str(i.get("peca_codigo") or "").strip() or None),
                          (i.get("peca_desc") or "")[:120] or None, (i.get("concluida_em") or "")[:10] or None))
        novos += max(cur.rowcount, 0)
    db.commit()
    return novos


def sugerir(db, modelo, defeito):
    """Peças mais usadas em OS concluídas do mesmo modelo e defeito. Devolve dict com base, ou motivo de não sugerir."""
    garantir(db)
    mn, dn = _n(modelo), _n(defeito)
    if not mn or not dn:
        return {"sugere": False, "motivo": "faltou o modelo ou o defeito"}
    palavras = [w for w in dn.split() if len(w) > 2]
    casos = [r for r in db.execute("SELECT so_nro, modelo, defeito, peca_codigo, peca_desc FROM reparo_casos WHERE peca_codigo IS NOT NULL").fetchall()
             if mn in _n(r["modelo"]) or _n(r["modelo"]) in mn]
    casos = [r for r in casos if palavras and all(w in _n(r["defeito"]) for w in palavras)]
    os_ = {r["so_nro"] for r in casos}
    if len(os_) < MIN_CASOS:
        return {"sugere": False, "casos": len(os_), "motivo": f"só {len(os_)} caso(s) iguais concluídos; preciso de pelo menos {MIN_CASOS} para sugerir"}
    cont = {}
    for r in casos:
        c = cont.setdefault(r["peca_codigo"], {"codigo": r["peca_codigo"], "descricao": r["peca_desc"], "os": set()})
        c["os"].add(r["so_nro"])
    ranque = sorted(({"codigo": c["codigo"], "descricao": c["descricao"], "casos": len(c["os"]), "parte": round(len(c["os"]) / len(os_), 2)} for c in cont.values()), key=lambda x: -x["casos"])
    top = ranque[0]
    if top["parte"] < MIN_CONFIANCA:
        return {"sugere": False, "casos": len(os_), "opcoes": ranque[:3], "motivo": "os casos anteriores usaram peças diferentes; não há uma peça dominante"}
    estoque = None
    try:
        estoque = db.execute("SELECT COALESCE(SUM(quantidade),0) FROM pecas WHERE codigo=? AND status='disponivel'", (top["codigo"],)).fetchone()[0]
    except Exception:
        pass
    return {"sugere": True, "casos": len(os_), "peca": top, "outras": ranque[1:3], "em_estoque": estoque}


def texto(s, modelo, defeito):
    if not s.get("sugere"):
        extra = ""
        if s.get("opcoes"):
            extra = " Mais usadas: " + "; ".join(f"{o['codigo']} ({o['casos']})" for o in s["opcoes"]) + "."
        return f"Não tenho base para sugerir peça para {modelo} com \"{defeito}\": {s.get('motivo')}.{extra}"
    p = s["peca"]
    est = "" if s.get("em_estoque") is None else (f" Há {int(s['em_estoque'])} em estoque." if s["em_estoque"] else " Não há em estoque agora.")
    return (f"Em {s['casos']} OS concluídas de {modelo} com \"{defeito}\", a peça usada foi {p['codigo']}{' - ' + p['descricao'] if p.get('descricao') else ''} "
            f"em {p['casos']} delas ({int(p['parte'] * 100)}%).{est} É uma sugestão pelo histórico; a decisão é do técnico.")


def responder(db, t):
    """Pergunta solta: 'que peça trocar no S23 tela preta' / 'peça para A54 sem imagem'."""
    m = re.search(r"\bpeca (?:para|pra|de|do|da|no|na)? ?(?:trocar |troca )?(?:no |na |do |da |para |pra )?([a-z]{0,3}[ \-]?[a-z]?\d{2,4}[a-z0-9]*) (.{3,60})$", t) or \
        re.search(r"\b(?:trocar|troca|trocou|usar|usou)\b.* (?:no |na |do |da |para |pra )?([a-z]{0,3}[ \-]?[a-z]?\d{2,4}[a-z0-9]*) (?:com |de |que tem )?(.{3,60})$", t)
    if not m or not re.search(r"\bpeca|trocar|troca|trocou|usar", t):
        return None
    modelo, defeito = m.group(1).strip(), m.group(2).strip()
    return {"ok": True, "resposta": texto(sugerir(db, modelo, defeito), modelo, defeito)}


def registrar(app, get_db, requer_auth):
    from flask import jsonify, request

    @app.route("/api/morgana/casos/importar", methods=["POST"])
    @requer_auth("admin")
    def casos_importar():
        itens = (request.get_json(silent=True) or {}).get("itens")
        if not isinstance(itens, list) or not itens or len(itens) > 20000:
            return jsonify({"erro": "Envie a lista de casos (até 20 mil)."}), 400
        db = get_db()
        return jsonify({"ok": True, "novos": importar(db, itens)})

    @app.route("/api/morgana/casos/sugerir", methods=["GET"])
    @requer_auth("admin", "balcao", "tecnico", "estoque")
    def casos_sugerir():
        mod, dfe = request.args.get("modelo", ""), request.args.get("defeito", "")
        return jsonify(sugerir(get_db(), mod, dfe))
