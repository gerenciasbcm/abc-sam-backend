"""Busca global (somente leitura): OS do GSPN e do SSAM por número, cliente ou modelo."""
PERFIS_OS = {"admin", "balcao", "inhome", "dtv", "mx", "estoque", "administrativo"}
PERFIS_SSAM = {"admin", "balcao"}


def _like(q):
    q = (q or "").strip()[:60]
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def buscar(db, q, perfil, setor_sql):
    if len((q or "").strip()) < 3 or perfil not in PERFIS_OS:
        return []
    p = _like(q)
    itens = []
    for r in db.execute(f"""SELECT o.so_nro, o.cliente, o.modelo, o.status, o.app_data, {setor_sql} AS setor FROM gspn_os o
        WHERE o.ativa=1 AND (o.so_nro LIKE ? ESCAPE '\\' OR o.cliente LIKE ? ESCAPE '\\' OR o.modelo LIKE ? ESCAPE '\\')
        ORDER BY o.app_data LIMIT 12""", [p, p, p]).fetchall():
        itens.append({"origem": "GSPN", "numero": r["so_nro"], "cliente": r["cliente"] or "—", "modelo": r["modelo"] or "—",
                      "info": f"{r['status'] or '—'} · atendimento {r['app_data'] or 'sem data'}", "setor": r["setor"]})
    if perfil in PERFIS_SSAM:
        for r in db.execute("""SELECT numero, cliente, modelo, situacao, entrada FROM ssam_os
            WHERE aberta=1 AND (numero LIKE ? ESCAPE '\\' OR cliente LIKE ? ESCAPE '\\' OR modelo LIKE ? ESCAPE '\\')
            ORDER BY entrada DESC LIMIT 12""", [p, p, p]).fetchall():
            itens.append({"origem": "SSAM", "numero": r["numero"], "cliente": r["cliente"] or "—", "modelo": r["modelo"] or "—",
                          "info": f"{r['situacao'] or '—'} · entrada {r['entrada'] or '—'}", "setor": None})
    return itens
