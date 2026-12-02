#!/usr/bin/env python3
"""Envia o backup comprimido para uma pasta do Google Drive (conta de serviço).

Sem bibliotecas do Google: usa requests + PyJWT (+ cryptography), já presentes no app.
Configuração (nada disso vai para o GitHub):
  - chave JSON da conta de serviço: ~/chave_drive.json  (ou env GOOGLE_KEY_PATH)
  - id da pasta do Drive:           ~/pasta_drive.txt   (ou env DRIVE_FOLDER_ID)
Guarda no Drive os últimos 7 dias (um arquivo por dia da semana, sobrescrito).
"""
import json
import os
import time
from datetime import datetime

import jwt
import requests

HOME = os.path.expanduser("~")
CHAVE = os.environ.get("GOOGLE_KEY_PATH", os.path.join(HOME, "chave_drive.json"))
PASTA_ARQ = os.path.join(HOME, "pasta_drive.txt")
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


def _checar(r):
    if r.status_code >= 400:
        raise RuntimeError("Drive %s: %s" % (r.status_code, r.text[:300].replace("\n", " ")))


def enviar(caminho):
    """Sobrescreve o arquivo do dia da semana (operacional-dia-N.db.gz) na pasta do Drive.

    Conta de serviço não tem espaço próprio no Drive, então ela não cria arquivos:
    os 7 arquivos (dia 1 a 7) são criados pelo dono da pasta e a conta só troca o conteúdo.
    Resultado: sempre os últimos 7 dias de backup fora do servidor.
    """
    h = {"Authorization": "Bearer " + _token()}
    pasta = _pasta()
    nome = "operacional-dia-%d.db.gz" % datetime.now().isoweekday()
    r = requests.get("https://www.googleapis.com/drive/v3/files", headers=h, timeout=30,
                     params={"q": "'%s' in parents and name = '%s' and trashed = false" % (pasta, nome),
                             "fields": "files(id,name)", "supportsAllDrives": "true",
                             "includeItemsFromAllDrives": "true"})
    _checar(r)
    achados = r.json().get("files", [])
    if not achados:
        raise RuntimeError("arquivo %s não existe na pasta do Drive" % nome)
    fid = achados[0]["id"]
    with open(caminho, "rb") as f:
        r = requests.patch(
            "https://www.googleapis.com/upload/drive/v3/files/%s?uploadType=media&supportsAllDrives=true" % fid,
            headers=dict(h, **{"Content-Type": "application/gzip"}), data=f, timeout=180)
    _checar(r)
    v = requests.get("https://www.googleapis.com/drive/v3/files/%s?fields=size&supportsAllDrives=true" % fid,
                     headers=h, timeout=30)
    _checar(v)
    if int(v.json().get("size", -1)) != os.path.getsize(caminho):
        raise RuntimeError("tamanho no Drive difere do arquivo local")
    return fid, nome
