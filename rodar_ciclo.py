"""Roda o ciclo diário da Morgana. Uso (tarefa agendada na PythonAnywhere): python3 rodar_ciclo.py"""
import sqlite3
import evolucao
from app import DB_PATH

if __name__ == "__main__":
    db = sqlite3.connect(DB_PATH); db.row_factory = sqlite3.Row
    r = evolucao.rodar_ciclo(db, origem="agendado")
    print("ciclo", r["ciclo_id"], r["status"], "propostas novas:", r["propostas_novas"])
    try:
        import datetime as _dt
        import vida
        print("vida", vida.ciclo(db, (_dt.datetime.utcnow() - _dt.timedelta(hours=3)).strftime("%Y-%m-%d"), "agendado"))
    except Exception as e:
        print("vida falhou:", e)
    try:
        import inteligencia
        print("vigia", inteligencia.vigiar(db, "agendado"))
    except Exception as e:
        print("vigia falhou:", e)
