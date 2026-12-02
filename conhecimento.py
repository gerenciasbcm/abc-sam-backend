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


# ── Cores ──────────────────────────────────────────────────────────────────────
# No código completo (ex.: SM-S911BZKRZTO) a cor vem logo depois da letra da região: Z + letra.
# Só entram aqui as letras de cor mais estáveis; o resto a Morgana diz que não sabe em vez de chutar.
COR_POR_LETRA = {"K": "preto", "W": "branco", "G": "verde", "B": "azul", "P": "rosa", "Y": "amarelo", "R": "vermelho", "V": "violeta", "S": "prata"}
LETRA_POR_COR = {v: k for k, v in COR_POR_LETRA.items()}
SINONIMOS = {"preta": "preto", "branca": "branco", "azul": "azul", "amarela": "amarelo", "vermelha": "vermelho", "rosa": "rosa"}
TEXTO_COR = {"black": "preto", "white": "branco", "green": "verde", "blue": "azul", "pink": "rosa", "yellow": "amarelo", "red": "vermelho",
             "violet": "violeta", "purple": "roxo", "silver": "prata", "gray": "cinza", "grey": "cinza", "cream": "creme", "gold": "dourado"}


def cor_no_texto(t):
    """Cor pedida na pergunta (preto, branca...). Devolve o nome padronizado ou None."""
    for palavra in re.findall(r"[a-z]+", t or ""):
        p = SINONIMOS.get(palavra, palavra)
        if p in LETRA_POR_COR:
            return p
    return None


def decodificar(codigo):
    """SM-S911BZKRZTO -> dict(modelo_prefixo, regiao, cor, certeza). Cor só quando a letra é conhecida."""
    m = re.fullmatch(r"SM-?([A-Z]\d{3})([A-Z])([A-Z]{2})([A-Z0-9]{1,2})([A-Z]{2,3})", (codigo or "").upper().replace(" ", ""))
    if not m:
        return None
    base, reg, cor2, _arm, pais = m.groups()
    cor = COR_POR_LETRA.get(cor2[1]) if cor2[0] == "Z" else None
    return {"prefixo": "SM-" + base, "regiao_letra": reg, "cor": cor, "cor_codigo": cor2, "brasil": pais == "ZTO"}


_COD = re.compile(r"^SM-?([A-Z]\d{3})([A-Z0-9]?)([A-Z0-9]{3})([A-Z0-9]{3})$")


def separar_codigo(codigo):
    """'SM-S911BZGJZTO' -> {'modelo':'S911','regiao':'B','cor':'ZGJ','operadora':'ZTO'} (None se não for código completo)."""
    m = _COD.match((codigo or "").strip().upper().replace(" ", ""))
    return {"modelo": m.group(1), "regiao": m.group(2), "cor": m.group(3), "operadora": m.group(4)} if m else None


CORES_PT = {"BLACK": "Preto", "WHITE": "Branco", "GRAY": "Cinza", "GREY": "Cinza", "PINK": "Rosa", "VIOLET": "Violeta", "PURPLE": "Roxo",
            "GREEN": "Verde", "BLUE": "Azul", "RED": "Vermelho", "YELLOW": "Amarelo", "GOLD": "Dourado", "SILVER": "Prata",
            "CREAM": "Creme", "LAVENDER": "Lavanda", "LIME": "Lima", "ORANGE": "Laranja", "TITANIUM": "Titânio", "NAVY": "Azul-marinho",
            "MINT": "Menta", "CORAL": "Coral", "BEIGE": "Bege", "BROWN": "Marrom"}


def cor_da_descricao(descricao):
    """'MOBILE,SM-G991B/DS,GRAY,ZTO' -> 'Cinza'. Mantém o texto original se a palavra não estiver na tabela."""
    partes = [p.strip() for p in (descricao or "").split(",")]
    if len(partes) < 3 or not partes[2]:
        return None
    return CORES_PT.get(partes[2].upper(), partes[2].title())
