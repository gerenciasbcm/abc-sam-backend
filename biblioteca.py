"""Biblioteca Samsung: informativos do GSPN (IT, ESI...) com versões. A Morgana responde sempre pela versão oficial (a mais recente)."""
import datetime as dt
import io
import re
import zipfile

import assistente

DDL = """
CREATE TABLE IF NOT EXISTS bib_docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, tipo TEXT NOT NULL DEFAULT 'OUTRO', codigo TEXT, versao TEXT, titulo TEXT,
    arquivo_nome TEXT, texto TEXT, resumo TEXT, resumo_mudanca TEXT, sem_texto INTEGER DEFAULT 0, revisar INTEGER DEFAULT 0,
    oficial INTEGER DEFAULT 0, ativo INTEGER DEFAULT 1, enviado_por INTEGER, enviado_em TEXT DEFAULT (datetime('now')), tamanho INTEGER);
CREATE TABLE IF NOT EXISTS bib_arquivos (doc_id INTEGER PRIMARY KEY, dados BLOB, mime TEXT);
CREATE INDEX IF NOT EXISTS ix_bib_codigo ON bib_docs (tipo, codigo, ativo);
"""
MAX_BYTES = 15 * 1024 * 1024
MAX_TEXTO = 400_000
TIPOS = ("IT", "ESI", "OUTRO")
STOP = set("para como qual quais quando onde esta este essa esse isso aqui sobre uma umas uns dos das nos nas com sem por que tem ter fazer faz posso pode devo preciso fazer segundo manual informativo samsung peca pecas gspn".split())


def garantir(db):
    db.executescript(DDL)
    _reanalisar(db)


def _reanalisar(db):
    """Documentos enviados antes sem código: tenta de novo (agora também lê o ESI da Samsung e dá código interno aos manuais)."""
    rows = db.execute("SELECT id, arquivo_nome, texto, tipo, titulo FROM bib_docs WHERE ativo=1 AND (codigo IS NULL OR codigo='')").fetchall()
    grupos = set()
    for r in rows:
        a = identificar(r["arquivo_nome"], r["texto"])
        if not a["codigo"]:
            continue
        db.execute("UPDATE bib_docs SET tipo=?, codigo=?, versao=COALESCE(versao, ?), titulo=?, revisar=0 WHERE id=?",
                   (a["tipo"], a["codigo"], a["versao"], a["titulo"] or r["titulo"], r["id"]))
        grupos.add((a["tipo"], a["codigo"]))
    for t, c in grupos:
        _recalcular(db, t, c)
    if grupos:
        db.commit()


# ── leitura dos arquivos ─────────────────────────────────────────────────────
def extrair_texto(nome, dados):
    n = (nome or "").lower()
    txt = ""
    try:
        if n.endswith(".pdf") or dados[:4] == b"%PDF":
            import pypdf
            rd = pypdf.PdfReader(io.BytesIO(dados))
            txt = "\n\n".join((p.extract_text() or "") for p in rd.pages)
        elif n.endswith(".docx") or dados[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(dados)) as z:
                xml = z.read("word/document.xml").decode("utf-8", "ignore")
            xml = re.sub(r"</w:p>", "\n", xml)
            xml = re.sub(r"<w:tab[^>]*/>", " ", xml)
            txt = re.sub(r"<[^>]+>", "", xml)
            txt = txt.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'")
        else:
            for enc in ("utf-8", "latin-1"):
                try:
                    txt = dados.decode(enc); break
                except Exception:
                    continue
    except Exception:
        txt = ""
    txt = re.sub(r"[ \t]+", " ", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt).strip()
    return txt[:MAX_TEXTO]


RE_COD = re.compile(r"\b(ESI|IT)\b[\s\-_#:.nº°]*([A-Z0-9]{1,6}(?:[\-_/.][A-Z0-9]{1,8}){0,3}|\d{3,})", re.I)
RE_VER = re.compile(r"(?:vers[aã]o|version|ver\.?|rev\.?|revis[aã]o|(?<![A-Za-z0-9])v)[\s.:_\-]*([0-9]+(?:\.[0-9]+){0,3})", re.I)


RE_ESI_SEDA = re.compile(r"SEDA\s*CS\s*[-_ ]*ESI\s*[-_ ]*(\d{5,10})", re.I)
RE_TITULO = re.compile(r"T[íi]tulo\s*:\s*([^\n]{6,160})", re.I)


def _slug(t):
    return re.sub(r"[^A-Z0-9]+", "-", assistente._norm(t or "").upper()).strip("-")


def identificar(nome, texto):
    """Acha tipo, código, versão e título. Documento sem código oficial (manual, guia) ganha um código interno
    pelo nome do arquivo: assim ele vale nas respostas e as versões novas se agrupam."""
    base = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", nome or "")
    cab = (texto or "")[:3000]
    tipo = codigo = versao = None
    for fonte in (base, cab):          # ESI da Samsung do Brasil: "SEDA CS-ESI-20240019"
        m = RE_ESI_SEDA.search(fonte)
        if m:
            tipo, codigo = "ESI", m.group(1); break
    if not codigo:
        for fonte in (RE_VER.sub(" ", base), RE_VER.sub(" ", cab)):
            m = RE_COD.search(fonte)
            if m and (m.group(2) or "").upper() not in ("", "DE", "DO", "DA", "EM", "NO", "NA"):
                tipo = m.group(1).upper(); codigo = re.sub(r"[\s_]+", "-", m.group(2).upper()).strip("-._/")
                if re.search(r"\d", codigo):
                    break
                codigo = None
    for fonte in (base, cab):
        m = RE_VER.search(fonte)
        if m:
            versao = m.group(1); break
    titulo = None
    mt = RE_TITULO.search(cab)
    if mt:
        titulo = mt.group(1).strip()
    if not titulo:
        for ln in (texto or "").split("\n"):
            ln = ln.strip()
            if 8 <= len(ln) <= 140 and not ln.isdigit() and not RE_VER.fullmatch(ln.strip()) and not re.match(r'(ESI|IT)\b', ln, re.I) and not re.fullmatch(r"(vers[aã]o|version)\s*[0-9.]*", ln, re.I):
                titulo = ln; break
    auto = False
    if not codigo:
        chave = _slug(RE_VER.sub(" ", base)) or _slug(titulo)
        if chave:
            codigo, auto = "DOC-" + chave[:48], True
    return {"tipo": tipo or "OUTRO", "codigo": codigo, "versao": versao, "titulo": titulo or base[:120], "codigo_auto": auto}


def _chave_versao(v):
    nums = [int(x) for x in re.findall(r"\d+", v or "")]
    return tuple(nums) if nums else (-1,)


def _resumo(texto):
    ls = [l.strip() for l in (texto or "").split("\n") if len(l.strip()) > 25]
    return " ".join(ls[:4])[:420]


def _linhas(t):
    return {re.sub(r"\s+", " ", l.strip().lower()) for l in (t or "").split("\n") if len(l.strip()) > 20}


def _recalcular(db, tipo, codigo):
    """A versão oficial de um documento é a de maior número de versão (empate: a enviada por último)."""
    if not codigo:
        return
    rows = db.execute("SELECT id, versao, enviado_em, oficial, texto FROM bib_docs WHERE tipo=? AND codigo=? AND ativo=1", (tipo, codigo)).fetchall()
    if not rows:
        return
    novo = max(rows, key=lambda r: (_chave_versao(r["versao"]), r["enviado_em"] or "", r["id"]))
    ant = next((r for r in rows if r["oficial"]), None)
    db.execute("UPDATE bib_docs SET oficial=0 WHERE tipo=? AND codigo=?", (tipo, codigo))
    db.execute("UPDATE bib_docs SET oficial=1 WHERE id=?", (novo["id"],))
    if ant and ant["id"] != novo["id"]:
        a, b = _linhas(ant["texto"]), _linhas(novo["texto"])
        add, rem = len(b - a), len(a - b)
        db.execute("UPDATE bib_docs SET resumo_mudanca=? WHERE id=?",
                   (f"Substitui a versão {ant['versao'] or 'anterior'}: {add} trecho(s) novo(s) e {rem} removido(s) ou alterado(s).", novo["id"]))


def adicionar(db, nome, dados, usuario_id, tipo=None, codigo=None, versao=None, titulo=None):
    garantir(db)
    if not dados:
        return None, "Arquivo vazio."
    if len(dados) > MAX_BYTES:
        return None, "Arquivo grande demais (limite de 15 MB)."
    texto = extrair_texto(nome, dados)
    auto = identificar(nome, texto)
    tipo = (tipo or auto["tipo"] or "OUTRO").upper()
    tipo = tipo if tipo in TIPOS else "OUTRO"
    codigo = (codigo or auto["codigo"] or "").strip().upper() or None
    versao = (versao or auto["versao"] or "").strip() or None
    titulo = (titulo or auto["titulo"] or nome or "")[:160]
    sem_texto = 1 if len(texto) < 40 else 0
    revisar = 0   # sem código Samsung ele ganha um código interno e já vale nas respostas
    cur = db.execute("""INSERT INTO bib_docs (tipo, codigo, versao, titulo, arquivo_nome, texto, resumo, sem_texto, revisar, enviado_por, tamanho)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (tipo, codigo, versao, titulo, (nome or "")[:200], texto, _resumo(texto), sem_texto, revisar, usuario_id, len(dados)))
    did = cur.lastrowid
    db.execute("INSERT INTO bib_arquivos (doc_id, dados, mime) VALUES (?,?,?)", (did, dados, "application/pdf" if dados[:4] == b"%PDF" else "application/octet-stream"))
    _recalcular(db, tipo, codigo)
    try:   # estuda o IT novo: o que achar de prazo/obrigação vira proposta para o gerente aprovar
        import cobrancas
        cobrancas.propor_regras_do_it(db, did, titulo, texto)
    except Exception:
        pass
    return did, None


def corrigir(db, did, campos):
    garantir(db)
    r = db.execute("SELECT * FROM bib_docs WHERE id=? AND ativo=1", (did,)).fetchone()
    if not r:
        return None
    tipo = (campos.get("tipo") or r["tipo"]).upper(); tipo = tipo if tipo in TIPOS else r["tipo"]
    codigo = (campos.get("codigo") if "codigo" in campos else r["codigo"]) or None
    codigo = codigo.strip().upper() if codigo else None
    versao = (campos.get("versao") if "versao" in campos else r["versao"]) or None
    titulo = (campos.get("titulo") or r["titulo"])[:160]
    db.execute("UPDATE bib_docs SET tipo=?, codigo=?, versao=?, titulo=?, revisar=? WHERE id=?", (tipo, codigo, versao, titulo, 0 if codigo else 1, did))
    _recalcular(db, r["tipo"], r["codigo"])
    _recalcular(db, tipo, codigo)
    if campos.get("oficial") and codigo:   # o gerente força esta versão como a oficial
        db.execute("UPDATE bib_docs SET oficial=0 WHERE tipo=? AND codigo=?", (tipo, codigo))
        db.execute("UPDATE bib_docs SET oficial=1 WHERE id=?", (did,))
    return True


def remover(db, did):
    """Tira da biblioteca (fica guardado, só deixa de valer)."""
    r = db.execute("SELECT tipo, codigo FROM bib_docs WHERE id=? AND ativo=1", (did,)).fetchone()
    if not r:
        return None
    db.execute("UPDATE bib_docs SET ativo=0, oficial=0 WHERE id=?", (did,))
    _recalcular(db, r["tipo"], r["codigo"])
    return True


def listar(db, admin):
    garantir(db)
    docs = {}
    for r in db.execute("SELECT * FROM bib_docs WHERE ativo=1 ORDER BY tipo, codigo, enviado_em DESC, id DESC"):
        if not admin and not r["oficial"]:
            continue
        k = (r["tipo"], r["codigo"] or f"sem-codigo-{r['id']}")
        d = docs.setdefault(k, {"tipo": r["tipo"], "codigo": r["codigo"], "titulo": r["titulo"], "oficial": None, "versoes": []})
        v = {"id": r["id"], "versao": r["versao"], "enviado_em": r["enviado_em"], "oficial": bool(r["oficial"]), "arquivo": r["arquivo_nome"],
             "resumo": r["resumo"], "resumo_mudanca": r["resumo_mudanca"], "sem_texto": bool(r["sem_texto"]), "revisar": bool(r["revisar"]), "titulo": r["titulo"], "tamanho": r["tamanho"]}
        d["versoes"].append(v)
        if r["oficial"] or (d["oficial"] is None and not r["codigo"]):
            d["oficial"] = v; d["titulo"] = r["titulo"]
    out = list(docs.values())
    for d in out:
        if d["oficial"] is None and d["versoes"]:
            d["oficial"] = d["versoes"][0]
    out.sort(key=lambda d: (d["oficial"]["revisar"] is False, d["tipo"], d["codigo"] or ""))
    return out


# ── perguntas ────────────────────────────────────────────────────────────────
def _tokens(t):
    out = []
    for w in re.findall(r"[a-z0-9]{4,}", assistente._norm(t)):
        if w in STOP:
            continue
        out.append(w[:-1] if len(w) > 5 and w.endswith("s") else w)   # plural simples: prazos -> prazo
    return out


RE_RODAPE = re.compile(r"^\s*(ESI N[ºo°]?\s*:.*|Este comunicado [ée] estritamente confidencial.*|Importante:\s*Este comunicado.*|autoriza[cç][aã]o expressa da Samsung.*|P[áa]gina\s+\d+\s+de\s+\d+.*)$", re.I)
RE_PERGUNTA_DE_DADOS = re.compile(r"\b(quant[oa]s|quais|resumo do dia|vencem|vencid|atrasad|aguardando pe[cç]a|sem gspn|minhas? (tarefas|os))\b", re.I)


RE_FALA_DOC = re.compile(r"\b(esi|it|manual|guia|informativo|informativos|samsung|stcm|norma|normas|procedimento|orienta[cç][aã]o|biblioteca|documento)\b", re.I)


def fala_de_documento(texto):
    return bool(RE_FALA_DOC.search(texto or "")) and not RE_PERGUNTA_DE_DADOS.search(texto or "") or bool(RE_COD.search(texto or ""))


def _limpo(texto):
    """Tira cabeçalho e rodapé repetidos de cada página (aviso de confidencialidade, número da página) para não virarem resposta."""
    return "\n".join(l for l in (texto or "").split("\n") if not RE_RODAPE.match(l))


def _trechos(texto, tam=520):
    ps = [p.strip() for p in re.split(r"\n{2,}|\n(?=[A-Z0-9][^\n]{0,60}\n)", texto or "") if p.strip()]
    out, cur = [], ""
    for p in ps:
        if len(cur) + len(p) < tam:
            cur = (cur + " " + p).strip()
        else:
            if cur:
                out.append(cur)
            cur = p
            while len(cur) > tam * 1.6:
                out.append(cur[:tam]); cur = cur[tam - 80:]
    if cur:
        out.append(cur)
    return out


def _data(s):
    return "/".join((s or "")[:10].split("-")[::-1]) if s else ""


def responder(db, texto):
    """Procura a resposta nos informativos OFICIAIS (última versão de cada IT/ESI)."""
    garantir(db)
    docs = db.execute("SELECT id, tipo, codigo, versao, titulo, texto, resumo, resumo_mudanca, enviado_em FROM bib_docs WHERE ativo=1 AND oficial=1").fetchall()
    if not docs:
        return None
    if RE_PERGUNTA_DE_DADOS.search(texto or "") and not RE_COD.search(texto or ""):
        return None   # pergunta sobre números do dia: quem responde são os dados do painel, não o informativo
    t = assistente._norm(texto)
    # pergunta citando o código ("o que diz o IT-1234?")
    m = RE_COD.search(texto or "")
    if m:
        cod = re.sub(r"[\s_]+", "-", m.group(2).upper()).strip("-._/")
        for d in docs:
            if d["codigo"] and d["codigo"] == cod and d["tipo"] == m.group(1).upper() and not set(_tokens(re.sub(RE_COD, "", texto or ""))) - {"diz", "fala"}:
                return {"ok": True, "tipo": "biblioteca", "resposta": _cab(d) + (d["resumo"] or "Sem texto legível neste arquivo.") + (" " + d["resumo_mudanca"] if d["resumo_mudanca"] else "")}
    toks = _tokens(texto)
    if len(toks) < 2:
        return None
    # peso: palavras raras nos documentos valem mais
    nd = len(docs); freq = {}
    cache = []
    for d in docs:
        trs = _trechos(_limpo(d["texto"]))
        nt = [assistente._norm(x) for x in trs]
        cache.append((d, trs, nt))
        for w in set(toks):
            if any(w in x for x in nt):
                freq[w] = freq.get(w, 0) + 1
    melhores = []
    for d, trs, nt in cache:
        cab = assistente._norm(f"{d['tipo']} {d['codigo']} {d['titulo']}")
        for tr, n in zip(trs, nt):
            sc = sum((1.0 + 1.0 / (1 + freq.get(w, 0))) for w in set(toks) if w in n) + sum(0.5 for w in set(toks) if w in cab)
            melhores.append((sc, d, tr))
    melhores.sort(key=lambda x: -x[0])
    if not melhores or melhores[0][0] < max(2.5, 0.55 * len(set(toks)) * 1.5):
        return None
    sc, d, tr = melhores[0]
    resp = _cab(d) + tr[:520] + ("…" if len(tr) > 520 else "")
    out = {"ok": True, "tipo": "biblioteca", "resposta": resp}
    if d["resumo_mudanca"] and _recente(d["enviado_em"]):
        out["resposta"] += " (Atenção: " + d["resumo_mudanca"][0].lower() + d["resumo_mudanca"][1:] + ")"
    return out


def _recente(em, dias=30):
    try:
        return (dt.datetime.utcnow() - dt.datetime.fromisoformat(em.replace(" ", "T"))).days <= dias
    except Exception:
        return False


def _cab(d):
    nome = f"{d['tipo']} {d['codigo']}" if d["codigo"] else (d["titulo"] or "documento")
    return f"Pelo {nome}" + (f", versão {d['versao']}" if d["versao"] else "") + (f" (enviado em {_data(d['enviado_em'])}, a mais recente que tenho)" if d["enviado_em"] else "") + ": "


# ---------- Regras da Samsung -> propostas de conferência no sistema ----------
RE_REGRA = re.compile(r"\b(deve|devem|dever[aá]|obrigat[óo]ri[oa]s?|necess[aá]ri[oa]s?|proibid[oa]s?|n[aã]o (?:[eé] )?permitid[oa]|n[aã]o deve|"
                      r"exig(?:e|em|ido)|prazo|at[eé] \d+|em at[eé]|\d+\s*(?:dias|horas|h)\b|foto|fotos|evid[eê]ncia|garantia|reincid[eê]ncia|"
                      r"retorno|reparo|pe[cç]a|substitui)", re.I)
RE_FORTE = re.compile(r"\b(deve|devem|dever[aá]|obrigat[óo]ri|proibid|n[aã]o (?:[eé] )?permitid|n[aã]o deve|exig|prazo|\d+\s*(?:dias|horas))", re.I)


RE_AVISO_LEGAL = re.compile(r"confidencial|reproduzid|autoriza[cç][aã]o expressa|direitos autorais|copyright|terceiros|uso interno", re.I)


def regras_do_documento(texto, limite=12):
    """Frases do informativo que dizem o que a Samsung exige (prazo, obrigação, proibição). Só leitura."""
    out, vistos = [], set()
    t = re.sub(r"\n{2,}", "\n\n", texto or "")
    t = re.sub(r"(?<!\n)\n(?!\n)", " ", t)                              # junta linhas quebradas do PDF
    t = re.sub(r"\s+(?=(?:\d{1,2}\)|\[\d{4}\]|•)\s*)", "\n", t)       # itens numerados começam nova frase
    for fr in re.split(r"(?<=[.;!?])\s+|\n+", t):
        fr = re.sub(r"\s+", " ", fr).strip(" -•*\t")
        fr = re.sub(r"^(importante|aten[cç][aã]o|observa[cç][aã]o|nota)\s*:\s*", "", fr, flags=re.I)
        if RE_AVISO_LEGAL.search(fr) or (fr[:1].islower()):   # aviso legal ou pedaço de frase
            continue
        if not 40 <= len(fr) <= 300 or not RE_FORTE.search(fr) or not RE_REGRA.search(fr):
            continue
        k = assistente._norm(fr)[:80]
        if k in vistos:
            continue
        vistos.add(k); out.append(fr)
        if len(out) >= limite:
            break
    return out


def regras_samsung(db):
    docs = db.execute("SELECT id, tipo, codigo, versao, titulo, texto FROM bib_docs WHERE ativo=1 AND oficial=1").fetchall()
    return [{"doc_id": d["id"], "tipo": d["tipo"], "codigo": d["codigo"], "versao": d["versao"], "titulo": d["titulo"],
             "regras": regras_do_documento(d["texto"])} for d in docs]


def propor_conferencias(db, propor):
    """Cria propostas PENDENTES (nunca altera o sistema): conferir se o sistema cumpre o que a Samsung define."""
    import hashlib
    n = 0
    for d in regras_samsung(db):
        for fr in d["regras"]:
            h = hashlib.sha1(assistente._norm(fr).encode()).hexdigest()[:10]
            rot = f"{d['tipo']} {d['codigo']}" + (f" v{d['versao']}" if d["versao"] else "")
            ok = propor(f"samsung:{d['doc_id']}:{h}", "samsung", f"Conferir no sistema ({rot}): {fr[:110]}",
                        f"A Samsung define em {rot} — {d['titulo'] or ''}: “{fr}”. Conferir se o sistema (prazos, tarefas, avisos) segue isso; se não seguir, ajustar. Samsung é inegociável.",
                        impacto=4, esforco=2, risco=1)
            n += 1 if ok else 0
    return n
