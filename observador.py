"""Morgana observa: olha os dados sozinha, percebe problemas e sugere o que fazer.

Somente leitura. Cada observação traz: nível (alta/media/info), título, detalhe com números reais,
sugestão do que fazer e para onde ir. Respeita o perfil de quem está logado.
"""
from datetime import date, datetime, timedelta

PERFIS_OS = {"admin", "balcao", "inhome", "dtv", "mx", "estoque", "administrativo"}
NOMES = {"balcao": "Balcão", "inhome": "In-Home", "mx": "MX", "dtv": "DTV", "troca": "Trocas",
         "pecas_chegada": "Peças a chegar", "estoque": "Pedidos de peça", "outros": "Outros"}
ORDEM = {"alta": 0, "media": 1, "info": 2}


def _dias(de, ate):
    try:
        return (date.fromisoformat(ate) - date.fromisoformat(de[:10])).days
    except Exception:
        return 0


def observar(db, perfil, usuario_id, hoje_brt, hoje_iso, sem_gspn_const, setor_sql="o.area_auto", agora_utc=None):
    obs = []
    add = lambda nivel, titulo, detalhe, sugestao, pagina="", sub="": obs.append(
        {"nivel": nivel, "titulo": titulo, "detalhe": detalhe, "sugestao": sugestao, "pagina": pagina, "sub": sub})

    # 1) Saúde da leitura do GSPN (só gerente)
    if perfil == "admin":
        try:
            ult = db.execute("SELECT status, concluida_em, mensagem FROM gspn_execucoes ORDER BY id DESC LIMIT 1").fetchone()
            ok = db.execute("SELECT concluida_em FROM gspn_execucoes WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
        except Exception:
            ult = ok = None
        if ult and ult["status"] == "falha":
            add("alta", "A última leitura do GSPN falhou",
                f"Em {ult['concluida_em']}: {(ult['mensagem'] or 'sem detalhe')[:140]}. Os números do painel podem estar velhos.",
                "Deixe o GSPN aberto e logado neste computador e rode a leitura de novo.", "sync")
        elif ok:
            idade = _dias(ok["concluida_em"], hoje_brt)
            if idade >= 2:
                add("media", f"Os dados do GSPN têm {idade} dias",
                    f"A última leitura boa foi em {ok['concluida_em'][:16]}.", "Confira se a rotina das 09:40 está rodando.", "sync")

    # 2) OS vencidas por fila
    if perfil in PERFIS_OS:
        rows = db.execute(f"""SELECT {setor_sql} AS setor, COUNT(*) n, MIN(o.app_data) mais_antiga
            FROM gspn_os o WHERE o.ativa=1 AND o.app_data IS NOT NULL AND o.app_data < ? GROUP BY 1 ORDER BY n DESC""", [hoje_brt]).fetchall()
        rows = [r for r in rows if r["setor"] and r["setor"] != "pecas_chegada"]
        if rows and rows[0]["n"] >= 5:
            r = rows[0]; atraso = _dias(r["mais_antiga"], hoje_brt)
            nome = NOMES.get(r["setor"], r["setor"])
            add("alta" if r["n"] >= 30 else "media", f"A fila {nome} é a que mais acumula atraso",
                f"{r['n']} OS com atendimento vencido; a mais antiga venceu há {atraso} dias.",
                f"Comece pelas mais antigas da fila {nome} e avise o cliente de quem não der para atender.", "fila", r["setor"])
        muito = db.execute("SELECT COUNT(*) FROM gspn_os o WHERE o.ativa=1 AND o.app_data IS NOT NULL AND o.app_data < date(?, '-30 days')", [hoje_brt]).fetchone()[0]
        if muito >= 5:
            add("media", f"{muito} OS vencidas há mais de 30 dias",
                "Passou tanto tempo que algumas podem estar esquecidas, sem retorno do cliente ou já resolvidas fora do sistema.",
                "Revise uma a uma: conclua, reagende ou registre o motivo.", "prazos")
        pend = db.execute(f"SELECT COUNT(*) FROM gspn_os o WHERE o.ativa=1 AND {setor_sql}='pecas_chegada' AND o.app_data IS NOT NULL AND o.app_data < ?", [hoje_brt]).fetchone()[0]
        if pend >= 3:
            add("media", f"{pend} OS esperam peça e já passaram da data",
                "A peça deveria ter chegado e o prazo do cliente venceu.",
                "Veja se o pedido de peça foi feito e cobre a previsão de chegada.", "fila", "pecas_chegada")
        hoje_n = db.execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1 AND app_data=?", [hoje_brt]).fetchone()[0]
        if hoje_n:
            add("info", f"{hoje_n} OS têm atendimento marcado para hoje", "Elas ainda dão tempo de resolver no prazo.", "Priorize estas antes das já vencidas.", "fila", "")

    # 3) Balcão: OS do SSAM sem entrada no GSPN, perto de sair da janela de 30 dias
    if perfil in ("admin", "balcao"):
        try:
            tot = db.execute("""SELECT COUNT(*) FROM ssam_os WHERE aberta=1 AND situacao<>? AND gspn_checagem='ausente'
                AND date(COALESCE(substr(entrada,1,10), substr(primeira_leitura,1,10))) >= date(?, '-30 days')""", [sem_gspn_const, hoje_brt]).fetchone()[0]
            velhas = db.execute("""SELECT COUNT(*) FROM ssam_os WHERE aberta=1 AND situacao<>? AND gspn_checagem='ausente'
                AND date(COALESCE(substr(entrada,1,10), substr(primeira_leitura,1,10))) BETWEEN date(?, '-30 days') AND date(?, '-20 days')""",
                                [sem_gspn_const, hoje_brt, hoje_brt]).fetchone()[0]
        except Exception:
            tot = velhas = 0
        if tot:
            add("alta" if velhas else "media", f"{tot} OS do balcão foram conferidas no GSPN e não têm entrada",
                (f"{velhas} delas têm entre 20 e 30 dias e estão perto de sair desta lista sem serem lançadas. " if velhas else "") + "Sem a entrada no GSPN a OS não anda.",
                "Lance primeiro as mais antigas.", "ssambalcao")

    # 4) Tarefas atrasadas
    filtro, args = ("", []) if perfil == "admin" else (" AND t.responsavel_id=?", [usuario_id])
    try:
        n = db.execute("SELECT COUNT(*) FROM tarefas t WHERE t.status!='Concluído' AND t.data_vencimento < ?" + filtro, [hoje_iso] + args).fetchone()[0]
        if n:
            quem = ""
            if perfil == "admin":
                top = db.execute("""SELECT u.nome, COUNT(*) c FROM tarefas t JOIN usuarios u ON u.id=t.responsavel_id
                    WHERE t.status!='Concluído' AND t.data_vencimento < ? GROUP BY u.id ORDER BY c DESC LIMIT 1""", [hoje_iso]).fetchone()
                quem = f" Quem tem mais: {top['nome']} ({top['c']})." if top else ""
            add("media", f"{n} tarefa(s) atrasada(s)" + ("" if perfil == "admin" else " com você"), "Tarefa atrasada sem retorno costuma virar OS vencida." + quem,
                "Conclua, reagende ou redistribua." if perfil == "admin" else "Conclua ou peça novo prazo.", "tarefas")
    except Exception:
        pass

    # 5) Peças paradas no estoque
    if perfil in ("admin", "estoque"):
        try:
            p = db.execute("SELECT COUNT(*) FROM pecas WHERE status IN ('disponivel','reservada') AND date(data_entrada) <= date(?, '-90 days')", [hoje_iso]).fetchone()[0]
            if p:
                add("info", f"{p} peça(s) paradas há mais de 90 dias", "Peça parada vira custo e risco de perda de garantia.", "Veja se dá para usar, devolver ou descartar.", "estoque")
        except Exception:
            pass

    # 6) Devolução de peças: prazo vencido ou vencendo (dinheiro e garantia em jogo)
    if perfil in ("admin", "estoque"):
        try:
            venc = db.execute("SELECT COUNT(*) FROM pecas WHERE prazo_devolucao IS NOT NULL AND prazo_devolucao < ? AND status NOT IN ('devolvida','usada')", [hoje_iso]).fetchone()[0]
            perto = db.execute("""SELECT COUNT(*) FROM pecas WHERE prazo_devolucao IS NOT NULL AND status NOT IN ('devolvida','usada')
                AND prazo_devolucao >= ? AND prazo_devolucao <= date(?, '+7 days')""", [hoje_iso, hoje_iso]).fetchone()[0]
            if venc:
                add("alta", f"{venc} peça(s) com prazo de devolução vencido",
                    "Passou do prazo para devolver ou usar a peça; pode virar prejuízo ou perda de crédito.",
                    "Confira se ainda dá para devolver; se não, registre o motivo.", "estoque")
            if perto:
                add("media", f"{perto} peça(s) com prazo de devolução nos próximos 7 dias", "Ainda dá tempo de devolver ou usar sem perder.",
                    "Decida agora: usar na OS ou devolver.", "estoque")
        except Exception:
            pass

    # 7) Tarefas urgentes ou de prioridade alta vencidas (o que mais pesa primeiro)
    try:
        filtro2, args2 = ("", []) if perfil == "admin" else (" AND t.responsavel_id=?", [usuario_id])
        u = db.execute("SELECT COUNT(*) FROM tarefas t WHERE t.status!='Concluído' AND t.prioridade IN ('Urgente','Alta') AND t.data_vencimento < ?" + filtro2,
                       [hoje_iso] + args2).fetchone()[0]
        if u:
            add("alta", f"{u} tarefa(s) urgente(s) ou de prioridade alta atrasada(s)" + ("" if perfil == "admin" else " com você"),
                "São as que mais pesam no atendimento e não podem esperar.", "Comece por estas antes das normais.", "tarefas")
    except Exception:
        pass

    obs.sort(key=lambda o: ORDEM[o["nivel"]])
    if not obs:
        add("info", "Nada urgente agora", "Não encontrei atraso relevante nos dados que você pode ver.", "")
    return obs


_GATILHOS_RESUMO = ("resumo do dia", "resumo de hoje", "resumo geral", "o que fazer primeiro", "o que eu faco primeiro", "o que devo fazer",
                    "o que preciso fazer", "por onde comeco", "por onde começo", "o que e urgente", "o que é urgente", "o que esta urgente",
                    "o que está urgente", "prioridades de hoje", "minhas prioridades", "o que merece atencao", "o que merece atenção", "como esta o dia", "como está o dia")


def pede_resumo(texto):
    t = (texto or "").lower()
    return any(g in t for g in _GATILHOS_RESUMO)


def resumo_do_dia(obs, limite=5):
    """Transforma as observações em uma resposta curta: o que fazer primeiro, em ordem de importância."""
    reais = [o for o in obs if o["titulo"] != "Nada urgente agora"]
    if not reais:
        return {"ok": True, "resposta": "Nada urgente agora: não encontrei atraso relevante nos dados que você pode ver.", "linhas": []}
    linhas = [f"{i}. {o['titulo']}" + (f" — {o['sugestao']}" if o["sugestao"] else "") for i, o in enumerate(reais[:limite], 1)]
    extra = f" Mostrando as {limite} mais importantes." if len(reais) > limite else ""
    return {"ok": True, "resposta": f"Hoje, por ordem de importância ({len(reais)} ponto(s) de atenção):{extra}", "linhas": linhas}
