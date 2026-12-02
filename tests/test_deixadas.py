import os, sqlite3, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import evolucao


def _db():
    db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS ia_alteracoes (id INTEGER PRIMARY KEY AUTOINCREMENT, descricao TEXT, em TEXT DEFAULT (datetime('now')))") if False else None
    evolucao.garantir(db)
    return db


def test_deixar_e_responder():
    db = _db()
    r, st = evolucao.deixar_pergunta(db, 7, "Qual o código interno do S24 Ultra?")
    assert st == 201
    r2, st2 = evolucao.deixar_pergunta(db, 7, "qual o codigo interno do s24 ultra")
    assert st2 == 200 and r2["ja_estava"]
    assert evolucao.dados_para_cerebro(db)["perguntas_deixadas"][0]["id"] == r["id"]
    res = evolucao.receber_do_cerebro(db, [{"tipo": "resposta", "id": r["id"], "resposta": "O código interno costuma começar com SM-S928.", "fonte": "https://www.samsung.com"}])
    assert res["respostas"] == 1
    l = evolucao.minhas_deixadas(db, 7)
    assert l[0]["status"] == "respondida" and l[0]["visto"] == 0
    assert evolucao.minhas_deixadas(db, 7)[0]["visto"] == 1
    # outro usuário não vê a resposta; resposta repetida é ignorada
    assert evolucao.minhas_deixadas(db, 8) == []
    assert evolucao.receber_do_cerebro(db, [{"tipo": "resposta", "id": r["id"], "resposta": "outra coisa qualquer"}])["ignorados"] == 1


def test_sem_resposta_e_limite():
    db = _db()
    ids = [evolucao.deixar_pergunta(db, 1, f"pergunta numero {i} longa")[0].get("id") for i in range(5)]
    assert all(ids)
    assert evolucao.deixar_pergunta(db, 1, "mais uma pergunta nova")[1] == 429
    evolucao.receber_do_cerebro(db, [{"tipo": "resposta", "id": ids[0], "ok": False}])
    assert evolucao.minhas_deixadas(db, 1, marcar_vistas=False)[-1]["status"] == "sem_resposta"

