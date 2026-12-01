"""Indicadores Samsung (scorecard do parceiro): cada perfil vê só os índices do seu setor; admin vê todos.
Dados: indicadores_base.json enviados pelo admin e guardados só no banco (tabela indicadores_dados); nada de números no repositório."""
import json
import os
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS indicadores_dados (
    id INTEGER PRIMARY KEY CHECK (id = 1), conteudo TEXT NOT NULL, atualizado_em TEXT, atualizado_por INTEGER
);
"""
BRT = timezone(timedelta(hours=-3))

T = ["balcao", "inhome", "mx", "dtv", "estoque"]
SETORES = {
    "ftc_hc": ["balcao", "inhome", "mx", "dtv"], "ftc_hc_vd": ["dtv", "inhome"], "ftc_hc_da": ["inhome"],
    "ftc_so": ["balcao", "inhome", "mx", "dtv"], "ftc_vd": ["dtv", "inhome"], "ftc_da": ["inhome"],
    "sdr_hhp": ["mx", "balcao"], "sdr_prem": ["mx", "balcao"], "sdr_hhp_ta": ["mx", "balcao"], "sdr_prem_ta": ["mx", "balcao"],
    "sdr_vd_ci": ["dtv", "balcao"], "v1": ["inhome"], "v1_mx": ["inhome", "mx"], "v1_vd": ["inhome", "dtv"],
    "d1": ["inhome"], "d3": ["inhome"], "d1sc": ["inhome"],
    "rtat_mx": ["mx", "balcao"], "rtat_vd": ["dtv", "balcao"], "rtat_vd_ci": ["dtv", "balcao"], "rtat_vd_ih": ["inhome", "dtv"], "rtat_da": ["inhome"],
    "rrr30": T[:4], "rrr_q": T[:4], "rrr_mx": ["mx", "balcao"], "rrr_mx_q": ["mx", "balcao"], "rrr_vd": ["dtv", "inhome"], "rrr_vd_q": ["dtv", "inhome"],
    "rrr_da": ["inhome"], "rrr_da_q": ["inhome"], "da_hass": ["inhome"], "eco_vd": ["dtv", "inhome"], "eco_fold": ["mx", "balcao"],
    "sr_pba": ["estoque", "mx"], "sr_abn": ["estoque"], "upc": ["estoque"], "sr_port": ["estoque"],
    "po_sd": ["estoque", "balcao"], "po_ih": ["estoque", "inhome"], "po_11": ["estoque"],
    "fill": ["estoque"], "fill_mx": ["estoque", "mx"], "fill_vd": ["estoque", "dtv"], "fill_da": ["estoque", "inhome"],
    "rnps": T[:4], "cmi": T[:4], "oow_ap": ["balcao", "inhome"],
    "stcm_r": ["balcao", "inhome"], "stcm_d": ["balcao", "inhome"], "wait": ["balcao", "inhome", "estoque"], "inter": ["balcao", "inhome"], "saw": ["balcao", "mx"],
}
# o = o que significa · m = como melhorar (mostrado quando está fora da meta) · p = parabéns (quando bate a meta)
TEXTO = {
    "ftc": ("Resolver o problema do cliente já na primeira visita ou atendimento, sem retorno.",
            "Antes de sair, confira se a peça certa foi pedida e se há acessórios/ferramentas. Se faltar peça, agende só quando ela chegar. Faça o happy call no mesmo dia.",
            "Primeira visita resolvendo — continue conferindo a peça antes de agendar."),
    "sdr": ("Parte dos reparos concluídos dentro do prazo de serviço.",
            "Olhe a fila GSPN todos os dias por ordem de antiguidade e trate primeiro as OS mais antigas. Peça aguardando há muito tempo: cobre o estoque.",
            "Reparos dentro do prazo. Mantenha a rotina de olhar as mais antigas primeiro."),
    "rtat": ("Dias entre a abertura e a conclusão do reparo de orçamento. Menor é melhor.",
             "Apresente o orçamento no mesmo dia em que ele fica pronto e cobre resposta em 48 h. Use a Mesa de orçamentos para ver quem está parado.",
             "Orçamentos andando rápido. Mantenha a apresentação no mesmo dia."),
    "rrr": ("Aparelhos que voltam com o mesmo defeito em até 30 dias. Menor é melhor.",
            "Teste o aparelho completo antes de entregar e registre o que foi feito. Nos retornos, descubra a causa antes de repetir o reparo.",
            "Poucos retornos — o teste final está funcionando."),
    "peca": ("Eficiência no pedido e no recebimento de peças.",
             "Faça os pedidos cedo (antes das 11h) e confira diariamente os pedidos pendentes. Peça em falta: avise o atendimento para reagendar.",
             "Pedidos e peças em dia. Continue pedindo cedo."),
    "qual": ("Satisfação do cliente e qualidade do atendimento.",
             "Retorne o contato rápido, avise o cliente do andamento e confirme a retirada. Responda a pesquisa negativa do cliente em até 1 dia útil.",
             "Cliente satisfeito — parabéns, continue assim."),
}
DICAS = {
    "oow_ap": ("Orçamentos aprovados pelo cliente sobre os apresentados.",
               "Apresente o orçamento por telefone/WhatsApp no mesmo dia, explique o defeito e o prazo, e ofereça pagamento facilitado. Faça um segundo contato em 48 h.",
               "Boa taxa de aprovação dos orçamentos — parabéns!"),
    "rnps": ("Nota de recomendação dada pelos clientes (R-NPS).",
             "Leia as respostas ruins, ligue para o cliente e corrija a causa. Os motivos mais comuns são demora e falta de aviso.",
             "Clientes recomendando a loja — parabéns!"),
    "wait": ("Tempo de espera, em dias. Menor é melhor.",
             "Atualize o cliente a cada 2 dias e não deixe OS aguardando peça sem previsão. Cobre o estoque das peças atrasadas.",
             "Espera dentro da meta."),
    "inter": ("Quantidade de contatos necessários por OS. Menor é melhor.",
              "Passe o status completo na primeira ligação (peça, prazo, valor) para o cliente não precisar ligar de novo.",
              "Poucos contatos por OS — ótimo."),
    "saw": ("Taxa de rejeição. Menor é melhor.",
            "Confira o preenchimento da OS (defeito, peça, fotos) antes de enviar; a maior parte das rejeições é erro de cadastro.",
            "Poucas rejeições — preenchimento correto."),
    "po_11": ("Pedidos de peça feitos antes das 11h.",
              "Monte a lista de peças logo no início do dia e envie antes das 11h. Quem pedir mais tarde só chega no dia seguinte.",
              "Pedidos no horário — ótimo."),
    "fill": ("Parte das peças pedidas que o fornecedor realmente atendeu.",
             "Esse índice depende em parte da Samsung, mas confira os pedidos pendentes e substitua a peça quando houver alternativa. Registre as faltas recorrentes.",
             "Peças sendo atendidas."),
}
FAMILIA_TEXTO = {"FTC": "ftc", "Velocidade": "sdr", "Perfeição": "rrr", "Peças": "peca", "Qualidade": "qual"}


def _texto(k):
    if k["id"] in DICAS:
        return DICAS[k["id"]]
    if k["id"].startswith("rtat"):
        return TEXTO["rtat"]
    if k["id"].startswith("sdr"):
        return TEXTO["sdr"]
    return TEXTO[FAMILIA_TEXTO.get(k["familia"], "qual")]


def _carregar(db):
    r = db.execute("SELECT conteudo, atualizado_em FROM indicadores_dados WHERE id=1").fetchone()
    if r:
        return json.loads(r["conteudo"]), r["atualizado_em"]
    return {"indicadores": []}, None   # os números ficam só no banco (o repositório é público); o admin envia pelo PUT


def registrar(app, get_db, requer_auth, rows_to_list):
    from flask import request, jsonify, g

    @app.route("/api/indicadores", methods=["GET"])
    @requer_auth()
    def indicadores_listar():
        db = get_db()
        dados, _ = _carregar(db)
        perfil = g.perfil
        saida = []
        for k in dados["indicadores"]:
            setores = SETORES.get(k["id"], ["balcao"])
            if perfil != "admin" and perfil not in setores:
                continue
            o, m, p = _texto(k)
            saida.append({**k, "setores": setores, "o_que": o, "como_melhorar": m, "parabens": p})
        return jsonify({"parceiro": dados.get("parceiro"), "atualizado": dados.get("atualizado"), "perfil": perfil, "indicadores": saida})

    @app.route("/api/indicadores", methods=["PUT"])
    @requer_auth("admin")
    def indicadores_atualizar():
        b = request.get_json(silent=True) or {}
        if not isinstance(b.get("indicadores"), list) or not b["indicadores"]:
            return jsonify({"erro": "Envie {indicadores: [...]} no mesmo formato do arquivo base"}), 400
        db = get_db()
        db.execute("""INSERT INTO indicadores_dados (id, conteudo, atualizado_em, atualizado_por) VALUES (1,?,?,?)
                      ON CONFLICT(id) DO UPDATE SET conteudo=excluded.conteudo, atualizado_em=excluded.atualizado_em, atualizado_por=excluded.atualizado_por""",
                   (json.dumps(b, ensure_ascii=False), datetime.now(BRT).strftime("%Y-%m-%d %H:%M:%S"), g.usuario_id))
        db.commit()
        return jsonify({"ok": True, "total": len(b["indicadores"])})
