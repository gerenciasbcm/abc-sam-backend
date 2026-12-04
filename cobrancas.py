"""Radar de cobranças da Samsung: a Morgana aprende com o que a Samsung cobra no grupo do WhatsApp e avisa ANTES da próxima cobrança.

- Aprende: o gerente anexa a conversa exportada do grupo (zip ou txt). Ela guarda só o que importa: número da OS, dia e tipo da cobrança.
  Nenhum nome, telefone ou texto de cliente é guardado.
- Previne: o vigia (inteligencia.py) chama detectar() a cada rodada e abre achados na página Inteligência (a mesma tela dos outros alertas):
  OS já cobradas várias vezes que continuam abertas, reparo completo perto de virar cobrança e agendamento com data vencida.
- Estuda os ITs: cada documento novo na Biblioteca é lido atrás de prazos e obrigações; o que achar vira PROPOSTA para o gerente aprovar.
- Só lê e sugere. Nada é alterado no GSPN, no SSAM nem em OS.
"""
import datetime as dt
import hashlib
import io
import json
import re
import zipfile

TABELAS = """
CREATE TABLE IF NOT EXISTS cob_eventos (
    id INTEGER PRIMARY KEY AUTOINCREMENT, so_nro TEXT NOT NULL, dia TEXT NOT NULL, categoria TEXT NOT NULL, codigo TEXT,
    UNIQUE (so_nro, dia, categoria));
CREATE INDEX IF NOT EXISTS ix_cob_so ON cob_eventos (so_nro);
CREATE TABLE IF NOT EXISTS cob_importacoes (id INTEGER PRIMARY KEY AUTOINCREMENT, em TEXT, mensagens INTEGER, eventos_novos INTEGER, os INTEGER, por INTEGER);
"""

NOSSOS = ("Marlon Santos", "Fernanda São Bernardo Rh", "Lab ABCSAM")   # quem é da loja no grupo: o que eles escrevem não é cobrança

# categoria: (rótulo, expressão que reconhece a cobrança, o que a Samsung exige, como evitar)
CATEGORIAS = {
    "pecas_pedido": ("Pedido de peça parado ou reparo esperando peça", r"pedido|peças|\bLTP\b|ETD|PN alternativo|prioriz|ExLTP|FIFO",
                     "SO com pedido de peça pendente, cancelado, travado por crédito ou sem QnA ETD é cobrada. Quando a peça chega a Samsung quer o reparo priorizado, do mais antigo para o mais novo.",
                     "Subir o QnA ETD no mesmo dia do pedido e conferir se há PN alternativo. Pedido bloqueado por crédito precisa ser subido de novo. Pedido cancelado: subir o SAW TC (QnA antes se a peça for de baixo custo). Antecipar os pedidos antes do corte do armazém (14h30 nos dias de corte às 15h)."),
    "reparo_completo_entrega": ("Reparo completo sem entrega", r"Reparo Completo|\[1315\]|\[1034\]|retirada do aparelho",
                                "Produto pronto e não entregue vira cobrança: Domicílio depois de 2 dias e Balcão/CI depois de 7. Pede-se contato com o cliente e, para HHP, envio pelos Correios.",
                                "Avisar o cliente no dia em que o reparo fica pronto, registrar cada tentativa de contato e finalizar a OS como Produto Entregue no mesmo dia da retirada."),
    "descarte60": ("Descarte após 60 dias em reparo completo", r"60 dias|descarte",
                   "CI em Reparo Completo há mais de 60 dias segue o procedimento de descarte e a OS é finalizada (ESI de descarte de produto abandonado, com carta registrada pelo Q&A Field Operation).",
                   "Fazer o último contato antes dos 45 dias, registrar e abrir o fluxo de descarte aos 55. Não deixar chegar à cobrança de 60."),
    "agendamento": ("Agendamento atrasado ou sem atualização (In-Home)", r"\[1019\]|\[8293\]|\[8319\]|\[8951\]|agendamento|Ultimo agenda|visita programada",
                    "Data de agendamento que já passou precisa virar uma data futura; depois do contato com o cliente, o campo ASC Último agendamento deve ser atualizado.",
                    "Toda manhã olhar as OS In-Home com data vencida: reagendar e atualizar o campo, ou registrar por que o cliente não atendeu."),
    "reconhecimento": ("Reconhecimento atrasado ou OS que deveria ser declinada", r"\[8003\]|reconhecimento|declin",
                       "OS no status de reconhecimento por mais de 6 horas é cobrada. Linhas que a loja não atende (ou área de risco) não se reconhece: declina-se com SAW de declínio.",
                       "Reconhecer ou declinar no mesmo dia em que a OS chega e deixar a reason correta."),
    "reason": ("Reason desatualizada ou vazia", r"\breason\b",
               "Toda mudança de tratativa exige status e reason corretos. OS sem reason há 2 dias ou mais é cobrada.",
               "Atualizar a reason sempre que falar com o cliente ou receber retorno da Samsung."),
    "saw": ("SAW errado, em revisão ou faltando", r"\bSAW\b|TC ?1",
            "SAW de troca (TC) deve ser aberto assim que a Samsung orientar ou o pedido for cancelado. Em revisão, os motivos mais comuns: evidência de serial ilegível (AL6), motivo/submotivo errados (P07) e o número de confirmação do pedido fora do campo SAMSUNG REF NO (P17).",
            "Antes de enviar o SAW conferir: serial legível na foto, motivo e submotivo certos, número da confirmação do pedido no campo SAMSUNG REF NO e NF com a marca d'água quando for Care."),
    "acordo_voucher": ("Trade Up, voucher e acordo em andamento (SH/RH)", r"trade ?up|voucher|acordo|cupom|reembolso|\[8309\]|\[8902\]",
                       "Acordo de reembolso, troca ou Trade Up pede confirmação de que o aparelho defeituoso está em posse da loja (ou a data da coleta), se o cliente usou o voucher e a tratativa registrada.",
                       "Registrar na OS cada contato, a posse do aparelho antigo e o uso do voucher. Acordo concluído: finalizar como Produto Entregue."),
    "docs_cliente": ("Cliente sem responder (documentos, orçamento, confirmação)", r"documentos/informações|INSTALAÇÃO INICIAL|confirmação pelo consumidor|aprovação de orçamento|orçamento",
                     "Cliente que não envia documentos ou não responde o orçamento por mais de 1 dia (confirmação) ou 5 dias (orçamento) é cobrado da loja.",
                     "Cobrar o cliente por mais de um canal, registrar cada tentativa e, sem retorno, subir o cancelamento ou seguir o fluxo da Samsung."),
    "reparo_demorado": ("Reparo demorado (STCM)", r"em reparo ha|reparo há|STCM|capacidade produtiva|impeditivo|finalizem|encerrar hj|fechar hj",
                        "SO em reparo há mais de 1 dia (CI) pesa no STCM: a Samsung pergunta o impeditivo e pede para finalizar no dia.",
                        "Iniciar o reparo no dia em que a peça chega, seguindo a ordem das mais antigas, e avisar o impeditivo antes de ser perguntado."),
}
ORDEM = list(CATEGORIAS)
_SO = re.compile(r"\b(417\d{7})\b")
_COD = re.compile(r"\[(\d{4})\]")
_CAB = re.compile(r"^(\d\d)/(\d\d)/(\d{4}) \d\d:\d\d - ([^:]+): (.*)$", re.S)


def garantir(db):
    db.executescript(TABELAS)


def _classificar(txt):
    achadas = [c for c in ORDEM if re.search(CATEGORIAS[c][1], txt, re.I)]
    return achadas or ["outros"]


def ler_arquivo(nome, dados):
    """Aceita o .zip exportado do WhatsApp (usa o .txt de dentro) ou o próprio .txt."""
    if (nome or "").lower().endswith(".zip") or dados[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(dados)) as z:
            txts = [n for n in z.namelist() if n.lower().endswith(".txt")]
            if not txts:
                return None
            dados = z.read(txts[0])
    return dados.decode("utf-8", "replace")


def importar_texto(db, texto, usuario_id=None, nossos=NOSSOS):
    """Lê a conversa e guarda uma linha por (OS, dia, tipo). Repetir a importação não duplica."""
    garantir(db)
    partes = re.split(r"\n(?=\d\d/\d\d/\d{4} \d\d:\d\d - )", texto or "")
    msgs = novos = 0
    vistas = set()
    for p in partes:
        m = _CAB.match(p.strip("\ufeff"))
        if not m:
            continue
        d, mo, a, autor, corpo = m.groups()
        msgs += 1
        if autor.strip() in nossos or "arquivo anexado" in corpo[:60]:
            continue
        sos = set(_SO.findall(corpo))
        if not sos:
            continue
        cod = (_COD.search(corpo) or [None, None])[1]
        for cat in _classificar(corpo):
            for so in sos:
                vistas.add(so)
                cur = db.execute("INSERT OR IGNORE INTO cob_eventos (so_nro, dia, categoria, codigo) VALUES (?,?,?,?)", (so, f"{a}-{mo}-{d}", cat, cod))
                novos += cur.rowcount if cur.rowcount > 0 else 0
    db.execute("INSERT INTO cob_importacoes (em, mensagens, eventos_novos, os, por) VALUES (datetime('now','-3 hours'),?,?,?,?)", (msgs, novos, len(vistas), usuario_id))
    db.commit()
    return {"mensagens": msgs, "eventos_novos": novos, "os": len(vistas)}


def resumo(db, hoje=None):
    garantir(db)
    hoje = hoje or (dt.datetime.utcnow() - dt.timedelta(hours=3)).date()
    tot = db.execute("SELECT COUNT(DISTINCT so_nro) os, COUNT(*) ev, MIN(dia) de, MAX(dia) ate FROM cob_eventos").fetchone()
    if not tot or not tot["ev"]:
        return {"importado": False, "licoes": _licoes({})}
    por = {r["categoria"]: {"cobrancas": r["n"], "os": r["os"]} for r in db.execute("SELECT categoria, COUNT(*) n, COUNT(DISTINCT so_nro) os FROM cob_eventos GROUP BY categoria")}
    rep = {r["so_nro"]: r["n"] for r in db.execute("SELECT so_nro, COUNT(DISTINCT dia) n FROM cob_eventos GROUP BY so_nro")}
    dois = sum(1 for n in rep.values() if n >= 2); tres = sum(1 for n in rep.values() if n >= 3)
    ativas = {r["so_nro"] for r in db.execute("SELECT so_nro FROM gspn_os WHERE ativa=1")}
    abertas_rep = sorted(((so, n) for so, n in rep.items() if n >= 2 and so in ativas), key=lambda x: -x[1])
    lim = (hoje - dt.timedelta(days=30)).isoformat()
    ult30 = {r["categoria"]: r["n"] for r in db.execute("SELECT categoria, COUNT(*) n FROM cob_eventos WHERE dia >= ? GROUP BY categoria", (lim,))}
    return {"importado": True, "os_cobradas": tot["os"], "eventos": tot["ev"], "de": tot["de"], "ate": tot["ate"], "cobradas_2x": dois, "cobradas_3x": tres,
            "por_categoria": por, "ultimos_30_dias": ult30, "reincidentes_abertas": [{"so": s, "vezes": n} for s, n in abertas_rep[:12]],
            "total_reincidentes_abertas": len(abertas_rep), "licoes": _licoes(por)}


def _licoes(por):
    out = []
    for c in ORDEM:
        rot, _rx, regra, evitar = CATEGORIAS[c]
        out.append({"categoria": c, "titulo": rot, "regra": regra, "como_evitar": evitar, "cobrancas": (por.get(c) or {}).get("cobrancas", 0), "os": (por.get(c) or {}).get("os", 0)})
    return sorted(out, key=lambda x: -x["cobrancas"])


def _dias(desde, hoje):
    try:
        return (hoje - dt.date.fromisoformat((desde or "")[:10])).days
    except Exception:
        return None


def detectar(db, hoje, vistos, achado):
    """Chamado pelo vigia. `achado` é inteligencia._achado. Devolve quantos achados novos abriu."""
    garantir(db)
    novos = 0
    import sync_gspn
    # 1) OS já cobradas várias vezes que continuam abertas: é o que mais incomoda a Samsung
    rep = {r["so_nro"]: r["n"] for r in db.execute("SELECT so_nro, COUNT(DISTINCT dia) n FROM cob_eventos GROUP BY so_nro HAVING n >= 2")}
    if rep:
        ativas = db.execute("SELECT so_nro, status FROM gspn_os WHERE ativa=1").fetchall()
        lista = sorted(((r["so_nro"], rep[r["so_nro"]], r["status"]) for r in ativas if r["so_nro"] in rep), key=lambda x: -x[1])
        if lista:
            novos += achado(db, vistos, "cob_reincidentes", "cobranca", "grave" if any(n >= 3 for _, n, _ in lista) else "atencao",
                            f"{len(lista)} OS já foram cobradas pela Samsung mais de uma vez e continuam abertas",
                            "A mesma OS cobrada de novo pesa mais que uma cobrança nova: mostra à Samsung que a tratativa não evoluiu.",
                            "Resolver estas primeiro: ver o que a Samsung pediu da última vez, fazer e registrar na OS. Se depender de cliente ou peça, deixar a reason certa e a tentativa registrada.",
                            {"os": [f"{so} ({n}x, {st})" for so, n, st in lista[:8]], "total": len(lista)}, "alta: histórico do grupo da Samsung importado", "grupo do WhatsApp x OS abertas", n=len(lista))
    # 2) reparo completo perto de virar cobrança (Domicílio: mais de 2 dias; demais: mais de 7)
    try:
        rel = sync_gspn.relogio(db)
    except Exception:
        rel = {}
    quase, agend = [], []
    for r in db.execute("SELECT so_nro, status, tipo_servico, app_data FROM gspn_os WHERE ativa=1").fetchall():
        st = (r["status"] or "").lower(); ih = (r["tipo_servico"] or "") == "Em Domicílio"
        if "reparo completo" in st:
            d = _dias((rel.get(r["so_nro"]) or {}).get("desde"), hoje)
            if d is not None and ((ih and 1 <= d <= 2) or (not ih and 5 <= d <= 7)):
                quase.append(f"{r['so_nro']} ({d} dia(s) pronto, {'In-Home' if ih else 'Balcão/CI'})")
        elif ih and r["app_data"] and ("pendente" in st or "agend" in st or "técnico" in st or "tecnico" in st):
            try:
                if dt.date.fromisoformat(r["app_data"][:10]) < hoje:
                    agend.append(f"{r['so_nro']} (data {r['app_data'][8:10]}/{r['app_data'][5:7]})")
            except Exception:
                pass
    if quase:
        novos += achado(db, vistos, "cob_quase_entrega", "cobranca", "atencao", f"{len(quase)} OS com reparo completo vão virar cobrança da Samsung se não forem entregues",
                        "A Samsung cobra reparo completo sem entrega: depois de 2 dias no In-Home e de 7 nas demais. Estas estão a um passo disso.",
                        "Ligar para o cliente hoje, registrar o contato e finalizar como Produto Entregue assim que retirar.",
                        {"os": quase[:8], "total": len(quase)}, "média: conto os dias desde a leitura do GSPN em que a OS ficou neste status", "relógio por status do painel", n=len(quase))
    if agend:
        novos += achado(db, vistos, "cob_agendamento", "cobranca", "atencao", f"{len(agend)} OS In-Home estão com a data de agendamento vencida",
                        "A Samsung cobra (código 1019) quando a data de agendamento passa e ninguém atualiza para uma data futura.",
                        "Falar com o cliente, reagendar e atualizar o campo ASC Último agendamento no GSPN, ou registrar por que não foi possível.",
                        {"os": agend[:8], "total": len(agend)}, "média: uso a data prevista que o GSPN envia", "GSPN x data de hoje", n=len(agend))
    return novos


# ── O que a Morgana sabe responder sobre cobranças (entra na base de conhecimento dela) ──
_FRASES = {
    "pecas_pedido": ["pedido de peca", "peca pendente", "ltp com pedido", "qna etd"],
    "reparo_completo_entrega": ["reparo completo sem entrega", "produto pronto nao entregue", "demora na entrega do produto", "cobranca 1315", "cobranca 1034"],
    "descarte60": ["descarte de 60 dias", "reparo completo mais de 60 dias", "produto abandonado", "descartar aparelho"],
    "agendamento": ["agendamento atrasado", "data de agendamento vencida", "cobranca 1019", "asc ultimo agendamento"],
    "reconhecimento": ["reconhecimento atrasado", "reconhecer a os", "cobranca 8003", "declinar a os"],
    "reason": ["reason desatualizada", "os sem reason", "atualizar a reason"],
    "saw": ["saw em revisando", "saw tc", "saw de troca", "saw rejeitado"],
    "acordo_voucher": ["trade up", "voucher", "acordo em andamento", "cobranca 8309", "cobranca 8902"],
    "docs_cliente": ["cliente nao responde", "orcamento sem resposta", "cliente nao envia documentos", "cobranca 8243"],
    "reparo_demorado": ["reparo demorado", "stcm", "os em reparo ha mais de um dia"],
}
BASE_COBRANCAS = []
for _c, _fr in _FRASES.items():
    _rot, _rx, _regra, _evitar = CATEGORIAS[_c]
    _q = [f"como evitar cobranca da samsung de {f}" for f in _fr] + [f"por que a samsung cobra {f}" for f in _fr] + list(_fr)
    BASE_COBRANCAS.append((_q, f"{_rot}. O que a Samsung exige: {_regra} Para não ser cobrado: {_evitar} (Aprendido com as cobranças do grupo da Samsung.)"))
BASE_COBRANCAS.append((["qual o prazo de resposta do orcamento pela samsung", "prazo do orcamento", "prazo de resposta do orcamento", "em quanto tempo o cliente precisa responder o orcamento", "orcamento sem resposta do cliente"],
                      "Pelo que a Samsung cobra no grupo: orçamento sem resposta do cliente passa a ser cobrado depois de 5 dias, e confirmação pelo consumidor depois de 1 dia. Antes disso, contate o cliente por mais de um canal e registre cada tentativa na OS. Sem retorno, siga o fluxo da Samsung (cancelamento). Confirme o prazo exato no IT do seu caso."))
BASE_COBRANCAS.append((["o que a samsung mais cobra", "quais sao as cobrancas da samsung", "como evitar cobranca da samsung", "como nao ser cobrado pela samsung", "radar de cobrancas", "o que o radar de cobrancas faz"],
                      "Eu aprendi com as cobranças do grupo da Samsung: as que mais se repetem são pedido de peça parado, reparo completo sem entrega, descarte de 60 dias, SAW errado e reason desatualizada. Na página Inteligência eu mostro as OS que já foram cobradas mais de uma vez e as que estão perto de virar cobrança, para resolver antes. Pergunte por um tipo, por exemplo: como evitar cobrança de reparo completo sem entrega."))

# ── ITs novos: a Morgana lê e PROPÕE regras; só valem depois que o gerente aprovar ──
_REGRA = re.compile(r"(\b\d{1,3}\s*(?:dias?(?:\s+úteis)?|horas?|h\b|minutos?)\b|obrigat[óo]ri|n[ãa]o\s+(?:pode|deve)|proibid|prazo\s+(?:m[áa]ximo|limite)|no\s+m[áa]ximo)", re.I)


def propor_regras_do_it(db, doc_id, titulo, texto, limite=5):
    """Procura no texto do IT frases com prazo, quantidade ou obrigação e abre propostas para o gerente aprovar. Devolve quantas abriu."""
    import evolucao
    evolucao.garantir(db)
    frases = [re.sub(r"\s+", " ", f).strip() for f in re.split(r"(?<=[.;:!?])\s+|\n{1,}", texto or "")]
    boas = [f for f in frases if 50 <= len(f) <= 320 and _REGRA.search(f)]
    n = 0
    for f in boas:
        if n >= limite:
            break
        chave = "it:%s:%s" % (doc_id, hashlib.md5(f.lower().encode("utf-8")).hexdigest()[:10])
        if evolucao._propor(db, chave, "ideia", f"Nova regra no IT “{(titulo or '')[:60]}”: vigiar isto?", f"Trecho do documento: “{f}”. Se você aprovar, eu passo a conferir as OS contra esta regra e a avisar antes de a Samsung cobrar.", 3, 2, 1):
            n += 1
    return n


def registrar(app, get_db, requer_auth):
    from flask import g, jsonify, request

    @app.route("/api/morgana/cobrancas", methods=["GET"])
    @requer_auth("admin")
    def cob_resumo():
        return jsonify(resumo(get_db()))

    @app.route("/api/morgana/cobrancas/importar", methods=["POST"])
    @requer_auth("admin")
    def cob_importar():
        f = request.files.get("arquivo")
        if not f:
            return jsonify({"erro": "Envie o arquivo da conversa (.zip ou .txt exportado do WhatsApp)."}), 400
        dados = f.read()
        if len(dados) > 25 * 1024 * 1024:
            return jsonify({"erro": "Arquivo grande demais (limite de 25 MB)."}), 400
        try:
            texto = ler_arquivo(f.filename, dados)
        except Exception:
            texto = None
        if not texto:
            return jsonify({"erro": "Não achei o texto da conversa dentro do arquivo."}), 400
        db = get_db()
        r = importar_texto(db, texto, g.usuario_id)
        if not r["mensagens"]:
            return jsonify({"erro": "Não reconheci o formato do WhatsApp. Exporte a conversa de novo, 'sem mídia' ou 'com mídia'."}), 400
        import inteligencia
        try:
            inteligencia.aprendi(db, "grupo da Samsung", f"Li {r['mensagens']} mensagens do grupo: {r['os']} OS cobradas. Vou avisar antes de cobrarem de novo.")
            db.commit()
        except Exception:
            pass
        return jsonify({"ok": True, **r, "resumo": resumo(db)})
