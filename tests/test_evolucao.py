import sqlite3, unittest
import assistente, evolucao


def banco():
    db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
    assistente.garantir_tabelas(db); evolucao.garantir(db)
    return db


def perg(db, texto, entendeu=0, util=None):
    db.execute("INSERT INTO ia_perguntas (texto, entendeu, util) VALUES (?,?,?)", [texto, entendeu, util])


class TestCiclo(unittest.TestCase):
    def test_ciclo_registra_e_propoe_so_apos_repeticao(self):
        db = banco(); perg(db, "garantia estendida?")
        r = evolucao.rodar_ciclo(db); self.assertEqual(r["status"], "ok"); self.assertEqual(r["propostas_novas"], 0)
        perg(db, "Garantia estendida?")
        r = evolucao.rodar_ciclo(db); self.assertEqual(r["propostas_novas"], 1)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM ia_ciclos WHERE status='ok'").fetchone()[0], 2)

    def test_nao_duplica_proposta(self):
        db = banco()
        for _ in range(3): perg(db, "tem fila de recall?")
        evolucao.rodar_ciclo(db); evolucao.rodar_ciclo(db)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM ia_propostas").fetchone()[0], 1)

    def test_nao_ajudou_vira_revisao(self):
        db = banco(); perg(db, "x pergunta", 1, 0); perg(db, "x pergunta", 1, 0)
        evolucao.rodar_ciclo(db)
        self.assertEqual(db.execute("SELECT tipo FROM ia_propostas").fetchone()[0], "revisao")

    def test_sugestao_de_usuario_vira_proposta(self):
        db = banco(); db.execute("INSERT INTO ia_retornos (tipo, texto) VALUES ('sugestao','mostrar foto do aparelho')")
        evolucao.rodar_ciclo(db)
        self.assertEqual(db.execute("SELECT tipo FROM ia_propostas").fetchone()[0], "sugestao_usuario")

    def test_aviso_ignorado_3x_vira_proposta(self):
        db = banco()
        for i in range(3): evolucao.registrar_feedback_aviso(db, i, f"{10+i} OS paradas", False)
        evolucao.rodar_ciclo(db)
        self.assertEqual(db.execute("SELECT tipo FROM ia_propostas").fetchone()[0], "aviso_ruido")

    def test_aprovar_e_recusar_gravam_historico(self):
        db = banco()
        for _ in range(2): perg(db, "algo novo")
        evolucao.rodar_ciclo(db); pid = db.execute("SELECT id FROM ia_propostas").fetchone()[0]
        self.assertEqual(evolucao.decidir_proposta(db, pid, "aprovar", 1), "aprovada")
        self.assertIsNone(evolucao.decidir_proposta(db, pid, "apagar", 1))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM ia_alteracoes").fetchone()[0], 1)

    def test_reavalia_reabre_se_problema_voltou_e_resolve_se_nao(self):
        db = banco()
        for _ in range(2): perg(db, "algo novo")
        evolucao.rodar_ciclo(db); pid = db.execute("SELECT id FROM ia_propostas").fetchone()[0]
        evolucao.decidir_proposta(db, pid, "aprovar", 1)
        db.execute("UPDATE ia_propostas SET decidida_em=datetime('now','-2 days')")
        db.execute("UPDATE ia_erros SET ultima_em=datetime('now','-3 days')")
        evolucao.rodar_ciclo(db)
        self.assertEqual(db.execute("SELECT estado FROM ia_propostas").fetchone()[0], "resolvida")
        db.execute("UPDATE ia_propostas SET estado='aprovada'"); db.execute("UPDATE ia_erros SET ultima_em=datetime('now')")
        evolucao.rodar_ciclo(db)
        self.assertEqual(db.execute("SELECT estado FROM ia_propostas").fetchone()[0], "reaberta")

    def test_continuidade_e_alerta(self):
        db = banco()
        self.assertTrue(evolucao.painel(db)["atrasado"])
        self.assertIsNotNone(evolucao.rodar_se_atrasado(db))
        self.assertIsNone(evolucao.rodar_se_atrasado(db))
        self.assertFalse(evolucao.painel(db)["atrasado"])

    def test_permissoes_semeadas_sem_codigo(self):
        db = banco()
        n = {r["acao"]: r["nivel"] for r in db.execute("SELECT acao, nivel FROM ia_permissoes")}
        self.assertEqual(n["alterar_codigo"], "proibida"); self.assertEqual(n["aplicar_regra"], "aprovacao")


class TestQuisDizer(unittest.TestCase):
    def test_sugere_parecida(self):
        db = banco(); s = assistente.SUGESTOES[0]
        self.assertIn(s, evolucao.parecidas(db, s[:-2] + "xx"))
    def test_nada_para_texto_curto(self):
        self.assertEqual(evolucao.parecidas(banco(), "a"), [])


class TestAprendizado(unittest.TestCase):
    def test_ensinar_cria_regra_aprovada_que_responde(self):
        db = banco()
        for _ in range(2): perg(db, "Qual o horario da loja?")
        evolucao.rodar_ciclo(db); pid = db.execute("SELECT id FROM ia_propostas").fetchone()[0]
        self.assertEqual(evolucao.decidir_proposta(db, pid, "ensinar", 1, "Das 9h às 18h."), "aprovada")
        self.assertEqual(assistente.regra_aprovada(db, "Qual o horario da loja?")["resposta"], "Das 9h às 18h.")
        self.assertIsNone(evolucao.decidir_proposta(db, pid, "ensinar", 1, "  "))

    def test_ensinar_so_vale_para_regra(self):
        db = banco(); db.execute("INSERT INTO ia_retornos (tipo, texto) VALUES ('sugestao','x y z')")
        evolucao.rodar_ciclo(db); pid = db.execute("SELECT id FROM ia_propostas").fetchone()[0]
        self.assertIsNone(evolucao.decidir_proposta(db, pid, "ensinar", 1, "resposta"))

    def test_sinonimo_so_vale_depois_de_aprovado(self):
        db = banco()
        evolucao.registrar_sinonimo(db, "OS que vencem hj", "quais OS vencem hoje?")
        self.assertIsNone(evolucao.sinonimo_aprovado(db, "OS que vencem hj"))
        evolucao.registrar_sinonimo(db, "OS que vencem hj", "quais OS vencem hoje?")
        evolucao.rodar_ciclo(db)
        row = db.execute("SELECT id, tipo FROM ia_propostas").fetchone(); self.assertEqual(row["tipo"], "sinonimo")
        self.assertIsNone(evolucao.sinonimo_aprovado(db, "OS que vencem hj"))
        evolucao.decidir_proposta(db, row["id"], "aprovar", 1)
        self.assertEqual(evolucao.sinonimo_aprovado(db, "os que vencem hj"), "quais OS vencem hoje?")

    def test_sinonimo_recusado_nao_vale(self):
        db = banco()
        for _ in range(2): evolucao.registrar_sinonimo(db, "aaa bbb", "ccc ddd")
        evolucao.rodar_ciclo(db); pid = db.execute("SELECT id FROM ia_propostas").fetchone()[0]
        evolucao.decidir_proposta(db, pid, "recusar", 1)
        self.assertIsNone(evolucao.sinonimo_aprovado(db, "aaa bbb"))

    def test_sinonimo_igual_ou_vazio_ignorado(self):
        db = banco()
        self.assertFalse(evolucao.registrar_sinonimo(db, "abc def", "ABC  def"))
        self.assertFalse(evolucao.registrar_sinonimo(db, "abc def", ""))


class TestOpiniao(unittest.TestCase):
    def _props(self, db, n, tipo="regra", estado="aprovada"):
        for i in range(n):
            db.execute("INSERT INTO ia_propostas (origem_chave,tipo,titulo,impacto,esforco,risco,estado,decidida_em) VALUES (?,?,?,?,?,?,?,datetime('now'))",
                       [f"x{tipo}{estado}{i}", tipo, "t", 3, 2, 1, estado])

    def test_sem_historico_confianca_baixa(self):
        db = banco(); p = {"tipo": "regra", "impacto": 1, "esforco": 2, "risco": 1}
        self.assertEqual(evolucao.opiniao(p, evolucao.perfil_decisoes(db))["confianca"], "baixa")

    def test_aprende_gosto_aprova_mais(self):
        db = banco(); self._props(db, 4, "regra", "aprovada")
        pf = evolucao.perfil_decisoes(db); p = {"tipo": "regra", "impacto": 2, "esforco": 2, "risco": 1}
        o = evolucao.opiniao(p, pf)
        self.assertEqual(o["recomendacao"], "aprovar"); self.assertEqual(o["confianca"], "alta")
        self.assertEqual(evolucao._ajuste(pf, "regra"), 2)

    def test_aprende_gosto_recusa_mais(self):
        db = banco(); self._props(db, 4, "aviso_ruido", "recusada")
        pf = evolucao.perfil_decisoes(db); p = {"tipo": "aviso_ruido", "impacto": 2, "esforco": 2, "risco": 1}
        self.assertEqual(evolucao.opiniao(p, pf)["recomendacao"], "recusar")
        self.assertEqual(evolucao._ajuste(pf, "aviso_ruido"), -2)

    def test_poucas_decisoes_nao_ajusta(self):
        db = banco(); self._props(db, 2, "regra", "aprovada")
        self.assertEqual(evolucao._ajuste(evolucao.perfil_decisoes(db), "regra"), 0)

    def test_painel_traz_opiniao_e_fila_reordena(self):
        db = banco(); self._props(db, 4, "revisao", "recusada")
        for _ in range(2): perg(db, "algo xyz", 1, 0)
        for _ in range(2): perg(db, "outra coisa qq")
        evolucao.rodar_ciclo(db)
        pr = evolucao.painel(db)["propostas"]
        self.assertTrue(all("opiniao" in x for x in pr))
        self.assertEqual(pr[0]["tipo"], "regra")  # revisão recusada 4x desce na fila
