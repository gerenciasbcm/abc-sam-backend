"""Testes das leituras de valores e datas do fechamento (erros aqui mudam o dinheiro)."""
import os, sys, tempfile, unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("DB_PATH", os.path.join(tempfile.mkdtemp(), "t.db"))
sys.path.insert(0, RAIZ)
import fechamento as f  # noqa: E402


class Valores(unittest.TestCase):
    def test_formatos_comuns(self):
        casos = {"R$ 1.234,56": 1234.56, "R$ 45,00": 45.0, "1.000": 1000.0, "0,5": 0.5, 12: 12.0, 3.5: 3.5}
        for entrada, esperado in casos.items():
            self.assertAlmostEqual(f.money(entrada), esperado, msg=str(entrada))

    def test_negativos(self):
        self.assertAlmostEqual(f.money("-R$ 45,00"), -45.0)
        self.assertAlmostEqual(f.money("(R$ 10,00)"), -10.0)
        self.assertAlmostEqual(f.money("−R$ 7,50"), -7.5)

    def test_vazio_e_texto_nao_viram_zero(self):
        for v in (None, "", "—", "-", "A CONFERIR", "a conferir no GSPN"):
            self.assertIsNone(f.money(v), repr(v))

    def test_ida_e_volta_com_brl(self):
        for v in (0.0, 1.5, 1234.56, -99.9, 1000000.0):
            self.assertAlmostEqual(f.money(f.brl(v)), v)


class Datas(unittest.TestCase):
    def test_br_para_iso_e_volta(self):
        self.assertEqual(f.data_iso("30/11/2026"), "2026-11-30")
        self.assertEqual(f.data_br("2026-11-30"), "30/11/2026")

    def test_iso_passa_direto_e_lixo_vira_none(self):
        self.assertEqual(f.data_iso("2026-11-30"), "2026-11-30")
        for v in (None, "", "ontem", "31-11", "2026/11/30"):
            self.assertIsNone(f.data_iso(v), repr(v))


if __name__ == "__main__":
    unittest.main()
