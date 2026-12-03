"""Iniciativa da Morgana, parte 2: placar por pessoa, estilo de decisão do gerente, resumo semanal e cobrança educada."""
import datetime as dt
import notificacoes
import previsao

DDL = "CREATE TABLE IF NOT EXISTS ia_placar (data TEXT, usuario_id INTEGER, abertas INTEGER, vencidas INTEGER, PRIMARY KEY (data, usuario_id));"
TIPOS = {"sem_resp": "OS sem responsável", "sobrecarga": "sobrecarga de pessoas", "vencidas": "OS vencidas", "paradas": "OS paradas",
         "modelo": "modelos que atrasam", "amanha": "vencimentos de amanhã"}
TOM_PADRAO = "Oi {nome}! A OS {os} está parada há {dias} dias no mesmo status. Precisa de ajuda ou de alguma peça? Se já resolveu, é só atualizar a situação."


def garantir(db):
    db.executescript(DDL)


def _d(s):
    return dt.date.fromisoformat(s)


# ── 2) Placar por pessoa ────────────────────────────────────────────────────
def snapshot(db, hoje):
    garantir(db)
    for x in previsao.carga(db, hoje):
        db.execute("INSERT OR REPLACE INTO ia_placar (data, usuario_id, abertas, vencidas) VALUES (?,?,?,?)", (hoje, x["id"], x["abertas"], x["vencidas"]))


def placar(db, hoje):
    """Evolução de cada pessoa em ~7 dias. delta negativo de vencidas = melhorou."""
    garantir(db)
    de = (_d(hoje) - dt.timedelta(days=7)).isoformat()
    out = []
    for x in previsao.carga(db, hoje):
        ant = db.execute("SELECT abertas, vencidas FROM ia_placar WHERE usuario_id=? AND data<=? AND data<? ORDER BY data DESC LIMIT 1", (x["id"], de, hoje)).fetchone() \
            or db.execute("SELECT abertas, vencidas FROM ia_placar WHERE usuario_id=? AND data<? ORDER BY data ASC LIMIT 1", (x["id"], hoje)).fetchone()
        res = db.execute("SELECT COUNT(*) FROM ia_mensagens WHERE usuario_id=? AND status='resolvida' AND resolvida_em>=?", (x["id"], de)).fetchone()[0]
        out.append({"nome": x["nome"], "abertas": x["abertas"], "vencidas": x["vencidas"], "resolvidos_semana": res,
                    "delta_vencidas": (x["vencidas"] - ant["vencidas"]) if ant else None})
    out.sort(key=lambda p: (p["delta_vencidas"] if p["delta_vencidas"] is not None else 0, -p["resolvidos_semana"]))
    return out


def destaque(pl):
    m = [p for p in pl if p["delta_vencidas"] is not None and p["delta_vencidas"] < 0]
    return m[0] if m else None


# ── 4) Estilo de decisão do gerente ─────────────────────────────────────────
def estilo(db):
    out = []
    for tipo, nome in TIPOS.items():
        r = db.execute("SELECT SUM(status IN ('aceita')) a, SUM(status='descartada') d FROM ia_reflexoes WHERE tipo=?", (tipo,)).fetchone()
        a, d = (r["a"] or 0), (r["d"] or 0)
        n = a + d
        sit = "normal"
        if n >= 3 and a / n < 0.2:
            sit = "parei"
        elif n >= 3 and a / n >= 0.8:
            sit = "prioridade"
        if n:
            out.append({"tipo": tipo, "nome": nome, "aceitas": a, "descartadas": d, "situacao": sit})
    return out


def situacao_tipo(db, tipo):
    return next((e["situacao"] for e in estilo(db) if e["tipo"] == tipo), "normal")


# ── 5) Resumo semanal ───────────────────────────────────────────────────────
def resumo_semanal(db, hoje):
    de = (_d(hoje) - dt.timedelta(days=7)).isoformat()
    linhas = []
    for r in db.execute("SELECT chave, alvo FROM ia_metas ORDER BY chave"):
        ant = db.execute("SELECT valor FROM ia_metricas WHERE chave=? AND data<=? ORDER BY data DESC LIMIT 1", (r["chave"], de)).fetchone() \
            or db.execute("SELECT valor FROM ia_metricas WHERE chave=? AND data<? ORDER BY data ASC LIMIT 1", (r["chave"], hoje)).fetchone()
        atual = db.execute("SELECT valor FROM ia_metricas WHERE chave=? ORDER BY data DESC LIMIT 1", (r["chave"],)).fetchone()
        if atual:
            nome = {"sem_resp": "OS sem responsável", "vencidas": "OS vencidas", "paradas": "OS paradas", "sobrecarga": "Pessoas sobrecarregadas"}.get(r["chave"], r["chave"])
            seta = ""
            if ant and ant["valor"] != atual["valor"]:
                seta = f" (era {ant['valor']}, {'melhorou' if atual['valor'] < ant['valor'] else 'piorou'})"
            linhas.append(f"{nome}: {atual['valor']}{seta}; meta {r['alvo']}.")
    s = db.execute("SELECT COUNT(*) n, SUM(status='aceita') a, SUM(resultado='melhorou') m, SUM(resultado='piorou') p FROM ia_reflexoes WHERE data>=? AND status<>'info'", (de,)).fetchone()
    if s["n"]:
        linhas.append(f"Sugeri {s['n']} coisa(s); você aceitou {s['a'] or 0}. Das conferidas, melhoraram {s['m'] or 0} e pioraram {s['p'] or 0}.")
    d = destaque(placar(db, hoje))
    if d:
        linhas.append(f"Destaque da semana: {d['nome'].split()[0]}, que reduziu {abs(d['delta_vencidas'])} OS vencida(s). Vale reconhecer.")
    for e in estilo(db):
        if e["situacao"] == "parei":
            linhas.append(f"Parei de sugerir {e['nome']}: você costuma descartar. Me diga se mudou de ideia.")
    if not linhas:
        linhas.append("Ainda não tenho dados de uma semana inteira. Volto a resumir quando tiver.")
    return f"Morgana · resumo da semana até {hoje[8:10]}/{hoje[5:7]}", linhas


def semanal_automatico(db, hoje):
    """Segunda-feira (ou 1ª vez em 6 dias): guarda o resumo e manda no Teams, se estiver configurado."""
    de = (_d(hoje) - dt.timedelta(days=6)).isoformat()
    if _d(hoje).weekday() != 0 or db.execute("SELECT 1 FROM ia_reflexoes WHERE tipo='semanal' AND data>=?", (de,)).fetchone():
        return False
    t, l = resumo_semanal(db, hoje)
    db.execute("INSERT INTO ia_reflexoes (data, tipo, titulo, observacao, status) VALUES (?,?,?,?,?)", (hoje, "semanal", t, "\n".join(l), "info"))
    url = notificacoes.get(db, "teams_webhook")
    if url:
        try:
            notificacoes.enviar_teams(url, t, l, "Resumo semanal automático da Morgana. Só consulta.")
        except Exception:
            pass
    return True


# ── 6) Cobrança educada (liga só depois do gerente aprovar o tom) ───────────
def cobranca_config(db):
    return {"ativa": notificacoes.get(db, "cobranca_ativa") == "1", "tom": notificacoes.get(db, "cobranca_tom") or TOM_PADRAO}


def salvar_cobranca(db, ativa, tom):
    tom = (tom or "").strip()[:400] or TOM_PADRAO
    if "{os}" not in tom:
        return False
    notificacoes.put(db, "cobranca_tom", tom)
    notificacoes.put(db, "cobranca_ativa", "1" if ativa else None)
    return True


def _montar(tom, nome, os_, dias, n):
    return tom.replace("{nome}", nome).replace("{os}", str(os_)).replace("{dias}", str(dias)).replace("{n}", str(n))


def exemplo(db):
    return _montar(cobranca_config(db)["tom"], "Carlos", "4181234567", 6, 3)


def cobranca(db, uid, nome, hoje):
    """Aviso educado para o funcionário com OS parada, no tom que o gerente aprovou. Só se estiver ligada."""
    cfg = cobranca_config(db)
    if not cfg["ativa"]:
        return None
    es = previsao.estagnadas(db, hoje, uid, 5)
    if not es:
        return None
    p = (nome or "").split(" ")[0] or "Oi"
    a = es[0]
    return {"chave": "cobranca_parada", "tipo": "cobranca_parada", "gravidade": "atencao",
            "titulo": f"{len(es)} OS sua(s) parada(s) além do normal",
            "corpo": _montar(cfg["tom"], p, a["so_nro"], a["dias"], len(es)),
            "passos": ["Abra a OS e veja o que está esperando (peça, cliente ou aprovação)", "Atualize a situação ou registre o contato", "Se estiver travado, toque em Preciso de ajuda"],
            "linhas": [f"{x['so_nro']} · {x['cliente'] or '—'} · {x['modelo'] or '—'} · \"{x['status']}\" há {x['dias']} dias" for x in es[:3]], "pagina": "fila", "sub": ""}


def painel_extra(db, hoje):
    pl = placar(db, hoje)
    return {"placar": pl, "destaque": (destaque(pl) or {}).get("nome"), "estilo": estilo(db), "cobranca": {**cobranca_config(db), "exemplo": exemplo(db)}}
