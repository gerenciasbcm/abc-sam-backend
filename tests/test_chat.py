"""Chat Interno: conversas, permissões, não lidas, arquivos e intervenções da Morgana."""
import io, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_seguranca import carregar_app


class Chat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app, _ = carregar_app()
        c = cls.c = cls.app.app.test_client()
        r = c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"})
        cls.h = {"admin": {"Authorization": "Bearer " + r.get_json()["token"]}}
        cls.uid = {}
        for slug, pid in {"a": 2, "b": 3, "c": 4}.items():
            n = c.post("/api/usuarios", headers=cls.h["admin"], json={"nome": "Chat " + slug, "usuario": "c." + slug, "perfil_id": pid})
            tok = c.post("/api/auth/login", json={"usuario": "c." + slug, "senha": n.get_json()["senha_provisoria"]}).get_json()["token"]
            cls.h[slug] = {"Authorization": "Bearer " + tok}
            with cls.app.app.app_context():
                cls.uid[slug] = cls.app.get_db().execute("SELECT id FROM usuarios WHERE usuario=?", ("c." + slug,)).fetchone()["id"]

    def enviar(self, quem, cid, texto, **k):
        return self.c.post(f"/api/chat/conversas/{cid}/mensagens", headers=self.h[quem], json={"texto": texto, **k})

    def msgs(self, quem, cid):
        return self.c.get(f"/api/chat/conversas/{cid}/mensagens", headers=self.h[quem]).get_json()["mensagens"]

    def test_exige_login(self):
        self.assertEqual(self.c.get("/api/chat/conversas").status_code, 401)

    def test_direta_privada_naoslidas_e_sem_duplicar(self):
        cid = self.c.post("/api/chat/conversas", headers=self.h["a"], json={"membros": [self.uid["b"]]}).get_json()["id"]
        # a mesma dupla reaproveita a conversa
        r2 = self.c.post("/api/chat/conversas", headers=self.h["b"], json={"membros": [self.uid["a"]]}).get_json()
        self.assertEqual(r2["id"], cid); self.assertTrue(r2["existente"])
        self.assertEqual(self.enviar("a", cid, "Oi, tudo bem?", uid="u1").status_code, 200)
        self.enviar("a", cid, "Oi, tudo bem?", uid="u1")   # reenvio: não duplica
        self.assertEqual(len([m for m in self.msgs("a", cid) if m["autor_id"] == self.uid["a"]]), 1)
        lista = self.c.get("/api/chat/conversas", headers=self.h["b"]).get_json()
        self.assertEqual(lista["nao_lidas"], 1)
        self.msgs("b", cid)   # abrir marca como lida
        self.assertEqual(self.c.get("/api/chat/conversas", headers=self.h["b"]).get_json()["nao_lidas"], 0)
        # quem não participa (nem o admin) não vê
        for q in ("c", "admin"):
            self.assertEqual(self.c.get(f"/api/chat/conversas/{cid}/mensagens", headers=self.h[q]).status_code, 404)
            self.assertEqual(self.enviar(q, cid, "intruso").status_code, 404)

    def test_grupo_e_resposta(self):
        cid = self.c.post("/api/chat/conversas", headers=self.h["a"], json={"tipo": "grupo", "nome": "Balcão", "membros": [self.uid["b"], self.uid["c"]]}).get_json()["id"]
        m1 = self.enviar("a", cid, "Bom dia time").get_json()["id"]
        self.enviar("c", cid, "Bom dia!", resposta_a=m1)
        ms = self.msgs("b", cid)
        self.assertEqual(ms[-1]["resposta"]["texto"], "Bom dia time")
        self.assertEqual(self.c.post("/api/chat/conversas", headers=self.h["a"], json={"tipo": "grupo", "membros": [self.uid["b"]]}).status_code, 400)

    def test_arquivo_so_para_membros(self):
        cid = self.c.post("/api/chat/conversas", headers=self.h["b"], json={"membros": [self.uid["c"]]}).get_json()["id"]
        r = self.c.post(f"/api/chat/conversas/{cid}/arquivo", headers=self.h["b"], data={"arquivo": (io.BytesIO(b"abc"), "nota.txt")}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200)
        mid = r.get_json()["id"]
        self.assertEqual(self.c.get(f"/api/chat/arquivo/{mid}", headers=self.h["c"]).status_code, 200)
        self.assertEqual(self.c.get(f"/api/chat/arquivo/{mid}", headers=self.h["a"]).status_code, 404)
        bad = self.c.post(f"/api/chat/conversas/{cid}/arquivo", headers=self.h["b"], data={"arquivo": (io.BytesIO(b"x"), "virus.exe")}, content_type="multipart/form-data")
        self.assertEqual(bad.status_code, 400)

    def _grupo(self):
        return self.c.post("/api/chat/conversas", headers=self.h["a"], json={"tipo": "grupo", "nome": "Fin", "membros": [self.uid["b"]]}).get_json()["id"]

    def test_morgana_intervem_so_quando_relevante_e_nao_repete(self):
        cid = self._grupo()
        self.enviar("a", cid, "bom dia pessoal")
        self.assertFalse([m for m in self.msgs("a", cid) if m["morgana"]])   # não responde a tudo
        self.enviar("a", cid, "Vamos considerar esse valor como pago")
        mg = [m for m in self.msgs("b", cid) if m["morgana"]]
        self.assertEqual(len(mg), 1); self.assertIn("depósito", mg[0]["texto"])
        self.enviar("b", cid, "vamos considerar como pago mesmo")   # mesmo assunto: não repete
        self.assertEqual(len([m for m in self.msgs("a", cid) if m["morgana"]]), 1)
        # alguém diz que resolveu, depois o assunto volta: pode avisar de novo
        self.enviar("a", cid, "já paguei e confirmei o depósito, resolvido")
        self.enviar("a", cid, "ok, agora podemos considerar como pago o outro também")
        self.assertEqual(len([m for m in self.msgs("a", cid) if m["morgana"]]), 2)

    def test_morgana_lucro_aporte_e_cliente_esperando(self):
        cid = self._grupo()
        self.enviar("a", cid, "Acho que tivemos R$ 5.000 de lucro nesse mês.")
        self.enviar("b", cid, "Mas ainda temos custos de peças que não foram aportados.")
        t = [m["texto"] for m in self.msgs("a", cid) if m["morgana"]]
        self.assertTrue(any("lucro líquido" in x and "aportes" in x for x in t))
        cid2 = self._grupo()
        self.enviar("a", cid2, "O cliente está esperando uma resposta há três dias.")
        self.assertTrue(any("pendência" in m["texto"] for m in self.msgs("b", cid2) if m["morgana"]))

    def test_morgana_confere_os_real_e_nao_inventa(self):
        with self.app.app.app_context():
            db = self.app.get_db()
            try:
                import sync_gspn; sync_gspn.garantir(db)
            except Exception:
                pass
            db.execute("INSERT OR REPLACE INTO gspn_os (so_nro, asc_job, cliente, status, motivo, app_data, ativa) VALUES ('4199887766','186359','Maria','Reparo','Aguardando peça','2026-12-01',1)")
            db.commit()
        cid = self._grupo()
        self.enviar("a", cid, "Alguém viu a OS 4199887766?")
        self.assertTrue(any("Aguardando peça" in m["texto"] for m in self.msgs("b", cid) if m["morgana"]))
        cid2 = self._grupo()
        self.enviar("a", cid2, "E a OS 9999999999?")
        self.assertFalse([m for m in self.msgs("a", cid2) if m["morgana"]])

    def test_morgana_desligada_nao_le_e_pergunta_direta(self):
        cid = self._grupo()
        self.assertEqual(self.c.post(f"/api/chat/conversas/{cid}/morgana", headers=self.h["b"], json={"ligar": False}).status_code, 403)
        self.assertEqual(self.c.post(f"/api/chat/conversas/{cid}/morgana", headers=self.h["a"], json={"ligar": False}).status_code, 200)
        self.enviar("a", cid, "Vamos considerar esse valor como pago")
        self.assertEqual(len([m for m in self.msgs("a", cid) if m["morgana"]]), 1)   # só o aviso de que parou de acompanhar
        self.c.post(f"/api/chat/conversas/{cid}/morgana", headers=self.h["a"], json={"ligar": True})
        self.enviar("a", cid, "@Morgana quanto é 2 + 2?")
        self.assertTrue(len([m for m in self.msgs("a", cid) if m["morgana"]]) >= 3)

    def test_morgana_acha_documento_na_biblioteca(self):
        with self.app.app.app_context():
            db = self.app.get_db()
            import biblioteca; biblioteca.garantir(db)
            db.execute("INSERT INTO bib_docs (arquivo_nome, tipo, codigo, versao, titulo, texto, ativo, oficial) VALUES ('g.pdf','DOC','DOC-GUIA-DO-STCM','1.5','Guia de utilização do STCM','texto sobre stcm',1,1)")
            db.commit()
        cid = self._grupo()
        self.enviar("a", cid, "alguem tem o it de stcm ?")
        t = [m["texto"] for m in self.msgs("b", cid) if m["morgana"]]
        self.assertTrue(t and "Tenho sim" in t[0] and "STCM" in t[0])
        cid2 = self._grupo()
        self.enviar("a", cid2, "alguem tem o manual de zzqwx ?")
        self.assertTrue(any("não achei" in m["texto"] for m in self.msgs("b", cid2) if m["morgana"]))

    def test_orcamento_7_dias_cita_samsung(self):
        cid = self._grupo()
        self.enviar("a", cid, "O orçamento tem 7 dias para o cliente aprovar")
        self.assertTrue(any("5 dias" in m["texto"] for m in self.msgs("b", cid) if m["morgana"]))


if __name__ == "__main__":
    unittest.main()


class PorPessoa(unittest.TestCase):
    setUpClass = classmethod(Chat.setUpClass.__func__)
    uid = {}

    def test_quais_os_sao_da_pessoa(self):
        with self.app.app.app_context():
            db = self.app.get_db()
            try:
                import sync_gspn; sync_gspn.garantir(db)
            except Exception:
                pass
            db.execute("INSERT OR REPLACE INTO gspn_os (so_nro, cliente, modelo, status, app_data, ativa) VALUES ('77001','Ana','S23','Reparo','2020-01-01',1)")
            db.execute("INSERT OR REPLACE INTO gspn_trabalho (so_nro, responsavel_id) VALUES ('77001',?)", (self.uid["a"],))
            db.execute("UPDATE usuarios SET nome='Marcelina' WHERE id=?", (self.uid["a"],))
            db.commit()
        r = self.c.post("/api/pergunta", headers=self.h["admin"], json={"texto": "quais os são da marcelina"}).get_json()
        self.assertIn("77001", " ".join(r.get("linhas") or []) + r["resposta"])
        r2 = self.c.post("/api/pergunta", headers=self.h["b"], json={"texto": "quais OS são da marcelina"}).get_json()
        self.assertNotIn("77001", str(r2))

    def test_pergunta_de_dados_nao_vira_informativo(self):
        with self.app.app.app_context():
            db = self.app.get_db()
            import biblioteca; biblioteca.garantir(db)
            db.execute("INSERT INTO bib_docs (arquivo_nome, tipo, codigo, versao, titulo, texto, ativo, oficial) VALUES ('s.pdf','DOC','DOC-STCM','1.5','Guia STCM','REGRAS ESPECIAIS balcão GSPN atraso na movimentação do produto ao técnico por mais de 20 minutos',1,1)")
            db.commit()
        r = self.c.post("/api/pergunta", headers=self.h["admin"], json={"texto": "O que o balcão ainda não abriu no GSPN?"}).get_json()
        self.assertNotEqual(r.get("tipo"), "biblioteca")
