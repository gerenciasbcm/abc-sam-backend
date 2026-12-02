import sqlite3, unittest
import busca

def banco():
    db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE gspn_os (so_nro TEXT, cliente TEXT, modelo TEXT, status TEXT, app_data TEXT, ativa INTEGER, area_auto TEXT);
    CREATE TABLE ssam_os (numero TEXT, cliente TEXT, modelo TEXT, situacao TEXT, entrada TEXT, aberta INTEGER);
    INSERT INTO gspn_os VALUES ('4170001','Maria Souza','SM-A15','Pendente','2026-12-05',1,'mx'),('4170002','João','QN55','Pendente',NULL,0,'dtv');
    INSERT INTO ssam_os VALUES ('188001','Maria Souza','SM-A15','A fazer','2026-12-01',1);
    """)
    return db

class TestBusca(unittest.TestCase):
    def test_acha_por_cliente_nos_dois_sistemas(self):
        r = busca.buscar(banco(), "maria", "admin", "o.area_auto")
        self.assertEqual(sorted(x["origem"] for x in r), ["GSPN", "SSAM"])
    def test_ignora_os_inativa(self):
        self.assertEqual(busca.buscar(banco(), "QN55", "admin", "o.area_auto"), [])
    def test_ssam_so_para_admin_e_balcao(self):
        r = busca.buscar(banco(), "maria", "mx", "o.area_auto")
        self.assertEqual([x["origem"] for x in r], ["GSPN"])
    def test_perfil_sem_acesso_nao_ve_nada(self):
        self.assertEqual(busca.buscar(banco(), "maria", "outro", "o.area_auto"), [])
    def test_texto_curto_nao_busca(self):
        self.assertEqual(busca.buscar(banco(), "ma", "admin", "o.area_auto"), [])
    def test_curingas_nao_viram_busca_total(self):
        self.assertEqual(busca.buscar(banco(), "%%%", "admin", "o.area_auto"), [])
