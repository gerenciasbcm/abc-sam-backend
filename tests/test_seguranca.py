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
    for m in ("app", "sync_gspn", "fechamento", "indicadores"):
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


if __name__ == "__main__":
    unittest.main()
