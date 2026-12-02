#!/usr/bin/env python3
"""Backup diário do banco do painel ABC SAM (SQLite).

Usa a API de backup do próprio SQLite (cópia consistente mesmo com o site no ar),
compacta e guarda os últimos 30 dias em ~/backups_abcsam. Confere a integridade
da cópia antes de guardar. Rode por uma Scheduled Task diária do PythonAnywhere:
    python3 /home/abcsam/abc-sam-backend/backup_db.py
"""
import gzip
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timedelta

AQUI = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("DB_PATH", os.path.join(AQUI, "operacional.db"))
DESTINO = os.environ.get("BACKUP_DIR", os.path.join(os.path.expanduser("~"), "backups_abcsam"))
GUARDAR_DIAS = 30


def main():
    if not os.path.exists(DB):
        print("ERRO: banco não encontrado em", DB)
        return 1
    os.makedirs(DESTINO, exist_ok=True)
    agora = datetime.now()
    base = os.path.join(DESTINO, "operacional-" + agora.strftime("%Y%m%d-%H%M"))
    tmp = base + ".db"

    src = sqlite3.connect(DB)
    dst = sqlite3.connect(tmp)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    chk = sqlite3.connect(tmp)
    try:
        ok = chk.execute("PRAGMA integrity_check").fetchone()[0]
        n = chk.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    finally:
        chk.close()
    if ok != "ok" or n == 0:
        os.remove(tmp)
        print("ERRO: cópia inválida (integridade:", ok, "tabelas:", n, ")")
        return 1

    with open(tmp, "rb") as a, gzip.open(base + ".db.gz", "wb") as b:
        shutil.copyfileobj(a, b)
    os.remove(tmp)

    limite = agora - timedelta(days=GUARDAR_DIAS)
    apagados = 0
    for nome in os.listdir(DESTINO):
        if nome.startswith("operacional-") and nome.endswith(".db.gz"):
            p = os.path.join(DESTINO, nome)
            if datetime.fromtimestamp(os.path.getmtime(p)) < limite:
                os.remove(p)
                apagados += 1
    tam = os.path.getsize(base + ".db.gz") / 1024
    print(f"OK {base}.db.gz ({tam:.0f} KB, {n} tabelas); antigos apagados: {apagados}")
    _enviar_drive(base + ".db.gz")
    return 0


def _enviar_drive(caminho):
    """Cópia fora do servidor (Google Drive). Falha aqui nunca invalida o backup local."""
    status = os.path.join(DESTINO, "ultimo_envio_drive.txt")
    try:
        import enviar_drive
        if not enviar_drive.configurado():
            return
        fid, nome = enviar_drive.enviar(caminho)
        msg = "OK " + datetime.now().strftime("%Y-%m-%d %H:%M") + " " + nome
    except Exception as e:
        msg = "FALHOU " + datetime.now().strftime("%Y-%m-%d %H:%M") + " " + str(e)[:200]
    print("Drive:", msg)
    with open(status, "w") as f:
        f.write(msg + "\n")


if __name__ == "__main__":
    sys.exit(main())
