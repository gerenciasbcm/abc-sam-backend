"""Testes das regras de prazo (LP/EXLTP/OW), troca e cruzamento SSAM x GSPN.
Rodar: python3 -m unittest discover -s tests"""
import os, sys, tempfile, unittest
from datetime import date

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(), "t.db"))
sys.path.insert(0, RAIZ)
import sync_gspn  # noqa: E402

HOJE = date(2026, 12, 10)


def os_(dias_atras, garantia="LP", tipo="Balcão", **kw):
    """OS aberta há N dias; dia 1 = dia da abertura."""
    d = date.fromordinal(HOJE.toordinal() - dias_atras)
    r = {"so_nro": "421000000001", "criado": d.isoformat(), "garantia": garantia,
         "tipo_servico": tipo, "motivo": "", "setor": "balcao"}
    r.update(kw)
    return r


class PrazosLP(unittest.TestCase):
    def prio(self, dias, tipo="Balcão"):
        return sync_gspn._prazos(os_(dias, "LP", tipo), {}, HOJE)

    def test_balcao_dia1_normal(self):
        r = self.prio(0)
        self.assertEqual((r["dia"], r["prio"]), (1, "normal"))

    def test_balcao_dia2_urgente(self):
        r = self.prio(1)
        self.assertEqual((r["dia"], r["prio"]), (2, "urgente"))

    def test_balcao_dia3_limite_maximo(self):
        r = self.prio(2)
        self.assertEqual((r["dia"], r["prio"]), (3, "maxima"))

    def test_balcao_dia4_ja_e_exltp(self):
        r = self.prio(3)
        self.assertEqual((r["dia"], r["prio"]), (4, "exltp"))
        self.assertIn("1 dia(s) além do limite de 3", r["fase"])

    def test_inhome_limite_e_de_7_dias(self):
        self.assertEqual(self.prio(5, "Em Domicílio")["prio"], "normal")   # dia 6
        self.assertEqual(self.prio(6, "Em Domicílio")["prio"], "maxima")   # dia 7
        self.assertEqual(self.prio(7, "Em Domicílio")["prio"], "exltp")    # dia 8

    def test_alertas_so_quando_urgente_ou_pior(self):
        self.assertEqual(self.prio(0)["alertas"], [])
        self.assertTrue(self.prio(1)["alertas"])
        self.assertTrue(self.prio(10)["alertas"])


class TrocaEOutrosCasos(unittest.TestCase):
    def test_troca_nunca_conta_como_exltp_nem_ow(self):
        for g in ("LP", "OW"):
            r = sync_gspn._prazos(os_(30, g, "Return Handling"), {}, HOJE)
            self.assertEqual(r.get("etapa"), "troca")
            self.assertIsNone(r["prio"])
            self.assertEqual(r["alertas"], [])
            self.assertEqual(r["tarefas"], [])

    def test_tipo_de_garantia_ausente_vai_para_conferir(self):
        r = sync_gspn._prazos(os_(5, None), {}, HOJE)
        self.assertTrue(r["conferir"])
        self.assertIsNone(r["prio"])

    def test_sem_data_de_abertura_nao_inventa_prazo(self):
        r = sync_gspn._prazos(os_(5, "LP", criado=None), {}, HOJE)
        self.assertIsNone(r["dia"])
        self.assertTrue(r["conferir"])

    def test_ow_entregue_nao_gera_atraso(self):
        r = sync_gspn._prazos(os_(40, "OW"), {"entregue_em": "2026-12-01"}, HOJE)
        self.assertEqual(r["etapa"], "entregue")

    def test_ow_recusada_vira_emergencia_e_pede_retirada(self):
        r = sync_gspn._prazos(os_(10, "OW"), {"resultado": "recusado"}, HOJE)
        self.assertEqual((r["etapa"], r["prio"]), ("recusada", "emergencia"))


class ChaveJob(unittest.TestCase):
    def test_pontos_espacos_e_zeros_a_esquerda(self):
        for v in ("187.948", "187948", "0187948", " 187 948 ", 187948):
            self.assertEqual(sync_gspn._chave_job(v), "187948", v)

    def test_vazio(self):
        self.assertEqual(sync_gspn._chave_job(None), "")
        self.assertEqual(sync_gspn._chave_job(""), "")


if __name__ == "__main__":
    unittest.main()
