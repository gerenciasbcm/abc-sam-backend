"""Notificações da Morgana: resumo da manhã no Teams (webhook de canal) e verificação dos avisos novos.
O webhook é configurado pelo gerente. Só vai o resumo da operação (nomes e números de OS, sem dados pessoais de cliente)."""
import datetime as dt
import json
import re
import urllib.error
import urllib.request

import gestao
import previsao

TABELA = "CREATE TABLE IF NOT EXISTS ia_config (chave TEXT PRIMARY KEY, valor TEXT, atualizado_em TEXT DEFAULT (datetime('now')));"
# Endereços que o plano gratuito do PythonAnywhere consegue alcançar e que o Teams usa para webhook/Workflows.
HOSTS_OK = (".webhook.office.com", ".api.powerplatform.com", ".logic.azure.com", ".webhook.office365.com")


def garantir(db):
    db.executescript(TABELA)


def get(db, chave):
    garantir(db)
    r = db.execute("SELECT valor FROM ia_config WHERE chave=?", (chave,)).fetchone()
    return r["valor"] if r else None


def put(db, chave, valor):
    garantir(db)
    if valor is None:
        db.execute("DELETE FROM ia_config WHERE chave=?", (chave,))
    else:
        db.execute("INSERT INTO ia_config (chave, valor, atualizado_em) VALUES (?,?,datetime('now')) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor, atualizado_em=excluded.atualizado_em", (chave, valor))
    db.commit()


def url_valida(url):
    m = re.match(r"^https://([a-z0-9.-]+)(:\d+)?/", (url or "").strip(), re.I)
    return bool(m) and any(m.group(1).lower().endswith(h) for h in HOSTS_OK)


def _mascara(url):
    return re.sub(r"(https://[^/]+/).*", r"\1…", url or "")


def estado(db):
    u = get(db, "teams_webhook")
    return {"configurado": bool(u), "destino": _mascara(u) if u else None, "ultimo_envio": get(db, "teams_ultimo_envio"), "hosts_aceitos": list(HOSTS_OK)}


def montar_cartao(titulo, linhas, rodape=""):
    corpo = [{"type": "TextBlock", "text": titulo, "weight": "Bolder", "size": "Medium", "wrap": True}]
    corpo += [{"type": "TextBlock", "text": l, "wrap": True, "spacing": "Small"} for l in linhas]
    if rodape:
        corpo.append({"type": "TextBlock", "text": rodape, "isSubtle": True, "size": "Small", "wrap": True})
    return {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None,
            "content": {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4", "body": corpo}}]}


def enviar_teams(url, titulo, linhas, rodape=""):
    """Devolve (ok, mensagem). Nunca levanta erro."""
    if not url_valida(url):
        return False, "Endereço do Teams não aceito. Use o link do webhook/Workflows do canal."
    try:
        req = urllib.request.Request(url, data=json.dumps(montar_cartao(titulo, linhas, rodape)).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=8) as r:
            return (200 <= r.status < 300), f"Teams respondeu {r.status}"
    except urllib.error.HTTPError as e:
        return False, f"O Teams recusou ({e.code}). Confira se o link do Workflows ainda está ativo."
    except Exception as e:
        return False, f"Não consegui falar com o Teams: {type(e).__name__}"


def resumo_manha(db, hoje, setor_sql):
    """Texto do resumo diário: operação, equipe e pontos de decisão."""
    eq = previsao.carga(db, hoje)
    tot_v = sum(x["vencidas"] for x in eq)
    linhas = []
    w = previsao.o_que_mudou(db, hoje)
    if w:
        linhas.append(f"Desde {w['desde'][8:10]}/{w['desde'][5:7]}: entraram {w['novas']} OS, saíram {w['encerradas']}; abertas hoje: {w['total_agora']}, vencidas: {w['vencidas_agora']}.")
    top = [x for x in eq if x["abertas"]][:6]
    if top:
        linhas.append("Equipe: " + "; ".join(f"{x['nome'].split()[0]} {x['abertas']} abertas/{x['vencidas']} vencidas" + (" (sobrecarregado)" if x["sobrecarregado"] else "") for x in top))
    ops = gestao.analisar_operacao(db, hoje, setor_sql)
    for o in ops[:4]:
        linhas.append(f"• {o['titulo']}. {o['hipotese']} Sugestão: {o['sugestao']}")
    graves = previsao._q(db, "SELECT COUNT(*) n FROM ia_mensagens WHERE gravidade='grave' AND status IN ('nova','vista','adiada')")
    if graves and graves[0]["n"]:
        linhas.append(f"{graves[0]['n']} aviso(s) grave(s) ainda sem ação na equipe.")
    if not linhas:
        linhas.append("Sem leituras suficientes para um resumo hoje.")
    return f"Morgana · resumo de {hoje[8:10]}/{hoje[5:7]}" + (f" · {tot_v} OS vencidas" if tot_v else ""), linhas


def enviar_resumo_diario(db, hoje, setor_sql, forcar=False):
    """Envia no máximo uma vez por dia. Devolve (enviado, mensagem)."""
    url = get(db, "teams_webhook")
    if not url:
        return False, "Teams não configurado."
    if not forcar and get(db, "teams_ultimo_envio") == hoje:
        return False, "Já enviado hoje."
    titulo, linhas = resumo_manha(db, hoje, setor_sql)
    ok, msg = enviar_teams(url, titulo, linhas, "Mensagem automática da Morgana (ABC SAM). Só consulta: nada foi alterado no GSPN.")
    if ok:
        put(db, "teams_ultimo_envio", hoje)
    return ok, msg


# ── Aviso pessoal: um link de Teams por pessoa (fluxo "Publicar em um chat" do Workflows) ──
def _chave(uid):
    return f"teams_pessoa_{int(uid)}"


def pessoas(db):
    garantir(db)
    us = db.execute("SELECT u.id, u.nome, p.slug perfil FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE COALESCE(u.ativo,1)=1 ORDER BY u.nome").fetchall()
    return [{"id": u["id"], "nome": u["nome"], "perfil": u["perfil"], "configurado": bool(get(db, _chave(u["id"]))),
             "ultimo_envio": get(db, _chave(u["id"]) + "_envio")} for u in us]


def enviar_pessoal(db, uid, hoje, setor_sql, forcar=False):
    """Manda à pessoa os avisos abertos dela (graves e de atenção). Uma vez por dia."""
    import mensagens
    url = get(db, _chave(uid))
    if not url:
        return False, "Sem Teams configurado para esta pessoa."
    if not forcar and get(db, _chave(uid) + "_envio") == hoje:
        return False, "Já enviado hoje."
    u = db.execute("SELECT u.nome, p.slug perfil FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE u.id=?", (uid,)).fetchone()
    if not u:
        return False, "Pessoa não encontrada."
    lista, _ = mensagens.gerar(db, uid, u["perfil"], u["nome"], hoje, setor_sql)
    abertas = [m for m in lista if m["status"] in ("nova", "vista", "conferindo")]
    if not abertas:
        return False, "Sem avisos abertos para enviar."
    linhas = []
    for m in abertas[:5]:
        linhas.append(f"• {m['titulo']}" + (f": {m['passos'][0]}" if m.get("passos") else ""))
    if len(abertas) > 5:
        linhas.append(f"... e mais {len(abertas) - 5} no painel (Avisos da Morgana).")
    nome1 = (u["nome"] or "").split()[0] if u["nome"] else ""
    ok, msg = enviar_teams(url, f"Morgana · bom dia, {nome1}. {len(abertas)} aviso(s) para você", linhas, "Abra o painel para marcar como feito ou pedir ajuda.")
    if ok:
        put(db, _chave(uid) + "_envio", hoje)
    return ok, msg


def enviar_pessoais_todos(db, hoje, setor_sql):
    n = 0
    for p in pessoas(db):
        if p["configurado"]:
            try:
                n += 1 if enviar_pessoal(db, p["id"], hoje, setor_sql)[0] else 0
            except Exception:
                pass
    return n
