"""Radar de cobranças da Samsung: aprende com a conversa do grupo, avisa antes da próxima cobrança e estuda ITs novos."""
import io, os, sys, unittest, zipfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_seguranca import carregar_app

CONVERSA = """22/09/2026 15:21 - As mensagens e ligações são protegidas com a criptografia de ponta a ponta.
23/09/2026 11:27 - Cesar Consultor Sbc Sol: Pessoal, **OVER 90 | REPARO COMPLETO** como está em Reparo Completo a mais de 60 dias sigam com o descarte.
Service Order 4179000001 113 4179000002 100
24/09/2026 09:00 - Marlon Santos: Bom dia, verificando a 4179000001
30/09/2026 14:02 - Fernando Ullmann tracking sbc: [1034] Demora na entrega do produto após conclusão pelo Posto Autorizado por mais de 2 dias (IH)
Service Order 4179000001 3 6
05/10/2026 10:21 - Cesar Consultor Sbc Sol: SO's com pedido pendente, priorizem os reparos assim que receberem as peças. 4179000001 4179000003
06/10/2026 10:00 - Cesar Consultor Sbc Sol: ‎IMG-20261006-WA0001.jpg (arquivo anexado) 4179000009
"""


class Cobrancas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, _ = carregar_app()
        c = cls.c = cls.app.app.test_client()
        cls.h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"}).get_json()["token"]}

    def _importar(self, nome="conversa.txt", dados=None):
        return self.c.post("/api/morgana/cobrancas/importar", headers=self.h, data={"arquivo": (io.BytesIO(dados or CONVERSA.encode("utf-8")), nome)},
                           content_type="multipart/form-data")

    def test_importa_aprende_e_nao_duplica(self):
        self.assertEqual(self.c.get("/api/morgana/cobrancas").status_code, 401)
        r = self._importar().get_json()
        self.assertTrue(r["ok"]); self.assertEqual(r["os"], 3)               # 4179000009 veio em anexo e a loja não conta
        res = r["resumo"]
        self.assertEqual(res["cobradas_3x"], 1); self.assertEqual(res["cobradas_2x"], 1)   # 4179000001: 3 dias diferentes; 4179000003 só 1 vez
        self.assertGreater(res["por_categoria"]["pecas_pedido"]["cobrancas"], 0)
        self.assertGreater(res["por_categoria"]["reparo_completo_entrega"]["cobrancas"], 0)
        n1 = r["eventos_novos"]
        self.assertEqual(self._importar().get_json()["eventos_novos"], 0)          # importar de novo não duplica
        self.assertGreater(n1, 0)
        # a fala da loja (Marlon) não vira cobrança; nome e telefone não são guardados
        with self.app.app.app_context():
            db = self.app.get_db()
            cols = [x[1] for x in db.execute("PRAGMA table_info(cob_eventos)").fetchall()]
            self.assertEqual(sorted(cols), ["categoria", "codigo", "dia", "id", "so_nro"])

    def test_zip_do_whatsapp(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Conversa do WhatsApp com Grupo.txt", CONVERSA); z.writestr("IMG-1.jpg", b"\xff\xd8")
        r = self._importar("grupo.zip", buf.getvalue()).get_json()
        self.assertTrue(r["ok"]); self.assertEqual(r["os"], 3)
        self.assertEqual(self._importar("vazio.txt", b"nada de whatsapp aqui").status_code, 400)

    def test_vigia_avisa_antes_da_proxima_cobranca(self):
        import datetime as dt
        self._importar()
        with self.app.app.app_context():
            db = self.app.get_db()
            try:
                db.execute("DELETE FROM ia_alertas_vigia")
            except Exception:   # a tabela só existe depois da primeira rodada do vigia
                pass
            for so, st in (("4179000001", "Reparo"), ("4179000003", "Reparo")):
                db.execute("INSERT OR REPLACE INTO gspn_os (so_nro, cliente, modelo, serie, status, motivo, criado, garantia, tipo_servico, ativa) VALUES (?,?,?,?,?,?,?,?,?,1)",
                           (so, "Ana", "S23", "R58X", st, "m", dt.date.today().isoformat(), "LP", "Balcão"))
            db.commit()
        r = self.c.post("/api/morgana/inteligencia/rodar", headers=self.h).get_json()
        self.assertTrue(r["ok"])
        a = next((x for x in r["painel"]["achados"] if x["chave"] == "cob_reincidentes"), None)
        self.assertIsNotNone(a); self.assertEqual(a["evidencias"]["total"], 1)       # só a OS cobrada 2+ vezes e ainda aberta
        self.assertIn("4179000001", a["evidencias"]["os"][0]); self.assertEqual(a["gravidade"], "grave")
        self.assertTrue(r["painel"]["cobrancas"]["importado"]); self.assertTrue(r["painel"]["cobrancas"]["licoes"])
        self.assertEqual(self.c.post("/api/morgana/inteligencia/rodar", headers=self.h).get_json()["achados_novos"], 0)   # sem repetir
        with self.app.app.app_context():   # a OS é entregue: o alerta fecha sozinho
            db = self.app.get_db(); db.execute("UPDATE gspn_os SET ativa=0 WHERE so_nro IN ('4179000001','4179000003')"); db.commit()
        r2 = self.c.post("/api/morgana/inteligencia/rodar", headers=self.h).get_json()
        self.assertNotIn("cob_reincidentes", {x["chave"] for x in r2["painel"]["achados"]})

    def test_it_novo_vira_proposta_e_morgana_responde(self):
        import cobrancas, cerebro_base
        with self.app.app.app_context():
            db = self.app.get_db()
            texto = ("Este informativo vale para todos os postos. O posto deve reconhecer a OS em no máximo 6 horas depois da abertura. "
                     "Texto sem regra nenhuma que deve ser ignorado pela leitura do documento.")
            n = cobrancas.propor_regras_do_it(db, 777, "IT de teste", texto)
            self.assertEqual(n, 1)
            self.assertEqual(cobrancas.propor_regras_do_it(db, 777, "IT de teste", texto), 0)      # não propõe duas vezes
            self.assertEqual(db.execute("SELECT estado FROM ia_propostas WHERE origem_chave LIKE 'it:777:%'").fetchone()["estado"], "nova")
        perguntas = " ".join(" ".join(q) for q, _ in cerebro_base.BASE)
        self.assertIn("o que a samsung mais cobra", perguntas)


if __name__ == "__main__":
    unittest.main()


class Perguntas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, _ = carregar_app()
        c = cls.c = cls.app.app.test_client()
        cls.h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"}).get_json()["token"]}

    def _p(self, texto):
        r = self.c.post("/api/pergunta", headers=self.h, json={"pergunta": texto, "texto": texto})
        j = r.get_json() or {}
        return j if "resposta" in j else (j.get("respostas") or [{}])[0]

    def test_os_da_pessoa(self):
        with self.app.app.app_context():
            db = self.app.get_db()
            db.execute("INSERT OR IGNORE INTO usuarios (nome, usuario, senha_hash, salt, perfil_id, ativo) VALUES ('Marcela Teste','marcela_t','x','x',(SELECT id FROM perfis LIMIT 1),1)")
            uid = db.execute("SELECT id FROM usuarios WHERE usuario='marcela_t'").fetchone()["id"]
            db.execute("INSERT OR REPLACE INTO gspn_os (so_nro, cliente, modelo, serie, status, motivo, criado, garantia, tipo_servico, ativa) VALUES ('4179555001','Ana','S23','R58X','Reparo','m','2026-12-01','LP','Balcão',1)")
            db.execute("INSERT OR REPLACE INTO gspn_trabalho (so_nro, responsavel_id) VALUES ('4179555001', ?)", (uid,))
            db.commit()
        r = self._p("quais OS são da Marcela?")
        self.assertIn("1 OS", r.get("resposta") or "")

    def test_resumo_do_dia_e_prazo_orcamento(self):
        r = self._p("Bom dia morgana, o que temos para hoje?")
        self.assertIn("hoje", (r.get("resposta") or "").lower())
        self.assertTrue(r.get("linhas"))
        r2 = self._p("qual o prazo de resposta do orçamento pela Samsung?")
        self.assertIn("5 dias", r2.get("resposta") or "")
