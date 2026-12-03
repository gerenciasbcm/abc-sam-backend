"""Vigia da Morgana: conformidade das OS, achados sem repetição, fechamento automático e painel."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_seguranca import carregar_app


class Intel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, _ = carregar_app()
        c = cls.c = cls.app.app.test_client()
        cls.h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"}).get_json()["token"]}

    def test_vigia_conformidade_achados(self):
        import datetime as dt
        velha = (dt.date.today() - dt.timedelta(days=20)).isoformat(); nova = dt.date.today().isoformat()
        with self.app.app.app_context():
            db = self.app.get_db()
            for so, st, cr, mod in (("9001", "Reparo Completo", velha, "S23"), ("9002", "Reparo", nova, "S24"), ("9003", "Reparo", nova, "")):
                db.execute("INSERT OR REPLACE INTO gspn_os (so_nro, cliente, modelo, serie, status, motivo, criado, garantia, tipo_servico, ativa) VALUES (?,?,?,?,?,?,?,?,?,1)",
                           (so, "Ana", mod, "R58X", st, "m", cr, "LP", "Balcão"))
            db.execute("UPDATE gspn_os SET ativa=0 WHERE so_nro IN ('9101','9102')")
            db.execute("DELETE FROM ia_alertas_vigia")
            db.commit()
        self.assertEqual(self.c.get("/api/morgana/inteligencia").status_code, 401)
        r = self.c.post("/api/morgana/inteligencia/rodar", headers=self.h).get_json()
        self.assertTrue(r["ok"]); self.assertEqual(r["os_analisadas"], 3); self.assertEqual(r["divergencias"], 2)
        p = r["painel"]
        self.assertEqual(p["conformidade"], {"conforme": 1, "pendente": 0, "divergencia": 2})
        chaves = {a["chave"] for a in p["achados"]}
        self.assertIn("conf_entrega7", chaves); self.assertIn("conf_incompleta", chaves)
        a = next(x for x in p["achados"] if x["chave"] == "conf_entrega7")
        self.assertIn("9001", a["evidencias"]["os"]); self.assertTrue(a["importa"] and a["recomendo"])
        # rodar de novo não duplica
        r2 = self.c.post("/api/morgana/inteligencia/rodar", headers=self.h).get_json()
        self.assertEqual(r2["achados_novos"], 0)
        self.assertEqual(self.c.post(f"/api/morgana/vigia/alertas/{a['id']}", headers=self.h, json={"acao": "aceitar"}).status_code, 200)
        # problema some dos dados -> achado fecha sozinho
        with self.app.app.app_context():
            db = self.app.get_db(); db.execute("UPDATE gspn_os SET ativa=0 WHERE so_nro='9001'"); db.commit()
        r3 = self.c.post("/api/morgana/inteligencia/rodar", headers=self.h).get_json()
        self.assertGreaterEqual(r3["resolvidos"], 1)
        self.assertNotIn("conf_entrega7", {x["chave"] for x in r3["painel"]["achados"]})
        d = self.c.get("/api/morgana/conformidade?estado=divergencia", headers=self.h).get_json()["itens"]
        self.assertEqual([x["so_nro"] for x in d], ["9003"])
        self.c.post("/api/pergunta", headers=self.h, json={"texto": "Quais OS vencem hoje?"})
        self.assertGreaterEqual(self.c.get("/api/morgana/inteligencia", headers=self.h).get_json()["respostas_medidas"], 1)

    def test_avisa_a_pessoa_resumo_e_aprende(self):
        import datetime as dt
        velha = (dt.date.today() - dt.timedelta(days=20)).isoformat()
        n = self.c.post("/api/usuarios", headers=self.h, json={"nome": "Tecnica Teste", "usuario": "tec.t", "perfil_id": 6}).get_json()
        ht = {"Authorization": "Bearer " + self.c.post("/api/auth/login", json={"usuario": "tec.t", "senha": n["senha_provisoria"]}).get_json()["token"]}
        with self.app.app.app_context():
            db = self.app.get_db()
            uid = db.execute("SELECT id FROM usuarios WHERE usuario='tec.t'").fetchone()["id"]
            for so in ("9101", "9102"):
                db.execute("INSERT OR REPLACE INTO gspn_os (so_nro, cliente, modelo, serie, status, motivo, criado, garantia, tipo_servico, ativa) VALUES (?,?,?,?,?,?,?,?,?,1)", (so, "Bia", "S23", "R1", "Reparo Completo", "m", velha, "LP", "Balcão"))
                db.execute("INSERT OR REPLACE INTO gspn_trabalho (so_nro, responsavel_id) VALUES (?,?)", (so, uid))
            db.commit()
        r = self.c.post("/api/morgana/inteligencia/rodar", headers=self.h).get_json()
        self.assertGreaterEqual(r["pessoas_avisadas"], 1)
        cs = self.c.get("/api/chat/conversas", headers=ht).get_json()
        conv = next(c for c in cs["conversas"] if c["nome"] == "Morgana")
        self.assertGreaterEqual(conv["nao_lidas"], 1)
        ms = self.c.get(f"/api/chat/conversas/{conv['id']}/mensagens", headers=ht).get_json()["mensagens"]
        self.assertIn("9101", ms[-1]["texto"]); self.assertIn("7 dias", ms[-1]["texto"])
        # não repete no mesmo dia
        self.assertEqual(self.c.post("/api/morgana/inteligencia/rodar", headers=self.h).get_json()["pessoas_avisadas"], 0)
        # gerente recebeu o resumo na conversa com a Morgana
        ca = next(c for c in self.c.get("/api/chat/conversas", headers=self.h).get_json()["conversas"] if c["nome"] == "Morgana")
        self.assertIn("Resumo de hoje", self.c.get(f"/api/chat/conversas/{ca['id']}/mensagens", headers=self.h).get_json()["mensagens"][0]["texto"])
        # pessoa responde na conversa com a Morgana e ela responde sem precisar de @
        self.c.post(f"/api/chat/conversas/{conv['id']}/mensagens", headers=ht, json={"texto": "quanto é 2 + 2?"})
        ms = self.c.get(f"/api/chat/conversas/{conv['id']}/mensagens", headers=ht).get_json()["mensagens"]
        self.assertTrue(ms[-1]["morgana"])
        # descartar vira aprendizado e silencia
        p = self.c.get("/api/morgana/inteligencia", headers=self.h).get_json()
        a = next(x for x in p["achados"] if x["chave"] == "conf_entrega7")
        self.c.post(f"/api/morgana/vigia/alertas/{a['id']}", headers=self.h, json={"acao": "descartar"})
        p2 = self.c.post("/api/morgana/inteligencia/rodar", headers=self.h).get_json()["painel"]
        self.assertNotIn("conf_entrega7", {x["chave"] for x in p2["achados"]})
        self.assertTrue(any("Não é problema" in x["texto"] for x in p2["aprendizados"]))

    def test_relogio_por_status(self):
        import datetime as dt, sync_gspn
        h = dt.date.today(); d = lambda n: (h - dt.timedelta(days=n)).isoformat()
        with self.app.app.app_context():
            db = self.app.get_db()
            ids = [db.execute("INSERT INTO gspn_execucoes (iniciada_em, concluida_em, status) VALUES (?,?, 'ok')", (d(n) + " 09:40:00", d(n) + " 09:45:00")).lastrowid for n in (10, 2, 0)]
            # 9201: Reparo -> Reparo Completo há 2 dias (vi a mudança): dentro dos 7 dias mesmo aberta há 20
            # 9202: SAW em duas leituras de dias diferentes: passou das 4 horas
            for so, sts in (("9201", ["Reparo", "Reparo Completo", "Reparo Completo"]), ("9202", ["Reparo", "Pendente SAW", "Pendente SAW"])):
                db.execute("INSERT OR REPLACE INTO gspn_os (so_nro, cliente, modelo, serie, status, motivo, criado, garantia, tipo_servico, ativa) VALUES (?,?,?,?,?,?,?,?,?,1)", (so, "Cid", "S23", "R1", sts[-1], "m", d(20), "LP", "Balcão"))
                for ex, st in zip(ids, sts):
                    db.execute("INSERT INTO gspn_os_hist (execucao_id, so_nro, status, motivo) VALUES (?,?,?,?)", (ex, so, st, "m"))
            db.commit()
            sync_gspn._REL_CACHE["ex"] = None
            rel = sync_gspn.relogio(db)
            self.assertEqual(rel["9201"]["desde"], d(2)); self.assertTrue(rel["9201"]["certo"])
            p1 = sync_gspn._prazos({"so_nro": "9201", "status": "Reparo Completo", "criado": d(20), "garantia": "LP", "tipo_servico": "Balcão"}, None, h, rel)
            self.assertFalse([x for x in p1["sugestoes"] if "sem entrega" in x])
            p2 = sync_gspn._prazos({"so_nro": "9202", "status": "Pendente SAW", "motivo": "m", "criado": d(20), "garantia": "LP", "tipo_servico": "Balcão", "setor": "mx"}, None, h, rel)
            self.assertTrue([x for x in p2["sugestoes"] if "passou do limite de 4 horas" in x])
            db.execute("UPDATE gspn_os SET ativa=0 WHERE so_nro IN ('9201','9202')"); db.commit()

    def test_fundo_nao_conta_atividade_tick_e_erros(self):
        with self.app.app.app_context():
            db = self.app.get_db(); db.execute("CREATE TABLE IF NOT EXISTS ia_atividade (usuario_id INTEGER, dia TEXT, primeira TEXT, ultima TEXT, PRIMARY KEY (usuario_id, dia))"); db.execute("DELETE FROM ia_atividade"); db.commit()
        self.c.get("/api/chat/novas", headers={**self.h, "X-Fundo": "1"})
        with self.app.app.app_context():
            self.assertEqual(self.app.get_db().execute("SELECT COUNT(*) FROM ia_atividade").fetchone()[0], 0)
        self.c.get("/api/chat/novas", headers=self.h)
        with self.app.app.app_context():
            self.assertEqual(self.app.get_db().execute("SELECT COUNT(*) FROM ia_atividade").fetchone()[0], 1)
        r = self.c.get("/api/vigia/tick")
        self.assertEqual(r.status_code, 200); self.assertEqual(r.get_json(), {"ok": True})
        self.assertEqual(self.c.post("/api/erro-cliente", json={"mensagem": "x"}).status_code, 401)
        self.c.post("/api/erro-cliente", headers=self.h, json={"onde": "tela", "mensagem": "boom"})
        p = self.c.get("/api/morgana/inteligencia", headers=self.h).get_json()
        self.assertTrue(any(e["mensagem"] == "boom" for e in p["erros"]))

    def test_autoavaliacao_e_escada(self):
        p = self.c.post("/api/morgana/inteligencia/rodar", headers=self.h).get_json()["painel"]
        self.assertEqual(len(p["autoavaliacao"]), 1); self.assertIn("conformes_pct", p["autoavaliacao"][0])
        self.assertEqual([n["nivel"] for n in p["escada"]], list(range(1, 11)))
        self.assertFalse(p["escada"][9]["atingido"]); self.assertFalse(p["escada"][7]["atingido"])   # nível não se declara sem histórico
