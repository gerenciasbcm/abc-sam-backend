"""Inteligência avançada: aprende tempos, prevê atrasos, vê a equipe, entende erros de digitação e correções."""
import os, sys, unittest, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_seguranca import carregar_app

HOJE = (dt.datetime.utcnow() - dt.timedelta(hours=3)).strftime("%Y-%m-%d")


def dia(n):
    return (dt.date.fromisoformat(HOJE) + dt.timedelta(days=n)).isoformat()


class Previsao(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, _ = carregar_app()
        c = cls.c = cls.app.app.test_client()
        r = c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"})
        cls.h = {"admin": {"Authorization": "Bearer " + r.get_json()["token"]}}
        n = c.post("/api/usuarios", headers=cls.h["admin"], json={"nome": "Carlos Teste", "usuario": "p.carlos", "perfil_id": 3})
        cls.h["carlos"] = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"usuario": "p.carlos", "senha": n.get_json()["senha_provisoria"]}).get_json()["token"]}
        with cls.app.app.app_context():
            db = cls.app.get_db()
            cls.cid = db.execute("SELECT id FROM usuarios WHERE usuario='p.carlos'").fetchone()["id"]
            ex = []
            for i, d in enumerate((-6, -5, -4, -3, -2, -1, 0)):
                ex.append(db.execute("INSERT INTO gspn_execucoes (iniciada_em, concluida_em, status) VALUES (?,?,'ok')", (dia(d) + " 09:40:00", dia(d) + " 09:50:00")).lastrowid)
            # OS PARADA: no mesmo status há 7 leituras. Várias OS encerradas que ficaram 2 dias em 'Aguardando peça' (aprende o normal)
            def os_(so, status, venc, ativa=1, cli="Cli"):
                db.execute("INSERT INTO gspn_os (so_nro, cliente, modelo, status, app_data, ativa, primeira_execucao, ultima_execucao) VALUES (?,?,?,?,?,?,?,?)",
                           (so, cli, "SM-X1", status, venc, ativa, ex[0], ex[-1]))
                db.execute("INSERT OR REPLACE INTO gspn_trabalho (so_nro, responsavel_id, situacao, atualizado_em) VALUES (?,?, 'A fazer', ?)", (so, cls.cid, dia(-10) + " 10:00:00"))
            os_("P1", "Aguardando peça", dia(-3))
            for e in ex:
                db.execute("INSERT INTO gspn_os_hist (execucao_id, so_nro, status, app_data) VALUES (?,?,?,?)", (e, "P1", "Aguardando peça", dia(-3)))
            for k in range(6):
                so = f"E{k}"
                os_(so, "Concluído", dia(-20), ativa=0)
                for j, e in enumerate(ex[:4]):
                    db.execute("INSERT INTO gspn_os_hist (execucao_id, so_nro, status, app_data) VALUES (?,?,?,?)", (e, so, "Aguardando peça" if j < 2 else "Concluído", dia(-20)))
            os_("V1", "Em andamento", dia(1), cli="Maria")
            db.execute("INSERT INTO gspn_os_hist (execucao_id, so_nro, status, app_data) VALUES (?,?,?,?)", (ex[-1], "V1", "Em andamento", dia(1)))
            os_("C1", "Aguardando cliente", dia(5), cli="Joao")
            db.commit()

    def test_aprende_e_acha_parada(self):
        with self.app.app.app_context():
            import previsao
            db = self.app.get_db()
            t = previsao.aprender(db, forcar=True)
            self.assertIn("Aguardando peça", t)
            self.assertEqual(t["Aguardando peça"]["n"], 6)
            es = previsao.estagnadas(db, HOJE)
            self.assertIn("P1", [x["so_nro"] for x in es])

    def test_vai_vencer_carga_e_prioridades(self):
        with self.app.app.app_context():
            import previsao
            db = self.app.get_db()
            self.assertIn("V1", [r["so_nro"] for r in previsao.vao_vencer(db, HOJE)])
            c = [x for x in previsao.carga(db, HOJE) if x["id"] == self.cid][0]
            self.assertGreaterEqual(c["abertas"], 3)
            pr = previsao.prioridades(db, self.cid, HOJE)
            self.assertTrue(any("P1" in x["titulo"] for x in pr) or pr)

    def test_o_que_mudou(self):
        with self.app.app.app_context():
            import previsao
            w = previsao.o_que_mudou(self.app.get_db(), HOJE)
            self.assertIsNotNone(w)
            self.assertIn("vencidas_agora", w)

    def test_corrige_digitacao(self):
        import previsao
        self.assertIn("vencida", previsao.corrigir("quantas vencidsa tem"))
        self.assertEqual(previsao.corrigir("SM-A546E ensine"), "SM-A546E ensine")
        self.assertTrue(previsao.corrigir("ensine: vencdas = x").startswith("ensine: vencdas"))

    def test_perguntas_e_contexto(self):
        def ask(h, t):
            return self.c.post("/api/pergunta", headers=h, json={"texto": t}).get_json()
        r = ask(self.h["admin"], "como está o Carlos?")
        self.assertIn("Carlos", r["resposta"])
        r2 = ask(self.h["admin"], "o que vai vencer?")
        self.assertTrue(r2.get("linhas"))
        r3 = ask(self.h["carlos"], "quais estão paradas?")
        self.assertTrue(any("P1" in l for l in r3.get("linhas", [])))
        r4 = ask(self.h["admin"], "o que mudou desde ontem?")
        self.assertIn("Desde", r4["resposta"])
        r5 = ask(self.h["admin"], "como está a equipe?")
        self.assertTrue(r5.get("linhas"))
        r6 = ask(self.h["admin"], "o que vai vencer? e como está o Carlos?")
        self.assertEqual(r6.get("tipo"), "multi")
        # funcionário não vê a equipe pela Morgana
        r7 = ask(self.h["carlos"], "como está o Carlos?")
        self.assertNotEqual(r7.get("tipo"), "previsao")

    def test_novas_perguntas_sem_resposta_generica(self):
        qs = ["qual setor esta pior", "quem esta sem fazer nada", "tem alguma os urgente", "o que aconteceu hoje", "quais os aguardam cliente", "quantas os de tv",
              "qual o tempo medio de reparo", "quando o painel atualizou", "quantas pecas paradas", "minhas tarefas", "tem os sem modelo",
              "quantas os fecharam esta semana", "quantas os entraram hoje", "qunatas os vencidas tem", "qual a garantia do galaxy", "me avisa quando acabar"]
        for q in qs:
            r = self.c.post("/api/pergunta", headers=self.h["admin"], json={"texto": q}).get_json()
            self.assertNotIn("prefiro admitir", r.get("resposta", ""), q)
        r = self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": "qual setor esta pior"}).get_json()
        self.assertIn("gerente", r["resposta"])
        r = self.c.post("/api/pergunta", headers=self.h["admin"], json={"texto": "quantas pecas paradas"}).get_json()
        self.assertNotIn("parada além do normal", r["resposta"])

    def test_gestora_hipoteses_dicas_e_novas_intencoes(self):
        with self.app.app.app_context():
            db = self.app.get_db()
            for k in range(4):
                db.execute("INSERT OR REPLACE INTO gspn_os (so_nro, cliente, modelo, status, app_data, ativa) VALUES (?,?,?,?,?,1)", (f"G{k}", "Ana" if k < 2 else f"C{k}", "SM-X1", "Aguardando peça", dia(-4)))
                db.execute("INSERT OR REPLACE INTO gspn_trabalho (so_nro, responsavel_id, situacao, atualizado_em) VALUES (?,?, 'A fazer', ?)", (f"G{k}", self.cid, dia(-9) + " 10:00:00"))
            db.commit()
            import gestao
            a = gestao.analisar_pessoa(db, self.cid, HOJE)
            self.assertTrue(any("peça" in x for x in a["hipoteses"]))
            self.assertTrue(any("Ana" in d for d in a["dicas"]))
            ops = gestao.analisar_operacao(db, HOJE, "o.area_auto")
            self.assertIsInstance(ops, list)
        r = self.c.get("/api/morgana/mensagens", headers=self.h["carlos"]).get_json()
        lg = [m for m in r["mensagens"] if m["tipo"] == "leitura_gestora"]
        self.assertTrue(lg and lg[0]["passos"])
        d = self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": "me dá uma dica"}).get_json()
        self.assertTrue(d.get("linhas"))
        for q in ["como está meu dia", "quantas os eu tenho", "o que vence amanhã", "tem feriado essa semana", "próximo feriado", "quantos dias úteis até o fim do mês",
                  "qual o modelo mais comum", "quais os produtos prontos", "quem sou eu", "o que é mais importante hoje"]:
            rr = self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": q}).get_json()
            self.assertNotIn("prefiro admitir", rr.get("resposta", ""), q)
        # continuidade
        self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": "o que vence amanhã"})
        rep = self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": "por que?"}).get_json()
        self.assertIn("última leitura", rep["resposta"])

    def test_correcao_vai_para_aprovacao(self):
        self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": "quantas OS vencidas tem"})
        r = self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": "errado, o certo é: confira também as agendadas para hoje"}).get_json()
        self.assertIn("gerente", r["resposta"])
        ad = self.c.get("/api/morgana/mensagens", headers=self.h["admin"]).get_json()
        sug = [m for m in ad["mensagens"] if m["tipo"] == "sugestao_resposta"]
        self.assertTrue(sug)
        self.assertEqual(self.c.post(f"/api/morgana/mensagens/{sug[0]['id']}", headers=self.h["carlos"], json={"acao": "aprovar"}).status_code, 404)
        self.assertEqual(self.c.post(f"/api/morgana/mensagens/{sug[0]['id']}", headers=self.h["admin"], json={"acao": "aprovar"}).status_code, 200)

    def test_avisos_e_resumo(self):
        r = self.c.get("/api/morgana/mensagens", headers=self.h["carlos"]).get_json()
        tipos = {m["tipo"] for m in r["mensagens"]}
        self.assertIn("vao_vencer", tipos)
        self.assertIn("estagnadas", tipos)
        self.assertIn("cliente_sem_retorno", tipos)
        h = self.c.get("/api/morgana/hoje", headers=self.h["carlos"]).get_json()
        self.assertTrue(h["prioridades"])
        self.assertNotIn("equipe", h)
        ha = self.c.get("/api/morgana/hoje", headers=self.h["admin"]).get_json()
        self.assertIn("equipe", ha)


if __name__ == "__main__":
    unittest.main()
