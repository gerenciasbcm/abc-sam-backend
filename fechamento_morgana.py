"""Morgana e o fechamento financeiro (somente gerente/admin).
Responde com os números reais do fechamento (fech_*): resumo do mês, receita, lucro, despesas, taxas, peças,
formas de pagamento, pendências, inconsistências, cortesias e comparação entre meses. Nunca inventa: se não há dado, diz."""
import datetime as dt
import re
import unicodedata

import fechamento

MESES = {"janeiro": 1, "jan": 1, "fevereiro": 2, "fev": 2, "marco": 3, "mar": 3, "abril": 4, "abr": 4, "maio": 5, "mai": 5,
         "junho": 6, "jun": 6, "julho": 7, "jul": 7, "agosto": 8, "ago": 8, "setembro": 9, "set": 9, "outubro": 10, "out": 10,
         "novembro": 11, "nov": 11, "dezembro": 12, "dez": 12}
NOME_MES = ["", "janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]

# Palavras que indicam pergunta financeira (para não roubar perguntas operacionais).
FINANCEIRO = re.compile(r"\b(fechamento|lucro|lucros|receita|receitas|faturamento|faturou|faturamos|faturei|despesa|despesas|"
                        r"margem|balanco|resultado do mes|resultado de|resultado financeiro|resultado de caixa|caixa do mes|"
                        r"taxa do cartao|taxas do cartao|taxas de cartao|taxa de cartao|mao de obra|parcela|parcelas|divida|"
                        r"cortesia|cortesias|quanto (a gente |nos |eu |a loja )?(recebe|receb|ganh|gast|entr|sai|lucr|fatur)\w*|"
                        r"quanto (foi|foram|deu|deram) (de |o |a |os |as )?(lucro|receita|despesa|custo|gasto)\w*)\b")


def _n(t):
    t = unicodedata.normalize("NFD", (t or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]+", " ", t).strip()


def _meses_com_dado(db):
    try:
        return [r["mes"] for r in db.execute("SELECT mes FROM fech_meses UNION SELECT mes FROM fech_lancamentos ORDER BY mes")]
    except Exception:
        return []


def _rotulo(mes):
    a, m = mes.split("-")
    return f"{NOME_MES[int(m)]} de {a}"


def _mes_pedido(tn, hoje, dados):
    """Devolve (mes 'AAAA-MM' ou None, explicito: bool, ano_citado)."""
    ano = re.search(r"\b(20\d{2})\b", tn)
    ref = dt.date.fromisoformat(hoje)
    atual = ref.strftime("%Y-%m")
    if re.search(r"\bmes passado\b|\bmes anterior\b|\bultimo mes\b", tn):
        p = (ref.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
        return p, True
    if re.search(r"\b(este|esse|neste|nesse|deste) mes\b|\bmes atual\b|\bmes corrente\b", tn):
        return atual, True
    for nome, n in MESES.items():
        if re.search(rf"\b{nome}\b", tn):
            a = int(ano.group(1)) if ano else None
            if a is None:
                # o mais recente com dado nesse mês; senão o ano da data de hoje
                cand = [m for m in dados if int(m[5:7]) == n]
                a = int(cand[-1][:4]) if cand else ref.year
            return f"{a}-{n:02d}", True
    if dados:
        return dados[-1], False
    return atual, False


def _val(x):
    return x or 0


def _q(db, sql, *a):
    try:
        return db.execute(sql, a).fetchall()
    except Exception:
        return []


def _linhas_resumo(r):
    brl = fechamento.brl
    ls = [f"Receita total: {brl(r['receita_total'])} ({r['qtd_os']} OS/vendas" + (f", mais {r['qtd_fora']} fora do caixa" if r.get('qtd_fora') else "") + ")",
          f"Custo das peças: {brl(r['custo_pecas'])}",
          f"Taxas de cartão: {brl(r['taxas_cartao'])}",
          f"Lucro bruto: {brl(r['lucro_bruto'])}",
          f"Despesas da loja: {brl(r['despesas'])}",
          f"Lucro líquido: {brl(r['lucro_liquido'])}"]
    if r.get("parcelas_divida"):
        ls.append(f"Parcelas de dívida (saída de caixa): {brl(r['parcelas_divida'])} → resultado de caixa {brl(r['resultado_caixa'])}")
    return ls


def _visao(db, mes, hoje, dados):
    brl = fechamento.brl
    r = fechamento.resumo_mes(db, mes)
    if r.get("legado") and r.get("lucro_bruto") is None:
        return {"resposta": f"Para {_rotulo(mes)} só tenho o resumo antigo, sem lançamentos detalhados.", "linhas": []}
    parcial = mes == dt.date.fromisoformat(hoje).strftime("%Y-%m")
    ls = _linhas_resumo(r)
    pend = r.get("itens_a_identificar") or 0
    inc = fechamento.consistencia(db, mes)
    extra = []
    if pend:
        extra.append(f"{pend} item(ns) a conferir/identificar")
    if inc:
        extra.append(f"{len(inc)} inconsistência(s) no lançamento")
    sinal = "positivo" if (r["lucro_liquido"] or 0) >= 0 else "negativo"
    txt = f"Fechamento de {_rotulo(mes)}{' (mês em andamento)' if parcial else ''}: lucro líquido {brl(r['lucro_liquido'])} ({sinal}) sobre receita de {brl(r['receita_total'])}."
    if extra:
        txt += " Atenção: " + " e ".join(extra) + "."
    # compara com o mês anterior disponível
    ant = [m for m in dados if m < mes]
    if ant:
        ra = fechamento.resumo_mes(db, ant[-1])
        if ra.get("lucro_liquido") is not None and r.get("lucro_liquido") is not None and not ra.get("legado"):
            d = r["lucro_liquido"] - ra["lucro_liquido"]
            txt += f" Contra {_rotulo(ant[-1])}: lucro líquido {'+' if d >= 0 else ''}{brl(d)}" + (" (mês anterior fechado inteiro, este ainda não)" if parcial else "") + "."
    return {"resposta": txt, "linhas": ls}


def _detalhe(db, mes, bloco, rotulo):
    brl = fechamento.brl
    rows = _q(db, "SELECT descricao, valor, data, situacao FROM fech_itens WHERE mes=? AND bloco=? AND ativo=1 ORDER BY COALESCE(valor,0) DESC", mes, bloco)
    total = sum(_val(r["valor"]) for r in rows)
    ls = [f"{(r['descricao'] or 'sem descrição')[:50]}: {brl(r['valor'])}" + (f" ({r['situacao']})" if r["situacao"] and r["situacao"] != "pago" else "") for r in rows[:8]]
    if len(rows) > 8:
        ls.append(f"... e mais {len(rows) - 8} item(ns)")
    return total, len(rows), ls


def responder(db, tn, uid, hoje, ctx=None):
    """Devolve dict (resposta, linhas, intencao) ou None se não é pergunta de fechamento. Só chamar para admin."""
    dados = _meses_com_dado(db)
    seguimento = False
    m_seg = re.match(r"^e (?:em |no |do |de |na |da )?(?:mes (?:de )?)?(\w+)(?: de (20\d{2}))?$", tn)
    if ctx and ctx[0] == "fech" and m_seg and (m_seg.group(1) in MESES or tn in ("e no mes passado", "e o mes passado", "e esse mes", "e este mes")):
        seguimento = True
    if not seguimento and not FINANCEIRO.search(tn) and not re.search(r"\b(recebemos|recebeu|receberam|entrou|entraram)\b.*\b(mes|novembro|outubro|dezembro)\b", tn):
        return None
    # perguntas que parecem financeiras mas são operacionais não passam: "quantas despesas de OS" não existe; "prazo" etc. ficam fora
    if re.search(r"\b(prazo|vencid|rodizio|responsavel|fila|tarefa)\b", tn) and "fechamento" not in tn and "lucro" not in tn:
        return None
    if not dados:
        return {"resposta": "Ainda não há lançamentos de fechamento no sistema. Importe o mês em Fechamento para eu responder.", "linhas": [], "intencao": "fech"}
    topico = ctx[1] if (seguimento and ctx) else None
    mes, explicito = _mes_pedido(tn, hoje, dados)
    brl = fechamento.brl
    if mes not in dados:
        return {"resposta": f"Não tenho lançamentos de {_rotulo(mes)} no fechamento. Meses disponíveis: " + ", ".join(_rotulo(m) for m in dados[-6:]) + ".", "linhas": [], "intencao": "fech"}
    r = fechamento.resumo_mes(db, mes)
    detalhado = not (r.get("legado") and r.get("lucro_bruto") is None)

    def out(txt, ls=None, top="visao"):
        return {"resposta": txt, "linhas": ls or [], "intencao": "fech", "alvo": top, "pagina": "fechamento"}

    t = topico or ""
    if not seguimento:
        if re.search(r"compar|versus|\bvs\b|evolu|cresc|melhor mes|pior mes|cada mes|por mes|todos os meses|historico|acumulad|total do ano|no ano|ate agora|mes a mes|serie", tn):
            t = "comparar"
        elif re.search(r"inconsist|erro|divergen|batendo|bate\b|confere|conferem", tn):
            t = "inconsistencia"
        elif re.search(r"a conferir|a identificar|pendenc|para decidir|em aberto|falta (identificar|conferir)", tn):
            t = "pendencia"
        elif re.search(r"despesa|gasto|gastamos|saida", tn):
            t = "despesa"
        elif re.search(r"taxa", tn):
            t = "taxa"
        elif re.search(r"mao de obra|samsung (pag|dev)|garantia.*(recebe|valor)", tn):
            t = "mo"
        elif re.search(r"custo.*pec|pecas.*custo|gasto com pecas|custo das pecas", tn):
            t = "pecas"
        elif re.search(r"parcela|divida|emprestimo|financiamento", tn):
            t = "divida"
        elif re.search(r"cortesia", tn):
            t = "cortesia"
        elif re.search(r"cartao|pix|dinheiro|forma.*pagamento|como (recebemos|pagaram)|recebido em", tn):
            t = "formas"
        elif re.search(r"quantas (os|vendas)|numero de os|quantidade de os|volume", tn):
            t = "qtd"
        elif re.search(r"\b(receita|faturamento|faturou|faturamos|faturei|recebemos|recebeu|entrou|entraram)\b|quanto .*(receb|entr|fatur)", tn) and not re.search(r"lucro|fechamento", tn):
            t = "receita"
        elif re.search(r"\b(lucro|lucros|margem|resultado)\b", tn) and not re.search(r"fechamento", tn):
            t = "lucro"
        else:
            t = "visao"
    if not detalhado:
        return out(f"Para {_rotulo(mes)} só tenho o resumo antigo (sem lançamentos). Lucro bruto não disponível.", [], t)

    if t == "comparar":
        ls, melhor, pior = [], None, None
        base = [m for m in dados if not fechamento.resumo_mes(db, m).get("legado")] or dados
        ant = None
        for m in base[-8:]:
            x = fechamento.resumo_mes(db, m)
            if x.get("lucro_liquido") is None:
                continue
            var = "" if ant is None else f" ({'+' if x['lucro_liquido'] - ant >= 0 else ''}{brl(x['lucro_liquido'] - ant)} vs mês anterior)"
            ls.append(f"{_rotulo(m)}: receita {brl(x['receita_total'])}, lucro líquido {brl(x['lucro_liquido'])}{var}")
            ant = x["lucro_liquido"]
            if melhor is None or x["lucro_liquido"] > melhor[1]:
                melhor = (m, x["lucro_liquido"])
            if pior is None or x["lucro_liquido"] < pior[1]:
                pior = (m, x["lucro_liquido"])
        if not ls:
            return out("Não tenho meses detalhados suficientes para comparar.", [], t)
        parcial = dt.date.fromisoformat(hoje).strftime("%Y-%m")
        txt = f"Comparando os meses lançados: melhor lucro líquido em {_rotulo(melhor[0])} ({brl(melhor[1])}), menor em {_rotulo(pior[0])} ({brl(pior[1])})."
        if parcial in base:
            txt += " O mês atual ainda está em andamento, então a comparação com ele é parcial."
        return out(txt, ls, t)
    if t == "inconsistencia":
        inc = fechamento.consistencia(db, mes)
        if not inc:
            return out(f"O fechamento de {_rotulo(mes)} está consistente: totais batem com as formas de pagamento e nenhuma OS aparece em dois meses.", [], t)
        return out(f"Encontrei {len(inc)} inconsistência(s) em {_rotulo(mes)}. Confira em Fechamento > Para Decidir.", [f"OS {i.get('numero') or '?'}: {i['detalhe']}" for i in inc[:8]], t)
    if t == "pendencia":
        rows = _q(db, "SELECT descricao, valor, situacao, bloco FROM fech_itens WHERE mes=? AND ativo=1 AND (situacao='a conferir' OR bloco='pendencia') ORDER BY COALESCE(valor,0) DESC", mes)
        lanc = _q(db, "SELECT numero, cliente, total_recebido FROM fech_lancamentos WHERE mes=? AND ativo=1 AND situacao='a conferir' LIMIT 8", mes)
        if not rows and not lanc:
            return out(f"Sem pendências em {_rotulo(mes)}: nada a conferir ou identificar.", [], t)
        ls = [f"{(x['descricao'] or 'sem descrição')[:50]}: {brl(x['valor'])}" for x in rows[:8]] + [f"OS {x['numero']} ({x['cliente'] or 's/ cliente'}): {brl(x['total_recebido'])} a conferir" for x in lanc]
        return out(f"{_rotulo(mes).capitalize()} tem {len(rows)} item(ns) pendente(s) e {len(lanc)} lançamento(s) a conferir. Decida em Fechamento > Para Decidir.", ls, t)
    if t == "despesa":
        tot, n, ls = _detalhe(db, mes, "despesa", "despesas")
        if not n:
            return out(f"Não há despesas da loja lançadas em {_rotulo(mes)}.", [], t)
        pct = f", equivalente a {tot / r['receita_total']:.0%} da receita" if r["receita_total"] else ""
        return out(f"Despesas da loja em {_rotulo(mes)}: {brl(tot)} em {n} item(ns){pct}. As maiores:", ls, t)
    if t == "taxa":
        tot, n, ls = _detalhe(db, mes, "taxa_cartao", "taxas")
        pct = f" ({tot / r['cartao']:.1%} do que entrou no cartão)" if r["cartao"] else ""
        return out(f"Taxas de cartão em {_rotulo(mes)}: {brl(tot)}{pct}.", ls, t)
    if t == "mo":
        tot, n, ls = _detalhe(db, mes, "mo_samsung", "mão de obra")
        return out(f"Mão de obra Samsung (garantia) em {_rotulo(mes)}: {brl(tot)} em {n} item(ns).", ls, t)
    if t == "pecas":
        pct = f", {r['custo_pecas'] / r['receita_total']:.0%} da receita" if r["receita_total"] else ""
        return out(f"Custo das peças em {_rotulo(mes)}: {brl(r['custo_pecas'])}{pct}.", [], t)
    if t == "divida":
        tot, n, ls = _detalhe(db, mes, "saida_nao_despesa", "parcelas")
        if not n:
            return out(f"Sem parcelas de dívida ou saídas que não são despesa em {_rotulo(mes)}.", [], t)
        return out(f"Saídas de caixa que não são despesa em {_rotulo(mes)}: {brl(tot)}. Resultado de caixa depois delas: {brl(r['resultado_caixa'])}.", ls, t)
    if t == "cortesia":
        rows = _q(db, "SELECT numero, cliente, cortesia, motivo_cortesia FROM fech_lancamentos WHERE mes=? AND ativo=1 AND COALESCE(cortesia,0)>0 ORDER BY cortesia DESC", mes)
        if not rows:
            return out(f"Sem cortesias lançadas em {_rotulo(mes)}.", [], t)
        tot = sum(x["cortesia"] for x in rows)
        return out(f"Cortesias em {_rotulo(mes)}: {brl(tot)} em {len(rows)} OS.", [f"OS {x['numero']}: {brl(x['cortesia'])}" + (f" — {x['motivo_cortesia']}" if x["motivo_cortesia"] else "") for x in rows[:8]], t)
    if t == "formas":
        tot = (r["cartao"] or 0) + (r["dinheiro"] or 0) + (r["pix"] or 0) + (r["pix_maquina"] or 0)
        if not tot:
            return out(f"Sem recebimentos lançados em {_rotulo(mes)}.", [], t)
        ls = [f"{n}: {brl(v)} ({v / tot:.0%})" for n, v in (("Cartão", r["cartao"]), ("Dinheiro", r["dinheiro"]), ("Pix", r["pix"]), ("Pix na máquina", r["pix_maquina"])) if v]
        return out(f"Recebimentos de {_rotulo(mes)} por forma de pagamento (total {brl(tot)}):", ls, t)
    if t == "qtd":
        media = f", ticket médio {brl(r['receita_total'] / r['qtd_os'])}" if r["qtd_os"] else ""
        return out(f"{_rotulo(mes).capitalize()} tem {r['qtd_os']} OS/vendas lançadas{media}.", [], t)
    if t == "receita":
        return out(f"Receita de {_rotulo(mes)}: {brl(r['receita_total'])} ({r['qtd_os']} OS/vendas, mais {brl(r['mo_samsung'])} de mão de obra Samsung incluída).", [f"Cartão {brl(r['cartao'])}, dinheiro {brl(r['dinheiro'])}, pix {brl(r['pix'])}, pix máquina {brl(r['pix_maquina'])}"], t)
    if t == "lucro":
        pct = f" ({r['lucro_liquido'] / r['receita_total']:.0%} de margem)" if r["receita_total"] else ""
        return out(f"Lucro líquido de {_rotulo(mes)}: {brl(r['lucro_liquido'])}{pct}. Lucro bruto {brl(r['lucro_bruto'])}, depois de peças e taxas; despesas {brl(r['despesas'])}.", [], t)
    v = _visao(db, mes, hoje, dados)
    return out(v["resposta"], v["linhas"], "visao")
