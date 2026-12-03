"""Consolidação da Morgana: segurança das rotas, painel x tela, investigação de pioras e rotinas do dia."""
import datetime as dt, json, os, re, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_seguranca import carregar_app, RAIZ

ABERTAS = {"/api/auth/login", "/api/sync/ingest-form", "/api/coletor/leitura", "/api/vigia/tick", "/api/health", "/api/versao"}   # o resto exige login
TECNICO_VE = {"/api/auth/me", "/api/tarefas", "/api/ordens", "/api/busca", "/api/morgana/mensagens", "/api/morgana/hoje", "/api/morgana/perfil",
              "/api/morgana/duvidas", "/api/biblioteca", "/api/pergunta/deixadas", "/api/ia/observacoes", "/api/sync/frescor", "/api/gspn/fila",
              "/api/gspn/prazos", "/api/indicadores", "/api/chat/usuarios", "/api/chat/conversas", "/api/chat/novas", "/api/vigia/tick", "/api/health", "/api/versao"}


class Consolidacao(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, _ = carregar_app()
        c = cls.c = cls.app.app.test_client()
        cls.h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"}).get_json()["token"]}
        n = c.post("/api/usuarios", headers=cls.h, json={"nome": "Tec Seg", "usuario": "seg.mx", "perfil_id": 6}).get_json()
        cls.ht = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"usuario": "seg.mx", "senha": n["senha_provisoria"]}).get_json()["token"]}

    def _url(self, regra):
        return re.sub(r"<[^>]+>", "x", re.sub(r"<int:[^>]+>", "1", regra))

    def test_toda_rota_de_dados_exige_login(self):
        furos = []
        for r in self.app.app.url_map.iter_rules():
            if not r.rule.startswith("/api/") or r.rule in ABERTAS or r.rule.startswith("/api/fechamento/"):
                continue
            for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                st = self.c.open(self._url(r.rule), method=m, json={} if m != "GET" else None).status_code
                if st != 401:
                    furos.append((m, r.rule, st))
        self.assertEqual(furos, [], "rota nova sem login: decidir de propósito e pôr em ABERTAS, ou proteger")

    def test_tecnico_so_abre_o_que_e_do_perfil(self):
        ve = set()
        for r in self.app.app.url_map.iter_rules():
            if r.rule.startswith("/api/") and "GET" in r.methods and self.c.get(self._url(r.rule), headers=self.ht).status_code == 200:
                ve.add(r.rule)
        self.assertEqual(ve - TECNICO_VE, set(), "técnico passou a enxergar rota nova: confirmar se é de propósito")
        for adm in ("/api/usuarios", "/api/morgana/inteligencia", "/api/dashboard", "/api/biblioteca/regras", "/api/morgana/conformidade"):
            self.assertEqual(self.c.get(adm, headers=self.ht).status_code, 403)

    def test_cabecalhos_de_protecao(self):
        r = self.c.get("/api/health")
        self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff"); self.assertEqual(r.headers.get("X-Frame-Options"), "SAMEORIGIN")

    def test_painel_entrega_tudo_que_a_tela_le(self):
        """Regressão do erro de 03/12 ('reading map' na tela Inteligência): a tela não pode ler campo que o servidor não manda."""
        html = open(os.path.join(RAIZ, "operacional.html"), encoding="utf-8").read()
        ini = html.index("async function mgIntel("); fim = html.index("async function mgColetor(", ini)
        usados = set(re.findall(r"\bp\.([a-z_0-9]+)", html[ini:fim])) - {"painel"}
        p = self.c.post("/api/morgana/inteligencia/rodar", headers=self.h).get_json()["painel"]
        self.assertEqual(usados - set(p), set())
        self.assertIn("forEach(k => { if (!Array.isArray(p[k])) p[k] = []; })", html[ini:fim])   # e a tela aguenta campo ausente

    def test_rotinas_do_dia_rodam_uma_vez_e_ficam_registradas(self):
        self.c.post("/api/morgana/inteligencia/rodar", headers=self.h)
        p = self.c.post("/api/morgana/inteligencia/rodar", headers=self.h).get_json()["painel"]
        self.assertEqual(sorted(r["rotina"] for r in p["rotinas_hoje"]), ["diario", "reflexoes"])
        self.assertTrue(all(r["ok"] for r in p["rotinas_hoje"]), p["rotinas_hoje"])

    def test_piora_abre_investigacao_acompanha_e_fecha(self):
        import inteligencia
        hoje = dt.date(2031, 5, 10); d = lambda n: (hoje + dt.timedelta(days=n)).isoformat()
        with self.app.app.app_context():
            db = self.app.get_db(); inteligencia.garantir(db)
            grava = lambda dia, pct: db.execute("INSERT OR REPLACE INTO ia_autoavaliacao (dia, dados) VALUES (?,?)", (dia, json.dumps({"respondidas_pct": pct, "conformes_pct": 50, "tempo_ms": 300, "erros_sistema": 0})))
            grava(d(-1), 90); grava(d(0), 60)
            self.assertEqual(inteligencia.investigar(db, hoje), 1)
            self.assertEqual(inteligencia.investigar(db, hoje), 0)   # não abre duas vezes
            inv = db.execute("SELECT * FROM ia_investigacoes WHERE indicador='respondidas_pct'").fetchone()
            self.assertEqual(inv["estado"], "acompanhando"); self.assertTrue(json.loads(inv["causas"])); self.assertTrue(inv["proposta"])
            grava(d(2), 70); inteligencia.investigar(db, hoje + dt.timedelta(days=2))   # ainda ruim: continua aberta
            self.assertEqual(db.execute("SELECT estado, tentativas FROM ia_investigacoes WHERE id=?", (inv["id"],)).fetchone()["tentativas"], 2)
            grava(d(4), 92); inteligencia.investigar(db, hoje + dt.timedelta(days=4))   # voltou: fecha e vira aprendizado
            self.assertEqual(db.execute("SELECT estado FROM ia_investigacoes WHERE id=?", (inv["id"],)).fetchone()["estado"], "melhorou")
            self.assertTrue(db.execute("SELECT 1 FROM ia_aprendizados WHERE origem='resultado medido' AND texto LIKE '%perguntas que entendi%'").fetchone())
            db.execute("DELETE FROM ia_autoavaliacao WHERE dia LIKE '2031%'"); db.commit()

    def test_escada_nao_sobe_por_acumulo(self):
        import inteligencia
        with self.app.app.app_context():
            db = self.app.get_db(); inteligencia.garantir(db)
            for i in range(40):
                db.execute("INSERT OR REPLACE INTO ia_autoavaliacao (dia, dados) VALUES (?,?)", ("2030-01-%02d" % (i % 28 + 1), json.dumps({"respondidas_pct": 50})))
            e = {n["nivel"]: n["atingido"] for n in inteligencia.escada(db)}
            self.assertFalse(e[8]); self.assertFalse(e[9]); self.assertFalse(e[5])   # dias de registro não provam capacidade
            db.execute("DELETE FROM ia_autoavaliacao WHERE dia LIKE '2030%'"); db.commit()

    def test_pergunta_no_chat_entra_na_contagem(self):
        with self.app.app.app_context():
            antes = self.app.get_db().execute("SELECT COUNT(*) FROM ia_perguntas").fetchone()[0] if self.app.get_db().execute("SELECT name FROM sqlite_master WHERE name='ia_perguntas'").fetchone() else 0
            uid = self.app.get_db().execute("SELECT id FROM usuarios WHERE usuario='seg.mx'").fetchone()["id"]
        cid = self.c.post("/api/chat/conversas", headers=self.h, json={"tipo": "grupo", "nome": "g", "membros": [uid]}).get_json()["id"]
        self.c.post(f"/api/chat/conversas/{cid}/mensagens", headers=self.h, json={"texto": "@Morgana quais OS vencem hoje?"})
        with self.app.app.app_context():
            self.assertEqual(self.app.get_db().execute("SELECT COUNT(*) FROM ia_perguntas").fetchone()[0], antes + 1)
