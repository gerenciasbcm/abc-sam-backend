import sqlite3, unittest
import assistente

def banco():
    db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE gspn_os (so_nro TEXT, cliente TEXT, modelo TEXT, status TEXT, app_data TEXT, ativa INTEGER, area_auto TEXT, motivo TEXT, criado TEXT, tipo_servico TEXT);
    CREATE TABLE tarefas (titulo TEXT, status TEXT, data_vencimento TEXT, responsavel_id INTEGER);
    CREATE TABLE pecas (data_entrada TEXT);
    CREATE TABLE ssam_os (aberta INTEGER, situacao TEXT, entrada TEXT, primeira_leitura TEXT, gspn_checagem TEXT);
    INSERT INTO gspn_os (so_nro,cliente,modelo,status,app_data,ativa,area_auto) VALUES ('1','A','M1','Pendente','2026-12-02',1,NULL),('2','B','M2','Pendente','2026-11-20',1,'pecas_chegada'),('3','C','M3','Pendente','2026-11-10',0,'pecas_chegada');
    INSERT INTO tarefas VALUES ('t1','Pendente','2026-11-30',1),('t2','Pendente','2026-11-30',2);
    """)
    return db

def r(texto, perfil="admin", uid=1):
    return assistente.responder(banco(), texto, perfil, uid, "2026-12-02", "2026-12-02", "No GSPN")

class TestAssistente(unittest.TestCase):
    def test_vencem_hoje(self):
        x = r("Quais OS vencem hoje?"); self.assertTrue(x["ok"]); self.assertIn("1 OS", x["resposta"])
    def test_vencidas_ignora_inativas(self):
        self.assertIn("1 OS", r("quantas OS estão com prazo vencido?")["resposta"])
    def test_aguardando_peca(self):
        self.assertIn("1 OS", r("quantas os aguardando peça")["resposta"])
    def test_tarefas_so_as_proprias(self):
        self.assertIn("1 tarefa", r("tarefas atrasadas", perfil="balcao", uid=2)["resposta"])
        self.assertIn("2 tarefa", r("tarefas atrasadas", perfil="admin")["resposta"])
    def test_financeiro_negado_a_nao_admin(self):
        x = r("qual o faturamento?", perfil="balcao"); self.assertFalse(x["ok"])
    def test_balcao_negado_a_outros(self):
        self.assertFalse(r("balcão sem gspn", perfil="mx")["ok"])
    def test_nao_entendeu(self):
        x = r("qual a cor do céu"); self.assertFalse(x["ok"]); self.assertIn("Ainda não entendi", x["resposta"])

class TestPalavraAmbigua(unittest.TestCase):
    def test_receita_de_bolo_nao_e_financeiro(self):
        x = r("receita de bolo"); self.assertIn("Ainda não entendi", x["resposta"])


class TestConsultas(unittest.TestCase):
    def test_os_pelo_numero(self):
        db = banco(); db.execute("INSERT INTO gspn_os (so_nro,cliente,modelo,status,app_data,ativa,area_auto) VALUES ('4170000001','Maria','SM-A1','Pendente','2026-12-05',1,'mx')"); db.commit()
        x = assistente.responder(db, "o que tem na OS 4170000001?", "admin", 1, "2026-12-02", "2026-12-02", "No GSPN")
        self.assertIn("Maria", x["resposta"]); self.assertIn("MX", x["resposta"])
    def test_os_inexistente(self):
        self.assertIn("Não achei", r("status da OS 9999999999")["resposta"])
    def test_quantas_por_fila(self):
        db = banco(); db.execute("INSERT INTO gspn_os (so_nro,cliente,modelo,status,app_data,ativa,area_auto) VALUES ('7','Z','SM-B','Pendente','2026-11-01',1,'mx')"); db.commit()
        x = assistente.responder(db, "quantas OS tem no MX?", "admin", 1, "2026-12-02", "2026-12-02", "No GSPN")
        self.assertIn("1 OS ativas, 1 com atendimento vencido", x["resposta"])
    def test_fila_negada_a_perfil_sem_acesso(self):
        self.assertFalse(r("quantas OS no MX", perfil="outro")["ok"])


class TestMemoriaValidada(unittest.TestCase):
    def setUp(self):
        self.db = banco(); assistente.garantir_tabelas(self.db)
    def test_regra_pendente_nao_responde(self):
        assistente.propor_regra(self.db, 2, "Qual o horário da loja?", "Das 9h às 18h.")
        self.assertIsNone(assistente.regra_aprovada(self.db, "qual o horario da loja"))
    def test_regra_aprovada_responde_e_ignora_acento_e_caixa(self):
        rid = assistente.propor_regra(self.db, 2, "Qual o horário da loja?", "Das 9h às 18h.")
        self.assertEqual(assistente.decidir_regra(self.db, rid, "aprovar", 1), "aprovada")
        self.assertEqual(assistente.regra_aprovada(self.db, "QUAL O HORARIO DA LOJA?")["resposta"], "Das 9h às 18h.")
    def test_nova_versao_substitui_a_anterior(self):
        a = assistente.propor_regra(self.db, 2, "horario", "Das 9h às 18h."); assistente.decidir_regra(self.db, a, "aprovar", 1)
        b = assistente.propor_regra(self.db, 2, "horario", "Das 8h às 17h."); assistente.decidir_regra(self.db, b, "aprovar", 1)
        self.assertEqual(assistente.regra_aprovada(self.db, "horario")["resposta"], "Das 8h às 17h.")
        self.assertEqual(self.db.execute("SELECT status, versao FROM ia_regras WHERE id=?", [a]).fetchone()["status"], "substituida")
        self.assertEqual(self.db.execute("SELECT versao FROM ia_regras WHERE id=?", [b]).fetchone()["versao"], 2)
    def test_rejeitada_e_desativada_nao_respondem(self):
        a = assistente.propor_regra(self.db, 2, "teste um", "x resposta"); assistente.decidir_regra(self.db, a, "rejeitar", 1)
        b = assistente.propor_regra(self.db, 2, "teste dois", "y resposta"); assistente.decidir_regra(self.db, b, "aprovar", 1); assistente.decidir_regra(self.db, b, "desativar", 1)
        self.assertIsNone(assistente.regra_aprovada(self.db, "teste um")); self.assertIsNone(assistente.regra_aprovada(self.db, "teste dois"))
    def test_acao_invalida(self):
        a = assistente.propor_regra(self.db, 2, "abc def", "resposta"); self.assertIsNone(assistente.decidir_regra(self.db, a, "apagar", 1))
    def test_proposta_vazia_recusada(self):
        self.assertIsNone(assistente.propor_regra(self.db, 2, "", "x"))
    def test_metricas(self):
        assistente.registrar_pergunta(self.db, 1, "admin", "quantas os", True, False)
        i = assistente.registrar_pergunta(self.db, 1, "admin", "blablabla", False, False)
        self.db.execute("UPDATE ia_perguntas SET util=0 WHERE id=?", [i])
        m = assistente.metricas(self.db)
        self.assertEqual((m["perguntas"], m["entendidas"], m["pct_entendidas"], m["avaliadas"], m["uteis"]), (2, 1, 50, 1, 0))
        self.assertEqual(m["mais_nao_entendidas"][0]["texto"], "blablabla")


class TestMorganaV2(unittest.TestCase):
    def test_corrige_digitacao(self):
        import assistente
        self.assertIn("vencidas", assistente._corrigir("quantas os vencdas"))
        self.assertIn("aguardando", assistente._corrigir("os aguardnado peca"))

    def test_nao_corrige_numero_nem_palavra_curta(self):
        import assistente
        self.assertEqual(assistente._corrigir("os 4176967395 mx"), "os 4176967395 mx")

    def test_os_por_nome_do_cliente(self):
        db = banco(); db.execute("INSERT INTO gspn_os (so_nro,cliente,modelo,status,app_data,ativa,area_auto) VALUES ('4170000009','Maria Souza','SM-A1','Pendente','2026-12-05',1,'mx')"); db.commit()
        x = assistente.responder(db, "OS da maria", "mx", 1, "2026-12-02", "2026-12-02", "No GSPN")
        self.assertTrue(x["ok"]); self.assertIn("Maria Souza", x["linhas"][0])
    def test_vencidas_por_fila(self):
        db = banco(); db.execute("INSERT INTO gspn_os (so_nro,cliente,modelo,status,app_data,ativa,area_auto) VALUES ('8','Z','SM-B','Pendente','2026-11-01',1,'mx')"); db.commit()
        x = assistente.responder(db, "OS vencdas no MX", "admin", 1, "2026-12-02", "2026-12-02", "No GSPN")
        self.assertIn("MX: 1 OS vencidas", x["resposta"])


class TestRetornoEWeb(unittest.TestCase):
    def test_elogio_e_guardado(self):
        db = banco(); x = assistente.responder(db, "Parabéns, muito bom!", "balcao", 2, "2026-12-02", "2026-12-02", "No GSPN")
        self.assertEqual(x["tipo"], "retorno"); self.assertIn("obrigada", x["resposta"].lower())
        self.assertEqual(db.execute("SELECT tipo FROM ia_retornos").fetchone()["tipo"], "elogio")
    def test_sugestao_e_guardada_para_o_gerente(self):
        db = banco(); x = assistente.responder(db, "Sugestão: mostrar o telefone do cliente na fila", "mx", 3, "2026-12-02", "2026-12-02", "No GSPN")
        self.assertIn("gerente", x["resposta"]); self.assertEqual(db.execute("SELECT tipo, perfil FROM ia_retornos").fetchone()["tipo"], "sugestao")
    def test_pergunta_nao_vira_elogio(self):
        db = banco(); x = assistente.responder(db, "quantas OS vencem hoje, obrigado?", "admin", 1, "2026-12-02", "2026-12-02", "No GSPN")
        self.assertNotEqual(x.get("tipo"), "retorno")
    def test_web_mostra_fonte_com_resultados(self):
        db = banco()
        falso = lambda q: {"ok": True, "resultados": [{"titulo": "T", "trecho": "x", "url": "https://exemplo.com"}], "fonte": "Google", "link": "https://www.google.com/search?q=" + q, "consulta": q}
        x = assistente.responder(db, "pesquise no Google erro E-12 lavadora", "admin", 1, "2026-12-02", "2026-12-02", "No GSPN", buscar_web=falso)
        self.assertEqual(x["tipo"], "web"); self.assertEqual(x["fonte"]["nome"], "Google"); self.assertEqual(x["fontes"][0]["url"], "https://exemplo.com")
        self.assertIn("E-12", x["fonte"]["consulta"].upper())
    def test_web_sem_chave_entrega_link_e_nao_inventa(self):
        import os
        os.environ.pop("GOOGLE_CSE_KEY", None)
        x = assistente.responder(banco(), "pesquise na internet erro E-12", "admin", 1, "2026-12-02", "2026-12-02", "No GSPN")
        self.assertEqual(x["fontes"], []); self.assertIn("google.com/search", x["fonte"]["link"])
    def test_web_nao_envia_dado_de_cliente(self):
        x = assistente.responder(banco(), "pesquise no google a OS 4176967395", "admin", 1, "2026-12-02", "2026-12-02", "No GSPN")
        self.assertFalse(x["ok"]); self.assertNotIn("fonte", x)


class TestModelos(unittest.TestCase):
    def r2(self, txt, perfil="admin"):
        db = banco(); db.execute("INSERT INTO gspn_os (so_nro,cliente,modelo,status,app_data,ativa,area_auto) VALUES ('9','x','SM-S928BZKJZTO','P','2026-12-05',1,'mx')"); db.commit()
        return assistente.responder(db, txt, perfil, 1, "2026-12-02", "2026-12-02", "No GSPN")
    def test_modelo_interno_do_s24_ultra(self):
        x = self.r2("qual modelo interno do s24 ultra"); self.assertIn("SM-S928", x["resposta"]); self.assertIn("1 OS", x["resposta"]); self.assertIn("Base de modelos", x["fonte"]["nome"])
    def test_prefere_nome_mais_longo(self):
        self.assertIn("SM-S928", self.r2("código do galaxy S24 Ultra")["resposta"]); self.assertIn("SM-S921", self.r2("código do galaxy s24")["resposta"])
    def test_reverso(self):
        self.assertIn("Galaxy S23", self.r2("o que é o SM-S911B modelo")["resposta"])
    def test_desconhecido_nao_inventa(self):
        x = self.r2("qual o modelo interno do galaxy s30 fe"); self.assertNotIn("usa o código", x["resposta"]); self.assertIn("google.com/search", x["fonte"]["link"])
    def test_perfil_sem_os_nao_ve_contagem(self):
        self.assertNotIn("OS ativa", self.r2("modelo do s24 ultra", perfil="outro")["resposta"])


class TestCores(unittest.TestCase):
    def db(self):
        db = banco()
        for i, m in enumerate(["SM-S911BZKRZTO", "SM-S911BZKKZTO", "SM-S911BZGJZTO", "SM-S911BZWJZTO", "SM-S911BZAJZTO"]):
            db.execute("INSERT INTO gspn_os (so_nro,cliente,modelo,status,app_data,ativa,area_auto) VALUES (?,?,?,?,?,1,'mx')", (str(100 + i), "x", m, "P", "2026-12-05"))
        db.commit(); return db
    def ask(self, txt, perfil="admin"):
        return assistente.responder(self.db(), txt, perfil, 1, "2026-12-02", "2026-12-02", "No GSPN")
    def test_conta_s23_preto(self):
        self.assertIn("2 OS ativa(s) de Galaxy S23 preto (de 5", self.ask("quantas OS de S23 preto")["resposta"])
    def test_branca_no_feminino(self):
        self.assertIn("1 OS ativa(s) de Galaxy S23 branco", self.ask("quantas os do galaxy s23 branca")["resposta"])
    def test_decodifica_codigo_completo(self):
        x = self.ask("o que é SM-S911BZKRZTO"); self.assertIn("Galaxy S23", x["resposta"]); self.assertIn("preto", x["resposta"]); self.assertIn("Brasil", x["resposta"])
    def test_cor_desconhecida_nao_chuta(self):
        x = self.ask("o que é SM-S911BZAJZTO"); self.assertIn("não vou chutar", x["resposta"]); self.assertNotIn("cor preto", x["resposta"])
    def test_perfil_sem_acesso(self):
        self.assertFalse(self.ask("quantas OS de S23 preto", perfil="outro")["ok"])


class TestCores(unittest.TestCase):
    def mk(self):
        db = banco(); assistente.garantir_tabelas(db)
        db.execute("INSERT INTO gspn_os (so_nro,cliente,modelo,status,app_data,ativa,area_auto) VALUES ('4170000007','Ana','SM-G991BZIJZTO','P','2026-12-05',1,'mx')"); db.commit()
        return db
    def ask(self, db, t, perfil="admin"):
        return assistente.responder(db, t, perfil, 1, "2026-12-02", "2026-12-02", "No GSPN")
    def test_separar_codigo(self):
        import conhecimento
        self.assertEqual(conhecimento.separar_codigo("SM-G991BZIJZTO"), {"modelo": "G991", "regiao": "B", "cor": "ZIJ", "operadora": "ZTO"})
        self.assertIsNone(conhecimento.separar_codigo("SM-G991B"))
    def test_cor_da_descricao_gspn(self):
        import conhecimento
        self.assertEqual(conhecimento.cor_da_descricao("MOBILE,SM-G991B/DS,GRAY,ZTO"), "Cinza")
        self.assertEqual(conhecimento.cor_da_descricao("MOBILE,SM-G991B,PINK,ZTO"), "Rosa")
    def test_nao_sabe_nao_chuta_e_lista_para_ensinar(self):
        db = self.mk(); x = self.ask(db, "qual a cor da OS 4170000007")
        self.assertIn("ninguém me ensinou", x["resposta"]); self.assertEqual(assistente.cores_para_ensinar(db)[0]["sufixo"], "ZIJ")
    def test_depois_de_ensinada_responde_com_fonte(self):
        db = self.mk(); self.assertTrue(assistente.ensinar_cor(db, "G991", "ZIJ", "Rosa", 1, "GSPN Pesquisa de Modelo"))
        x = self.ask(db, "qual a cor da OS 4170000007"); self.assertIn("Rosa", x["resposta"]); self.assertIn("GSPN", x["fonte"]["nome"])
        self.assertEqual(assistente.cores_para_ensinar(db), [])
        self.assertIn("Cor: Rosa", self.ask(db, "o que tem na OS 4170000007")["resposta"])
    def test_entrada_invalida_recusada(self):
        self.assertFalse(assistente.ensinar_cor(self.mk(), "x", "ZIJ", "Rosa", 1))
    def test_perfil_sem_acesso_nao_ve_cor(self):
        self.assertNotIn("Rosa", self.ask(self.mk(), "cor da OS 4170000007", perfil="outro")["resposta"])
