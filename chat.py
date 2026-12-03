"""Chat Interno: conversas entre usuários (individuais e grupos) com a Morgana como participante atenta.

Regras de privacidade: cada pessoa só vê conversas de que participa (nem o admin lê as dos outros).
A Morgana só lê conversas com o acompanhamento ligado (padrão), e isso aparece na tela para todos.
A Morgana não responde a tudo: só intervém quando uma regra acha algo relevante, uma vez por assunto,
e para de avisar quando alguém diz que resolveu. Sem IA paga: as regras são locais; consulta dados reais do painel.
"""
import datetime as dt
import os
import re
import uuid as _uuid

from flask import g, jsonify, request, send_file

TABELAS = """
CREATE TABLE IF NOT EXISTS chat_conversas (
    id INTEGER PRIMARY KEY AUTOINCREMENT, tipo TEXT NOT NULL DEFAULT 'direta', nome TEXT,
    criada_por INTEGER, criada_em TEXT DEFAULT (datetime('now')), chave_direta TEXT UNIQUE,
    morgana INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS chat_membros (
    conversa_id INTEGER NOT NULL, usuario_id INTEGER NOT NULL, lida_ate INTEGER NOT NULL DEFAULT 0,
    entrou_em TEXT DEFAULT (datetime('now')), PRIMARY KEY (conversa_id, usuario_id)
);
CREATE TABLE IF NOT EXISTS chat_mensagens (
    id INTEGER PRIMARY KEY AUTOINCREMENT, conversa_id INTEGER NOT NULL, autor_id INTEGER,  -- NULL = Morgana
    texto TEXT, resposta_a INTEGER, arquivo_nome TEXT, arquivo_tipo TEXT, arquivo_caminho TEXT,
    uid_cliente TEXT, criada_em TEXT DEFAULT (datetime('now')), UNIQUE (conversa_id, uid_cliente)
);
CREATE INDEX IF NOT EXISTS ix_chat_msg_conv ON chat_mensagens (conversa_id, id);
CREATE TABLE IF NOT EXISTS chat_analises (
    conversa_id INTEGER PRIMARY KEY, ate_msg_id INTEGER NOT NULL DEFAULT 0, feita_em TEXT, achou INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS chat_avisos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, conversa_id INTEGER NOT NULL, chave TEXT NOT NULL, msg_id INTEGER,
    estado TEXT NOT NULL DEFAULT 'aberto', resolvido_msg INTEGER, criado_em TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS chat_presenca (usuario_id INTEGER PRIMARY KEY, visto_em TEXT);
"""
EXT_OK = {"png", "jpg", "jpeg", "gif", "webp", "pdf", "txt", "csv", "xlsx", "xls", "docx", "doc", "mp4", "mp3", "ogg", "m4a"}
LIMITE_ARQ = 6 * 1024 * 1024
ONLINE_SEG = 90


def agora():
    return (dt.datetime.utcnow() - dt.timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")


def garantir(db):
    db.executescript(TABELAS)


# ---------- regras da Morgana (locais, sem custo) ----------
RE_RESOLVIDO = re.compile(r"\b(resolvid[oa]s?|j[aá] (resolvi|resolveu|enviei|liguei|paguei|retornei|respondi|fiz|foi feito|foi resolvido)|tudo certo|pronto,? (resolvi|feito)|feito)\b", re.I)
NUM = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "três": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7}
RE_OS = re.compile(r"\b(?:os|so|asc|ordem)\s*(?:n[ºo.]?\s*)?#?\s*(\d[\d.]{4,12})\b", re.I)


def _valores(txt):
    out = []
    for m in re.finditer(r"R\$\s*([\d.]+(?:,\d{1,2})?)", txt):
        try:
            out.append(float(m.group(1).replace(".", "").replace(",", ".")))
        except ValueError:
            pass
    return out


def _brl(v):
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _regra_pago(msgs, db):
    for m in msgs:
        if re.search(r"(considerar|dar|marcar|tratar)[^.!?]{0,25}\b(como )?(pago|quitado)\b|\bj[aá] (est[aá]|foi) (pago|quitado)\b", m["texto"] or "", re.I):
            return m, ("Uma observação: antes de considerar o pagamento concluído, confirme se o depósito foi realmente feito e se está registrado no sistema. "
                       "(Hipótese minha: não vi essa confirmação na conversa.)")


def _regra_lucro_aporte(msgs, db):
    lucro = next((m for m in msgs if re.search(r"\blucro\b", m["texto"] or "", re.I) and _valores(m["texto"] or "")), None)
    custo = next((m for m in msgs if lucro and m["id"] > lucro["id"] and re.search(r"aport|pe[cç]as? (n[aã]o|sem)|custos? (de )?pe[cç]as?|pendente", m["texto"] or "", re.I)), None)
    if lucro and custo:
        return custo, ("Atenção! É importante diferenciar o lucro líquido dos aportes realizados. Se ainda há custos de peças sem aporte, eles precisam entrar na análise "
                       "do resultado disponível: lucro real = lucro líquido + custo das peças − aportes. Veja a tela Fechamento > Resumo Geral. (Eu não vi os números do fechamento aqui, é uma orientação de método.)")


def _regra_valores_diferentes(msgs, db):
    por = {}
    for m in msgs:
        t = m["texto"] or ""
        if re.search(r"\blucro\b|\btotal\b|\bfaturamento\b|\bcusto\b", t, re.I):
            for v in _valores(t):
                por.setdefault(m["autor_id"], []).append((v, m))
    autores = [a for a in por if a is not None]
    if len(autores) >= 2:
        a, b = por[autores[0]][-1], por[autores[1]][-1]
        if a[0] > 0 and b[0] > 0 and abs(a[0] - b[0]) / max(a[0], b[0]) > 0.05:
            return b[1], (f"Percebi dois valores diferentes na conversa ({_brl(a[0])} e {_brl(b[0])}). Vale confirmar qual está certo antes de seguir "
                          "(eu não sei qual é o correto; confirmem no fechamento).")


def _regra_cliente_espera(msgs, db):
    for m in msgs:
        t = (m["texto"] or "").lower()
        mm = re.search(r"(cliente|consumidor)[^.!?]{0,50}(espera|aguarda)[^.!?]{0,30}?(\d+|um|uma|dois|duas|tr[eê]s|quatro|cinco|seis|sete)\s*dias?", t)
        if mm:
            n = NUM.get(mm.group(3), None) or (int(mm.group(3)) if mm.group(3).isdigit() else 0)
            if n >= 2:
                return m, ("Identifiquei uma possível pendência no atendimento (cliente esperando há cerca de %d dias). "
                           "Recomendo retornar ao cliente hoje e registrar o contato na OS. Nos informativos da Samsung, orçamento sem resposta passa a ser anormalidade depois de 5 dias." % n)


def _regra_orcamento_7dias(msgs, db):
    for m in msgs:
        if re.search(r"or[cç]amento", m["texto"] or "", re.I) and re.search(r"\b(7|sete)\s*dias\b", m["texto"] or "", re.I):
            return m, ("Sobre o prazo do orçamento: pelos informativos da Samsung (Guia do STCM) a resposta do cliente deve vir em até 5 dias. "
                       "Hoje o painel usa 7 dias para o OW. Isso está nas minhas sugestões para você decidir; até lá, o que vale no painel são os 7 dias.")


def _regra_peca(msgs, db):
    for m in msgs:
        if re.search(r"pe[cç]a[^.!?]{0,30}(n[aã]o chegou|atrasad|faltando|sem previs)|(falta|faltando|sem) pe[cç]a", m["texto"] or "", re.I):
            return m, ("Sobre a peça: confira em Peças pendentes (GSPN) se o pedido existe e qual é a previsão. "
                       "Se passou de 3 dias do prazo, vale abrir o Q&A de peças (Service Parts) no GSPN.")


REGRAS = [("pago", _regra_pago), ("lucro_aporte", _regra_lucro_aporte), ("valores_diferentes", _regra_valores_diferentes),
          ("cliente_espera", _regra_cliente_espera), ("orcamento_7dias", _regra_orcamento_7dias), ("peca", _regra_peca)]


def _dados_da_os(msgs, db):
    """Confere no painel as OS citadas. Só fatos que existem."""
    for m in reversed(msgs):
        for num in RE_OS.findall(m["texto"] or ""):
            n = num.replace(".", "")
            try:
                r = db.execute("SELECT so_nro, asc_job, cliente, status, motivo, app_data FROM gspn_os WHERE ativa=1 AND (so_nro=? OR replace(asc_job,'.','')=?)", (n, n)).fetchone()
            except Exception:
                r = None
            if r:
                return m, (f"Conferi no painel a OS {num}: status {r['status'] or '—'}, motivo {r['motivo'] or '—'}"
                           + (f", prazo do atendimento {r['app_data'][:10]}" if r["app_data"] else "") + ". (Dado do GSPN lido na última atualização.)"), "os_" + n
    return None


RE_PEDE_DOC = re.compile(r"(algu[eé]m (tem|sabe|viu)|\btem (o|a|um|uma)\b|onde (est[aá]|fica|acho|encontro)|cad[eê]|preciso d[oa]|procurando|qual (o|a|[eé] o|[eé] a)|manda(r)? (o|a))[^.!?]{0,30}\b(it|esi|manual|guia|informativo|documento)\b", re.I)
RE_NOME_DOC = re.compile(r"\b(?:it|esi|manual|guia|informativo|documento)\s+(?:d[eoa]s?\s+)?([\w\-./]{2,40})", re.I)


def _norm(t):
    import unicodedata
    return unicodedata.normalize("NFKD", (t or "").lower()).encode("ascii", "ignore").decode()


def _dado_documento(msgs, db):
    """Alguém procura um IT/ESI/manual: confere na Biblioteca da Morgana (só fatos que existem)."""
    for m in reversed(msgs):
        t = m["texto"] or ""
        if not RE_PEDE_DOC.search(t):
            continue
        mm = RE_NOME_DOC.search(t)
        kw = _norm(mm.group(1)) if mm else ""
        if len(kw) < 3 or kw in ("que", "para", "com", "uma", "isso", "esse", "essa", "aqui"):
            continue
        try:
            docs = db.execute("SELECT tipo, codigo, versao, titulo, resumo, texto FROM bib_docs WHERE ativo=1").fetchall()
        except Exception:
            return None
        achados = [d for d in docs if kw in _norm(f"{d['tipo']} {d['codigo']} {d['titulo']}") or kw in _norm((d["texto"] or "")[:3000])]
        achados.sort(key=lambda d: 0 if kw in _norm(f"{d['codigo']} {d['titulo']}") else 1)
        if achados:
            d = achados[0]
            resumo = (d["resumo"] or "").strip().replace("\n", " ")[:260]
            extra = f" Resumo: {resumo}" if resumo else ""
            return m, (f"Tenho sim! Na Biblioteca está {d['tipo']} {d['codigo']}" + (f" (versão {d['versao']})" if d["versao"] else "") + f" — {d['titulo'] or 'sem título'}."
                       f"{extra} Para ler, abra Morgana > Biblioteca; para tirar dúvida do conteúdo, pergunte aqui com @Morgana."), "doc_" + kw
        return m, (f"Procurei na Biblioteca por “{mm.group(1)}” e não achei nenhum documento com esse nome ou código. "
                   "Se você tem o arquivo, anexe em Morgana > Biblioteca que eu passo a conhecer."), "doc_" + kw
    return None


def analisar(db, conversa_id):
    """Olha só o que chegou depois da última análise; agrupa as mensagens; no máximo 1 aviso por assunto. Devolve id do aviso ou None."""
    conv = db.execute("SELECT morgana FROM chat_conversas WHERE id=?", (conversa_id,)).fetchone()
    if not conv or not conv["morgana"]:
        return None
    an = db.execute("SELECT ate_msg_id FROM chat_analises WHERE conversa_id=?", (conversa_id,)).fetchone()
    ate = an["ate_msg_id"] if an else 0
    ultimo = db.execute("SELECT COALESCE(MAX(id),0) FROM chat_mensagens WHERE conversa_id=? AND autor_id IS NOT NULL", (conversa_id,)).fetchone()[0]
    if ultimo <= ate:
        return None
    msgs = [dict(r) for r in db.execute("SELECT id, autor_id, texto, resposta_a FROM chat_mensagens WHERE conversa_id=? AND autor_id IS NOT NULL ORDER BY id DESC LIMIT 30", (conversa_id,)).fetchall()][::-1]
    novas = [m for m in msgs if m["id"] > ate]
    # 1) reconhece o que foi resolvido
    for av in db.execute("SELECT * FROM chat_avisos WHERE conversa_id=? AND estado='aberto'", (conversa_id,)).fetchall():
        if any(m["id"] > av["msg_id"] and RE_RESOLVIDO.search(m["texto"] or "") for m in novas):
            db.execute("UPDATE chat_avisos SET estado='resolvido', resolvido_msg=? WHERE id=?", (ultimo, av["id"]))
    achou = None
    candidatos = []
    for chave, fn in REGRAS:
        try:
            r = fn(novas if chave in ("pago", "cliente_espera", "orcamento_7dias", "peca") else msgs, db)
        except Exception:
            r = None
        if r:
            candidatos.append((chave, r[0], r[1]))
    for f in (_dados_da_os, _dado_documento):
        try:
            d = f(novas, db)
        except Exception:
            d = None
        if d:
            candidatos.append((d[2], d[0], d[1]))
    for chave, gatilho, texto in candidatos:
        ja = db.execute("SELECT id, estado, resolvido_msg FROM chat_avisos WHERE conversa_id=? AND chave=? ORDER BY id DESC LIMIT 1", (conversa_id, chave)).fetchone()
        if ja and (ja["estado"] == "aberto" or gatilho["id"] <= (ja["resolvido_msg"] or 0)):
            continue   # já avisei sobre isso e não houve fato novo
        cur = db.execute("INSERT INTO chat_mensagens (conversa_id, autor_id, texto, resposta_a, uid_cliente) VALUES (?,NULL,?,?,?)",
                         (conversa_id, texto, gatilho["id"], "morgana-" + _uuid.uuid4().hex[:12]))
        db.execute("INSERT INTO chat_avisos (conversa_id, chave, msg_id) VALUES (?,?,?)", (conversa_id, chave, cur.lastrowid))
        achou = cur.lastrowid
        break   # um aviso por rodada: não interrompe demais
    db.execute("INSERT INTO chat_analises (conversa_id, ate_msg_id, feita_em, achou) VALUES (?,?,?,?) "
               "ON CONFLICT(conversa_id) DO UPDATE SET ate_msg_id=excluded.ate_msg_id, feita_em=excluded.feita_em, achou=excluded.achou",
               (conversa_id, ultimo, agora(), 1 if achou else 0))
    return achou


def mensagem_da_morgana(db, uid, texto):
    """Morgana fala direto com uma pessoa (conversa própria 'Morgana'). Devolve o id da mensagem."""
    garantir(db)
    chave = f"morgana-{uid}"
    c = db.execute("SELECT id FROM chat_conversas WHERE chave_direta=?", (chave,)).fetchone()
    if c:
        cid = c["id"]
    else:
        cid = db.execute("INSERT INTO chat_conversas (tipo, nome, chave_direta, morgana) VALUES ('morgana','Morgana',?,1)", (chave,)).lastrowid
        db.execute("INSERT OR IGNORE INTO chat_membros (conversa_id, usuario_id) VALUES (?,?)", (cid, uid))
    return db.execute("INSERT INTO chat_mensagens (conversa_id, autor_id, texto, uid_cliente) VALUES (?,NULL,?,?)", (cid, texto, "morgana-" + _uuid.uuid4().hex[:12])).lastrowid


def _chamou_morgana(texto):
    return bool(re.search(r"(^|\s)@?morgana\b", texto or "", re.I))


# ---------- rotas ----------
def registrar(app, get_db, requer_auth, rows_to_list, pasta_arquivos, responder_morgana=None):
    os.makedirs(pasta_arquivos, exist_ok=True)

    def _db():
        db = get_db()
        garantir(db)
        return db

    def _sou_membro(db, cid):
        return db.execute("SELECT 1 FROM chat_membros WHERE conversa_id=? AND usuario_id=?", (cid, g.usuario_id)).fetchone() is not None

    def _presenca(db):
        db.execute("INSERT INTO chat_presenca (usuario_id, visto_em) VALUES (?,?) ON CONFLICT(usuario_id) DO UPDATE SET visto_em=excluded.visto_em", (g.usuario_id, agora()))

    def _online(visto):
        if not visto:
            return False
        try:
            return (dt.datetime.strptime(agora(), "%Y-%m-%d %H:%M:%S") - dt.datetime.strptime(visto, "%Y-%m-%d %H:%M:%S")).total_seconds() < ONLINE_SEG
        except Exception:
            return False

    def _msg_json(db, r):
        d = dict(r)
        d.pop("arquivo_caminho", None)
        d["morgana"] = r["autor_id"] is None
        d["tem_arquivo"] = bool(r["arquivo_nome"])
        return d

    @app.route("/api/chat/usuarios", methods=["GET"])
    @requer_auth()
    def chat_usuarios():
        db = _db(); _presenca(db); db.commit()
        rows = db.execute("SELECT u.id, u.nome, p.nome AS setor, cp.visto_em FROM usuarios u LEFT JOIN perfis p ON p.id=u.perfil_id "
                          "LEFT JOIN chat_presenca cp ON cp.usuario_id=u.id WHERE u.ativo=1 AND u.id<>? ORDER BY u.nome", (g.usuario_id,)).fetchall()
        return jsonify({"usuarios": [{"id": r["id"], "nome": r["nome"], "setor": r["setor"], "online": _online(r["visto_em"])} for r in rows]})

    @app.route("/api/chat/conversas", methods=["GET"])
    @requer_auth()
    def chat_conversas():
        db = _db(); _presenca(db); db.commit()
        out = []
        for c in db.execute("SELECT c.* FROM chat_conversas c JOIN chat_membros m ON m.conversa_id=c.id WHERE m.usuario_id=?", (g.usuario_id,)).fetchall():
            membros = db.execute("SELECT u.id, u.nome, cp.visto_em FROM chat_membros m JOIN usuarios u ON u.id=m.usuario_id "
                                 "LEFT JOIN chat_presenca cp ON cp.usuario_id=u.id WHERE m.conversa_id=?", (c["id"],)).fetchall()
            eu = db.execute("SELECT lida_ate FROM chat_membros WHERE conversa_id=? AND usuario_id=?", (c["id"], g.usuario_id)).fetchone()
            nao = db.execute("SELECT COUNT(*) FROM chat_mensagens WHERE conversa_id=? AND id>? AND COALESCE(autor_id,0)<>?", (c["id"], eu["lida_ate"], g.usuario_id)).fetchone()[0]
            ult = db.execute("SELECT texto, arquivo_nome, autor_id, criada_em, id FROM chat_mensagens WHERE conversa_id=? ORDER BY id DESC LIMIT 1", (c["id"],)).fetchone()
            nome = c["nome"]
            outro = None
            if c["tipo"] == "morgana":
                nome = "Morgana"
            if c["tipo"] == "direta":
                outro = next((m for m in membros if m["id"] != g.usuario_id), None)
                nome = outro["nome"] if outro else "Conversa"
            out.append({"id": c["id"], "tipo": c["tipo"], "nome": nome, "morgana": bool(c["morgana"]), "nao_lidas": nao,
                        "online": bool(outro and _online(outro["visto_em"])) if outro else None,
                        "membros": [{"id": m["id"], "nome": m["nome"], "online": _online(m["visto_em"])} for m in membros],
                        "ultima": ({"texto": ult["texto"] or ("📎 " + (ult["arquivo_nome"] or "")), "em": ult["criada_em"], "morgana": ult["autor_id"] is None, "id": ult["id"]} if ult else None)})
        out.sort(key=lambda x: (x["ultima"] or {}).get("id", 0), reverse=True)
        return jsonify({"conversas": out, "nao_lidas": sum(x["nao_lidas"] for x in out)})

    @app.route("/api/chat/conversas", methods=["POST"])
    @requer_auth()
    def chat_criar():
        b = request.get_json() or {}
        db = _db()
        ids = sorted({int(x) for x in (b.get("membros") or []) if str(x).isdigit() and int(x) != g.usuario_id})
        if not ids:
            return jsonify({"erro": "Escolha pelo menos uma pessoa."}), 400
        validos = [r["id"] for r in db.execute("SELECT id FROM usuarios WHERE ativo=1 AND id IN (%s)" % ",".join("?" * len(ids)), ids).fetchall()]
        if len(validos) != len(ids):
            return jsonify({"erro": "Pessoa não encontrada."}), 400
        if len(ids) == 1 and b.get("tipo") != "grupo":
            chave = "-".join(str(x) for x in sorted([g.usuario_id, ids[0]]))
            ex = db.execute("SELECT id FROM chat_conversas WHERE chave_direta=?", (chave,)).fetchone()
            if ex:
                return jsonify({"id": ex["id"], "existente": True})
            cur = db.execute("INSERT INTO chat_conversas (tipo, criada_por, chave_direta) VALUES ('direta',?,?)", (g.usuario_id, chave))
        else:
            nome = (b.get("nome") or "").strip()[:60]
            if not nome:
                return jsonify({"erro": "Dê um nome ao grupo."}), 400
            cur = db.execute("INSERT INTO chat_conversas (tipo, nome, criada_por) VALUES ('grupo',?,?)", (nome, g.usuario_id))
        cid = cur.lastrowid
        for u in [g.usuario_id] + ids:
            db.execute("INSERT OR IGNORE INTO chat_membros (conversa_id, usuario_id) VALUES (?,?)", (cid, u))
        db.commit()
        return jsonify({"id": cid, "existente": False})

    @app.route("/api/chat/conversas/<int:cid>/mensagens", methods=["GET"])
    @requer_auth()
    def chat_msgs(cid):
        db = _db()
        if not _sou_membro(db, cid):
            return jsonify({"erro": "Conversa não encontrada"}), 404
        _presenca(db)
        depois = request.args.get("depois", type=int) or 0
        antes = request.args.get("antes", type=int)
        if antes:
            rows = db.execute("SELECT * FROM (SELECT m.*, u.nome AS autor_nome FROM chat_mensagens m LEFT JOIN usuarios u ON u.id=m.autor_id WHERE conversa_id=? AND m.id<? ORDER BY m.id DESC LIMIT 50) ORDER BY id", (cid, antes)).fetchall()
        elif depois:
            rows = db.execute("SELECT m.*, u.nome AS autor_nome FROM chat_mensagens m LEFT JOIN usuarios u ON u.id=m.autor_id WHERE conversa_id=? AND m.id>? ORDER BY m.id", (cid, depois)).fetchall()
        else:
            rows = db.execute("SELECT * FROM (SELECT m.*, u.nome AS autor_nome FROM chat_mensagens m LEFT JOIN usuarios u ON u.id=m.autor_id WHERE conversa_id=? ORDER BY m.id DESC LIMIT 60) ORDER BY id", (cid,)).fetchall()
        msgs = [_msg_json(db, r) for r in rows]
        for m in msgs:
            if m["resposta_a"]:
                o = db.execute("SELECT m.texto, m.arquivo_nome, u.nome FROM chat_mensagens m LEFT JOIN usuarios u ON u.id=m.autor_id WHERE m.id=? AND m.conversa_id=?", (m["resposta_a"], cid)).fetchone()
                m["resposta"] = {"nome": (o["nome"] or "Morgana") if o else "", "texto": ((o["texto"] or ("📎 " + (o["arquivo_nome"] or ""))) if o else "")[:140]} if o else None
        if msgs:
            top = max(m["id"] for m in msgs)
            db.execute("UPDATE chat_membros SET lida_ate=MAX(lida_ate,?) WHERE conversa_id=? AND usuario_id=?", (top, cid, g.usuario_id))
        db.commit()
        c = db.execute("SELECT morgana FROM chat_conversas WHERE id=?", (cid,)).fetchone()
        return jsonify({"mensagens": msgs, "morgana_acompanha": bool(c["morgana"]), "eu": g.usuario_id})

    def _grava(db, cid, texto, resposta_a, uid_cliente, arq=None):
        resposta_a = resposta_a if resposta_a and db.execute("SELECT 1 FROM chat_mensagens WHERE id=? AND conversa_id=?", (resposta_a, cid)).fetchone() else None
        try:
            cur = db.execute("INSERT INTO chat_mensagens (conversa_id, autor_id, texto, resposta_a, arquivo_nome, arquivo_tipo, arquivo_caminho, uid_cliente) VALUES (?,?,?,?,?,?,?,?)",
                             (cid, g.usuario_id, texto, resposta_a, *(arq or (None, None, None)), uid_cliente or _uuid.uuid4().hex))
        except Exception:   # mesma mensagem reenviada (duplicidade): devolve a que já existe
            ex = db.execute("SELECT id FROM chat_mensagens WHERE conversa_id=? AND uid_cliente=?", (cid, uid_cliente)).fetchone()
            return ex["id"] if ex else None
        mid = cur.lastrowid
        db.execute("UPDATE chat_membros SET lida_ate=MAX(lida_ate,?) WHERE conversa_id=? AND usuario_id=?", (mid, cid, g.usuario_id))
        return mid

    @app.route("/api/chat/conversas/<int:cid>/mensagens", methods=["POST"])
    @requer_auth()
    def chat_enviar(cid):
        db = _db()
        if not _sou_membro(db, cid):
            return jsonify({"erro": "Conversa não encontrada"}), 404
        b = request.get_json() or {}
        texto = (b.get("texto") or "").strip()
        if not texto:
            return jsonify({"erro": "Escreva uma mensagem."}), 400
        mid = _grava(db, cid, texto[:4000], b.get("resposta_a"), (b.get("uid") or "")[:40] or None)
        _presenca(db)
        aviso = None
        try:
            c = db.execute("SELECT morgana, tipo FROM chat_conversas WHERE id=?", (cid,)).fetchone()
            if responder_morgana and (c["tipo"] == "morgana" or (c["morgana"] and _chamou_morgana(texto))):
                resp = responder_morgana(db, texto, cid)
                if not resp and c["tipo"] == "morgana":
                    resp = "Essa eu não soube responder. Tente de outro jeito, por exemplo: minhas OS, quais OS vencem hoje, ou pergunte de um informativo da Samsung."
                if resp:
                    cur = db.execute("INSERT INTO chat_mensagens (conversa_id, autor_id, texto, resposta_a, uid_cliente) VALUES (?,NULL,?,?,?)", (cid, resp, mid, "morgana-" + _uuid.uuid4().hex[:12]))
                    aviso = cur.lastrowid
            if not aviso and c["tipo"] != "morgana":
                aviso = analisar(db, cid)
        except Exception:
            aviso = None
        db.commit()
        return jsonify({"ok": True, "id": mid, "morgana": bool(aviso)})

    @app.route("/api/chat/conversas/<int:cid>/arquivo", methods=["POST"])
    @requer_auth()
    def chat_arquivo(cid):
        db = _db()
        if not _sou_membro(db, cid):
            return jsonify({"erro": "Conversa não encontrada"}), 404
        f = request.files.get("arquivo")
        if not f or not f.filename:
            return jsonify({"erro": "Escolha um arquivo."}), 400
        nome = os.path.basename(f.filename)[:120]
        ext = nome.rsplit(".", 1)[-1].lower() if "." in nome else ""
        if ext not in EXT_OK:
            return jsonify({"erro": "Tipo de arquivo não permitido."}), 400
        dados = f.read(LIMITE_ARQ + 1)
        if len(dados) > LIMITE_ARQ:
            return jsonify({"erro": "Arquivo grande demais (máximo 6 MB)."}), 400
        guardado = f"{cid}_{_uuid.uuid4().hex}.{ext}"
        with open(os.path.join(pasta_arquivos, guardado), "wb") as fh:
            fh.write(dados)
        tipo = "imagem" if ext in ("png", "jpg", "jpeg", "gif", "webp") else "arquivo"
        mid = _grava(db, cid, (request.form.get("texto") or "").strip()[:4000] or None, request.form.get("resposta_a", type=int), request.form.get("uid"), (nome, tipo, guardado))
        _presenca(db); db.commit()
        return jsonify({"ok": True, "id": mid})

    @app.route("/api/chat/arquivo/<int:mid>", methods=["GET"])
    @requer_auth()
    def chat_baixar(mid):
        db = _db()
        m = db.execute("SELECT * FROM chat_mensagens WHERE id=?", (mid,)).fetchone()
        if not m or not m["arquivo_caminho"] or not _sou_membro(db, m["conversa_id"]):
            return jsonify({"erro": "Arquivo não encontrado"}), 404
        caminho = os.path.join(pasta_arquivos, os.path.basename(m["arquivo_caminho"]))
        if not os.path.exists(caminho):
            return jsonify({"erro": "Arquivo não encontrado"}), 404
        return send_file(caminho, as_attachment=m["arquivo_tipo"] != "imagem", download_name=m["arquivo_nome"])

    @app.route("/api/chat/conversas/<int:cid>/morgana", methods=["POST"])
    @requer_auth()
    def chat_morgana_liga(cid):
        db = _db()
        c = db.execute("SELECT * FROM chat_conversas WHERE id=?", (cid,)).fetchone()
        if not c or not _sou_membro(db, cid):
            return jsonify({"erro": "Conversa não encontrada"}), 404
        if c["tipo"] == "grupo" and c["criada_por"] != g.usuario_id and g.perfil != "admin":
            return jsonify({"erro": "Só quem criou o grupo muda isso."}), 403
        ligar = 1 if (request.get_json() or {}).get("ligar") else 0
        db.execute("UPDATE chat_conversas SET morgana=? WHERE id=?", (ligar, cid))
        txt = "A Morgana passou a acompanhar esta conversa." if ligar else "A Morgana deixou de acompanhar esta conversa."
        db.execute("INSERT INTO chat_mensagens (conversa_id, autor_id, texto, uid_cliente) VALUES (?,NULL,?,?)", (cid, txt, "morgana-" + _uuid.uuid4().hex[:12]))
        db.commit()
        return jsonify({"ok": True, "morgana": bool(ligar)})

    @app.route("/api/chat/novas", methods=["GET"])
    @requer_auth()
    def chat_novas():
        db = _db(); _presenca(db); db.commit()
        n = db.execute("""SELECT COUNT(*) FROM chat_mensagens x JOIN chat_membros m ON m.conversa_id=x.conversa_id AND m.usuario_id=?
                          WHERE x.id>m.lida_ate AND COALESCE(x.autor_id,0)<>?""", (g.usuario_id, g.usuario_id)).fetchone()[0]
        ult = db.execute("""SELECT x.id, x.texto, x.conversa_id, COALESCE(u.nome,'Morgana') AS nome FROM chat_mensagens x JOIN chat_membros m ON m.conversa_id=x.conversa_id AND m.usuario_id=?
                            LEFT JOIN usuarios u ON u.id=x.autor_id WHERE x.id>m.lida_ate AND COALESCE(x.autor_id,0)<>? ORDER BY x.id DESC LIMIT 1""", (g.usuario_id, g.usuario_id)).fetchone()
        # leituras do coletor da Morgana (selo "GSPN lido às…" do painel): a última de cada rotina; sem coletor, vai vazio
        col = []
        try:
            col = [dict(r) for r in db.execute("""SELECT id, COALESCE(tipo,'os') AS tipo, em, n, erro FROM coletor_leituras
                                                  WHERE id IN (SELECT MAX(id) FROM coletor_leituras GROUP BY COALESCE(tipo,'os'))""").fetchall()]
        except Exception:
            pass
        return jsonify({"coletor": col, "nao_lidas": n, "ultima": ({"id": ult["id"], "conversa_id": ult["conversa_id"], "nome": ult["nome"], "texto": (ult["texto"] or "📎 arquivo")[:90]} if ult else None)})
