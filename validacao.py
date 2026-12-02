"""Validação de entrada dos formulários (servidor). Cada função devolve a mensagem de erro (str) ou None se estiver tudo certo."""
import re
from datetime import date

RE_USUARIO = re.compile(r"^[a-z0-9][a-z0-9._-]{2,29}$")
RE_CODIGO_PECA = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/ -]{2,39}$")
RE_OS = re.compile(r"^[0-9A-Za-z.\-]{5,20}$")


def data_ok(valor, rotulo="Data"):
    if valor in (None, ""):
        return None
    try:
        date.fromisoformat(str(valor)[:10])
    except ValueError:
        return f"{rotulo} inválida (use o calendário)."
    return None


def usuario(nome, login):
    if len(nome) < 3 or len(nome) > 80:
        return "O nome deve ter de 3 a 80 letras."
    if not RE_USUARIO.match(login):
        return "O usuário deve ter de 3 a 30 caracteres: letras minúsculas, números, ponto, hífen ou sublinhado, sem espaços."
    return None


def peca(codigo, descricao, quantidade, entrada=None, prazo_dev=None):
    if not RE_CODIGO_PECA.match(codigo or ""):
        return "Código da peça inválido (3 a 40 caracteres: letras, números, hífen ou ponto)."
    if len(descricao or "") < 3 or len(descricao) > 200:
        return "A descrição deve ter de 3 a 200 caracteres."
    try:
        q = int(quantidade)
    except (TypeError, ValueError):
        return "A quantidade deve ser um número inteiro."
    if q < 1 or q > 99999:
        return "A quantidade deve ser de 1 a 99999."
    for v, r in ((entrada, "Data de entrada"), (prazo_dev, "Prazo de devolução")):
        e = data_ok(v, r)
        if e:
            return e
    if entrada and prazo_dev and str(prazo_dev)[:10] < str(entrada)[:10]:
        return "O prazo de devolução não pode ser antes da entrada."
    return None


def tarefa(titulo, prazo=None):
    if len(titulo) < 3 or len(titulo) > 200:
        return "O título deve ter de 3 a 200 caracteres."
    return data_ok(prazo, "Prazo")


def ordem(numero_gspn, telefone=None):
    if not RE_OS.match(numero_gspn or ""):
        return "Número da OS inválido (5 a 20 caracteres: números, letras, ponto ou hífen)."
    if telefone:
        d = re.sub(r"\D", "", telefone)
        if len(d) < 8 or len(d) > 13:
            return "Telefone inválido (informe com DDD)."
    return None
