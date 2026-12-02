"""Etapa 4: validação dos formulários no servidor."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import validacao as v
from test_seguranca import carregar_app


class Regras(unittest.TestCase):
    def test_usuario(self):
        self.assertIsNone(v.usuario("Ana Souza", "ana.souza"))
        self.assertIsNotNone(v.usuario("An", "ana"))
        self.assertIsNotNone(v.usuario("Ana Souza", "ana souza"))
        self.assertIsNotNone(v.usuario("Ana Souza", "AB"))

    def test_peca(self):
        self.assertIsNone(v.peca("BN96-52508A", "ASSY OPEN CELL", 2, "2026-12-01", "2026-12-10"))
        self.assertIsNotNone(v.peca("??", "ASSY OPEN CELL", 1))
        self.assertIsNotNone(v.peca("BN96-52508A", "ASSY", 0))
        self.assertIsNotNone(v.peca("BN96-52508A", "ASSY", "abc"))
        self.assertIsNotNone(v.peca("BN96-52508A", "ASSY", 1, "2026-12-10", "2026-12-01"))
        self.assertIsNotNone(v.peca("BN96-52508A", "ASSY", 1, "31/12/2026"))

    def test_tarefa_e_ordem(self):
        self.assertIsNone(v.tarefa("Ligar para o cliente", "2026-12-05"))
        self.assertIsNotNone(v.tarefa("ok"))
        self.assertIsNotNone(v.tarefa("Ligar", "amanhã"))
        self.assertIsNone(v.ordem("4177139868", "(11) 98888-7777"))
        self.assertIsNotNone(v.ordem("12"))
        self.assertIsNotNone(v.ordem("4177139868", "123"))


class Rotas(unittest.TestCase):
    def setUp(self):
        self.app, _ = carregar_app()
        self.c = self.app.app.test_client()
        r = self.c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"})
        self.h = {"Authorization": "Bearer " + r.get_json()["token"]}

    def test_rotas_recusam_dados_ruins(self):
        self.assertEqual(self.c.post("/api/usuarios", headers=self.h, json={"nome": "Ana Souza", "usuario": "ana souza", "perfil_id": 2}).status_code, 400)
        self.assertEqual(self.c.post("/api/pecas", headers=self.h, json={"codigo": "BN96-52508A", "descricao": "ASSY OPEN CELL", "quantidade": -3}).status_code, 400)
        self.assertEqual(self.c.post("/api/tarefas", headers=self.h, json={"titulo": "x"}).status_code, 400)
        self.assertEqual(self.c.post("/api/ordens", headers=self.h, json={"numero_gspn": "1"}).status_code, 400)

    def test_rotas_aceitam_dados_bons(self):
        self.assertEqual(self.c.post("/api/pecas", headers=self.h, json={"codigo": "BN96-52508A", "descricao": "ASSY OPEN CELL", "quantidade": 2}).status_code, 201)
        self.assertEqual(self.c.post("/api/tarefas", headers=self.h, json={"titulo": "Ligar para o cliente"}).status_code, 201)


if __name__ == "__main__":
    unittest.main()
