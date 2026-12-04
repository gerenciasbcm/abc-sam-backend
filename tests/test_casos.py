"""Casos concluídos: a Morgana só sugere a peça com base suficiente e sem inventar."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_seguranca import carregar_app


class Casos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, _ = carregar_app()
        c = cls.c = cls.app.app.test_client()
        cls.h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"}).get_json()["token"]}

    def test_sugere_so_com_base(self):
        import casos
        itens = [{"so_nro": f"41790000{i:02d}", "modelo": "SM-S911B", "defeito": "Tela preta", "peca_codigo": "GH82-30000A", "peca_desc": "Display S23"} for i in range(4)]
        itens.append({"so_nro": "4179000099", "modelo": "SM-S911B", "defeito": "Tela preta", "peca_codigo": "GH96-99999A"})
        itens.append({"so_nro": "4179000050", "modelo": "SM-A546E", "defeito": "Sem imagem", "peca_codigo": "GH82-11111A"})
        r = self.c.post("/api/morgana/casos/importar", headers=self.h, json={"itens": itens}).get_json()
        self.assertEqual(r["novos"], 6)
        self.assertEqual(self.c.post("/api/morgana/casos/importar", headers=self.h, json={"itens": itens}).get_json()["novos"], 0)
        s = self.c.get("/api/morgana/casos/sugerir?modelo=S911B&defeito=tela preta", headers=self.h).get_json()
        self.assertTrue(s["sugere"]); self.assertEqual(s["peca"]["codigo"], "GH82-30000A"); self.assertEqual(s["casos"], 5)
        pouco = self.c.get("/api/morgana/casos/sugerir?modelo=A546E&defeito=sem imagem", headers=self.h).get_json()
        self.assertFalse(pouco["sugere"]); self.assertIn("pelo menos", pouco["motivo"])
        self.assertFalse(self.c.get("/api/morgana/casos/sugerir?modelo=Z999&defeito=barulho", headers=self.h).get_json()["sugere"])

    def test_morgana_responde_sem_inventar(self):
        r = self.c.post("/api/pergunta", headers=self.h, json={"texto": "que peça trocar no S911B tela preta"}).get_json()
        self.assertTrue("GH82-30000A" in r["resposta"] or "base" in r["resposta"].lower())
