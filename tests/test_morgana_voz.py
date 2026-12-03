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
