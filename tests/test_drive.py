import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import enviar_drive, backup_db


class TestDrive(unittest.TestCase):
    def test_sem_config_nao_configurado(self):
        enviar_drive.CHAVE = "/nao/existe.json"
        self.assertFalse(enviar_drive.configurado())

    def test_falha_do_drive_nao_quebra_backup(self):
        d = tempfile.mkdtemp()
        backup_db.DESTINO = d
        f = os.path.join(d, "x.db.gz"); open(f, "wb").write(b"x")
        k = os.path.join(d, "k.json"); open(k, "w").write("{}")
        enviar_drive.CHAVE = k
        os.environ["DRIVE_FOLDER_ID"] = "abc"
        try:
            backup_db._enviar_drive(f)  # chave inválida -> só registra FALHOU
        finally:
            del os.environ["DRIVE_FOLDER_ID"]
        self.assertTrue(open(os.path.join(d, "ultimo_envio_drive.txt")).read().startswith("FALHOU"))


if __name__ == "__main__":
    unittest.main()
