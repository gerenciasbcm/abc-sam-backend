"""Mensagens proativas da Morgana: cada pessoa só vê as suas; ela comemora quando resolve; pedido de ajuda chega ao gerente."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_seguranca import carregar_app


class Mensagens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, _ = carregar_app()
        c = cls.c = cls.app.app.test_client()
        r = c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"})
        cls.h = {"admin": {"Authorization": "Bearer " + r.get_json()["token"]}}
        for slug, pid in {"balcao": 2, "inhome": 3}.items():
            n = c.post("/api/usuarios", headers=cls.h["admin"], json={"nome": "Teste " + slug, "usuario": "m." + slug, "perfil_id": pid})
            tok = c.post("/api/auth/login", json={"usuario": "m." + slug, "senha": n.get_json()["senha_provisoria"]}).get_json()["token"]
            cls.h[slug] = {"Authorization": "Bearer " + tok}
        cls.uid = {s: cls._uid(s) for s in ("balcao", "inhome")}

    @classmethod
    def _uid(cls, slug):
        with cls.app.app.app_context():
            return cls.app.get_db().execute("SELECT id FROM usuarios WHERE usuario=?", ("m." + slug,)).fetchone()["id"]

    def test_exige_login(self):
        self.assertEqual(self.c.get("/api/morgana/mensagens").status_code, 401)

    def test_tarefa_atrasada_gera_aviso_so_para_dono_e_comemora(self):
        with self.app.app.app_context():
            db = self.app.get_db()
            db.execute("INSERT INTO tarefas (titulo, status, responsavel_id, data_vencimento) VALUES ('Contar caixa', 'Pendente', ?, '2020-01-01')", (self.uid["balcao"],))
            db.commit()
        r = self.c.get("/api/morgana/mensagens", headers=self.h["balcao"]).get_json()
        self.assertTrue(any(m["tipo"] == "tarefas_atrasadas" for m in r["mensagens"]))
        r2 = self.c.get("/api/morgana/mensagens", headers=self.h["inhome"]).get_json()
        self.assertFalse(any(m["tipo"] == "tarefas_atrasadas" for m in r2["mensagens"]))
        mid = next(m["id"] for m in r["mensagens"] if m["tipo"] == "tarefas_atrasadas")
        # outra pessoa não mexe no aviso
        self.assertEqual(self.c.post(f"/api/morgana/mensagens/{mid}", headers=self.h["inhome"], json={"acao": "vista"}).status_code, 404)
        self.assertEqual(self.c.post(f"/api/morgana/mensagens/{mid}", headers=self.h["balcao"], json={"acao": "passo", "valor": 0}).status_code, 200)
        self.assertEqual(self.c.post(f"/api/morgana/mensagens/{mid}", headers=self.h["balcao"], json={"acao": "xx"}).status_code, 400)
        # ajuda -> admin recebe
        self.c.post(f"/api/morgana/mensagens/{mid}", headers=self.h["balcao"], json={"acao": "ajuda"})
        ra = self.c.get("/api/morgana/mensagens", headers=self.h["admin"]).get_json()
        self.assertTrue(any(m["tipo"] == "pedido_ajuda" for m in ra["mensagens"]))
        # resolve a tarefa -> aviso vira resolvido e é comemorado
        with self.app.app.app_context():
            db = self.app.get_db()
            db.execute("UPDATE tarefas SET status='Concluído' WHERE titulo='Contar caixa'"); db.commit()
        r3 = self.c.get("/api/morgana/mensagens", headers=self.h["balcao"]).get_json()
        self.assertTrue(r3["resolvidas_agora"])
        self.assertEqual(r3["pendentes"], 0)


if __name__ == "__main__":
    unittest.main()


class AjudaDoGerente(unittest.TestCase):
    def test_gerente_pedindo_ajuda_recebe_sugestao_e_nao_avisa_outros_admins(self):
        import json, sqlite3, tempfile
        import mensagens
        db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
        db.executescript("""CREATE TABLE perfis (id INTEGER PRIMARY KEY, slug TEXT); CREATE TABLE usuarios (id INTEGER PRIMARY KEY, nome TEXT, perfil_id INTEGER, ativo INTEGER DEFAULT 1);
                            INSERT INTO perfis VALUES (1,'admin'),(2,'balcao'); INSERT INTO usuarios (id,nome,perfil_id) VALUES (1,'Marlon',1),(2,'Sandro',1),(3,'Marcela',2);""")
        mensagens.garantir(db)
        db.execute("INSERT INTO ia_mensagens (usuario_id, chave, tipo, gravidade, titulo, corpo, passos, linhas, pagina, sub, feitos) VALUES (1,'x','aviso_parado','grave','t','c','[]',?,'usuarios','','[]')",
                   (json.dumps(["Marcela: 1 aviso(s) grave(s)"]),))
        mid = db.execute("SELECT id FROM ia_mensagens").fetchone()[0]
        r, cod = mensagens.agir(db, mid, 1, "ajuda", nome="Marlon", hoje="2026-12-04")
        self.assertEqual(cod, 200)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM ia_mensagens").fetchone()[0], 1)   # ninguém mais é avisado
        self.assertIn("Marcela", db.execute("SELECT nota FROM ia_mensagens WHERE id=?", (mid,)).fetchone()[0])
