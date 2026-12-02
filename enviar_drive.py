#!/usr/bin/env python3
"""Envia o backup comprimido para uma pasta do Google Drive (conta de serviço).

Sem bibliotecas do Google: usa requests + PyJWT (+ cryptography), já presentes no app.
Configuração (nada disso vai para o GitHub):
  - chave JSON da conta de serviço: ~/chave_drive.json  (ou env GOOGLE_KEY_PATH)
  - id da pasta do Drive:           ~/pasta_drive.txt   (ou env DRIVE_FOLDER_ID)
Guarda no Drive os últimos 30 dias (apaga só arquivos operacional-*.db.gz da pasta).
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone

import jwt
import requests

HOME = os.path.expanduser("~")
CHAVE = os.environ.get("GOOGLE_KEY_PATH", os.path.join(HOME, "chave_drive.json"))
PASTA_ARQ = os.path.join(HOME, "pasta_drive.txt")
GUARDAR_DIAS = 30
ESCOPO = "https://www.googleapis.com/auth/drive"


def _pasta():
    p = os.environ.get("DRIVE_FOLDER_ID", "").strip()
    if not p and os.path.exists(PASTA_ARQ):
        p = open(PASTA_ARQ).read().strip()
    return p


def configurado():
    return os.path.exists(CHAVE) and bool(_pasta())


def _token():
    info = json.load(open(CHAVE))
    agora = int(time.time())
    asserc = jwt.encode(
        {"iss": info["client_email"], "scope": ESCOPO, "aud": "https://oauth2.googleapis.com/token",
         "iat": agora, "exp": agora + 3000},
        info["private_key"], algorithm="RS256")
    r = requests.post("https://oauth2.googleapis.com/token", timeout=30, data={
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": asserc})
    r.raise_for_status()
    return r.json()["access_token"]


def enviar(caminho):
    """Envia o arquivo e devolve (id, nome). Levanta exceção se falhar."""
    tok = _token()
    h = {"Authorization": "Bearer " + tok}
    pasta = _pasta()
    nome = os.path.basename(caminho)
    meta = {"name": nome, "parents": [pasta]}
    with open(caminho, "rb") as f:
        r = requests.post(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&supportsAllDrives=true",
            headers=h, timeout=120,
            files={"metadata": (None, json.dumps(meta), "application/json"),
                   "file": (nome, f, "application/gzip")})
    r.raise_for_status()
    novo = r.json()
    # confere que o arquivo existe no Drive com o tamanho certo
    v = requests.get("https://www.googleapis.com/drive/v3/files/%s?fields=id,name,size&supportsAllDrives=true" % novo["id"],
                     headers=h, timeout=30)
    v.raise_for_status()
    if int(v.json().get("size", -1)) != os.path.getsize(caminho):
        raise RuntimeError("tamanho no Drive difere do arquivo local")
    _limpar(h, pasta)
    return novo["id"], nome


def _limpar(h, pasta):
    corte = (datetime.now(timezone.utc) - timedelta(days=GUARDAR_DIAS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    q = "'%s' in parents and name contains 'operacional-' and createdTime < '%s' and trashed = false" % (pasta, corte)
    r = requests.get("https://www.googleapis.com/drive/v3/files", headers=h, timeout=30,
                     params={"q": q, "fields": "files(id,name)", "supportsAllDrives": "true",
                             "includeItemsFromAllDrives": "true"})
    if r.status_code != 200:
        return
    for f in r.json().get("files", []):
        if f["name"].endswith(".db.gz"):
            requests.delete("https://www.googleapis.com/drive/v3/files/" + f["id"],
                            headers=h, timeout=30, params={"supportsAllDrives": "true"})
