import sqlite3, unittest
import assistente

def banco():
    db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE gspn_os (so_nro TEXT, cliente TEXT, modelo TEXT, status TEXT, app_data TEXT, ativa INTEGER, area_auto TEXT, motivo TEXT, criado TEXT, tipo_servico TEXT);
    CREATE TABLE tarefas (titulo TEXT, status TEXT, data_vencimento TEXT, responsavel_id INTEGER);
    CREATE TABLE pecas (data_entrada TEXT);
    CREATE TABLE ssam_os (aberta INTEGER, situacao TEXT, entrada TEXT, primeira_leitura TEXT);
    INSERT INTO gspn_os (so_nro,cliente,modelo,status,app_data,ativa,area_auto) VALUES ('1','A','M1','Pendente','2026-12-02',1,NULL),('2','B','M2','Pendente','2026-11-20',1,'pecas_chegada'),('3','C','M3','Pendente','2026-11-10',0,'pecas_chegada');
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


class TestConsultas(unittest.TestCase):
    def test_os_pelo_numero(self):
        db = banco(); db.execute("INSERT INTO gspn_os (so_nro,cliente,modelo,status,app_data,ativa,area_auto) VALUES ('4170000001','Maria','SM-A1','Pendente','2026-12-05',1,'mx')"); db.commit()
        x = assistente.responder(db, "o que tem na OS 4170000001?", "admin", 1, "2026-12-02", "2026-12-02", "No GSPN")
        self.assertIn("Maria", x["resposta"]); self.assertIn("MX", x["resposta"])
    def test_os_inexistente(self):
        self.assertIn("Não achei", r("status da OS 9999999999")["resposta"])
    def test_quantas_por_fila(self):
        db = banco(); db.execute("INSERT INTO gspn_os (so_nro,cliente,modelo,status,app_data,ativa,area_auto) VALUES ('7','Z','SM-B','Pendente','2026-11-01',1,'mx')"); db.commit()
        x = assistente.responder(db, "quantas OS tem no MX?", "admin", 1, "2026-12-02", "2026-12-02", "No GSPN")
        self.assertIn("1 OS ativas, 1 com atendimento vencido", x["resposta"])
    def test_fila_negada_a_perfil_sem_acesso(self):
        self.assertFalse(r("quantas OS no MX", perfil="outro")["ok"])
