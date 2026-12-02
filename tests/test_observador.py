import sqlite3, unittest
import observador

def banco():
    db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE gspn_os (so_nro TEXT, cliente TEXT, modelo TEXT, status TEXT, app_data TEXT, ativa INTEGER, area_auto TEXT);
    CREATE TABLE tarefas (titulo TEXT, status TEXT, data_vencimento TEXT, responsavel_id INTEGER);
    CREATE TABLE usuarios (id INTEGER, nome TEXT);
    CREATE TABLE pecas (data_entrada TEXT, status TEXT);
    CREATE TABLE ssam_os (aberta INTEGER, situacao TEXT, entrada TEXT, primeira_leitura TEXT, gspn_checagem TEXT);
    CREATE TABLE gspn_execucoes (id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT, concluida_em TEXT, mensagem TEXT);
    INSERT INTO usuarios VALUES (2,'Ana');
    """)
    return db

def obs(db, perfil="admin", uid=1):
    return observador.observar(db, perfil, uid, "2026-12-02", "2026-12-02", "No GSPN", "o.area_auto")

class TestObservador(unittest.TestCase):
    def test_nada_urgente(self):
        x = obs(banco()); self.assertEqual(x[0]["titulo"], "Nada urgente agora")
    def test_fila_com_mais_atraso_e_sugestao(self):
        db = banco()
        for i in range(6): db.execute("INSERT INTO gspn_os VALUES (?,?,?,?,?,1,'mx')", (str(i), "c", "m", "P", "2026-11-20"))
        x = obs(db); self.assertIn("MX", x[0]["titulo"]); self.assertIn("6 OS", x[0]["detalhe"]); self.assertTrue(x[0]["sugestao"])
    def test_falha_do_gspn_e_alta_e_so_admin(self):
        db = banco(); db.execute("INSERT INTO gspn_execucoes (status,concluida_em,mensagem) VALUES ('falha','2026-12-02 09:41','sem GSPN')")
        self.assertEqual(obs(db)[0]["nivel"], "alta")
        self.assertNotIn("GSPN falhou", " ".join(o["titulo"] for o in obs(db, "mx")))
    def test_tarefas_so_as_proprias(self):
        db = banco(); db.execute("INSERT INTO tarefas VALUES ('t','Pendente','2026-11-30',2)")
        self.assertIn("1 tarefa", obs(db, "balcao", 2)[0]["titulo"])
        self.assertEqual(obs(db, "balcao", 3)[0]["titulo"], "Nada urgente agora")
        self.assertIn("Ana", [o for o in obs(db) if "tarefa" in o["titulo"]][0]["detalhe"])
    def test_balcao_perto_de_sair_da_lista(self):
        db = banco(); db.execute("INSERT INTO ssam_os VALUES (1,'Aberta','2026-11-07',NULL,'ausente')")
        x = obs(db, "balcao"); self.assertEqual(x[0]["nivel"], "alta"); self.assertIn("20 e 30", x[0]["detalhe"])
    def test_perfil_sem_acesso_a_os_nao_ve_filas(self):
        db = banco()
        for i in range(6): db.execute("INSERT INTO gspn_os VALUES (?,?,?,?,?,1,'mx')", (str(i), "c", "m", "P", "2026-11-20"))
        self.assertEqual(obs(db, "outro")[0]["titulo"], "Nada urgente agora")


class TestObservadorV3(unittest.TestCase):
    def test_devolucao_vencida_e_a_vencer(self):
        db = banco(); db.execute("ALTER TABLE pecas ADD COLUMN prazo_devolucao TEXT")
        db.execute("INSERT INTO pecas (data_entrada,status,prazo_devolucao) VALUES ('2026-11-01','disponivel','2026-11-30')")
        db.execute("INSERT INTO pecas (data_entrada,status,prazo_devolucao) VALUES ('2026-11-01','disponivel','2026-12-05')")
        db.execute("INSERT INTO pecas (data_entrada,status,prazo_devolucao) VALUES ('2026-11-01','devolvida','2026-11-01')")
        t = [o for o in obs(db) if "devolução" in o["titulo"]]
        self.assertEqual(len(t), 2); self.assertEqual(t[0]["nivel"], "alta"); self.assertIn("1 peça", t[0]["titulo"])
    def test_devolucao_so_para_admin_e_estoque(self):
        db = banco(); db.execute("ALTER TABLE pecas ADD COLUMN prazo_devolucao TEXT")
        db.execute("INSERT INTO pecas (data_entrada,status,prazo_devolucao) VALUES ('2026-11-01','disponivel','2026-11-30')")
        self.assertFalse([o for o in obs(db, "mx") if "devolução" in o["titulo"]])
        self.assertTrue([o for o in obs(db, "estoque") if "devolução" in o["titulo"]])
    def test_tarefa_urgente_atrasada_e_alta(self):
        db = banco(); db.execute("ALTER TABLE tarefas ADD COLUMN prioridade TEXT")
        db.execute("INSERT INTO tarefas (titulo,status,data_vencimento,responsavel_id,prioridade) VALUES ('t','Pendente','2026-11-30',2,'Urgente')")
        db.execute("INSERT INTO tarefas (titulo,status,data_vencimento,responsavel_id,prioridade) VALUES ('t2','Pendente','2026-11-30',2,'Normal')")
        u = [o for o in obs(db) if "urgente" in o["titulo"]]
        self.assertEqual(len(u), 1); self.assertEqual(u[0]["nivel"], "alta"); self.assertIn("1 tarefa", u[0]["titulo"])


class TestResumo(unittest.TestCase):
    def test_reconhece_pedidos(self):
        for t in ("Resumo do dia", "o que devo fazer hoje?", "Por onde começo?", "o que é urgente"):
            self.assertTrue(observador.pede_resumo(t), t)
        self.assertFalse(observador.pede_resumo("quantas OS vencem hoje?"))
    def test_resumo_em_ordem_e_limitado(self):
        db = banco()
        for i in range(6): db.execute("INSERT INTO gspn_os VALUES (?,?,?,?,?,1,'mx')", (str(i), "c", "m", "P", "2026-11-20"))
        db.execute("INSERT INTO tarefas VALUES ('t','Pendente','2026-11-30',2)")
        r = observador.resumo_do_dia(obs(db))
        self.assertTrue(r["ok"]); self.assertTrue(r["linhas"][0].startswith("1. ")); self.assertIn("MX", r["linhas"][0])
        self.assertLessEqual(len(r["linhas"]), 5)
    def test_sem_nada_urgente(self):
        r = observador.resumo_do_dia(obs(banco())); self.assertEqual(r["linhas"], []); self.assertIn("Nada urgente", r["resposta"])
