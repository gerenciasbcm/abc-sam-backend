import os, sys, sqlite3, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import assistente, morgana_voz
from test_assistente import banco
from test_seguranca import carregar_app


class Voz(unittest.TestCase):
    def test_conversa(self):
        for q, trecho in [("Bom dia", "Bom dia, Marlon"), ("quem é você?", "Morgana"), ("o que você sabe fazer?", "Posso ajudar"),
                          ("conta uma piada", "OS"), ("tchau", "Até mais"), ("estou cansado", "puxado")]:
            r = morgana_voz.conversar(q, "Marlon Santos", "admin", 9, "2026-12-02")
            self.assertTrue(r and trecho in r["resposta"], q)

    def test_pergunta_de_dados_nao_e_conversa(self):
        for q in ["Quais OS vencem hoje?", "quantas OS por status", "OS da Maria", "oi vencidas no mx"]:
            self.assertIsNone(morgana_voz.conversar(q, "Ana", "admin", 9, "2026-12-02"), q)

    def test_temperar_nao_mexe_nos_numeros(self):
        r = morgana_voz.temperar({"ok": True, "resposta": "57 OS estão com a data de atendimento vencida."}, "Ana")
        self.assertTrue(r["resposta"].startswith("57 OS estão com a data de atendimento vencida."))
        z = morgana_voz.temperar({"ok": True, "resposta": "Nenhuma tarefa atrasada."}, "Ana")
        self.assertGreater(len(z["resposta"]), len("Nenhuma tarefa atrasada."))
        self.assertEqual(morgana_voz.temperar({"ok": False, "resposta": "x"}, "Ana")["resposta"], "x")

    def test_inteligencia(self):
        db = banco()
        db.executescript("CREATE TABLE gspn_trabalho (so_nro TEXT, responsavel_id INTEGER); CREATE TABLE usuarios (id INTEGER, nome TEXT);"
                         "INSERT INTO gspn_trabalho VALUES ('1', 7); INSERT INTO usuarios VALUES (7, 'Ana');")
        resp = lambda q, p="admin", u=7: assistente.responder(db, q, p, u, "2026-12-02", "2026-12-02", "No GSPN")
        self.assertIn("1 OS", resp("quais OS estão sem responsável")["resposta"])
        self.assertIn("Você tem 1 OS", resp("minhas os")["resposta"])
        self.assertIn("Ana: 1", " ".join(resp("quem tem mais os")["linhas"]))
        self.assertFalse(resp("quem tem mais os", p="balcao")["ok"])
        self.assertIn("por status", resp("quantas os por status")["resposta"])

    def test_endpoint_e_continuacao(self):
        app, _ = carregar_app()
        c = app.app.test_client()
        tok = c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"}).get_json()["token"]
        h = {"Authorization": "Bearer " + tok}
        r = c.post("/api/pergunta", headers=h, json={"texto": "bom dia"}).get_json()
        self.assertTrue(r["ok"] and r["tipo"] == "conversa")
        r = c.post("/api/pergunta", headers=h, json={"texto": "qwertyuiop zxcv"}).get_json()
        self.assertFalse(r["ok"]); self.assertIn("eu não peguei", r["resposta"])
        c.post("/api/pergunta", headers=h, json={"texto": "OS vencidas no balcão"})
        r = c.post("/api/pergunta", headers=h, json={"texto": "e no MX?"}).get_json()
        self.assertTrue(r["ok"]); self.assertIn("MX", r["resposta"])


if __name__ == "__main__":
    unittest.main()


class Cerebro(unittest.TestCase):
    def test_base_entende_o_sentido(self):
        import cerebro
        for q, trecho in [("por que minha os sumiu", "Três causas"), ("como faço pra mudar a senha", "senha"), ("cliente tá reclamando que demora", "calma"),
                          ("a peça veio errada", "Não use a peça"), ("o painel altera o gspn?", "Nada"), ("como cadastro um usuario", "Usuários")]:
            r, _ = cerebro.responder_conhecimento(q)
            self.assertTrue(r and trecho in r["resposta"], q)

    def test_nao_inventa_fora_do_assunto(self):
        import cerebro
        for q in ["qual o horario da pizzaria", "quem é o presidente", "receita de bolo"]:
            r, _ = cerebro.responder_conhecimento(q)
            self.assertIsNone(r, q)

    def test_contas_e_datas(self):
        import cerebro
        self.assertIn("34,50", cerebro.conta("quanto é 15% de 230")["resposta"])
        self.assertIn("300", cerebro.conta("quanto é 1200/4")["resposta"])
        self.assertIsNone(cerebro.conta("quanto é __import__('os')"))
        self.assertIn("05/12/2026", cerebro.datas("quando vence uma os lp aberta hoje", "2026-12-02")["resposta"])
        self.assertIn("11/12/2026", cerebro.datas("daqui a 7 dias uteis", "2026-12-02")["resposta"])
        self.assertIn("24 dias", cerebro.datas("quantos dias entre 01/12 e 25/12", "2026-12-02")["resposta"])

    def test_proximo_passo(self):
        import cerebro
        self.assertIn("entregue", cerebro.proximo_passo("Reparo Completo"))
        self.assertIn("Reconheça", cerebro.proximo_passo("Reconhecimento(ASC)"))

    def test_endpoint_ensinar_diagnostico_e_kb(self):
        app, _ = carregar_app()
        c = app.app.test_client()
        h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"}).get_json()["token"]}
        p = lambda t: c.post("/api/pergunta", headers=h, json={"texto": t}).get_json()
        self.assertIn("Aprendi", p("ensine: qual o ramal do estoque = Ramal 204")["resposta"])
        self.assertIn("204", p("qual o ramal do estoque")["resposta"])
        self.assertEqual(p("diagnóstico do sistema")["tipo"], "diagnostico")
        self.assertIn("34,50", p("quanto é 15% de 230")["resposta"])
        self.assertIn("Nada", p("o painel altera o gspn?")["resposta"])
        r = p("ensine: x = y y y y")
        self.assertTrue(r["ok"] or "Não consegui" in r["resposta"])
