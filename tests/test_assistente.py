import sqlite3, unittest
import assistente

def banco():
    db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE gspn_os (so_nro TEXT, cliente TEXT, modelo TEXT, status TEXT, app_data TEXT, ativa INTEGER, area_auto TEXT);
    CREATE TABLE tarefas (titulo TEXT, status TEXT, data_vencimento TEXT, responsavel_id INTEGER);
    CREATE TABLE pecas (data_entrada TEXT);
    CREATE TABLE ssam_os (aberta INTEGER, situacao TEXT, entrada TEXT, primeira_leitura TEXT);
    INSERT INTO gspn_os VALUES ('1','A','M1','Pendente','2026-12-02',1,NULL),('2','B','M2','Pendente','2026-11-20',1,'pecas_chegada'),('3','C','M3','Pendente','2026-11-10',0,'pecas_chegada');
    INSERT INTO tarefas VALUES ('t1','Pendente','2026-11-30',1),('t2','Pendente','2026-11-30',2);
    """)
    return db

def r(texto, perfil="admin", uid=1):
    return assistente.responder(banco(), texto, perfil, uid, "2026-12-02", "2026-12-02", "No GSPN")

class TestAssistente(unittest.TestCase):
    def test_vencem_hoje(self):
        x = r("Quais OS vencem hoje?"); self.assertTrue(x["ok"]); self.assertIn("1 OS", x["resposta"])
    def test_vencidas_ignora_inativas(self):
        self.assertIn("1 OS", r("quantas OS estão com prazo vencido?")["resposta"])
    def test_aguardando_peca(self):
        self.assertIn("1 OS", r("quantas os aguardando peça")["resposta"])
    def test_tarefas_so_as_proprias(self):
        self.assertIn("1 tarefa", r("tarefas atrasadas", perfil="balcao", uid=2)["resposta"])
        self.assertIn("2 tarefa", r("tarefas atrasadas", perfil="admin")["resposta"])
    def test_financeiro_negado_a_nao_admin(self):
        x = r("qual o faturamento?", perfil="balcao"); self.assertFalse(x["ok"])
    def test_balcao_negado_a_outros(self):
        self.assertFalse(r("balcão sem gspn", perfil="mx")["ok"])
    def test_nao_entendeu(self):
        x = r("qual a cor do céu"); self.assertFalse(x["ok"]); self.assertIn("Ainda não entendi", x["resposta"])

class TestPalavraAmbigua(unittest.TestCase):
    def test_receita_de_bolo_nao_e_financeiro(self):
        x = r("receita de bolo"); self.assertIn("Ainda não entendi", x["resposta"])
