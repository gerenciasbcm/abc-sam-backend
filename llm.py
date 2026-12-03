"""Raciocínio com IA gratuita (opcional). A Morgana continua respondendo primeiro por regras e dados do painel;
só quando não entende é que pede apoio a um modelo de linguagem de plano gratuito (Gemini, Groq ou OpenRouter).
Privacidade: a pergunta é limpa de telefones/CPF/e-mails e o contexto leva só números agregados (nunca nome ou telefone de cliente).
Aprendizado: se a pessoa marcar a resposta como útil, ela vira uma sugestão de regra para o gerente aprovar; aprovada, não gasta mais IA."""
import json
import re
import urllib.error
import urllib.request

import notificacoes

PROVEDORES = {
    "gemini": {"nome": "Google Gemini", "modelo": "gemini-2.0-flash"},
    "groq": {"nome": "Groq", "modelo": "llama-3.3-70b-versatile"},
    "openrouter": {"nome": "OpenRouter", "modelo": "meta-llama/llama-3.3-70b-instruct:free"},
}
LIMITE_DIA = 150
TABELA = "CREATE TABLE IF NOT EXISTS ia_llm_respostas (pergunta_id INTEGER PRIMARY KEY, pergunta TEXT, resposta TEXT, em TEXT DEFAULT (datetime('now','-3 hours')));"

SISTEMA = ("Você é a Morgana, gestora e assistente da operação de uma assistência técnica Samsung (loja ABC SAM) em português do Brasil. "
           "Fale como uma colega experiente: direta, gentil, prática, em no máximo 6 frases curtas. "
           "Use SOMENTE os números do CONTEXTO quando falar de números da loja; se não estiver no contexto, diga que não tem esse dado. "
           "Nunca invente prazos, regras da Samsung, valores ou nomes de clientes. Quando for hipótese, diga que é hipótese. "
           "Termos: OS=ordem de serviço; LP=garantia (3 dias de prazo); OW=orçamento fora de garantia (cliente tem 7 dias); GSPN=sistema da Samsung. "
           "Dê um próximo passo concreto quando fizer sentido. Não use markdown pesado.")


def limpar(texto):
    t = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[e-mail]", texto or "")
    t = re.sub(r"\b\d{3}[.\s]?\d{3}[.\s]?\d{3}[-\s]?\d{2}\b", "[doc]", t)
    t = re.sub(r"\(?\b\d{2}\)?[\s-]?9?\d{4}[-\s]?\d{4}\b", "[telefone]", t)
    return t.strip()[:500]


def estado(db):
    prov, chave = notificacoes.get(db, "llm_provedor"), notificacoes.get(db, "llm_chave")
    hoje = notificacoes.get(db, "llm_dia") or ""
    return {"configurado": bool(prov and chave), "provedor": prov, "modelo": notificacoes.get(db, "llm_modelo") or (PROVEDORES.get(prov or "", {}).get("modelo")),
            "chave_final": ("…" + chave[-4:]) if chave else None, "limite_dia": LIMITE_DIA, "provedores": {k: v["nome"] for k, v in PROVEDORES.items()}}


def salvar(db, provedor, chave, modelo=None):
    if provedor not in PROVEDORES:
        return False, "Escolha Gemini, Groq ou OpenRouter."
    chave = (chave or "").strip()
    if len(chave) < 15 or " " in chave:
        return False, "A chave parece incompleta. Copie a chave inteira do site do provedor."
    notificacoes.put(db, "llm_provedor", provedor)
    notificacoes.put(db, "llm_chave", chave)
    notificacoes.put(db, "llm_modelo", (modelo or "").strip() or None)
    return True, "ok"


def remover(db):
    for k in ("llm_provedor", "llm_chave", "llm_modelo"):
        notificacoes.put(db, k, None)


def _contar(db, hoje):
    d = notificacoes.get(db, "llm_dia") or ""
    n = int(notificacoes.get(db, "llm_n") or 0) if d == hoje else 0
    return n


def _marcar(db, hoje):
    n = _contar(db, hoje) + 1
    notificacoes.put(db, "llm_dia", hoje); notificacoes.put(db, "llm_n", str(n))


def _chamar(prov, chave, modelo, sistema, pergunta, contexto):
    """Faz a chamada HTTP. Devolve (texto|None, erro|None)."""
    prompt = f"CONTEXTO (números agregados da loja, sem dados de clientes):\n{contexto}\n\nPERGUNTA:\n{pergunta}"
    try:
        if prov == "gemini":
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={chave}"
            corpo = {"systemInstruction": {"parts": [{"text": sistema}]}, "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                     "generationConfig": {"temperature": 0.4, "maxOutputTokens": 500}}
            req = urllib.request.Request(url, data=json.dumps(corpo).encode(), headers={"Content-Type": "application/json"}, method="POST")
        else:
            url = "https://api.groq.com/openai/v1/chat/completions" if prov == "groq" else "https://openrouter.ai/api/v1/chat/completions"
            corpo = {"model": modelo, "temperature": 0.4, "max_tokens": 500,
                     "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": prompt}]}
            req = urllib.request.Request(url, data=json.dumps(corpo).encode(), method="POST",
                                         headers={"Content-Type": "application/json", "Authorization": "Bearer " + chave})
        with urllib.request.urlopen(req, timeout=15) as r:
            j = json.loads(r.read().decode())
        if prov == "gemini":
            txt = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"])
        else:
            txt = j["choices"][0]["message"]["content"]
        return (txt or "").strip() or None, None
    except urllib.error.HTTPError as e:
        return None, f"O provedor recusou ({e.code}). Confira a chave e o limite gratuito."
    except Exception as e:
        return None, f"Não consegui falar com o provedor: {type(e).__name__}"


def contexto(db, perfil, hoje):
    """Só números agregados. Sem nome, telefone ou qualquer dado de cliente."""
    ls = [f"Hoje é {hoje}."]
    try:
        r = db.execute("SELECT COUNT(*) n, SUM(CASE WHEN app_data IS NOT NULL AND app_data < ? THEN 1 ELSE 0 END) v FROM gspn_os WHERE ativa=1", (hoje,)).fetchone()
        ls.append(f"OS abertas: {r['n']}; vencidas: {r['v'] or 0}.")
        st = db.execute("SELECT status, COUNT(*) n FROM gspn_os WHERE ativa=1 GROUP BY status ORDER BY n DESC LIMIT 6").fetchall()
        ls.append("Por situação: " + "; ".join(f"{x['status']} {x['n']}" for x in st))
        sr = db.execute("SELECT COUNT(*) FROM gspn_os o LEFT JOIN gspn_trabalho t ON t.so_nro=o.so_nro WHERE o.ativa=1 AND t.responsavel_id IS NULL").fetchone()[0]
        ls.append(f"OS sem responsável: {sr}.")
    except Exception:
        pass
    if perfil == "admin":
        try:
            import previsao
            eq = previsao.carga(db, hoje)
            ls.append("Equipe (abertas/vencidas): " + "; ".join(f"{x['nome'].split()[0]} {x['abertas']}/{x['vencidas']}" for x in eq[:8]))
        except Exception:
            pass
    return "\n".join(ls)


def perguntar(db, texto, perfil, hoje):
    """Devolve (resposta|None, motivo). Respeita o limite diário."""
    prov, chave = notificacoes.get(db, "llm_provedor"), notificacoes.get(db, "llm_chave")
    if not prov or not chave:
        return None, "sem_ia"
    if _contar(db, hoje) >= LIMITE_DIA:
        return None, "limite"
    q = limpar(texto)
    if len(q) < 4:
        return None, "curta"
    modelo = notificacoes.get(db, "llm_modelo") or PROVEDORES[prov]["modelo"]
    _marcar(db, hoje)
    txt, erro = _chamar(prov, chave, modelo, SISTEMA, q, contexto(db, perfil, hoje))
    if not txt:
        return None, erro or "vazio"
    return txt[:1200], None


def guardar(db, pergunta_id, pergunta, resposta):
    db.executescript(TABELA)
    db.execute("INSERT OR REPLACE INTO ia_llm_respostas (pergunta_id, pergunta, resposta) VALUES (?,?,?)", (pergunta_id, pergunta[:300], resposta[:800]))


def promover(db, pergunta_id, uid):
    """Resposta da IA marcada como útil → vira sugestão de regra (o gerente aprova)."""
    import assistente
    try:
        db.executescript(TABELA)
        r = db.execute("SELECT pergunta, resposta FROM ia_llm_respostas WHERE pergunta_id=?", (pergunta_id,)).fetchone()
        if not r:
            return None
        ja = db.execute("SELECT id FROM ia_regras WHERE pergunta_norm=? AND status IN ('pendente','aprovada')", (assistente._norm(r["pergunta"]),)).fetchone()
        if ja:
            return None
        return assistente.propor_regra(db, uid, r["pergunta"], r["resposta"])
    except Exception:
        return None
