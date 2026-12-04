"""Acessos por pessoa: o administrador escolhe o que cada um vê; a mesa de orçamentos o servidor também protege."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_seguranca import carregar_app

ROTA = "/api/gspn/orcamentos"


class Acessos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, _ = carregar_app()
        c = cls.c = cls.app.app.test_client()
        r = c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"})
        cls.h = {"admin": {"Authorization": "Bearer " + r.get_json()["token"]}}
        cls.ids = {}
        pid_adm = [p for p in c.get("/api/usuarios", headers=cls.h["admin"]).get_json()][0]["perfil_id"]
        import sqlite3
        db = sqlite3.connect(cls.app.DB_PATH)
        pid_administrativo = db.execute("SELECT id FROM perfis WHERE slug='administrativo'").fetchone()[0]
        db.close()
        for slug, pid in {"balcao": 2, "estoque": 4, "administrativo": pid_administrativo, "adm2": 1}.items():
            n = c.post("/api/usuarios", headers=cls.h["admin"], json={"nome": "Teste " + slug, "usuario": "a." + slug, "perfil_id": pid}).get_json()
            cls.ids[slug] = n["id"]
            login = c.post("/api/auth/login", json={"usuario": "a." + slug, "senha": n["senha_provisoria"]}).get_json()
            cls.h[slug] = {"Authorization": "Bearer " + login["token"]}

    def definir(self, slug, perm):
        return self.c.patch("/api/usuarios/%d" % self.ids[slug], headers=self.h["admin"], json={"permissoes": perm})

    def me(self, slug):
        return self.c.get("/api/auth/me", headers=self.h[slug]).get_json()

    def code(self, slug):
        return self.c.get(ROTA, headers=self.h[slug]).status_code

    def tearDown(self):
        for s in self.ids:
            self.definir(s, None)

    def test_padrao_sem_lista(self):
        self.assertIsNone(self.me("balcao")["permissoes"])
        self.assertEqual(self.code("balcao"), 403)
        self.assertEqual(self.code("administrativo"), 200)

    def test_guardar_e_voltar_ao_padrao(self):
        self.assertEqual(self.definir("estoque", ["dashboard", "estoque"]).status_code, 200)
        self.assertEqual(self.me("estoque")["permissoes"], ["dashboard", "estoque"])
        lista = self.c.get("/api/usuarios", headers=self.h["admin"]).get_json()
        self.assertEqual([u for u in lista if u["id"] == self.ids["estoque"]][0]["permissoes"], ["dashboard", "estoque"])
        self.assertEqual(self.definir("estoque", None).status_code, 200)
        self.assertIsNone(self.me("estoque")["permissoes"])

    def test_modulo_invalido(self):
        self.assertEqual(self.definir("balcao", ["nao_existe"]).status_code, 400)
        self.assertEqual(self.definir("balcao", "tudo").status_code, 400)

    def test_liberar_orcamentos_so_consulta(self):
        self.assertEqual(self.definir("balcao", ["dashboard", "orcamentos"]).status_code, 200)
        self.assertEqual(self.code("balcao"), 200)
        r = self.c.patch(ROTA + "/4170000001", headers=self.h["balcao"], json={"resultado": "aprovado"})
        self.assertEqual(r.status_code, 403)          # liberar é só para consultar
        self.definir("balcao", None)
        self.assertEqual(self.code("balcao"), 403)

    def test_desligar_bloqueia_de_verdade(self):
        self.assertEqual(self.code("administrativo"), 200)
        self.assertEqual(self.definir("administrativo", ["dashboard", "tarefas"]).status_code, 200)
        self.assertEqual(self.code("administrativo"), 403)
        self.assertEqual(self.code("adm2"), 200)
        self.assertEqual(self.definir("adm2", ["dashboard", "usuarios", "sync"]).status_code, 200)
        self.assertEqual(self.code("adm2"), 403)

    def test_admin_nao_perde_tela_de_usuarios(self):
        self.assertEqual(self.definir("adm2", ["dashboard"]).status_code, 400)


if __name__ == "__main__":
    unittest.main()
