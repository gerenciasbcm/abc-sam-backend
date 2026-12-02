"""Pesquisa na internet da Morgana (Google), sempre mostrando a fonte.

Só sai da pergunta o texto da pesquisa. Nunca enviamos número de OS, e-mail, telefone, CPF ou nome de cliente.
Sem chave configurada, a Morgana entrega o link da busca no Google em vez de inventar resposta.
Variáveis de ambiente: GOOGLE_CSE_KEY (chave da API) e GOOGLE_CSE_CX (id do mecanismo de busca programável).
"""
import json
import os
import re
import urllib.parse
import urllib.request

GATILHOS = ("pesquise", "pesquisa ", "pesquisar", "busque na", "buscar na", "procure na", "no google", "na internet", "na web")


def pede_web(t):
    return any(g in t for g in GATILHOS)


def limpar_consulta(t):
    """Tira o pedido ('pesquise', 'no google'...) e devolve só o assunto. Retorna None se tiver dado sensível."""
    if re.search(r"\d{6,}|@|\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b", t):
        return None
    q = re.sub(r"\b(pesquis\w*|busqu\w*|procur\w*|buscar|na internet|no google|na web|no|na|sobre|por favor|para mim|o|a)\b", " ", t)
    return re.sub(r"\s+", " ", q).strip()[:120]


def link_google(q):
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(q)


def pesquisar(q, abrir=urllib.request.urlopen):
    """Devolve {'ok', 'resultados':[{titulo, trecho, url}], 'fonte', 'link'}."""
    key, cx = os.environ.get("GOOGLE_CSE_KEY"), os.environ.get("GOOGLE_CSE_CX")
    base = {"fonte": "Google", "link": link_google(q), "consulta": q}
    if not (key and cx):
        return dict(base, ok=False, motivo="sem_chave", resultados=[])
    url = "https://www.googleapis.com/customsearch/v1?" + urllib.parse.urlencode({"key": key, "cx": cx, "q": q, "num": 3, "hl": "pt-BR", "lr": "lang_pt"})
    try:
        with abrir(url, timeout=8) as r:
            dados = json.loads(r.read().decode("utf-8"))
    except Exception:
        return dict(base, ok=False, motivo="falha", resultados=[])
    itens = [{"titulo": (i.get("title") or "")[:120], "trecho": (i.get("snippet") or "")[:220], "url": i.get("link", "")} for i in dados.get("items", [])[:3]]
    return dict(base, ok=bool(itens), motivo=None if itens else "vazio", resultados=itens)
