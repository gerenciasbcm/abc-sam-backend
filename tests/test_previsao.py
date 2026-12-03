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

    def test_contato_com_cliente(self):
        with self.app.app.app_context():
            db = self.app.get_db()
            db.execute("INSERT OR REPLACE INTO gspn_os (so_nro, cliente, modelo, status, app_data, ativa, area_auto) VALUES ('K1','Zé','SM-K','Aguardando cliente',?,1,'inhome')", (dia(2),))
            db.execute("INSERT OR REPLACE INTO gspn_trabalho (so_nro, responsavel_id, situacao) VALUES ('K1', ?, 'A fazer')", (self.cid,))
            db.commit()
        u = "/api/gspn/os/K1/contato"
        self.assertEqual(self.c.post(u, headers=self.h["carlos"], json={"resultado": "xx"}).status_code, 400)
        for _ in range(3):
            r = self.c.post(u, headers=self.h["carlos"], json={"resultado": "sem_resposta"})
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()["sem_resposta_seguidas"], 3)
        self.assertEqual(len(self.c.get(u.replace("contato", "contatos"), headers=self.h["carlos"]).get_json()["contatos"]), 3)
        ms = self.c.get("/api/morgana/mensagens", headers=self.h["carlos"]).get_json()["mensagens"]
        self.assertIn("contato_sem_resposta", {m["tipo"] for m in ms})
        self.assertEqual(self.c.post("/api/gspn/os/NAOEXISTE/contato", headers=self.h["carlos"], json={"resultado": "falei"}).status_code, 404)

    def test_teams_so_gerente_e_so_enderecos_aceitos(self):
        e = "/api/morgana/teams"
        self.assertEqual(self.c.get(e, headers=self.h["carlos"]).status_code, 403)
        self.assertEqual(self.c.post(e, headers=self.h["carlos"], json={"url": "https://x.webhook.office.com/a"}).status_code, 403)
        self.assertEqual(self.c.post(e, headers=self.h["admin"], json={"url": "https://evil.example.com/hook"}).status_code, 400)
        self.assertEqual(self.c.post(e, headers=self.h["admin"], json={"url": "http://x.webhook.office.com/a"}).status_code, 400)
        self.assertEqual(self.c.post("/api/morgana/teams/testar", headers=self.h["admin"], json={}).status_code, 400)
        r = self.c.post(e, headers=self.h["admin"], json={"url": "https://contoso.webhook.office.com/webhookb2/segredo"})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("segredo", str(r.get_json()))
        self.assertEqual(self.c.delete(e, headers=self.h["admin"]).status_code, 200)
        self.assertFalse(self.c.get(e, headers=self.h["admin"]).get_json()["configurado"])

    def test_gerente_e_avisado_de_quem_nao_abriu_o_sistema(self):
        import datetime as _dt, mensagens
        orig = mensagens._agora_brt
        try:
            mensagens._agora_brt = lambda: _dt.datetime(2026, 12, 9, 15, 0)
            with self.app.app.app_context():
                db = self.app.get_db()
                mensagens.registrar_atividade(db, 1)
                lista, _ = mensagens.gerar(db, 1, "admin", "Gerente", "2026-12-09", "o.area_auto")
                m = [x for x in lista if x["tipo"] == "sem_acesso"]
                self.assertTrue(m)
                self.assertEqual(m[0]["gravidade"], "grave")
                mensagens._agora_brt = lambda: _dt.datetime(2026, 12, 9, 9, 0)
                lista, _ = mensagens.gerar(db, 1, "admin", "Gerente", "2026-12-09", "o.area_auto")
                self.assertFalse([x for x in lista if x["tipo"] == "sem_acesso" and x["status"] != "resolvida"])
                mensagens._agora_brt = lambda: _dt.datetime(2026, 12, 12, 15, 0)   # sábado
                lista, _ = mensagens.gerar(db, 1, "admin", "Gerente", "2026-12-12", "o.area_auto")
                self.assertFalse([x for x in lista if x["tipo"] == "sem_acesso" and x["status"] != "resolvida"])
        finally:
            mensagens._agora_brt = orig

    def test_gerente_e_avisado_de_quem_abriu_e_nao_fez_nada(self):
        import datetime as _dt, mensagens
        orig = mensagens._agora_brt
        try:
            mensagens._agora_brt = lambda: _dt.datetime(2026, 12, 9, 17, 0)
            with self.app.app.app_context():
                db = self.app.get_db()
                sc = mensagens._sem_acao(db, "2026-12-09", "Gerente")
                if sc:
                    self.assertEqual(sc["gravidade"], "grave")
                    self.assertTrue(all("nenhuma ação" in l for l in sc["linhas"]))
                mensagens._agora_brt = lambda: _dt.datetime(2026, 12, 9, 10, 0)
                self.assertIsNone(mensagens._sem_acao(db, "2026-12-09", "Gerente"))
        finally:
            mensagens._agora_brt = orig

    def test_aplicativo_instalavel_usa_o_mesmo_painel(self):
        m = self.c.get("/manifest.webmanifest"); self.assertEqual(m.status_code, 200)
        self.assertEqual(m.get_json()["start_url"], "/painel")
        self.assertEqual(self.c.get("/sw.js").status_code, 200)
        self.assertEqual(self.c.get("/pwa/icone-192.png").status_code, 200)
        self.assertEqual(self.c.get("/pwa/../app.py").status_code, 404)
        self.assertIn(b"manifest.webmanifest", self.c.get("/painel").data)
        r = self.c.get("/morgana"); self.assertEqual(r.status_code, 200)
        self.assertIn(b"MODO_MORGANA = true", r.data); self.assertIn(b"/morgana.webmanifest", r.data)
        self.assertNotIn(b"MODO_MORGANA = true", self.c.get("/painel").data)
        mm = self.c.get("/morgana.webmanifest").get_json()
        self.assertEqual((mm["start_url"], mm["id"], mm["scope"]), ("/morgana/", "/morgana/", "/morgana/"))
        self.assertEqual(self.c.get("/morgana/").status_code, 200)
        self.assertEqual(self.c.get("/manifest.webmanifest").get_json()["scope"], "/painel")
        self.assertIn(b"morgana-180.png", self.c.get("/morgana").data)
        self.assertIn(b"btn-instalar", self.c.get("/morgana").data)
        self.assertIn(b"mg-instalar", self.c.get("/painel").data)
        self.assertIn(b"mm-voltar", self.c.get("/morgana").data)
        self.assertIn(b"btn-tema", self.c.get("/painel").data)
        v = self.c.get("/api/versao").get_json()["versao"]
        self.assertIn(v.encode(), self.c.get("/painel").data); self.assertIn(v.encode(), self.c.get("/morgana").data)
        self.assertNotIn(b"@@VERSAO@@", self.c.get("/morgana").data)
        self.assertEqual(self.c.get("/pwa/morgana-512.png").status_code, 200)

    def test_morgana_responde_fechamento_so_para_gerente(self):
        with self.app.app.app_context():
            db = self.app.get_db()
            for mes, base in (("2026-10", 1000), ("2026-11", 1500)):
                db.execute("INSERT OR IGNORE INTO fech_meses (mes, rotulo) VALUES (?,?)", (mes, mes))
                for i in range(3):
                    db.execute("INSERT INTO fech_lancamentos (mes, secao, data, numero, total_recebido, cartao, pix, custo_pecas, situacao, cortesia, motivo_cortesia) VALUES (?, 'entra', ?, ?, ?, ?, ?, ?, 'pago', ?, ?)",
                               (mes, mes + "-1%d" % i, f"{mes}-{i}", base, base // 2, base - base // 2, base // 5, 50 if i == 0 else None, "cliente antigo" if i == 0 else None))
                db.execute("INSERT INTO fech_itens (mes, bloco, descricao, valor) VALUES (?, 'despesa', 'Aluguel', ?)", (mes, base))
                db.execute("INSERT INTO fech_itens (mes, bloco, descricao, valor) VALUES (?, 'taxa_cartao', 'Taxa', 80)", (mes,))
            db.execute("INSERT INTO fech_itens (mes, bloco, descricao, valor, situacao) VALUES ('2026-11', 'pendencia', 'Pix sem dono', 300, 'a conferir')")
            db.commit()
        def ask(t, h="admin"):
            return self.c.post("/api/pergunta", headers=self.h[h], json={"texto": t}).get_json()
        r = ask("como estamos de fechamento em novembro")
        self.assertIn("novembro de 2026", r["resposta"]); self.assertIn("lucro líquido", r["resposta"])
        self.assertTrue(r.get("linhas"))
        self.assertIn("Receita total", r["linhas"][0])
        r = ask("e em outubro?"); self.assertIn("outubro de 2026", r["resposta"])
        for q, esp in (("quanto foi de despesa em novembro", "Despesas da loja"), ("quanto pagamos de taxa de cartao em novembro", "Taxas de cartão"),
                       ("tem pendencia no fechamento de novembro", "pendente"), ("compare os meses do fechamento", "melhor lucro"),
                       ("quanto recebemos em novembro por pix e cartao", "forma de pagamento"), ("tivemos cortesia em novembro", "Cortesias"),
                       ("qual o lucro de outubro", "Lucro líquido"), ("o fechamento de novembro esta batendo", "consistente"),
                       ("como estamos de fechamento em marco", "Não tenho lançamentos")):
            self.assertIn(esp, ask(q)["resposta"], q)
        rc = ask("como estamos de fechamento em novembro", "carlos")
        self.assertNotIn("Receita total", str(rc))

    def test_pagina_da_morgana_perfil_e_carinho(self):
        r = self.c.get("/api/morgana/perfil", headers=self.h["carlos"]).get_json()
        self.assertIn("frase", r); self.assertIn("aprendi", r["numeros"]); self.assertTrue(r["humor"])
        antes = r["numeros"]["carinhos"]
        c = self.c.post("/api/morgana/carinho", headers=self.h["carlos"], json={"texto": "Obrigado por lembrar das OS!"})
        self.assertEqual(c.status_code, 200); self.assertIn("Carlos", c.get_json()["resposta"])
        self.assertEqual(self.c.get("/api/morgana/perfil", headers=self.h["admin"]).get_json()["numeros"]["carinhos"], antes + 1)
        self.assertEqual(self.c.post("/api/morgana/carinho", headers=self.h["carlos"], json={"texto": ""}).status_code, 400)

    def test_ia_gratuita_fallback_e_aprendizado(self):
        import llm
        u = "/api/morgana/ia"
        self.assertEqual(self.c.get(u, headers=self.h["carlos"]).status_code, 403)
        self.assertFalse(self.c.get(u, headers=self.h["admin"]).get_json()["configurado"])
        self.assertEqual(self.c.post(u, headers=self.h["admin"], json={"provedor": "x", "chave": "a" * 30}).status_code, 400)
        self.assertEqual(self.c.post(u, headers=self.h["admin"], json={"provedor": "groq", "chave": "curta"}).status_code, 400)
        pergunta = "xyzzy plugh como funciona o fluxo zorblax da peca"
        r = self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": pergunta}).get_json()
        self.assertNotIn("ia", r)  # sem chave, não chama IA
        chamadas = []
        orig = llm._chamar
        llm._chamar = lambda prov, chave, modelo, sis, perg, ctx: (chamadas.append((perg, ctx)) or "Resposta de teste da IA.", None)
        try:
            ok = self.c.post(u, headers=self.h["admin"], json={"provedor": "groq", "chave": "gsk_" + "a" * 30}).get_json()
            self.assertTrue(ok["configurado"]); self.assertNotIn("aaaaaaaa", str(ok)); self.assertTrue(ok["chave_final"].endswith("aaaa"))
            r = self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": pergunta + " fulano@x.com 11 98888-7777"}).get_json()
            self.assertTrue(r.get("ia")); self.assertIn("Resposta de teste", r["resposta"])
            self.assertNotIn("fulano@x.com", chamadas[-1][0]); self.assertNotIn("98888", chamadas[-1][0])
            self.assertNotIn("Cli", chamadas[-1][1])  # contexto sem nomes de clientes
            n = len(self.c.get("/api/morgana/regras", headers=self.h["admin"]).get_json().get("regras", [])) if False else None
            v = self.c.post(f"/api/pergunta/{r['id']}/avaliar", headers=self.h["carlos"], json={"util": True})
            self.assertEqual(v.status_code, 200)
            with self.app.app.app_context():
                db = self.app.get_db()
                self.assertTrue(db.execute("SELECT 1 FROM ia_regras WHERE status='pendente' AND resposta LIKE 'Resposta de teste%'").fetchone())
            t = self.c.post("/api/morgana/ia/testar", headers=self.h["admin"]).get_json()
            self.assertTrue(t["ok"])
        finally:
            llm._chamar = orig
            self.c.delete(u, headers=self.h["admin"])
        self.assertFalse(self.c.get(u, headers=self.h["admin"]).get_json()["configurado"])

    def test_reflexao_metas_verificacao_e_pergunta(self):
        import reflexao
        self.assertEqual(self.c.get("/api/morgana/reflexoes", headers=self.h["carlos"]).status_code, 403)
        r = self.c.post("/api/morgana/reflexoes/executar", headers=self.h["admin"]).get_json()
        self.assertTrue(r["metas"]); self.assertTrue(r["reflexoes"])
        x = next(i for i in r["reflexoes"] if i["status"] == "nova" and i["tipo"] != "samsung" and not i["tipo"].endswith("_duvida"))
        self.assertEqual(self.c.post("/api/morgana/reflexoes/executar", headers=self.h["admin"]).get_json()["novas"], 0)  # não repete
        self.assertEqual(self.c.post(f"/api/morgana/reflexoes/{x['id']}", headers=self.h["admin"], json={"acao": "aceitar"}).status_code, 200)
        self.assertEqual(self.c.post(f"/api/morgana/reflexoes/{x['id']}", headers=self.h["admin"], json={"acao": "xx"}).status_code, 400)
        self.assertEqual(self.c.post("/api/morgana/metas", headers=self.h["admin"], json={"chave": "vencidas", "alvo": 5}).status_code, 200)
        self.assertEqual(self.c.post("/api/morgana/metas", headers=self.h["admin"], json={"chave": "naoexiste", "alvo": 5}).status_code, 400)
        with self.app.app.app_context():
            db = self.app.get_db()
            db.execute("UPDATE ia_reflexoes SET antes=antes+50, verificar_em=? WHERE id=?", (dia(-1), x["id"]))
            self.assertGreaterEqual(reflexao.verificar(db, HOJE), 1)
            self.assertEqual(db.execute("SELECT resultado FROM ia_reflexoes WHERE id=?", (x["id"],)).fetchone()["resultado"], "melhorou")
            self.assertEqual(reflexao.eficacia(db, x["tipo"])[0] >= 1, True)
            db.commit()
        a = self.c.post("/api/pergunta", headers=self.h["admin"], json={"texto": "o que você pensou hoje?"}).get_json()
        self.assertIn("Metas", a["resposta"])
        self.assertNotIn("Metas:", self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": "o que você pensou hoje?"}).get_json()["resposta"])

    def test_iniciativa_placar_estilo_semana_e_cobranca(self):
        import iniciativa, reflexao, mensagens
        H = self.h["admin"]
        self.c.post("/api/morgana/reflexoes/executar", headers=H)
        r = self.c.get("/api/morgana/reflexoes", headers=H).get_json()
        self.assertIn("placar", r["iniciativa"]); self.assertIn("exemplo", r["iniciativa"]["cobranca"])
        s = self.c.get("/api/morgana/semana", headers=H).get_json()
        self.assertIn("resumo da semana", s["titulo"]); self.assertTrue(s["linhas"])
        self.assertEqual(self.c.get("/api/morgana/semana", headers=self.h["carlos"]).status_code, 403)
        self.assertIn("resumo da semana", self.c.post("/api/pergunta", headers=H, json={"texto": "resumo da semana"}).get_json()["resposta"])
        # estilo: 3 descartes seguidos do mesmo tipo => para de sugerir
        with self.app.app.app_context():
            db = self.app.get_db(); reflexao.garantir(db)
            for i in range(3):
                db.execute("INSERT INTO ia_reflexoes (data, tipo, titulo, status) VALUES (?, 'modelo', 'x', 'descartada')", (dia(-9 - i),))
            self.assertEqual(iniciativa.situacao_tipo(db, "modelo"), "parei")
            db.execute("DELETE FROM ia_reflexoes WHERE titulo='x'"); db.commit()
        # cobrança: só depois de aprovada; precisa de {os}
        self.assertEqual(self.c.post("/api/morgana/cobranca", headers=H, json={"ativa": True, "tom": "sem marcador"}).status_code, 400)
        self.assertEqual(self.c.post("/api/morgana/cobranca", headers=self.h["carlos"], json={"ativa": True}).status_code, 403)
        with self.app.app.app_context():
            db = self.app.get_db()
            self.assertIsNone(iniciativa.cobranca(db, self.cid, "Carlos Teste", HOJE))
        ok = self.c.post("/api/morgana/cobranca", headers=H, json={"ativa": True, "tom": "Oi {nome}, a OS {os} esta parada ha {dias} dias."})
        self.assertEqual(ok.status_code, 200)
        with self.app.app.app_context():
            db = self.app.get_db()
            c = iniciativa.cobranca(db, self.cid, "Carlos Teste", HOJE)
            self.assertTrue(c); self.assertIn("Oi Carlos, a OS", c["corpo"])
            self.assertNotIn("{", c["corpo"])
        self.c.post("/api/morgana/cobranca", headers=H, json={"ativa": False, "tom": "Oi {nome}, a OS {os}"})
        with self.app.app.app_context():
            self.assertIsNone(iniciativa.cobranca(self.app.get_db(), self.cid, "Carlos Teste", HOJE))

    def test_saber_duvidas_playbook_e_acompanhamento(self):
        import saber
        H = self.h["admin"]
        self.assertEqual(self.c.get("/api/morgana/duvidas", headers=self.h["carlos"]).status_code, 200)
        with self.app.app.app_context():
            db = self.app.get_db(); saber.garantir(db)
            db.execute("INSERT INTO gspn_execucoes (iniciada_em, concluida_em, status) VALUES (?,?,'ok')", (dia(-8) + " 09:40:00", dia(-8) + " 09:50:00"))
            for i in range(4):
                db.execute("INSERT INTO gspn_os (so_nro, cliente, modelo, status, ativa) VALUES (?,?,?,?,1)", (f"Z{i}", "Cli", "SM-ZZ9", "Status Misterioso"))
            db.commit()
        d = self.c.get("/api/morgana/duvidas", headers=H).get_json()
        self.assertTrue(d["pendentes"])
        dv = next(x for x in d["pendentes"] if "Status Misterioso" in x["pergunta"])
        self.assertEqual(self.c.post(f"/api/morgana/duvidas/{dv['id']}", headers=H, json={"acao": "responder", "resposta": "x"}).status_code, 400)
        self.assertEqual(self.c.post(f"/api/morgana/duvidas/{dv['id']}", headers=H, json={"acao": "responder", "resposta": "Ligar para o cliente e registrar o contato."}).status_code, 200)
        self.assertEqual(self.c.post(f"/api/morgana/duvidas/{dv['id']}", headers=H, json={"acao": "dispensar"}).status_code, 400)  # já respondida
        r = self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": "o que fazer quando a os esta em Status Misterioso"}).get_json()
        self.assertIn("Ligar para o cliente", r["resposta"])  # aprendeu: vale para a equipe toda
        self.assertGreaterEqual(self.c.get("/api/morgana/duvidas", headers=H).get_json()["aprendi"], 1)
        # playbook
        with self.app.app.app_context():
            db = self.app.get_db()
            pb = saber.playbook(db, "SM-X1", True)
            self.assertIsNotNone(pb); self.assertGreaterEqual(pb["encerradas"], 1)
        rp = self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": "como costumamos resolver os do modelo SM-X1"}).get_json()
        self.assertIn("SM-X1", rp["resposta"]); self.assertNotIn("Quem resolve mais rápido", rp["resposta"])  # nomes só para o gerente
        self.assertIn("não tenho OS", self.c.post("/api/pergunta", headers=H, json={"texto": "como costumamos resolver os do modelo QWERTY99"}).get_json()["resposta"])
        # acompanhamento
        with self.app.app.app_context():
            db = self.app.get_db()
            saber.acompanhar(db, HOJE)
            self.assertGreaterEqual(db.execute("SELECT COUNT(*) FROM ia_acompanha").fetchone()[0], 1)
            db.execute("UPDATE ia_acompanha SET verificar_em=?", (dia(-1),))
            db.execute("UPDATE gspn_os SET status='Concluído', ativa=0 WHERE so_nro='P1'")
            saber.acompanhar(db, HOJE)
            self.assertEqual(db.execute("SELECT resultado FROM ia_acompanha WHERE so_nro='P1'").fetchone()["resultado"], "destravou")
            db.rollback()

    def test_biblioteca_versoes_e_resposta(self):
        import io
        H = self.h["admin"]
        v1 = "ESI 2024-015 Reparo\n\nVersao 1.0\n\nProblema: tela com linhas verdes no Galaxy S23. Solucao: trocar o display GH82-30000A e atualizar o firmware antes de entregar ao cliente."
        v2 = v1.replace("1.0", "1.1").replace("30000A", "30001B")
        for nome, txt in (("ESI-2024-015_v1.0.txt", v1), ("ESI-2024-015_v1.1.txt", v2)):
            r = self.c.post("/api/biblioteca", headers=H, data={"arquivo": (io.BytesIO(txt.encode()), nome)}, content_type="multipart/form-data")
            self.assertEqual(r.status_code, 200)
        docs = self.c.get("/api/biblioteca", headers=H).get_json()["docs"]
        d = next(x for x in docs if x["codigo"] == "2024-015")
        self.assertEqual(d["oficial"]["versao"], "1.1"); self.assertEqual(len(d["versoes"]), 2)
        # funcionário só vê o oficial e não envia
        dc = self.c.get("/api/biblioteca", headers=self.h["carlos"]).get_json()["docs"]
        self.assertEqual(len(next(x for x in dc if x["codigo"] == "2024-015")["versoes"]), 1)
        self.assertEqual(self.c.post("/api/biblioteca", headers=self.h["carlos"], data={"arquivo": (io.BytesIO(b"x"), "a.txt")}, content_type="multipart/form-data").status_code, 403)
        # a Morgana responde pela versão nova
        rr = self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": "o que fazer quando a tela do S23 tem linhas verdes?"}).get_json()
        self.assertIn("30001B", rr["resposta"]); self.assertNotIn("30000A", rr["resposta"]); self.assertIn("1.1", rr["resposta"])
        # volta a oficial a antiga e some o código sem arquivo
        old = next(v for v in d["versoes"] if not v["oficial"])
        self.assertEqual(self.c.patch(f"/api/biblioteca/{old['id']}", headers=H, json={"oficial": True}).status_code, 200)
        rr = self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": "o que fazer quando a tela do S23 tem linhas verdes?"}).get_json()
        self.assertIn("30000A", rr["resposta"])

    def test_vida_ciclo_objetivos_e_diario(self):
        H = self.h["admin"]
        self.assertEqual(self.c.get("/api/morgana/vida", headers=self.h["carlos"]).status_code, 403)
        p = self.c.get("/api/morgana/vida", headers=H).get_json()
        self.assertTrue(p["ciclos"]); self.assertEqual(p["ciclos"][0]["notas"][0]["etapa"], "observar")
        n = p["total_ciclos"]
        # nada mudou: abrir de novo não cria ciclo (sem atividade artificial)
        pp = self.c.get("/api/morgana/vida", headers=H).get_json(); self.assertEqual(pp["total_ciclos"], n)
        # objetivo do gerente com número: nasce ativo, com valor inicial medido
        r = self.c.post("/api/morgana/objetivos", headers=H, json={"titulo": "Zerar OS vencidas", "metrica": "vencidas", "alvo": 0, "prazo": dia(30)})
        self.assertEqual(r.status_code, 200, r.get_json())
        o = next(x for x in r.get_json()["objetivos"]["ativos"] if x["titulo"] == "Zerar OS vencidas")
        self.assertIsNotNone(o["inicial"]); self.assertIn("pct", o)
        self.assertEqual(self.c.post("/api/morgana/objetivos", headers=H, json={"titulo": "x"}).status_code, 400)
        with self.app.app.app_context():
            import vida
            db = self.app.get_db()
            # sugestão dela nasce como proposta e só vale aprovada
            oid = vida.criar_objetivo(db, HOJE, "Entender mais perguntas da equipe", origem="morgana"); db.commit()
            self.assertIsNone(vida.criar_objetivo(db, HOJE, "Ja no alvo", "vencidas", 999))
            self.assertEqual(db.execute("SELECT status FROM ia_objetivos WHERE id=?", (oid,)).fetchone()[0], "proposto")
            # achado: dúvidas velhas -> vira prioridade, vai para Reflexões e, quando some, é dado como resolvido e vira lição
            import saber
            saber.garantir(db)
            for i in range(3):
                db.execute("INSERT INTO ia_duvidas (chave, origem, pergunta, criada_em) VALUES (?,?,?,?)", (f"tv{i}", "teste", "Como faço X?", dia(-6) + " 10:00:00"))
            db.commit()
            r1 = vida.ciclo(db, HOJE, "teste")
            self.assertTrue(r1 and r1["achados"] >= 1)
            a = db.execute("SELECT * FROM ia_achados WHERE chave='duvidas_paradas'").fetchone()
            self.assertEqual(a["status"], "aberto")
            self.assertTrue(db.execute("SELECT 1 FROM ia_reflexoes WHERE tipo='vida_duvidas_paradas'").fetchone())
            db.execute("UPDATE ia_duvidas SET status='respondida', respondida_em=? WHERE chave LIKE 'tv%'", (HOJE,)); db.commit()
            r2 = vida.ciclo(db, HOJE, "teste")
            self.assertEqual(db.execute("SELECT status FROM ia_achados WHERE chave='duvidas_paradas'").fetchone()[0], "resolvido")
            self.assertTrue(db.execute("SELECT 1 FROM ia_experiencias WHERE chave='achado:duvidas_paradas'").fetchone())
            self.assertIsNone(vida.ciclo(db, HOJE, "teste"))
        self.assertEqual(self.c.post(f"/api/morgana/objetivos/{oid}", headers=H, json={"acao": "aprovar"}).status_code, 200)
        rr = self.c.post("/api/pergunta", headers=H, json={"texto": "o que você fez hoje?"}).get_json()
        self.assertEqual(rr.get("tipo"), "vida"); self.assertTrue(rr["linhas"])
        rr = self.c.post("/api/pergunta", headers=self.h["carlos"], json={"texto": "quais são suas limitações?"}).get_json()
        self.assertEqual(rr.get("tipo"), "vida")

    def test_rotinas_conferidas_por_dados(self):
        import tarefas
        H = self.h["admin"]
        self.assertEqual(self.c.get("/api/morgana/rotinas", headers=self.h["carlos"]).status_code, 403)
        p = self.c.get("/api/morgana/rotinas", headers=H).get_json()
        self.assertEqual([r["id"] for r in p["rotinas"]], ["ssam", "gspn", "conferencia", "cerebro", "compat"])
        self.assertEqual(p["rotinas"][0]["hora"], "09:20"); self.assertTrue(p["rotinas"][0]["proxima"])
        qua = dt.date(2026, 12, 2)   # quarta-feira, dia útil
        with self.app.app.app_context():
            db = self.app.get_db()
            for r in tarefas.ROTINAS:
                self.assertIn(r["id"], tarefas.POR_ID)
            def estado(h, rid):
                return next(x for x in tarefas.painel(db, dt.datetime.combine(qua, dt.time(*h)))["rotinas"] if x["id"] == rid)
            self.assertEqual(estado((8, 0), "ssam")["estado"], "agendada")
            self.assertEqual(estado((9, 30), "ssam")["estado"], "andamento")
            self.assertEqual(estado((11, 0), "ssam")["estado"], "atrasada")
            self.assertEqual(estado((11, 0), "cerebro")["estado"], "sem_sinal")   # ausência não prova falha
            # leitura incompleta NÃO conta como feita; completa conta
            db.execute("INSERT INTO ssam_leituras (em, total, novas, saidas, sem_gspn, escopo_completo) VALUES ('2026-12-02 09:30:00', 100, 0, 0, 5, 0)")
            self.assertEqual(estado((11, 0), "ssam")["estado"], "atrasada")
            db.execute("INSERT INTO ssam_leituras (em, total, novas, saidas, sem_gspn, escopo_completo) VALUES ('2026-12-02 09:31:00', 100, 0, 0, 5, 1)")
            self.assertEqual(estado((11, 0), "ssam")["estado"], "ok")
            # resultado fora do normal: 3 dias normais e hoje muito menor
            for d, n in (("2026-11-27", 200), ("2026-11-30", 205), ("2026-12-01", 198)):
                db.execute("INSERT INTO ssam_leituras (em, total, novas, saidas, sem_gspn, escopo_completo) VALUES (?,?,0,0,5,1)", (d + " 09:30:00", n))
            self.assertTrue(estado((11, 0), "ssam")["fora_do_padrao"])
            # falha registrada pelo Claude aparece
            db.execute("INSERT INTO gspn_execucoes (iniciada_em, concluida_em, origem, status, mensagem) VALUES ('2026-12-02 09:41:00','2026-12-02 09:41:00','agendada','falha','GSPN deslogado')")
            g = estado((11, 0), "gspn"); self.assertEqual(g["estado"], "falhou"); self.assertIn("deslogado", g["detalhe"])
            # fim de semana: nada a cobrar; próxima execução cai na segunda
            sab = tarefas.painel(db, dt.datetime(2026, 12, 5, 12, 0))["rotinas"][0]
            self.assertEqual(sab["estado"], "folga"); self.assertTrue(sab["proxima"].startswith("2026-12-07"))
            self.assertTrue(any(a["chave"].startswith("rotina_") for a in tarefas.achados(db, dt.datetime.combine(qua, dt.time(11, 0)))))
            db.rollback()
        rr = self.c.post("/api/pergunta", headers=H, json={"texto": "as rotinas rodaram hoje?"}).get_json()
        self.assertEqual(rr.get("tipo"), "rotinas"); self.assertTrue(rr["linhas"])

    def test_compat_peca_modelo(self):
        H = self.h["admin"]
        r = self.c.post("/api/pecas/compat", headers=H, json={"codigo": "bn98-07936a", "modelos": [{"modelo_cod": "UN43RU7100GXZD", "modelo": "UN43RU7100G"}, {"modelo_cod": "UN49RU7100GXZD", "modelo": "UN49RU7100G"}],
                                                              "verificacoes": [{"modelo_cod": "UN43RU7100GXZD", "versao": "AA03", "compativel": True}, {"modelo_cod": "UN43RU7100GXZD", "versao": "CC07", "compativel": False}], "completa": False})
        self.assertEqual(r.status_code, 200); self.assertEqual(r.get_json()["modelos"], 2)
        self.assertEqual(self.c.post("/api/pecas/compat", headers=H, json={}).status_code, 400)
        self.assertEqual(self.c.post("/api/pecas/compat", headers=self.h["carlos"], json={"codigo": "X"}).status_code, 403)
        pend = self.c.get("/api/pecas/compat/pendentes", headers=H).get_json()
        self.assertIn("total_pendentes", pend)

    def test_duvidas_sem_limite_por_setor_e_radar(self):
        import saber, movimento
        H = self.h["admin"]
        d = self.c.get("/api/morgana/duvidas", headers=H).get_json()
        cats = {x["categoria"] for x in d["pendentes"]}
        self.assertTrue({"atendimento", "pecas", "tecnica"} <= cats)           # sementes dos três setores
        self.assertGreater(len(d["pendentes"]), 5)                              # sem limite de 3
        self.assertTrue(all(x["ha"] for x in d["pendentes"]))                   # tempo de espera
        self.assertEqual(self.c.get("/api/morgana/duvidas", headers=H).get_json()["pendentes"][0]["id"], d["pendentes"][0]["id"])  # não somem
        # funcionário técnico (perfil 3) só vê/responde técnica
        dc = self.c.get("/api/morgana/duvidas", headers=self.h["carlos"]).get_json()
        self.assertTrue(dc["pendentes"]); self.assertEqual({x["categoria"] for x in dc["pendentes"]}, {"tecnica"})
        self.assertEqual(dc["revisar"], [])
        aten = next(x for x in d["pendentes"] if x["categoria"] == "atendimento")
        self.assertEqual(self.c.post(f"/api/morgana/duvidas/{aten['id']}", headers=self.h["carlos"], json={"acao": "responder", "resposta": "resposta qualquer"}).status_code, 400)
        tec = dc["pendentes"][0]
        self.assertEqual(self.c.post(f"/api/morgana/duvidas/{tec['id']}", headers=self.h["carlos"], json={"acao": "dispensar"}).status_code, 400)
        self.assertEqual(self.c.post(f"/api/morgana/duvidas/{tec['id']}", headers=self.h["carlos"], json={"acao": "responder", "resposta": "Registrar no GSPN e avisar o cliente."}).status_code, 200)
        rev = self.c.get("/api/morgana/duvidas", headers=H).get_json()["revisar"]
        self.assertTrue(any(x["id"] == tec["id"] for x in rev))                 # gerente vê a resposta para aprovar
        self.assertNotIn(tec["id"], [x["id"] for x in self.c.get("/api/morgana/duvidas", headers=self.h["carlos"]).get_json()["pendentes"]])
        self.assertEqual(self.c.post(f"/api/morgana/duvidas/{tec['id']}", headers=self.h["carlos"], json={"acao": "aprovar"}).status_code, 400)
        self.assertEqual(self.c.post(f"/api/morgana/duvidas/{tec['id']}", headers=H, json={"acao": "aprovar"}).status_code, 200)
        # radar
        self.assertEqual(self.c.get("/api/morgana/top", headers=self.h["carlos"]).status_code, 403)
        with self.app.app.app_context():
            db = self.app.get_db()
            for i in range(3):
                db.execute("INSERT OR REPLACE INTO gspn_os (so_nro, modelo, criado, status, ativa) VALUES (?,?,?,?,1)", (f"R{i}", "SM-A546E/DS", dia(-10), "x"))
            db.execute("INSERT OR REPLACE INTO gspn_os (so_nro, modelo, criado, status, ativa) VALUES ('R9','SM-OLD1',?, 'x',1)", (dia(-200),))
            db.execute("INSERT INTO gspn_pecas (chave, pedido, item, codigo, descricao, quantidade) VALUES ('k1','P1','1','GH82-99999A','LCD ASSY SM-A546E OCTA',2)")
            db.commit()
        t = self.c.get("/api/morgana/top", headers=H).get_json()
        self.assertEqual(t["aparelhos"][0]["modelo"], "SM-A546E"); self.assertEqual(t["aparelhos"][0]["entradas"], 3)
        self.assertNotIn("SM-OLD1", str(t["aparelhos"]))                        # fora dos 3 meses
        pc = next(x for x in t["pecas"] if x["codigo"] == "GH82-99999A")
        self.assertEqual(pc["pedidas"], 2); self.assertIn("SM-A546E", pc["modelos"])
        self.assertIn("SM-A546E", self.c.post("/api/pergunta", headers=H, json={"texto": "quais os aparelhos que mais entram?"}).get_json()["resposta"])

    def test_mascote_da_morgana_so_na_pagina_dela(self):
        h = self.c.get("/painel").get_data(as_text=True)
        self.assertIn('id="mg-mascote"', h); self.assertIn("body.na-morgana #mg-mascote", h)
        self.assertIn("classList.toggle('na-morgana', page === 'morgana')", h)
        self.assertIn("prefers-reduced-motion", h)

    def test_perguntas_da_morgana_em_pagina_propria(self):
        h = self.c.get("/painel").get_data(as_text=True)
        self.assertIn('id="page-duvidas"', h); self.assertIn("page:'duvidas'", h.replace(" ", ""))
        a, b = h.index('id="page-morgana"'), h.index('id="page-duvidas"')
        self.assertNotIn('id="mg-duv"', h[a:a + 6000] if a < b else "")     # não fica dentro da tela dela
        self.assertIn("navegarPara('duvidas')", h)                           # aviso curto leva para a página

    def test_teams_por_pessoa(self):
        ps = self.c.get("/api/morgana/teams/pessoas", headers=self.h["admin"]).get_json()["pessoas"]
        self.assertTrue(ps)
        uid = ps[0]["id"]
        u = f"/api/morgana/teams/pessoas/{uid}"
        self.assertEqual(self.c.get("/api/morgana/teams/pessoas", headers=self.h["carlos"]).status_code, 403)
        self.assertEqual(self.c.post(u, headers=self.h["carlos"], json={"url": "https://x.webhook.office.com/a"}).status_code, 403)
        self.assertEqual(self.c.post(u, headers=self.h["admin"], json={"url": "https://evil.example.com/a"}).status_code, 400)
        self.assertEqual(self.c.post(u, headers=self.h["admin"], json={"url": "https://x.webhook.office.com/segredo"}).status_code, 200)
        ps = self.c.get("/api/morgana/teams/pessoas", headers=self.h["admin"]).get_json()["pessoas"]
        self.assertTrue(next(p for p in ps if p["id"] == uid)["configurado"])
        self.assertNotIn("segredo", str(ps))
        self.assertEqual(self.c.delete(u, headers=self.h["admin"]).status_code, 200)
        self.assertEqual(self.c.post("/api/morgana/teams/pessoas/99999", headers=self.h["admin"], json={"url": "https://x.webhook.office.com/a"}).status_code, 404)

    def test_resumo_da_manha_monta_texto(self):
        with self.app.app.app_context():
            import notificacoes
            titulo, linhas = notificacoes.resumo_manha(self.app.get_db(), HOJE, "o.area_auto")
            self.assertIn("Morgana", titulo)
            self.assertTrue(linhas)
            self.assertEqual(notificacoes.enviar_resumo_diario(self.app.get_db(), HOJE, "o.area_auto")[0], False)
            c = notificacoes.montar_cartao("t", ["a"], "r")
            self.assertEqual(c["attachments"][0]["content"]["type"], "AdaptiveCard")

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
