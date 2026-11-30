"""
Sincronização GSPN -> ABC SAM (SOMENTE LEITURA no GSPN).
Este módulo só RECEBE e guarda dados que já foram lidos do GSPN; nunca fala com o GSPN.
Tudo é identificado por chave única (nº da SO; pedido+item da peça) para não duplicar,
e cada consulta fica no histórico (nada é apagado).
"""
import json
from datetime import date, datetime, timedelta, timezone
from flask import request, jsonify, g

BRT = timezone(timedelta(hours=-3))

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
CREATE TABLE IF NOT EXISTS feriados_extra (
    data TEXT PRIMARY KEY, descricao TEXT NOT NULL, criado_por INTEGER,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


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


def registrar(app, get_db, requer_auth, rows_to_list):
    def agora():
        return datetime.now(BRT).strftime("%Y-%m-%d %H:%M:%S")

    @app.route("/api/sync/hoje", methods=["GET"])
    @requer_auth("admin")
    def sync_hoje():
        ok, motivo = _executa_hoje(get_db())
        return jsonify({"executa": ok, "motivo": motivo, "agora_brt": agora()})

    @app.route("/api/sync/ingest", methods=["POST"])
    @requer_auth("admin")
    def sync_ingest():
        """Recebe o que foi LIDO do GSPN. Escopo das OS = lista de OS pendentes (campo os_escopo)."""
        db = get_db()
        body = request.get_json(silent=True) or {}
        os_in = body.get("os") or []
        pecas_in = body.get("pecas") or []
        if not isinstance(os_in, list) or not isinstance(pecas_in, list) or not (os_in or pecas_in):
            return jsonify({"erro": "Envie 'os' e/ou 'pecas' com os registros lidos do GSPN."}), 400
        if body.get("os_escopo_completo") and not os_in:
            return jsonify({"erro": "Lista de OS vazia não pode ser tratada como completa."}), 400

        cur = db.execute("INSERT INTO gspn_execucoes (iniciada_em, origem, status, usuario_id) VALUES (?,?,?,?)",
                         (agora(), body.get("origem") or "agendada", "ok", g.usuario_id))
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

        pecas_atual = 0
        for p in pecas_in:
            pedido, item = _txt(p.get("pedido")), _txt(p.get("item"))
            if not pedido or not item:
                continue
            chave = f"{pedido}|{item}"
            pn = {k: _txt(p.get(k)) for k in ("codigo", "descricao", "status", "previsao")}
            qtd = p.get("quantidade")
            old = db.execute("SELECT * FROM gspn_pecas WHERE chave=?", (chave,)).fetchone()
            if not old:
                pecas_atual += 1
                db.execute("""INSERT INTO gspn_pecas (chave, pedido, item, codigo, descricao, quantidade, status, previsao,
                              primeira_execucao, ultima_execucao) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                           (chave, pedido, item, pn["codigo"], pn["descricao"], qtd, pn["status"], pn["previsao"], ex, ex))
                evento("peca_nova", chave, {"codigo": pn["codigo"], "status": pn["status"], "previsao": pn["previsao"]})
            else:
                if (old["status"] or "") != (pn["status"] or ""):
                    pecas_atual += 1
                    s = (pn["status"] or "").lower()
                    evento("peca_recebida" if ("receb" in s or "entreg" in s or "deliver" in s) else "peca_status",
                           chave, {"de": old["status"], "para": pn["status"]})
                if (old["previsao"] or "") != (pn["previsao"] or ""):
                    evento("peca_prazo", chave, {"de": old["previsao"], "para": pn["previsao"]})
                db.execute("""UPDATE gspn_pecas SET codigo=?, descricao=?, quantidade=?, status=?, previsao=?, ultima_execucao=?
                              WHERE chave=?""", (pn["codigo"], pn["descricao"], qtd, pn["status"], pn["previsao"], ex, chave))

        db.executemany("INSERT INTO gspn_eventos (execucao_id, tipo, referencia, detalhe) VALUES (?,?,?,?)", ev)
        total_os = db.execute("SELECT COUNT(*) c FROM gspn_os WHERE ativa=1").fetchone()["c"]
        db.execute("""UPDATE gspn_execucoes SET concluida_em=?, total_os=?, novas_os=?, os_atualizadas=?, os_saidas_pendentes=?,
                      os_atrasadas=?, novas_pendencias=?, pecas_atualizadas=?, devolucoes_atencao=?, mensagem=? WHERE id=?""",
                   (agora(), len(os_in), novas, atual, saidas, atrasadas, novas_pend, pecas_atual,
                    int(body.get("devolucoes_atencao") or 0), body.get("mensagem"), ex))
        db.commit()
        return jsonify({"execucao_id": ex, "total_os_consultadas": len(os_in), "novas_os": novas, "os_atualizadas": atual,
                        "os_saidas_pendentes": saidas, "os_atrasadas": atrasadas, "pecas_atualizadas": pecas_atual,
                        "os_ativas_no_abc_sam": total_os}), 201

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
