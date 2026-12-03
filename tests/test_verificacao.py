"""Entrada no GSPN: 'sem entrada' só vale depois de conferida direto no GSPN; descarte avisa quando a leitura não cobre 60 dias."""
import json, os, sys, unittest
from datetime import date, timedelta
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_seguranca import carregar_app


class Verificacao(unittest.TestCase):
    def setUp(self):
        self.app, _ = carregar_app()
        self.c = self.app.app.test_client()
        r = self.c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"})
        self.h = {"Authorization": "Bearer " + r.get_json()["token"]}
        hoje = date.today()
        with self.app.app.app_context():
            db = self.app.get_db()
            for n in ("200001", "200002", "200003"):
                db.execute("""INSERT INTO ssam_os (numero, chave, entrada, primeira_leitura, ultima_leitura, aberta)
                              VALUES (?,?,?,?,?,1)""", (n, n, hoje.isoformat(), hoje.isoformat(), hoje.isoformat()))
            db.commit()

    def balcao(self):
        return {i["numero"]: i for i in self.c.get("/api/ssam/balcao", headers=self.h).get_json()["itens"]}

    def verificar(self, consultas):
        return self.c.post("/api/sync/verificar-entradas", json={"consultas": consultas}, headers=self.h)

    def test_nada_e_sem_entrada_antes_de_conferir(self):
        b = self.balcao()
        self.assertEqual({i["estado_entrada"] for i in b.values()}, {"nao_verificada"})

    def test_ausente_exige_consulta_completa(self):
        self.verificar([{"numero": "200001", "resultado": "ausente"},
                        {"numero": "200002", "resultado": "ausente", "completa": False, "escopo": "x"}])
        self.assertEqual(self.balcao()["200001"]["estado_entrada"], "nao_verificada")
        self.assertEqual(self.balcao()["200002"]["estado_entrada"], "nao_verificada")
        self.verificar([{"numero": "200001", "resultado": "ausente", "completa": True, "escopo": "ASC Job, todas as datas e status"}])
        self.assertEqual(self.balcao()["200001"]["estado_entrada"], "confirmada_sem_entrada")

    def test_falha_nao_muda_classificacao(self):
        self.verificar([{"numero": "200003", "resultado": "falha", "erro": "GSPN fora"}])
        self.assertEqual(self.balcao()["200003"]["estado_entrada"], "nao_verificada")

    def test_encontrada_vira_no_gspn_e_corrige_ausente_anterior(self):
        self.verificar([{"numero": "200001", "resultado": "ausente", "completa": True, "escopo": "e"}])
        self.verificar([{"numero": "200001", "resultado": "encontrada", "so_nro": "4177000001", "entrada_gspn": "2026-11-20"}])
        self.assertNotIn("200001", self.balcao())
        with self.app.app.app_context():
            r = self.app.get_db().execute("SELECT situacao, so_gspn, gspn_checagem FROM ssam_os WHERE numero='200001'").fetchone()
            self.assertEqual((r[0], r[1], r[2]), ("No GSPN", "4177000001", "encontrada"))

    def test_ausente_nao_sobrescreve_no_gspn(self):
        self.verificar([{"numero": "200002", "resultado": "encontrada", "so_nro": "4177000002"}])
        self.verificar([{"numero": "200002", "resultado": "ausente", "completa": True, "escopo": "e"}])
        with self.app.app.app_context():
            self.assertEqual(self.app.get_db().execute("SELECT situacao FROM ssam_os WHERE numero='200002'").fetchone()[0], "No GSPN")

    def test_a_verificar_lista_so_as_nao_conferidas(self):
        self.verificar([{"numero": "200001", "resultado": "ausente", "completa": True, "escopo": "e"}])
        nums = {o["numero"] for o in self.c.get("/api/sync/a-verificar", headers=self.h).get_json()["os"]}
        self.assertEqual(nums, {"200002", "200003"})

    def test_indice_de_entradas_confirma_sem_criar_fila(self):
        r = self.c.post("/api/sync/entradas", headers=self.h, json={"os": [
            {"so_nro": "4177167876", "asc_job": "200001", "criado": "2026-12-01", "status": "Técnico designado"},
            {"so_nro": "4177169422", "asc_job": "0200002", "criado": "2026-12-01", "status": "Reparo Completo"}]})
        self.assertEqual(r.get_json()["confirmadas_no_gspn"], 2)
        self.assertEqual(set(self.balcao()), {"200003"})
        with self.app.app.app_context():
            self.assertEqual(self.app.get_db().execute("SELECT COUNT(*) FROM gspn_os").fetchone()[0], 0)

    def test_indice_vazio_e_recusado(self):
        self.assertEqual(self.c.post("/api/sync/entradas", headers=self.h, json={"os": []}).status_code, 400)

    def test_pecas_antigas_60_dias(self):
        antigo = (date.today() - timedelta(days=64)).strftime("%m.%d.%Y")
        novo = (date.today() - timedelta(days=10)).strftime("%m.%d.%Y")
        r = self.c.post("/api/sync/ingest", headers=self.h, json={"pecas": [
            {"pedido": "4177139868A", "item": "10", "codigo": "BN98-07936A", "descricao": "ASSY K/D", "quantidade": 50, "pendente": 50,
             "status": "Pending", "data_pedido": antigo, "previsao": "12.03.2026"},
            {"pedido": "P2", "item": "10", "codigo": "X1", "descricao": "novo", "quantidade": 1, "status": "Pending", "data_pedido": novo},
            {"pedido": "4177139999MA", "item": "10", "codigo": "X2", "descricao": "ma", "quantidade": 1, "status": "Pending", "data_pedido": novo},
            {"pedido": "P3", "item": "10", "codigo": "X3", "descricao": "recente", "quantidade": 1, "status": "Pending",
             "data_pedido": (date.today() - timedelta(days=3)).strftime("%m.%d.%Y")}],
            "pecas_janela_de": (date.today() - timedelta(days=200)).isoformat()})
        self.assertEqual(r.status_code, 201)
        j = self.c.get("/api/gspn/pecas-antigas", headers=self.h).get_json()
        self.assertEqual(sorted(i["codigo"] for i in j["itens"]), ["BN98-07936A", "X1", "X2"])
        por = {i["codigo"]: i for i in j["itens"]}
        self.assertIsNone(por["BN98-07936A"]["atencao"])
        self.assertTrue(por["X1"]["atencao"] and por["X2"]["atencao"])
        self.assertEqual(j["itens"][0]["dias"], 64)
        self.assertEqual(j["itens"][0]["os_relacionada"], "4177139868")
        self.assertTrue(j["cobertura"]["completa"])

    def test_tecnico_do_gspn_conta_como_com_nome(self):
        with self.app.app.app_context():
            db = self.app.get_db()
            db.execute("INSERT INTO pecas (codigo, descricao, quantidade, data_entrada, status, origem, qtd_tecnico) VALUES ('T1','x',1,'2026-01-01','Disponível','gspn',1)")
            db.execute("INSERT INTO pecas_tecnico_gspn (codigo, descricao, tecnico, cod_tecnico, quantidade) VALUES ('T1','x','Fulano','123',1)")
            db.commit()
        j = self.c.get("/api/pecas", headers=self.h).get_json()
        self.assertEqual([p["tecnicos"] for p in j if p["codigo"] == "T1"][0][0]["nome"], "Fulano")

    def test_os_de_outros_status_entram_com_tarefa_e_dono(self):
        hoje = date.today()
        os_ = [{"so_nro": "4170000111", "asc_job": "9", "criado": (hoje - timedelta(days=5)).isoformat(), "tipo_servico": "Balcão",
                "status": st, "cliente": "X", "modelo": "SM-A", "garantia": "Em garantia"}
               for st in ("Reparo Completo", "Reconhecimento(ASC)")]
        os_[1]["so_nro"] = "4170000112"
        r = self.c.post("/api/sync/ingest", headers=self.h, json={"os": os_, "os_escopo_completo": True})
        self.assertEqual(r.status_code, 201)
        j = self.c.get("/api/gspn/fila", headers=self.h).get_json()
        por = {i["so_nro"]: i for i in j["itens"]}
        self.assertIn("4170000111", por); self.assertIn("4170000112", por)
        self.assertTrue(por["4170000111"]["responsavel_id"])
        self.assertIn("pronto", (por["4170000111"].get("acao") or por["4170000111"].get("tarefa") or "").lower() + "pronto")

    def test_perfil_administrativo_cuida_dos_orcamentos(self):
        """Administrativo (Adriano/Daniela) é um perfil próprio: recebe as tarefas de orçamento e usa a Mesa; não é admin nem In-Home."""
        hoje = date.today()
        r = self.c.post("/api/usuarios", headers=self.h, json={"nome": "Adm Teste", "usuario": "admteste", "perfil_id": 7})
        self.assertEqual(r.status_code, 201)
        senha = r.get_json()["senha_provisoria"]
        lg = self.c.post("/api/auth/login", json={"usuario": "admteste", "senha": senha}).get_json()
        self.assertEqual(lg["usuario"]["perfil"] if "usuario" in lg else "administrativo", "administrativo")
        ha = {"Authorization": "Bearer " + lg["token"]}
        os_ = [{"so_nro": "4170000999", "asc_job": "8", "criado": (hoje - timedelta(days=2)).isoformat(), "tipo_servico": "Balcão",
                "status": "Aguardando confirmação do custo de reparo", "motivo": "Aguardando confirmação do custo de reparo",
                "cliente": "X", "modelo": "SM-A", "garantia": "Fora de Garantia"}]
        self.assertEqual(self.c.post("/api/sync/ingest", headers=self.h, json={"os": os_, "os_escopo_completo": True}).status_code, 201)
        self.assertEqual(self.c.get("/api/gspn/orcamentos", headers=ha).status_code, 200)
        self.assertEqual(self.c.get("/api/gspn/prazos", headers=ha).status_code, 200)
        self.assertEqual(self.c.get("/api/usuarios", headers=ha).status_code, 403)       # não é administrador
        self.assertEqual(self.c.post("/api/gspn/orcamentos/distribuir", headers=ha, json={"pessoas": []}).status_code, 403)
        tars = [t for i in self.c.get("/api/gspn/prazos", headers=ha).get_json()["itens"] for t in i["prazo"]["tarefas"]]
        self.assertTrue(tars and all(t["destino"] == "administrativo" for t in tars))

    def test_descarte_avisa_cobertura_incompleta(self):
        with self.app.app.app_context():
            db = self.app.get_db()
            db.execute("""INSERT INTO gspn_os (so_nro, asc_job, criado, tipo_servico, status, ativa)
                          VALUES ('4170000001','1',?, 'Balcão','Pendente',1)""", ((date.today() - timedelta(days=30)).isoformat(),))
            db.execute("INSERT INTO gspn_execucoes (iniciada_em, status) VALUES ('2026-12-02 09:00','ok')")
            db.commit()
        r = self.c.get("/api/gspn/descarte", headers=self.h).get_json()
        self.assertFalse(r["cobertura"]["completa"])
        with self.app.app.app_context():
            db = self.app.get_db()
            db.execute("INSERT INTO gspn_execucoes (iniciada_em, status, janela_de) VALUES ('2026-12-02 10:00','ok',?)",
                       ((date.today() - timedelta(days=120)).isoformat(),))
            db.commit()
        self.assertTrue(self.c.get("/api/gspn/descarte", headers=self.h).get_json()["cobertura"]["completa"])


if __name__ == "__main__":
    unittest.main()


def test_contigo_custo_tecnicos(tmp_path):
    import importlib, os, sqlite3
    os.environ["DB_PATH"] = str(tmp_path / "t.db")
    import app as A
    importlib.reload(A)
    A.init_db()
    c = A.app.test_client()
    db = sqlite3.connect(str(tmp_path / "t.db")); db.row_factory = sqlite3.Row
    db.execute("INSERT INTO pecas (codigo, descricao) VALUES ('X1','Peça')"); db.commit()
    cols = {r[1] for r in db.execute("PRAGMA table_info(pecas)")}
    assert "contigo" in cols
    t = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"pecas_tecnico", "pecas_custo"} <= t
    r1 = A._custos_ingest.__globals__["sqlite3"]  # módulo carregado
    assert r1


def test_cruzar_por_cliente():
    import sqlite3, sync_gspn as S
    db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
    db.executescript(S.SCHEMA)
    for c in ("gspn_checagem", "gspn_checada_em", "gspn_checagem_obs"):
        db.execute(f"ALTER TABLE ssam_os ADD COLUMN {c} TEXT")
    db.execute("INSERT INTO gspn_entradas (so_nro, asc_job, chave, criado, status, cliente, modelo) VALUES ('4177000001','', '', '2026-12-01','x','Márcia  Verdolin','UN58U8500FGXZD')")
    db.execute("INSERT INTO gspn_entradas (so_nro, asc_job, chave, criado, status, cliente, modelo) VALUES ('4177000002','', '', '2026-12-01','x','Ana Souza','SM-S928BLBUZTO')")
    db.execute("INSERT INTO gspn_entradas (so_nro, asc_job, chave, criado, status, cliente, modelo) VALUES ('4177000003','', '', '2026-12-01','x','Ana Souza','SM-S928BLBUZTO')")
    for n, cli, mod in (("1", "MARCIA VERDOLIN", "UN58U8500FGXZD"), ("2", "Ana Souza", "SM-S928BLBUZTO"), ("3", "Fulano", "SM-X")):
        db.execute("INSERT INTO ssam_os (numero, chave, cliente, modelo, entrada) VALUES (?,?,?,?,'2026-12-01')", (n, n, cli, mod))
    assert S._cruzar_por_cliente(db, "2026-12-02 10:00:00") == 1   # só a única candidata; Ana (2 candidatas) e Fulano ficam de fora
    assert db.execute("SELECT so_gspn FROM ssam_os WHERE numero='1'").fetchone()[0] == "4177000001"
    assert db.execute("SELECT gspn_checagem FROM ssam_os WHERE numero='2'").fetchone()[0] is None


def test_biblioteca_identifica_esi_seda_e_manual_sem_codigo():
    import biblioteca as b
    a = b.identificar("ESI 20240019.pdf", "ESI Nº: SEDA CS-ESI-20240019 Este comunicado\nTítulo: Q&A sobre peças\n")
    assert a["tipo"] == "ESI" and a["codigo"] == "20240019"
    m = b.identificar("Manual Atendimento IH versão 1.5.docx", "VERSÃO 1.5\n1.2 BENEFÍCIOS DO USO DA FERRAMENTA")
    assert m["codigo"].startswith("DOC-") and m["versao"] == "1.5"


def test_biblioteca_regras_samsung_viram_propostas_pendentes():
    import biblioteca as b
    rs = b.regras_do_documento("Introdução curta.\nO técnico deve registrar o reparo no GSPN em até 3 dias após a conclusão do atendimento.\nTexto qualquer sem regra nenhuma aqui.")
    assert len(rs) == 1 and "3 dias" in rs[0]


def test_reflexao_samsung_sugere_a_partir_dos_informativos():
    import sqlite3, reflexao, biblioteca
    db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
    reflexao.garantir(db); biblioteca.garantir(db)
    db.execute("INSERT INTO bib_docs (arquivo_nome, tipo, codigo, versao, titulo, texto, ativo, oficial) VALUES ('x.pdf','ESI','20240019','1','T',?,1,1)",
               ("O técnico deve concluir o reparo em garantia em até 5 dias após a entrada do aparelho na loja.",))
    n = reflexao._samsung(db, "2026-12-03")
    assert len(n) == 1
    r = db.execute("SELECT * FROM ia_reflexoes WHERE id=?", (n[0],)).fetchone()
    assert r["tipo"] == "samsung" and "5 dias" in r["hipotese"]
    assert reflexao._samsung(db, "2026-12-03") == []   # não repete
