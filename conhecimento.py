"""Base de modelos Samsung da Morgana: nome comercial <-> código interno (prefixo SM-xxxx).

Lista curada e pequena. A Morgana sempre diz de onde veio, mostra quantas OS do próprio sistema
confirmam o código e manda conferir no GSPN. O que não está aqui ela NÃO inventa: sugere a pesquisa no Google.
A letra final do código (B, U, N...) indica a região; no Brasil costuma ser B.
"""
import re
import urllib.parse

MODELOS = {
    "Galaxy S25": "SM-S931", "Galaxy S25+": "SM-S936", "Galaxy S25 Ultra": "SM-S938",
    "Galaxy S24": "SM-S921", "Galaxy S24+": "SM-S926", "Galaxy S24 Ultra": "SM-S928",
    "Galaxy S23": "SM-S911", "Galaxy S23+": "SM-S916", "Galaxy S23 Ultra": "SM-S918",
    "Galaxy S22": "SM-S901", "Galaxy S22+": "SM-S906", "Galaxy S22 Ultra": "SM-S908",
    "Galaxy S21": "SM-G991", "Galaxy S21+": "SM-G996", "Galaxy S21 Ultra": "SM-G998",
    "Galaxy A15": "SM-A155", "Galaxy A14": "SM-A145", "Galaxy A34": "SM-A346", "Galaxy A35": "SM-A356",
    "Galaxy A54": "SM-A546", "Galaxy A55": "SM-A556",
    "Galaxy Z Flip5": "SM-F731", "Galaxy Z Flip6": "SM-F741", "Galaxy Z Fold5": "SM-F946", "Galaxy Z Fold6": "SM-F956",
}
FONTE = "Base de modelos da Morgana (lista curada de modelos Samsung)"


def _chave(t):
    t = (t or "").lower().replace("+", "plus")
    t = re.sub(r"\bgalaxy\b|\bsamsung\b", " ", t)
    return re.sub(r"[^a-z0-9]", "", t)


_POR_CHAVE = {_chave(n): (n, c) for n, c in MODELOS.items()}
_POR_CODIGO = {c.replace("SM-", ""): n for n, c in MODELOS.items()}


def link_google(q):
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(q)


def achar_nome(texto_norm):
    """Procura um nome comercial dentro do texto. Prefere o mais longo (S24 Ultra antes de S24)."""
    t = _chave(texto_norm)
    for k in sorted(_POR_CHAVE, key=len, reverse=True):
        if k in t:
            return _POR_CHAVE[k]
    return None


def achar_codigo(texto_norm):
    m = re.search(r"sm-?([a-z]\d{3})", texto_norm or "")
    if m and m.group(1).upper() in _POR_CODIGO:
        return _POR_CODIGO[m.group(1).upper()], "SM-" + m.group(1).upper()
    return None
