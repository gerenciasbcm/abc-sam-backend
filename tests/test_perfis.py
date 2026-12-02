"""Etapa 5: o que cada perfil consegue (e não consegue) abrir. Dinheiro e administração ficam só com o admin."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_seguranca import carregar_app

PERFIS = {"balcao": 2, "inhome": 3, "estoque": 4, "dtv": 5, "mx": 6}

# rota -> perfis que PODEM abrir (admin sempre pode)
SO_ADMIN = ["/api/usuarios", "/api/gspn/descarte",
            "/api/sync/execucoes", "/api/feriados"]
ADMIN_E_ESTOQUE = ["/api/pecas", "/api/pecas/tecnicos", "/api/gspn/pecas-antigas"]
QUALQUER = ["/api/tarefas", "/api/gspn/fila", "/api/sync/frescor"]


class Perfis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, _ = carregar_app()
        c = cls.c = cls.app.app.test_client()
        r = c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"})
        cls.h = {"admin": {"Authorization": "Bearer " + r.get_json()["token"]}}
        for slug, pid in PERFIS.items():
            n = c.post("/api/usuarios", headers=cls.h["admin"], json={"nome": "Teste " + slug, "usuario": "t." + slug, "perfil_id": pid})
            senha = n.get_json()["senha_provisoria"]
            tok = c.post("/api/auth/login", json={"usuario": "t." + slug, "senha": senha}).get_json()["token"]
            cls.h[slug] = {"Authorization": "Bearer " + tok}

    def code(self, perfil, rota):
        return self.c.get(rota, headers=self.h[perfil]).status_code

    def test_so_admin(self):
        for rota in SO_ADMIN:
            self.assertEqual(self.code("admin", rota), 200, rota)
            for p in PERFIS:
                self.assertEqual(self.code(p, rota), 403, f"{p} não deveria abrir {rota}")

    def test_estoque(self):
        for rota in ADMIN_E_ESTOQUE:
            for p in ("admin", "estoque"):
                self.assertEqual(self.code(p, rota), 200, f"{p} {rota}")
            for p in ("balcao", "inhome", "dtv", "mx"):
                self.assertEqual(self.code(p, rota), 403, f"{p} não deveria abrir {rota}")

    def test_comuns_e_sem_login(self):
        for rota in QUALQUER:
            for p in ["admin"] + list(PERFIS):
                self.assertEqual(self.code(p, rota), 200, f"{p} {rota}")
            self.assertEqual(self.c.get(rota).status_code, 401, rota)

    def test_reportar_problema(self):
        for p in ["admin"] + list(PERFIS):
            r = self.c.post("/api/ia/problema", headers=self.h[p], json={"texto": "A tela de estoque demora", "tela": "estoque"})
            self.assertEqual(r.status_code, 201, p)
        self.assertEqual(self.c.post("/api/ia/problema", headers=self.h["mx"], json={"texto": "x"}).status_code, 400)
        self.assertEqual(self.c.post("/api/ia/problema", json={"texto": "sem login aqui"}).status_code, 401)
        lista = self.c.get("/api/ia/retornos", headers=self.h["admin"]).get_json()
        self.assertTrue(any(x["tipo"] == "problema" for x in lista))
        self.assertEqual(self.c.get("/api/ia/retornos", headers=self.h["mx"]).status_code, 403)

    def test_fila_so_do_proprio_setor(self):
        for p in ("balcao", "mx", "dtv", "inhome"):
            self.assertEqual(self.c.get("/api/gspn/fila?setor=" + p, headers=self.h[p]).status_code, 200, p)
        for setor in ("estoque", "pecas_chegada"):
            self.assertEqual(self.c.get("/api/gspn/fila?setor=" + setor, headers=self.h["estoque"]).status_code, 200, setor)
        self.assertEqual(self.c.get("/api/gspn/fila?setor=mx", headers=self.h["balcao"]).status_code, 403)
        self.assertEqual(self.c.get("/api/gspn/fila?setor=balcao", headers=self.h["mx"]).status_code, 403)

    def test_funcionario_nao_escreve_no_fechamento(self):
        for p in PERFIS:
            # rotas antigas do fechamento estão desligadas (410) para todos: dinheiro só no Supabase/admin
            self.assertEqual(self.c.post("/api/fechamento/lancamentos", headers=self.h[p], json={}).status_code, 410, p)
            self.assertEqual(self.c.post("/api/usuarios", headers=self.h[p], json={"nome": "Xis Yps", "usuario": "xis.yps", "perfil_id": 1}).status_code, 403, p)


if __name__ == "__main__":
    unittest.main()
