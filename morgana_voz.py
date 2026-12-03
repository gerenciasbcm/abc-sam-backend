"""A voz da Morgana: conversa, personalidade e um toque humano nas respostas de dados.

Sem IA paga: tudo aqui é regra simples e frases escritas à mão. Ela é direta, calorosa,
um pouco bem-humorada, e nunca inventa dado: quando não sabe, diz.
"""
import hashlib
import re
import unicodedata


def _n(t):
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s?]", " ", t)).strip()


def _pick(opcoes, semente):
    """Escolhe uma frase de forma estável (mesma pergunta no mesmo dia = mesma frase)."""
    h = int(hashlib.md5(semente.encode("utf-8")).hexdigest(), 16)
    return opcoes[h % len(opcoes)]


def _periodo(hora):
    return "Bom dia" if hora < 12 else ("Boa tarde" if hora < 18 else "Boa noite")


EXEMPLOS = ["Quais OS vencem hoje?", "O que eu faço primeiro?", "Quais OS estão sem responsável?",
            "Qual a OS mais antiga?", "Quantas OS por status?", "OS vencidas no MX", "OS da Maria"]

PIADAS = [
    "Por que o técnico levou a escada para o laboratório? Porque o prazo estava alto demais.",
    "O cliente perguntou se o aparelho tem conserto. Eu disse: tem, mas primeiro precisa de OS aberta no GSPN.",
    "Sabe o que a OS disse para o prazo? Para de correr, eu já estou vencida.",
]


def conversar(texto, nome, perfil, hora, dia_iso=""):
    """Responde conversa leve. Devolve um dict de resposta ou None se não for conversa."""
    t = _n(texto)
    if not t:
        return None
    p = (nome or "").split(" ")[0]
    quem = f", {p}" if p else ""
    sem = t + dia_iso

    # Saudação (só quando a frase é basicamente a saudação)
    if len(t) <= 28 and re.fullmatch(r"(oi+|ola+|e ai|eae|opa|bom dia|boa tarde|boa noite|hey|salve|oie)( morgana)?( tudo bem)?\??", t):
        base = _periodo(hora)
        return {"ok": True, "tipo": "conversa", "saudacao": True, "resposta": _pick([
            f"{base}{quem}! Estou por aqui. Quer que eu faça o resumo do dia ou prefere perguntar alguma coisa?",
            f"{base}{quem}! Bora ver o que merece atenção hoje? É só pedir o resumo do dia.",
            f"{base}{quem}! Pode mandar a pergunta que eu corro nos dados."], sem)}

    if re.search(r"\b(tudo bem|como vai|como voce esta|como vc esta|tudo certo)\b", t) and len(t) < 45:
        return {"ok": True, "tipo": "conversa", "resposta": _pick([
            f"Tudo ótimo por aqui{quem}, sem fila de espera para mim. E com você? Se quiser, começo pelo resumo do dia.",
            f"Funcionando a todo vapor{quem}! Obrigada por perguntar. Em que posso ajudar?"], sem)}

    if re.search(r"\b(quem (e|eh) voce|quem e vc|qual (o )?seu nome|voce e (uma )?(ia|robo|pessoa|gente)|quem te (criou|fez)|o que voce e)\b", t):
        return {"ok": True, "tipo": "conversa", "resposta":
                "Eu sou a Morgana, a assistente do painel ABC SAM. Não sou uma pessoa: sou um programa que lê os dados do painel e te ajuda a achar rápido o que importa. "
                "Fui criada por Marlon Santos. Só respondo com o que está no sistema e, quando não sei, eu falo em vez de inventar."}

    if re.search(r"\b(o que (voce|vc) (sabe|consegue|pode) fazer|o que posso (te )?perguntar|me ajuda|como (te )?uso|como funciona (a )?morgana|ajuda)\b", t) and len(t) < 60:
        return {"ok": True, "tipo": "conversa", "resposta": f"Posso ajudar{quem}! Eu sei dizer o que vence hoje e o que já venceu, quantas OS há em cada fila, quais estão sem responsável, "
                "qual é a mais antiga, suas tarefas, peças paradas e o que você deve fazer primeiro. Também decifro código de modelo Samsung e pesquiso na internet quando você pedir. Tente:",
                "linhas": EXEMPLOS}

    if re.search(r"\b(piada|conta uma|me faz rir|algo engracado)\b", t):
        return {"ok": True, "tipo": "conversa", "resposta": _pick(PIADAS, sem) + " Pronto, agora de volta às OS?"}

    if re.search(r"\b(cansad[oa]|estressad[oa]|dia puxado|dia pesado|sem paciencia|desanimad[oa]|muita coisa)\b", t):
        return {"ok": True, "tipo": "conversa", "resposta": f"Dia puxado dá mesmo uma canseira{quem}. Vamos por partes: peça o resumo do dia que eu separo só o que é urgente, e o resto espera. Respira, um passo de cada vez."}

    if re.search(r"\b(tchau|ate mais|ate amanha|ate logo|falou|boa noite pra voce|fui)\b", t) and len(t) < 30:
        return {"ok": True, "tipo": "conversa", "resposta": _pick([
            f"Até mais{quem}! Qualquer coisa, é só chamar.", f"Tchau{quem}! Bom descanso e boa sorte com as OS."], sem)}

    if re.search(r"\b(que dia e hoje|data de hoje|que horas|qual a data)\b", t):
        h = hora
        return {"ok": True, "tipo": "conversa", "resposta": f"Hoje é {dia_iso[8:10]}/{dia_iso[5:7]}/{dia_iso[:4]}." if dia_iso else "Não consegui ver a data agora."}

    return None


def temperar(r, nome, dia_iso=""):
    """Acrescenta um comentário curto e útil a respostas de dados, sem mudar os números."""
    if not isinstance(r, dict) or not r.get("ok") or r.get("tipo") in ("conversa", "conhecimento", "web", "retorno") or r.get("temperada"):
        return r
    txt = r.get("resposta") or ""
    if not txt or len(txt) > 260:
        return r
    t = _n(txt)
    p = (nome or "").split(" ")[0]
    extra = ""
    if re.search(r"\b(nenhuma|nenhum)\b", t) or re.search(r"\b0 (os|tarefa|peca)", t):
        extra = _pick(["Tudo em dia por aí, parabéns!", "Zerado. Assim dá gosto!", "Nada pendente aqui. Boa!"], t + dia_iso)
    else:
        m = re.search(r"\b(\d+) (os|tarefa|peca)", t)
        if m and int(m.group(1)) >= 30 and re.search(r"venc|atras|parad", t):
            extra = "É bastante coisa. Sugiro atacar primeiro as mais antigas." + (f" Quer o resumo do dia, {p}?" if p else " Quer o resumo do dia?")
        elif m and int(m.group(1)) >= 1 and re.search(r"venc|atras", t):
            extra = _pick(["Vale resolver primeiro as mais antigas.", "Bora limpar essa lista!"], t + dia_iso)
    if extra:
        r = dict(r); r["resposta"] = txt.rstrip() + " " + extra; r["temperada"] = True
    return r


def mensagem_nao_entendi(nome, sugestoes):
    p = (nome or "").split(" ")[0]
    return (f"Hum{', ' + p if p else ''}, essa eu não peguei, e prefiro admitir a inventar. Tente com outras palavras, por exemplo: "
            + "; ".join(sugestoes[:3]) + ". Se for assunto de fora do sistema, escreva \"pesquise no Google ...\".")
