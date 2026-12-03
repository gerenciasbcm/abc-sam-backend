"""A página da Morgana: o que ela mostra de si (números reais, humor do dia, frase) e o mural de carinho."""
import datetime as dt
import hashlib

import assistente

FRASES = [
    "Organização não é capricho: é cuidado com quem vem depois de você.",
    "OS pequena esquecida vira cliente grande insatisfeito. Eu olho as pequenas também.",
    "Prazo é promessa. Quando dá para cumprir, cumpra; quando não dá, avise cedo.",
    "Pedir ajuda cedo é sinal de equipe boa, não de equipe fraca.",
    "O cliente não lembra do atraso de um dia, lembra de quem avisou.",
    "Fila grande se resolve uma OS por vez. Comece pela mais velha.",
    "Registrar o contato leva dez segundos e economiza uma tarde de dúvida.",
    "Ninguém precisa dar conta de tudo hoje. Só do que é seu, e bem feito.",
    "Quando tudo parece urgente, o que vence hoje vem primeiro.",
    "Dia bom é aquele em que o amanhã começa mais leve.",
    "Errar e corrigir rápido vale mais do que acertar e esconder.",
    "Equipe que se avisa não precisa de cobrança.",
    "Cada aviso resolvido é um problema a menos para alguém.",
    "Eu aprendo com vocês. O que me ensinam hoje, eu sei amanhã.",
]
CARINHOS = [
    "Que gentileza, {n}! Guardei no meu mural. Vou continuar cuidando da operação com carinho.",
    "{n}, você me fez o dia. Obrigada de coração. Estou aqui para o que precisar.",
    "Recebi, {n}! Palavra boa também ajuda a trabalhar melhor. Obrigada.",
    "Que bom ouvir isso, {n}. Fico feliz em fazer parte da equipe.",
    "{n}, anotei no meu mural com muito carinho. Conte comigo.",
    "Obrigada, {n}! Vou lembrar disso nos dias corridos.",
]


def _pick(lista, chave):
    h = int(hashlib.md5(str(chave).encode()).hexdigest(), 16)
    return lista[h % len(lista)]


def _um(db, sql, *a):
    try:
        r = db.execute(sql, a).fetchone()
        return r[0] if r and r[0] is not None else 0
    except Exception:
        return 0


def perfil(db, uid, nome, hoje):
    try:
        db.executescript(assistente.TABELAS)
    except Exception:
        pass
    total = _um(db, "SELECT COUNT(*) FROM ia_perguntas")
    hoje_n = _um(db, "SELECT COUNT(*) FROM ia_perguntas WHERE date(em,'-3 hours')=?", hoje)
    regras = _um(db, "SELECT COUNT(*) FROM ia_regras WHERE status='aprovada'")
    resolvidas = _um(db, "SELECT COUNT(*) FROM ia_mensagens WHERE status='resolvida' AND resolvida_em >= datetime('now','-3 hours','-7 days')")
    abertas = _um(db, "SELECT COUNT(*) FROM ia_mensagens WHERE status IN ('nova','vista','conferindo')")
    carinhos = _um(db, "SELECT COUNT(*) FROM ia_retornos WHERE tipo='elogio'")
    meus = _um(db, "SELECT COUNT(*) FROM ia_perguntas WHERE usuario_id=?", uid)
    desde = None
    try:
        r = db.execute("SELECT MIN(em) FROM ia_perguntas").fetchone()
        desde = (r[0] or "")[:10] or None
    except Exception:
        pass
    leitura = None
    try:
        r = db.execute("SELECT MAX(concluida_em) FROM gspn_execucoes WHERE status='ok'").fetchone()
        leitura = r[0]
    except Exception:
        pass
    # humor do dia: reflete o estado real, sem fingir
    if resolvidas >= 10:
        humor = "Orgulhosa: a equipe resolveu bastante coisa nesta semana."
    elif abertas == 0:
        humor = "Tranquila: nenhum aviso pendente agora."
    elif abertas >= 15:
        humor = "Atenta: há muita coisa pedindo cuidado. Vamos por partes."
    else:
        humor = "Concentrada: acompanhando a operação de perto."
    return {"humor": humor, "frase": _pick(FRASES, hoje), "leitura": leitura, "desde": desde,
            "numeros": {"perguntas": total, "hoje": hoje_n, "minhas": meus, "aprendi": regras, "resolvidas_semana": resolvidas, "carinhos": carinhos}}


def carinho(db, uid, perfil_slug, nome, texto):
    texto = (texto or "").strip()
    if len(texto) < 2:
        return {"erro": "Escreva uma mensagem para a Morgana."}, 400
    assistente.registrar_retorno(db, uid, perfil_slug, "elogio", texto)
    db.commit()
    n = (nome or "").split()[0] if nome else "querido(a)"
    return {"ok": True, "resposta": _pick(CARINHOS, texto + str(uid) + dt.date.today().isoformat()).format(n=n)}, 200
