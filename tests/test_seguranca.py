"""Testes de segurança do login. Rodar: python3 -m unittest discover -s tests"""
import os, sys, tempfile, unittest, importlib
from datetime import datetime, timedelta, timezone

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def carregar_app(extra_env=None):
    tmp = tempfile.mkdtemp()
    os.environ["DB_PATH"] = os.path.join(tmp, "t.db")
    os.environ.pop("JWT_SECRET", None)
    os.environ["SENHA_INICIAL"] = "Teste#12345"
    for k, v in (extra_env or {}).items():
        os.environ[k] = v
    sys.path.insert(0, RAIZ)
    os.environ["BACKUP_DIR"] = os.path.join(tmp, "backups")
    for m in ("app", "sync_gspn", "fechamento", "indicadores", "backup_db"):
        sys.modules.pop(m, None)
    app = importlib.import_module("app")
    app.init_db()
    return app, tmp


class Seguranca(unittest.TestCase):
    def test_chave_nao_e_a_antiga_e_fica_salva_fora_do_git(self):
        app, tmp = carregar_app()
        self.assertNotEqual(app.SECRET_KEY, app._CHAVE_ANTIGA)
        self.assertGreaterEqual(len(app.SECRET_KEY), 32)
        self.assertTrue(os.path.exists(os.path.join(tmp, ".jwt_secret")))
        # segunda carga lê a mesma chave
        chave = app.SECRET_KEY
        os.environ["DB_PATH"] = os.path.join(tmp, "t.db")
        for m in ("app", "sync_gspn", "fechamento", "indicadores"):
            sys.modules.pop(m, None)
        self.assertEqual(importlib.import_module("app").SECRET_KEY, chave)

    def test_token_com_chave_antiga_vale_so_ate_a_data_limite(self):
        import jwt
        app, _ = carregar_app()
        agora = datetime.now(tz=timezone.utc)
        tok = jwt.encode({"sub": "1", "perfil": "admin", "exp": agora + timedelta(hours=1)},
                         app._CHAVE_ANTIGA, algorithm="HS256")
        c = app.app.test_client()
        h = {"Authorization": "Bearer " + tok}
        if agora < app._CHAVE_ANTIGA_ATE:
            self.assertNotEqual(c.get("/api/auth/me", headers=h).status_code, 401)
        app._CHAVE_ANTIGA_ATE = agora - timedelta(days=1)
        self.assertEqual(c.get("/api/auth/me", headers=h).status_code, 401)

    def test_login_bloqueia_apos_5_falhas_e_libera_com_senha_certa_antes(self):
        app, _ = carregar_app()
        c = app.app.test_client()
        for _ in range(4):
            self.assertEqual(c.post("/api/auth/login", json={"usuario": "admin", "senha": "errada"}).status_code, 401)
        ok = c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"})
        self.assertEqual(ok.status_code, 200)  # acerto zera o contador
        for _ in range(5):
            c.post("/api/auth/login", json={"usuario": "admin", "senha": "errada"})
        r = c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"})
        self.assertEqual(r.status_code, 429)

    def test_bloqueio_de_um_usuario_nao_afeta_outro(self):
        app, _ = carregar_app()
        c = app.app.test_client()
        for _ in range(5):
            c.post("/api/auth/login", json={"usuario": "admin", "senha": "errada"})
        r = c.post("/api/auth/login", json={"usuario": "balcao01", "senha": "Teste#12345"})
        self.assertEqual(r.status_code, 200)

    def test_senha_inicial_sorteada_quando_nao_definida(self):
        app, _ = carregar_app()
        os.environ.pop("SENHA_INICIAL", None)
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            tmp = tempfile.mkdtemp()
            os.environ["DB_PATH"] = os.path.join(tmp, "n.db")
            for m in ("app", "sync_gspn", "fechamento", "indicadores"):
                sys.modules.pop(m, None)
            a2 = importlib.import_module("app")
            a2.init_db()
        self.assertIn("Senha provisória sorteada", buf.getvalue())
        r = a2.app.test_client().post("/api/auth/login", json={"usuario": "admin", "senha": "@Novasenha2029"})
        self.assertEqual(r.status_code, 401)


class BaixarBackup(unittest.TestCase):
    def _token(self, c, usuario):
        r = c.post("/api/auth/login", json={"usuario": usuario, "senha": "Teste#12345"})
        return {"Authorization": "Bearer " + r.get_json()["token"]}

    def test_so_admin_baixa_e_recebe_o_arquivo_mais_recente(self):
        app, tmp = carregar_app()
        c = app.app.test_client()
        adm, bal = self._token(c, "admin"), self._token(c, "balcao01")
        self.assertEqual(c.get("/api/backup/ultimo").status_code, 401)
        self.assertEqual(c.get("/api/backup/ultimo", headers=bal).status_code, 403)
        pasta = os.path.join(tmp, "backups")
        import shutil
        shutil.rmtree(pasta, ignore_errors=True)
        self.assertEqual(c.get("/api/backup/ultimo", headers=adm).status_code, 404)
        os.makedirs(pasta)
        for nome, conteudo in (("operacional-20261201-0900.db.gz", b"velho"), ("operacional-20261202-0900.db.gz", b"novo")):
            open(os.path.join(pasta, nome), "wb").write(conteudo)
        r = c.get("/api/backup/ultimo", headers=adm)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, b"novo")


class SenhaProvisoria(unittest.TestCase):
    def test_usuario_novo_e_reset_recebem_senha_aleatoria_e_trocam_no_primeiro_acesso(self):
        app, _ = carregar_app()
        c = app.app.test_client()
        r = c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"})
        h = {"Authorization": "Bearer " + r.get_json()["token"]}
        n1 = c.post("/api/usuarios", json={"nome": "Ana Teste", "usuario": "ana1", "perfil_id": 2}, headers=h)
        n2 = c.post("/api/usuarios", json={"nome": "Beto Teste", "usuario": "beto1", "perfil_id": 2}, headers=h)
        s1, s2 = n1.get_json()["senha_provisoria"], n2.get_json()["senha_provisoria"]
        self.assertEqual(n1.status_code, 201)
        self.assertNotEqual(s1, s2)
        self.assertNotEqual(s1, "@Novasenha2029")
        self.assertGreaterEqual(len(s1), 10)
        ok = c.post("/api/auth/login", json={"usuario": "ana1", "senha": s1})
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.get_json()["primeiro_acesso"])
        uid = n2.get_json()["id"]
        rs = c.patch("/api/usuarios/%d" % uid, json={"reset_senha": True}, headers=h)
        nova = rs.get_json()["senha_provisoria"]
        self.assertNotEqual(nova, s2)
        self.assertEqual(c.post("/api/auth/login", json={"usuario": "beto1", "senha": s2}).status_code, 401)
        self.assertEqual(c.post("/api/auth/login", json={"usuario": "beto1", "senha": nova}).status_code, 200)

    def test_senha_fixa_antiga_nao_existe_mais_no_codigo(self):
        for arq in ("app.py", "operacional.html", "index.html"):
            self.assertNotIn("Novasenha2029", open(os.path.join(RAIZ, arq), encoding="utf-8").read(), arq)


if __name__ == "__main__":
    unittest.main()
