"""Coletor da Morgana: chave própria, modo sombra (só compara), troca para oficial só com 3 leituras batendo, e a leitura no GSPN simulado."""
import datetime as dt, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_seguranca import carregar_app, RAIZ


def _os(n, status="Pendente"):
    return [{"so_nro": str(4190000000 + i), "asc_job": str(1000 + i), "criado": dt.date.today().isoformat(), "modelo": "SM-S928B", "serie": "R%d" % i, "cliente": "Cliente %d" % i,
             "tipo_servico": "Balcão", "status": status, "motivo": "m", "garantia": "Em garantia"} for i in range(n)]


class Coletor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, _ = carregar_app()
        c = cls.c = cls.app.app.test_client()
        cls.h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"}).get_json()["token"]}

    def _passa_tempo(self):
        with self.app.app.app_context():
            db = self.app.get_db(); db.execute("UPDATE coletor_leituras SET em=datetime(em,'-10 minutes')"); db.commit()

    def test_fluxo_completo(self):
        c = self.c
        self.assertEqual(c.post("/api/coletor/leitura", json={"os": _os(3)}).status_code, 403)               # sem chave
        self.assertEqual(c.post("/api/coletor/chave").status_code, 401)                                     # só admin cria
        k = c.post("/api/coletor/chave", headers=self.h).get_json()["chave"]
        hk = {"X-Coletor-Chave": k}
        self.assertEqual(c.get("/api/usuarios", headers=hk).status_code, 401)                               # a chave não abre mais nada
        # leitura oficial de referência (como a rotina faz hoje)
        self.assertIn(c.post("/api/sync/ingest", headers=self.h, json={"os": _os(10), "os_escopo_completo": True}).status_code, (200, 201))
        # sombra: compara e NÃO altera
        r = c.post("/api/coletor/leitura", headers=hk, json={"os": _os(12, "Reparo Completo"), "total_monitor": 12, "versao": "t"}).get_json()
        self.assertEqual(r["modo"], "sombra"); self.assertFalse(r["aceita"]); self.assertEqual(r["comparacao"]["so_coletor"], 2); self.assertEqual(r["comparacao"]["status_diferentes"], 10)
        with self.app.app.app_context():
            self.assertEqual(self.app.get_db().execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1").fetchone()[0], 10)
            self.assertEqual(self.app.get_db().execute("SELECT COUNT(*) FROM gspn_os WHERE status='Reparo Completo'").fetchone()[0], 0)
        self.assertEqual(c.post("/api/coletor/leitura", headers=hk, json={"os": _os(10)}).status_code, 429)   # muito perto da anterior
        # não vira oficial sem 3 leituras batendo
        self.assertEqual(c.post("/api/coletor/modo", headers=self.h, json={"modo": "oficial"}).status_code, 400)
        self._passa_tempo()
        c.post("/api/coletor/leitura", headers=hk, json={"os": _os(10)})                                    # sem total do GSPN não conta como prova
        for _ in range(2):
            self._passa_tempo()
            self.assertEqual(c.post("/api/coletor/leitura", headers=hk, json={"os": _os(14), "total_monitor": 14}).status_code, 200)
        self.assertEqual(c.post("/api/coletor/modo", headers=self.h, json={"modo": "oficial"}).status_code, 400)
        self._passa_tempo()
        c.post("/api/coletor/leitura", headers=hk, json={"os": _os(10), "total_monitor": 10})               # 3ª que bate com o GSPN (a oficial tem 10, mas isso não é o critério)
        st = c.get("/api/coletor/status", headers=self.h).get_json()
        self.assertTrue(st["pode_virar_oficial"]); self.assertTrue(st["chave_ativa"]); self.assertEqual(st["modo"], "sombra")
        self.assertEqual(c.post("/api/coletor/modo", headers=self.h, json={"modo": "oficial"}).status_code, 200)
        # oficial: leitura incoerente com o Monitoramento é recusada e nada muda
        self._passa_tempo()
        r = c.post("/api/coletor/leitura", headers=hk, json={"os": _os(4), "total_monitor": 10}).get_json()
        self.assertFalse(r["aceita"])
        with self.app.app.app_context():
            self.assertEqual(self.app.get_db().execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1").fetchone()[0], 10)
        # oficial coerente: grava de verdade
        self._passa_tempo()
        r = c.post("/api/coletor/leitura", headers=hk, json={"os": _os(11, "Reparo Completo"), "total_monitor": 11}).get_json()
        self.assertTrue(r["aceita"])
        with self.app.app.app_context():
            db = self.app.get_db()
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1 AND status='Reparo Completo'").fetchone()[0], 11)
            self.assertEqual(db.execute("SELECT origem FROM gspn_execucoes ORDER BY id DESC LIMIT 1").fetchone()["origem"], "coletor")
        # falha avisada fica registrada; chave cancelada para de valer
        self._passa_tempo()
        c.post("/api/coletor/leitura", headers=hk, json={"erro": "GSPN não está aberto"})
        self.assertEqual(c.get("/api/coletor/status", headers=self.h).get_json()["leituras"][0]["erro"], "GSPN não está aberto")
        c.post("/api/coletor/chave/cancelar", headers=self.h)
        self.assertEqual(c.post("/api/coletor/leitura", headers=hk, json={"os": _os(3)}).status_code, 403)

    def test_estoque_e_ping(self):
        c = self.c
        k = c.post("/api/coletor/chave", headers=self.h).get_json()["chave"]; hk = {"X-Coletor-Chave": k}
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"ping": True}).get_json()["ping"])
        self.assertEqual(c.post("/api/coletor/leitura", headers={"X-Coletor-Chave": "errada"}, json={"ping": True}).status_code, 403)
        itens = [{"codigo": "GH82-%05d" % i, "descricao": "LCD %d" % i, "qtd_total": 2, "qtd_tecnico": 0, "valor_unit": 10.5, "modificado": "2026-12-03"} for i in range(5)] + [{"codigo": "JIG-1", "descricao": "JIG TESTE", "qtd_total": 1}]
        r = c.post("/api/coletor/leitura", headers=hk, json={"tipo": "estoque", "itens": itens, "total": 6}).get_json()
        self.assertEqual(r["modo"], "sombra")
        with self.app.app.app_context():
            self.assertEqual(self.app.get_db().execute("SELECT COUNT(*) FROM pecas WHERE codigo LIKE 'GH82-%'").fetchone()[0], 0)   # sombra não grava
        self.assertEqual(c.post("/api/coletor/modo", headers=self.h, json={"modo": "oficial", "tipo": "estoque"}).status_code, 400)
        for _ in range(2):
            c.post("/api/coletor/leitura", headers=hk, json={"tipo": "estoque", "itens": itens, "total": 6})
        self.assertEqual(c.post("/api/coletor/modo", headers=self.h, json={"modo": "oficial", "tipo": "estoque"}).status_code, 200)
        self.assertFalse(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "estoque", "itens": itens, "total": 9}).get_json()["aceita"])   # incompleta: recusa
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "estoque", "itens": itens, "total": 6}).get_json()["aceita"])
        with self.app.app.app_context():
            db = self.app.get_db()
            self.assertEqual(db.execute("SELECT COUNT(*) FROM pecas WHERE codigo LIKE 'GH82-%'").fetchone()[0], 5)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM pecas WHERE codigo='JIG-1'").fetchone()[0], 0)
        st = c.get("/api/coletor/status", headers=self.h).get_json()
        self.assertEqual({r["tipo"]: r["modo"] for r in st["rotinas"]}["estoque"], "oficial")

    def test_peca_que_sumiu_do_gspn_sai_do_estoque(self):
        """Regra do gerente (03/12): peça que não existe mais no Estoque Geral do GSPN foi usada e sai do estoque.
        Só com leitura completa; nada é apagado; se voltar ao GSPN, volta ao estoque; sumiço em massa não tira nada."""
        c = self.c; hk = {"X-Coletor-Chave": c.post("/api/coletor/chave", headers=self.h).get_json()["chave"]}
        c.post("/api/coletor/modo", headers=self.h, json={"modo": "sombra", "tipo": "estoque"})   # outro teste pode ter deixado em oficial
        # as peças que outros testes já deixaram no banco vão em toda leitura (continuam existindo no GSPN)
        outros = [{"codigo": p["codigo"], "descricao": p["descricao"], "qtd_total": p["quantidade"]} for p in c.get("/api/pecas", headers=self.h).get_json() if p.get("origem") == "GSPN"]
        it = lambda n: [{"codigo": "SUM-%05d" % i, "descricao": "LCD %d" % i, "qtd_total": 2, "qtd_tecnico": 0, "valor_unit": 10.5, "modificado": "2026-12-03"} for i in range(n)] + outros
        cods = lambda: sorted(p["codigo"] for p in c.get("/api/pecas", headers=self.h).get_json() if p["codigo"].startswith("SUM-"))
        # leitura da manhã (sem 'escopo_completo') e leitura em sombra nunca tiram peça
        c.post("/api/pecas/importar-gspn", headers=self.h, json={"itens": it(6)})
        c.post("/api/pecas/importar-gspn", headers=self.h, json={"itens": it(4)})
        self.assertEqual(len(cods()), 6)
        for _ in range(3):
            c.post("/api/coletor/leitura", headers=hk, json={"tipo": "estoque", "itens": it(5), "total": 5 + len(outros)})
        self.assertEqual(len(cods()), 6)
        c.post("/api/coletor/modo", headers=self.h, json={"modo": "oficial", "tipo": "estoque"})
        # oficial e completa: a 6ª peça não veio -> sai do estoque, com histórico
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "estoque", "itens": it(5), "total": 5 + len(outros)}).get_json()["aceita"])
        self.assertEqual(cods(), ["SUM-%05d" % i for i in range(5)])
        todas = {p["codigo"]: p for p in c.get("/api/pecas?saidas=1", headers=self.h).get_json()}
        self.assertEqual(todas["SUM-00005"]["quantidade"], 0); self.assertTrue(todas["SUM-00005"]["saiu_gspn_em"])
        with self.app.app.app_context():
            m = self.app.get_db().execute("SELECT acao, quantidade FROM pecas_mov ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual((m[0], m[1]), ("saiu_gspn", 2))
        self.assertIn("saíram do estoque", c.get("/api/coletor/status", headers=self.h).get_json()["leituras"][0]["motivo"])
        # voltou a aparecer no GSPN: volta ao estoque com a quantidade de lá
        c.post("/api/coletor/leitura", headers=hk, json={"tipo": "estoque", "itens": it(6), "total": 6 + len(outros)})
        self.assertEqual(len(cods()), 6)
        self.assertEqual({p["codigo"]: p["quantidade"] for p in c.get("/api/pecas", headers=self.h).get_json()}["SUM-00005"], 2)
        # sumiço de mais da metade de uma vez parece leitura errada: não tira nenhuma
        c.post("/api/coletor/leitura", headers=hk, json={"tipo": "estoque", "itens": it(1)[:1], "total": 1})
        self.assertEqual(len(cods()), 6)
        self.assertIn("não tirei nenhuma", c.get("/api/coletor/status", headers=self.h).get_json()["leituras"][0]["motivo"])

    def test_estoque_dos_tecnicos(self):
        """Sombra só compara; oficial exige 3 leituras completas; leitura completa substitui o estoque de TODOS os técnicos."""
        c = self.c; hk = {"X-Coletor-Chave": c.post("/api/coletor/chave", headers=self.h).get_json()["chave"]}
        its = [{"codigo": "BN1", "descricao": "PLACA", "cod_tec": "6086000001", "tecnico": "Ana", "quantidade": 2, "map": 10.5},
               {"codigo": "BN2", "descricao": "CABO", "cod_tec": "6086000002", "tecnico": "Beto", "quantidade": 1, "map": 3}]
        self.assertEqual(c.post("/api/coletor/modo", headers=self.h, json={"modo": "oficial", "tipo": "tecnicos"}).status_code, 400)
        for _ in range(3):
            r = c.post("/api/coletor/leitura", headers=hk, json={"tipo": "tecnicos", "itens": its, "total": 2}).get_json()
            self.assertEqual(r["modo"], "sombra"); self.assertFalse(r["aceita"])
        self.assertEqual(c.get("/api/pecas/tecnicos", headers=self.h).get_json(), [])            # sombra não gravou nada
        self.assertEqual(c.post("/api/coletor/modo", headers=self.h, json={"modo": "oficial", "tipo": "tecnicos"}).status_code, 200)
        self.assertFalse(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "tecnicos", "itens": its, "total": 5}).get_json()["aceita"])
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "tecnicos", "itens": its, "total": 2}).get_json()["aceita"])
        self.assertEqual(sorted(x["tecnico"] for x in c.get("/api/pecas/tecnicos", headers=self.h).get_json()), ["Ana", "Beto"])
        # Beto devolveu a peça: a leitura completa seguinte vem sem ele e o estoque dele some
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "tecnicos", "itens": its[:1], "total": 1}).get_json()["aceita"])
        self.assertEqual([x["tecnico"] for x in c.get("/api/pecas/tecnicos", headers=self.h).get_json()], ["Ana"])
        # ninguém com peça: total 0 é leitura válida
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "tecnicos", "itens": [], "total": 0}).get_json()["aceita"])
        self.assertEqual(c.get("/api/pecas/tecnicos", headers=self.h).get_json(), [])
        self.assertEqual(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "tecnicos", "itens": []}).status_code, 400)   # vazio sem total: inválido

    def test_pecas_pendentes_e_entregues(self):
        """Peças pendentes e entregues/canceladas: sombra não grava; oficial só aceita leitura com todas as janelas respondidas;
        peças não criam 'consulta' nova de OS (o relógio das OS depende da última consulta)."""
        c = self.c; hk = {"X-Coletor-Chave": c.post("/api/coletor/chave", headers=self.h).get_json()["chave"]}
        c.post("/api/sync/ingest", headers=self.h, json={"os": _os(3), "os_escopo_completo": True})
        def n_exec():
            with self.app.app.app_context():
                return self.app.get_db().execute("SELECT COUNT(*) FROM gspn_execucoes").fetchone()[0]
        ex0 = n_exec()
        pec = [{"pedido": "4177000001A", "item": "000010", "codigo": "BN1", "descricao": "PLACA", "quantidade": 1, "pendente": 1, "status": "Pending", "previsao": "12.20.2026", "data_pedido": "11.01.2026", "dias": 32},
               {"pedido": "PEDIDOMA", "item": "000020", "codigo": "GH2", "descricao": "LCD", "quantidade": 2, "pendente": 2, "status": "Pending", "data_pedido": "10.01.2026", "dias": 63}]
        ent = [{"so_nro": "4199000001", "asc_job": "190001", "criado": "2026-11-30", "status": "Produto Entregue", "cliente": "Ana", "modelo": "SM-A1"}]
        for tipo, corpo in (("pecas", {"itens": pec}), ("entradas", {"os": ent})):
            self.assertEqual(c.post("/api/coletor/leitura", headers=hk, json={"tipo": tipo, **corpo}).status_code, 400)                # sem contagem de janelas
            self.assertEqual(c.post("/api/coletor/modo", headers=self.h, json={"modo": "oficial", "tipo": tipo}).status_code, 400)
            for _ in range(3):
                self.assertFalse(c.post("/api/coletor/leitura", headers=hk, json={"tipo": tipo, "janelas": 12, "janelas_ok": 12, **corpo}).get_json()["aceita"])
        with self.app.app.app_context():
            db = self.app.get_db()
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gspn_pecas").fetchone()[0], 0); self.assertEqual(db.execute("SELECT COUNT(*) FROM gspn_entradas WHERE so_nro='4199000001'").fetchone()[0], 0)
        for tipo in ("pecas", "entradas"):
            self.assertEqual(c.post("/api/coletor/modo", headers=self.h, json={"modo": "oficial", "tipo": tipo}).status_code, 200)
        self.assertFalse(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "pecas", "itens": pec, "janelas": 12, "janelas_ok": 11}).get_json()["aceita"])
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "pecas", "itens": pec, "janelas": 12, "janelas_ok": 12, "janela_de": "2025-12-09"}).get_json()["aceita"])
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "entradas", "os": ent, "janelas": 15, "janelas_ok": 15}).get_json()["aceita"])
        r = c.get("/api/gspn/pecas-antigas", headers=self.h).get_json()
        self.assertEqual(sorted(i["pedido"] for i in r["itens"]), ["4177000001A", "PEDIDOMA"]); self.assertEqual(r["cobertura"]["janela_de"], "2025-12-09")
        # a peça que chegou some da leitura completa seguinte e deixa de ser pendente
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "pecas", "itens": pec[:1], "janelas": 12, "janelas_ok": 12}).get_json()["aceita"])
        self.assertEqual([i["pedido"] for i in c.get("/api/gspn/pecas-antigas", headers=self.h).get_json()["itens"]], ["4177000001A"])
        with self.app.app.app_context():
            self.assertEqual(self.app.get_db().execute("SELECT status FROM gspn_entradas WHERE so_nro='4199000001'").fetchone()[0], "Produto Entregue")
        self.assertEqual(n_exec(), ex0)                                                        # nenhuma consulta de OS a mais

    def test_custo_real(self):
        """Custo real: só acrescenta; custo já gravado não muda; em oficial os pedidos lidos ficam marcados para não reabrir."""
        c = self.c; hk = {"X-Coletor-Chave": c.post("/api/coletor/chave", headers=self.h).get_json()["chave"]}
        its = [{"codigo": "GH82-37134A", "pedido": "4177157927", "valor_unit": 1006.23, "quantidade": 1, "data_pedido": "2026-12-01", "confirmacao": "1378638079"}]
        lidos = [{"confirmacao": "1378638079", "pedido": "4177157927"}]
        self.assertEqual(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "custos", "itens": its}).status_code, 400)
        for _ in range(3):
            self.assertFalse(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "custos", "itens": its, "lidos": lidos}).get_json()["aceita"])
        self.assertEqual(c.post("/api/coletor/leitura", headers=hk, json={"consulta": "custos_lidos"}).get_json()["lidos"], [])     # sombra não marca
        self.assertEqual(c.post("/api/coletor/modo", headers=self.h, json={"modo": "oficial", "tipo": "custos"}).status_code, 200)
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "custos", "itens": its, "lidos": lidos}).get_json()["aceita"])
        self.assertEqual(c.post("/api/coletor/leitura", headers=hk, json={"consulta": "custos_lidos"}).get_json()["lidos"], ["1378638079"])
        its[0]["valor_unit"] = 5.0   # mesmo código e pedido com outro valor: o gravado não muda
        c.post("/api/coletor/leitura", headers=hk, json={"tipo": "custos", "itens": its, "lidos": lidos})
        with self.app.app.app_context():
            rows = self.app.get_db().execute("SELECT valor_unit, data_pedido FROM pecas_custo WHERE codigo='GH82-37134A' AND pedido='4177157927'").fetchall()
        self.assertEqual([(r[0], r[1]) for r in rows], [(1006.23, "2026-12-01")])
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "custos", "itens": [], "lidos": []}).get_json()["aceita"])   # nada novo é resposta válida

    def test_compatibilidade(self):
        c = self.c; hk = {"X-Coletor-Chave": c.post("/api/coletor/chave", headers=self.h).get_json()["chave"]}
        self.assertIn("peca", c.post("/api/coletor/leitura", headers=hk, json={"consulta": "compat_pendente"}).get_json())
        corpo = {"tipo": "compat", "codigo": "bn96-60364a", "modelos": [{"modelo_cod": "LS32H5000FGXZD", "modelo": "S32H5000FG"}],
                 "verificacoes": [{"modelo_cod": "LS32H5000FGXZD", "versao": "DD06", "compativel": True}, {"modelo_cod": "LS32H5000FGXZD", "versao": "XC07", "compativel": False}], "completa": True}
        self.assertEqual(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "compat", "codigo": "X"}).status_code, 400)
        for _ in range(3):
            self.assertFalse(c.post("/api/coletor/leitura", headers=hk, json=corpo).get_json()["aceita"])
        with self.app.app.app_context():
            import movimento; db = self.app.get_db(); movimento.garantir_compat(db)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM peca_compat").fetchone()[0], 0)
        self.assertEqual(c.post("/api/coletor/modo", headers=self.h, json={"modo": "oficial", "tipo": "compat"}).status_code, 200)
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json=corpo).get_json()["aceita"])
        with self.app.app.app_context():
            db = self.app.get_db()
            self.assertEqual([(r[0], r[1]) for r in db.execute("SELECT versao, compativel FROM peca_compat WHERE codigo='BN96-60364A' ORDER BY versao")], [("DD06", 1), ("XC07", 0)])
            self.assertEqual(db.execute("SELECT completa FROM peca_consulta WHERE codigo='BN96-60364A'").fetchone()[0], 1)
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "compat", "nada_pendente": True}).get_json()["aceita"])

    def test_ssam(self):
        c = self.c; hk = {"X-Coletor-Chave": c.post("/api/coletor/chave", headers=self.h).get_json()["chave"]}
        osl = [{"numero": str(188000 + i), "cliente": "Cliente %d" % i, "modelo": "SM-A1", "entrada": "2026-12-0%d" % (1 + i % 3), "status": "EXECUTE MANUTENÇÃO"} for i in range(6)]
        self.assertEqual(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "ssam", "os": osl}).status_code, 400)
        for _ in range(3):
            self.assertFalse(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "ssam", "os": osl, "total": 6, "linhas": 6}).get_json()["aceita"])
        self.assertIsNone(c.get("/api/ssam/balcao", headers=self.h).get_json()["ultima_leitura"])                       # sombra não gravou
        self.assertEqual(c.post("/api/coletor/modo", headers=self.h, json={"modo": "oficial", "tipo": "ssam"}).status_code, 200)
        self.assertFalse(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "ssam", "os": osl, "total": 9, "linhas": 6}).get_json()["aceita"])
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "ssam", "os": osl, "total": 6, "linhas": 6}).get_json()["aceita"])
        self.assertEqual(c.get("/api/ssam/balcao", headers=self.h).get_json()["ultima_leitura"]["total"], 6)
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "ssam", "os": osl[:4], "total": 4, "linhas": 4}).get_json()["aceita"])   # 2 OS fecharam no SSAM
        u = c.get("/api/ssam/balcao", headers=self.h).get_json()["ultima_leitura"]; self.assertEqual((u["total"], u["saidas"]), (4, 2))

    def test_selo_do_painel_recebe_a_ultima_leitura(self):
        """O painel mostra a todos 'GSPN lido às…': /api/chat/novas leva a última leitura de cada rotina."""
        r = self.c.get("/api/chat/novas", headers=self.h).get_json()
        self.assertIn("coletor", r)
        html = open(os.path.join(RAIZ, "operacional.html"), encoding="utf-8").read()
        self.assertIn("colSelo(r.coletor || [])", html); self.assertIn("function colSelo(L)", html)

    def test_pacote_da_extensao_esta_inteiro(self):
        """Regressão de 03/12: o manifesto foi publicado vazio. O pacote que o gerente baixa tem de abrir no Chrome."""
        import io, json, re, zipfile
        z = zipfile.ZipFile(io.BytesIO(self.c.get("/api/coletor/extensao", headers=self.h).data))
        nomes = set(z.namelist())
        self.assertEqual(nomes, {"manifest.json", "background.js", "coleta.js", "popup.html", "popup.js"})   # tudo na raiz do zip
        m = json.loads(z.read("manifest.json"))
        self.assertEqual(m["manifest_version"], 3); self.assertEqual(m["background"]["service_worker"], "background.js")
        bg = z.read("background.js").decode(); col = z.read("coleta.js").decode()
        self.assertEqual(re.search(r"VERSAO = '([\d.]+)'", bg).group(1), m["version"])
        for fn in re.findall(r"'(__abcsam\w+)'", bg):
            self.assertIn("window." + fn + " = async function", col)
        self.assertTrue(all(len(z.read(n)) > 100 for n in nomes))

    def test_leitura_no_gspn_simulado(self):
        """Roda o coleta.js de verdade num GSPN de mentira (mesma estrutura de frames) e confere o que ele devolve."""
        try:
            from playwright.sync_api import sync_playwright
        except Exception:
            self.skipTest("sem Playwright")
        js = open(os.path.join(RAIZ, "coletor_extensao", "coleta.js"), encoding="utf-8").read()
        import json as _j
        menu = "<table><tr><td onclick=\"parent.parent.abrir('/svctracking/lite/ServiceOrderListLite.jsp')\">SO</td><td onclick=\"parent.parent.abrir('/svctracking/monitor/SVCJobSummarybyStatus.jsp')\">Mon</td></tr></table>"
        lista = '<input name="status1" value=""><input name="req_date_to1"><input name="req_date_from1"><script>var jsonObj=null;function displaySearch(){var s=document.getElementsByName("status1")[0].value;setTimeout(function(){jsonObj={etSvcInfo:parent.DADOS[s]};},120);}</script>'
        monitor = '<table><tr><td>Total</td><td>0-1</td><td>31-60</td></tr><tr><td>3</td><td>2</td><td>1</td></tr><tr><td>Status</td><td>Motivo</td><td>Total</td></tr></table><script>function displaySearch(){}</script>'
        # GSPN de mentira com endereços de verdade; começa na tela de Estoque (que também tem displaySearch) e a tela
        # pedida demora 1,5 s para chegar — foi assim que a primeira leitura real falhou em 03/12
        estoque = '<p>Estoque</p><script>function displaySearch(){} function gridDraw(){}</script>'
        pagina = """<html><body><iframe id="f0" src="/menuwrap"></iframe><iframe id="f1" src="/invmgnt/inv/StockOverview.jsp"></iframe><script>
        window.DADOS = { '': [{service_order_no:'41001',asc_job_no:'186.359',request_date:'11.28.2026',model:'SM-A556',serial_no:'R1',customer_name:' Ana ',status_desc:'Pendente',reason_desc:'Peça',anticipated_date:'00.00.0000',wty_type:'Em garantia',service_type_desc:'CI'}],
          ST010: [{service_order_no:'41002',request_date:'12.01.2026',status_desc:'Técnico designado',customer_name:'Bia'}], ST015: [],
          ST025: [{service_order_no:'41001',request_date:'11.28.2026',status_desc:'Pendente',customer_name:'Ana'}], ST030: [{service_order_no:'41003',status_desc:'Produto Entregue'}],
          ST035: [{service_order_no:'41004',request_date:'12.02.2026',status_desc:'Reparo Completo',customer_name:'Caio'}] };
        window.cliques = [];
        window.abrir = function (c) { window.cliques.push(c); document.getElementById('f1').src = c; };
        </script></body></html>"""
        import time as _t
        paginas = {"/gspn/operate.do": pagina, "/menuwrap": '<iframe id="m" src="/menu"></iframe>', "/menu": menu,
                   "/invmgnt/inv/StockOverview.jsp": estoque, "/svctracking/lite/ServiceOrderListLite.jsp": lista, "/svctracking/monitor/SVCJobSummarybyStatus.jsp": monitor}
        def serve(route):
            caminho = route.request.url.split("gspn.test", 1)[1].split("?")[0]
            if "svctracking" in caminho: _t.sleep(1.5)
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body="<html><body>" + paginas.get(caminho, "") + "</body></html>")
        with sync_playwright() as p:
            br = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
            pg = br.new_page(); pg.route("**/*", serve); pg.goto("https://gspn.test/gspn/operate.do"); pg.wait_for_timeout(800)
            pg.add_script_tag(content=js)
            r = pg.evaluate("() => window.__abcsamColetar({esperaMenu: 300, esperaBusca: 3000, pausa: 50})")
            salvou = pg.evaluate("() => window.cliques")
            br.close()
        self.assertNotIn("erro", r, r)
        nums = sorted(o["so_nro"] for o in r["os"])
        self.assertEqual(nums, ["41001", "41002", "41004"])                      # sem repetir a 41001 e sem a entregue
        o1 = next(o for o in r["os"] if o["so_nro"] == "41001")
        self.assertEqual(o1["criado"], "2026-11-28"); self.assertIsNone(o1["app_data"]); self.assertEqual(o1["cliente"], "Ana"); self.assertEqual(o1["garantia"], "Em garantia")
        self.assertEqual(r["total_monitor"], 3)
        self.assertEqual(len(salvou), 2)                                         # só abriu as duas telas de consulta, nada mais


if __name__ == "__main__":
    unittest.main()


class ColetorCasos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, _ = carregar_app()
        c = cls.c = cls.app.app.test_client()
        cls.h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"}).get_json()["token"]}

    def test_pecas_trocadas_sombra_e_oficial(self):
        c = self.c; hk = {"X-Coletor-Chave": c.post("/api/coletor/chave", headers=self.h).get_json()["chave"]}
        itens = [{"so_nro": "4170000001", "modelo": "SM-A546E", "peca_codigo": "GH81-27147A", "peca_desc": "A/S-TAPE", "quantidade": 1, "concluida_em": "2026-02-12"},
                 {"so_nro": "4170000001", "modelo": "SM-A546E", "peca_codigo": "GH82-37134A", "peca_desc": "SVC PBA", "quantidade": 1, "concluida_em": "2026-02-12"}]
        corpo = {"tipo": "casos", "itens": itens, "lidos": ["4170000001"], "diag": {"abrir": ["TD:goDetail('4170000001')"]}}
        r = c.post("/api/coletor/leitura", headers=hk, json=corpo).get_json()
        self.assertTrue(r["ok"]); self.assertFalse(r["aceita"])                                    # sombra: não grava
        with self.app.app.app_context():
            db = self.app.get_db()
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='reparo_casos'").fetchone()[0] and db.execute("SELECT COUNT(*) FROM reparo_casos").fetchone()[0], 0)
            self.assertIn("goDetail", db.execute("SELECT valor FROM gspn_meta WHERE chave='casos_diag'").fetchone()["valor"])
        self.assertEqual(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "casos", "consulta": "casos_lidos"}).get_json()["lidos"], [])   # sombra não marca como lida
        self.assertEqual(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "casos", "itens": "x", "lidos": []}).status_code, 400)
        self.app.get_db  # modo oficial grava (a troca de modo exige leituras conferidas; força direto no banco só neste teste)
        with self.app.app.app_context():
            db = self.app.get_db()
            db.execute("INSERT OR REPLACE INTO gspn_meta (chave, valor, atualizado_em) VALUES ('coletor_modo_casos','oficial',datetime('now'))"); db.commit()
        self.assertTrue(c.post("/api/coletor/leitura", headers=hk, json=corpo).get_json()["aceita"])
        with self.app.app.app_context():
            n = self.app.get_db().execute("SELECT COUNT(*) FROM reparo_casos WHERE so_nro='4170000001'").fetchone()[0]
        self.assertEqual(n, 2)
        self.assertEqual(c.post("/api/coletor/leitura", headers=hk, json={"tipo": "casos", "consulta": "casos_lidos"}).get_json()["lidos"], ["4170000001"])
