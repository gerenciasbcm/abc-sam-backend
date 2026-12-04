"""
ABC SAM — Backend Operacional
Flask + SQLite + JWT
"""

import validacao
import sqlite3
import hashlib
import secrets
import json
import os
import re
from datetime import datetime, timedelta, timezone
from functools import wraps
from flask import Flask, request, jsonify, g, send_from_directory, send_file, Response

import jwt as pyjwt
import assistente
import morgana_voz
import cerebro
import mensagens
import chat
import inteligencia
import previsao
import notificacoes
import evolucao
import observador
import busca
import sync_gspn
import fechamento
import indicadores

# ─── Config ───────────────────────────────────────────────────────────────────
DB_PATH    = os.environ.get("DB_PATH", os.path.join(os.path.dirname(__file__), "operacional.db"))


def _carregar_chave_jwt():
    """Chave de assinatura dos logins: variável de ambiente ou arquivo local gerado uma vez
    (fora do Git). Nunca usa uma chave fixa no código."""
    env = os.environ.get("JWT_SECRET")
    if env:
        return env
    caminho = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), ".jwt_secret")
    try:
        with open(caminho) as f:
            chave = f.read().strip()
            if len(chave) >= 32:
                return chave
    except OSError:
        pass
    chave = secrets.token_hex(32)
    try:
        fd = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(chave)
    except OSError:
        print("AVISO: não foi possível gravar a chave de login; ela vale só até reiniciar.")
    return chave


SECRET_KEY = _carregar_chave_jwt()
# Chave antiga (estava fixa no código). Aceita só até esta data, para ninguém ser deslogado
# de repente; depois disso, logins feitos com ela deixam de valer.
_CHAVE_ANTIGA = "abc-sam-secret-2026-change-in-prod"
_CHAVE_ANTIGA_ATE = datetime(2026, 12, 9, tzinfo=timezone.utc)
TOKEN_EXP_HOURS = 168  # 7 dias

app = Flask(__name__)

# ─── CORS manual (sem flask-cors) ─────────────────────────────────────────────
ALLOWED_ORIGINS = [
    "https://abc-sam-app.netlify.app",
    "http://localhost:3000",
    "http://localhost:8080",
    "http://127.0.0.1:5500",
]

@app.after_request
def add_cors(response):
    origin = request.headers.get("Origin", "")
    if origin in ALLOWED_ORIGINS or os.environ.get("DEV_MODE"):
        response.headers["Access-Control-Allow-Origin"]  = origin or "*"
    else:
        response.headers["Access-Control-Allow-Origin"]  = "https://abc-sam-app.netlify.app"
    response.headers["Access-Control-Allow-Credentials"] = "true"
    # proteções básicas do navegador: não adivinhar tipo de arquivo, não abrir o painel dentro de outro site, não vazar endereço
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers["Access-Control-Allow-Methods"]     = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    response.headers["Access-Control-Allow-Headers"]     = "Content-Type, Authorization, X-Fundo"
    return response

@app.before_request
def handle_preflight():
    if request.method == "OPTIONS":
        return jsonify({}), 200

# ─── Backup diário automático (o plano grátis do PythonAnywhere não tem tarefa agendada) ─────────────
_backup_dia = {"dia": None, "rodando": False}

@app.before_request
def backup_diario():
    """No primeiro acesso de cada dia, copia o banco em segundo plano (backup_db.py guarda 30 dias)."""
    try:
        hoje = datetime.now(timezone(timedelta(hours=-3))).strftime("%Y%m%d")
        if _backup_dia["dia"] == hoje or _backup_dia["rodando"] or request.method == "OPTIONS":
            return
        destino = os.environ.get("BACKUP_DIR", os.path.join(os.path.expanduser("~"), "backups_abcsam"))
        if os.path.isdir(destino) and any(n.startswith("operacional-" + hoje) for n in os.listdir(destino)):
            _backup_dia["dia"] = hoje
            return
        _backup_dia["rodando"] = True

        def _rodar():
            try:
                import backup_db
                if backup_db.main() == 0:
                    _backup_dia["dia"] = hoje
            except Exception as e:  # nunca derruba o site por causa do backup
                print("backup diário falhou:", e)
            finally:
                _backup_dia["rodando"] = False
        import threading
        threading.Thread(target=_rodar, daemon=True).start()
    except Exception as e:
        print("backup diário (verificação) falhou:", e)

# ─── Banco de dados ───────────────────────────────────────────────────────────
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        g.db.execute("PRAGMA journal_mode = WAL")
    return g.db

@app.teardown_appcontext
def close_db(exc):
    db = g.pop("db", None)
    if db:
        db.close()

PECAS_MOV_SCHEMA = """
CREATE TABLE IF NOT EXISTS pecas_mov (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    peca_id    INTEGER NOT NULL REFERENCES pecas(id),
    acao       TEXT NOT NULL,      -- recebida | conferida | usada | separada_devolucao | devolvida | ajuste
    quantidade INTEGER,
    obs        TEXT,
    usuario_id INTEGER REFERENCES usuarios(id),
    criado_em  TEXT NOT NULL DEFAULT (datetime('now','-3 hours'))
);
CREATE INDEX IF NOT EXISTS ix_pecas_mov_peca ON pecas_mov (peca_id);
"""
ACOES_MOV = {"recebida": "Recebida", "conferida": "Conferida", "usada": "Usada em reparo",
             "separada_devolucao": "Separada para devolução", "devolvida": "Devolvida", "ajuste": "Ajuste de quantidade"}

def init_db():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")

    db.executescript("""
    -- Perfis de acesso
    CREATE TABLE IF NOT EXISTS perfis (
        id   INTEGER PRIMARY KEY,
        nome TEXT NOT NULL UNIQUE,
        slug TEXT NOT NULL UNIQUE   -- balcao, inhome, estoque, dtv, mx, admin
    );

    -- Usuários
    CREATE TABLE IF NOT EXISTS usuarios (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        nome            TEXT NOT NULL,
        usuario         TEXT NOT NULL UNIQUE,
        senha_hash      TEXT NOT NULL,
        salt            TEXT NOT NULL,
        perfil_id       INTEGER NOT NULL REFERENCES perfis(id),
        primeiro_acesso INTEGER NOT NULL DEFAULT 1,  -- 1 = exige troca de senha
        ativo           INTEGER NOT NULL DEFAULT 1,
        criado_em       TEXT NOT NULL DEFAULT (datetime('now'))
    );

    -- OS (ordens de serviço)
    CREATE TABLE IF NOT EXISTS ordens (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        numero_gspn     TEXT NOT NULL,
        numero_ssam     TEXT,
        cliente_nome    TEXT,
        cliente_tel     TEXT,
        cliente_end     TEXT,
        produto         TEXT,
        defeito         TEXT,
        tipo            TEXT NOT NULL DEFAULT 'balcao', -- balcao | inhome | dtv | mx
        status          TEXT NOT NULL DEFAULT 'Pendente',
        prioridade      TEXT NOT NULL DEFAULT 'Normal',  -- Normal | Alta | Urgente
        prazo_dias      INTEGER,
        data_entrada    TEXT NOT NULL DEFAULT (date('now')),
        data_prazo      TEXT,
        tecnico_id      INTEGER REFERENCES usuarios(id),
        atendente_id    INTEGER REFERENCES usuarios(id),
        observacoes     TEXT,
        criado_em       TEXT NOT NULL DEFAULT (datetime('now')),
        atualizado_em   TEXT NOT NULL DEFAULT (datetime('now'))
    );

    -- Tarefas diárias
    CREATE TABLE IF NOT EXISTS tarefas (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        titulo          TEXT NOT NULL,
        descricao       TEXT,
        proxima_acao    TEXT,
        status          TEXT NOT NULL DEFAULT 'Pendente',
        prioridade      TEXT NOT NULL DEFAULT 'Normal',
        responsavel_id  INTEGER NOT NULL REFERENCES usuarios(id),
        ordem_id        INTEGER REFERENCES ordens(id),
        data_vencimento TEXT,
        concluida_em    TEXT,
        criado_em       TEXT NOT NULL DEFAULT (datetime('now')),
        atualizado_em   TEXT NOT NULL DEFAULT (datetime('now'))
    );

    -- Peças em estoque
    CREATE TABLE IF NOT EXISTS pecas (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        codigo          TEXT NOT NULL,
        descricao       TEXT NOT NULL,
        quantidade      INTEGER NOT NULL DEFAULT 1,
        data_entrada    TEXT NOT NULL DEFAULT (date('now')),
        ordem_id        INTEGER REFERENCES ordens(id),
        status          TEXT NOT NULL DEFAULT 'disponivel', -- disponivel | reservada | devolver | devolvida
        prazo_devolucao TEXT,
        observacoes     TEXT,
        criado_em       TEXT NOT NULL DEFAULT (datetime('now'))
    );

    -- Log de atividades
    CREATE TABLE IF NOT EXISTS log_atividades (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        usuario_id  INTEGER REFERENCES usuarios(id),
        acao        TEXT NOT NULL,
        tabela      TEXT,
        registro_id INTEGER,
        detalhes    TEXT,
        criado_em   TEXT NOT NULL DEFAULT (datetime('now'))
    );

    -- Seed: perfis
    INSERT OR IGNORE INTO perfis (id, nome, slug) VALUES
        (1, 'Administrador',              'admin'),
        (2, 'Atendimento — Balcão',       'balcao'),
        (3, 'Atendimento — In-Home',      'inhome'),
        (4, 'Estoque',                    'estoque'),
        (5, 'Técnico DTV — Balcão',       'dtv'),
        (6, 'Técnico MX — Laboratório',   'mx'),
        (7, 'Administrativo',             'administrativo');
    """)
    db.commit()
    db.executescript(sync_gspn.SCHEMA)
    db.executescript(indicadores.SCHEMA)
    db.commit()
    db.executescript(PECAS_MOV_SCHEMA)
    db.commit()
    if "responsavel_id" not in {r[1] for r in db.execute("PRAGMA table_info(gspn_trabalho)").fetchall()}:
        db.execute("ALTER TABLE gspn_trabalho ADD COLUMN responsavel_id INTEGER")
    _co = {r[1] for r in db.execute("PRAGMA table_info(gspn_os)").fetchall()}
    for _n, _t in (("categoria", "TEXT"), ("area_auto", "TEXT"), ("area_motivo", "TEXT"), ("dtv_inhome", "TEXT"),
                   ("agenda_data", "TEXT"), ("agenda_hora", "TEXT"), ("agenda_lida", "INTEGER DEFAULT 0"), ("garantia", "TEXT")):
        if _n not in _co:
            db.execute(f"ALTER TABLE gspn_os ADD COLUMN {_n} {_t}")
    _cs = {r[1] for r in db.execute("PRAGMA table_info(ssam_os)").fetchall()}
    for _n, _t in (("gspn_checagem", "TEXT"), ("gspn_checada_em", "TEXT"), ("gspn_checagem_obs", "TEXT")):
        if _cs and _n not in _cs:
            db.execute(f"ALTER TABLE ssam_os ADD COLUMN {_n} {_t}")
    _cp = {r[1] for r in db.execute("PRAGMA table_info(gspn_pecas)").fetchall()}
    for _n, _t in (("data_pedido", "TEXT"), ("pendente", "REAL"), ("status_pecas", "TEXT"), ("ativa", "INTEGER NOT NULL DEFAULT 1"),
                   ("dias_gspn", "INTEGER"), ("lida_em", "TEXT")):
        if _cp and _n not in _cp:
            db.execute(f"ALTER TABLE gspn_pecas ADD COLUMN {_n} {_t}")
    db.execute("CREATE TABLE IF NOT EXISTS gspn_meta (chave TEXT PRIMARY KEY, valor TEXT, atualizado_em TEXT)")
    _ce = {r[1] for r in db.execute("PRAGMA table_info(gspn_execucoes)").fetchall()}
    if _ce and "janela_de" not in _ce:
        db.execute("ALTER TABLE gspn_execucoes ADD COLUMN janela_de TEXT")
    db.execute("""CREATE TABLE IF NOT EXISTS gspn_ow (so_nro TEXT PRIMARY KEY, analise_em TEXT, apresentado_em TEXT, valor TEXT,
                  resultado TEXT, visita_em TEXT, pecas_pedidas_em TEXT, msg_enviada_em TEXT, concluido_em TEXT, entregue_em TEXT,
                  atualizado_por INTEGER, atualizado_em TEXT)""")
    try:
        sync_gspn._reclassificar(db)
    except Exception as _e:
        print("reclassificar:", _e)
    fechamento.init_tabelas(db)
    if "categorias" not in {r[1] for r in db.execute("PRAGMA table_info(usuarios)").fetchall()}:
        db.execute("ALTER TABLE usuarios ADD COLUMN categorias TEXT")
    if "permissoes" not in {r[1] for r in db.execute("PRAGMA table_info(usuarios)").fetchall()}:
        db.execute("ALTER TABLE usuarios ADD COLUMN permissoes TEXT")   # lista JSON de módulos; vazio = padrão do setor
    if "setor_manual" not in {r[1] for r in db.execute("PRAGMA table_info(gspn_trabalho)").fetchall()}:
        db.execute("ALTER TABLE gspn_trabalho ADD COLUMN setor_manual TEXT")
    cols = {r[1] for r in db.execute("PRAGMA table_info(pecas)").fetchall()}
    for nome, tipo in (("origem", "TEXT DEFAULT 'manual'"), ("qtd_gspn", "INTEGER"), ("qtd_tecnico", "INTEGER"),
                       ("localizacao", "TEXT"), ("valor_unit", "REAL"), ("gspn_modificado", "TEXT"),
                       ("conferida_qtd", "INTEGER"), ("conferida_em", "TEXT"), ("conferida_por", "INTEGER"),
                       ("contigo", "INTEGER NOT NULL DEFAULT 0"), ("contigo_em", "TEXT"), ("contigo_por", "INTEGER"),
                       ("saiu_gspn_em", "TEXT")):
        if nome not in cols:
            db.execute(f"ALTER TABLE pecas ADD COLUMN {nome} {tipo}")
    if "cliente" not in {r[1] for r in db.execute("PRAGMA table_info(gspn_entradas)").fetchall()}:
        for c_ in ("cliente", "modelo", "serie"):
            db.execute(f"ALTER TABLE gspn_entradas ADD COLUMN {c_} TEXT")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS pecas_tecnico (
        id INTEGER PRIMARY KEY AUTOINCREMENT, codigo TEXT NOT NULL, tecnico TEXT NOT NULL,
        quantidade INTEGER NOT NULL DEFAULT 0, lida_em TEXT NOT NULL DEFAULT (datetime('now')),
        UNIQUE(codigo, tecnico));
    CREATE TABLE IF NOT EXISTS pecas_tecnico_gspn (
        id INTEGER PRIMARY KEY AUTOINCREMENT, codigo TEXT NOT NULL, descricao TEXT, tecnico TEXT NOT NULL,
        cod_tecnico TEXT, quantidade INTEGER NOT NULL DEFAULT 0, custo_medio REAL,
        lida_em TEXT NOT NULL DEFAULT (datetime('now')), UNIQUE(codigo, cod_tecnico));
    CREATE TABLE IF NOT EXISTS pecas_custo (
        id INTEGER PRIMARY KEY AUTOINCREMENT, codigo TEXT NOT NULL, pedido TEXT NOT NULL,
        data_pedido TEXT, valor_unit REAL NOT NULL, quantidade INTEGER,
        lido_em TEXT NOT NULL DEFAULT (datetime('now')),
        UNIQUE(codigo, pedido));
    """)
    db.commit()

    # Criar usuários iniciais se não existirem
    _create_initial_users(db)
    db.close()


def _hash_senha(senha: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", senha.encode(), salt.encode(), 200_000).hex()


def _create_initial_users(db):
    # Senha provisória dos usuários criados pela primeira vez: vem do ambiente ou é sorteada
    # (e mostrada uma única vez no log). Todos precisam trocá-la no primeiro acesso.
    SENHA_INICIAL = os.environ.get("SENHA_INICIAL")
    if not SENHA_INICIAL:
        SENHA_INICIAL = secrets.token_urlsafe(9)
        sorteada = True
    else:
        sorteada = False
    criados = []
    users = [
        ("Administrador",    "admin",    1),
        ("Atendimento Balcão","balcao01",2),
        ("Atendimento In-Home","inhome01",3),
        ("Estoque",          "estoque01",4),
        ("Técnico DTV",      "dtv01",    5),
        ("Técnico MX",       "mx01",     6),
    ]
    for nome, usuario, perfil_id in users:
        existente = db.execute("SELECT id FROM usuarios WHERE usuario = ?", (usuario,)).fetchone()
        if not existente:
            salt      = secrets.token_hex(16)
            hash_     = _hash_senha(SENHA_INICIAL, salt)
            db.execute(
                "INSERT INTO usuarios (nome, usuario, senha_hash, salt, perfil_id, primeiro_acesso) VALUES (?,?,?,?,?,1)",
                (nome, usuario, hash_, salt, perfil_id)
            )
            criados.append(usuario)
    if criados and sorteada:
        print("Usuários criados (%s). Senha provisória sorteada: %s" % (", ".join(criados), SENHA_INICIAL))
    # Usuários antigos do app de fechamento (perfil admin, senha já definida, sem troca obrigatória).
    # Guardados só como hash PBKDF2 — nenhuma senha em texto no código.
    admins_legados = [
        ("Marlon", "marlon", "5affbe8fec9c73a4540f840e07d76b74e0b374f2991cdd713abd79e37b7de5ca", "d942ff1720207f0be30c0bcf47ef88b2"),
        ("Vorell Capital", "vorell capital", "a13ad49ceadfc09ae435589792eb8fa2a00d870e272598c38689616b07f460fa", "3563dbde87963afac53a9c4aa174d2c9"),
        ("Sandro", "sandro", "03ac7eebfefd33b4c9bd3a2bb536d7feab0ca8b7b09bf799e4c051d2707b0c35", "98258e296a43d5e266fdd38bc6c6f378"),
    ]
    for nome, usuario, hash_, salt in admins_legados:
        if not db.execute("SELECT id FROM usuarios WHERE usuario = ?", (usuario,)).fetchone():
            db.execute(
                "INSERT INTO usuarios (nome, usuario, senha_hash, salt, perfil_id, primeiro_acesso) VALUES (?,?,?,?,1,0)",
                (nome, usuario, hash_, salt)
            )
    db.commit()

# ─── Auth ─────────────────────────────────────────────────────────────────────
def gerar_token(usuario_id: int, perfil_slug: str) -> str:
    payload = {
        "sub":   str(usuario_id),
        "perfil": perfil_slug,
        "exp":   datetime.now(tz=timezone.utc) + timedelta(hours=TOKEN_EXP_HOURS),
        "iat":   datetime.now(tz=timezone.utc),
    }
    return pyjwt.encode(payload, SECRET_KEY, algorithm="HS256")


def _decodificar_token(token):
    try:
        return pyjwt.decode(token, SECRET_KEY, algorithms=["HS256"])
    except pyjwt.ExpiredSignatureError:
        raise
    except pyjwt.InvalidTokenError:
        if datetime.now(tz=timezone.utc) < _CHAVE_ANTIGA_ATE:
            return pyjwt.decode(token, _CHAVE_ANTIGA, algorithms=["HS256"])
        raise


# Acessos por pessoa (o administrador escolhe o que cada um vê). Vazio = padrão do setor.
MODULOS_VALIDOS = {
    "dashboard", "tarefas", "chat", "indicadores", "morgana", "inteligencia", "radar", "ssambalcao", "ordens",
    "ordens_dtv", "ordens_mx", "estoque", "filas_todas", "fila_propria", "descarte", "pecaspend", "orcamentos",
    "prazos", "ajuda", "sync", "usuarios", "fechamento",
}
# Áreas que o servidor também protege (não só o menu): liberar dá só consulta; desligar bloqueia de verdade.
# (O fechamento financeiro lê direto do Supabase com login próprio, então aqui ele só some do menu.)
MODULO_POR_ROTA = (("/api/gspn/orcamentos", "orcamentos"),)


def _perm_lista(raw):
    """Lista de módulos escolhida para a pessoa, ou None quando vale o padrão do setor."""
    if not raw:
        return None
    try:
        v = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return [m for m in v if m in MODULOS_VALIDOS] if isinstance(v, list) else None


def requer_auth(*perfis_permitidos):
    """Decorator: requer token JWT válido. Se perfis_permitidos vazio = qualquer perfil."""
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            auth = request.headers.get("Authorization", "")
            if not auth.startswith("Bearer "):
                return jsonify({"erro": "Token ausente"}), 401
            token = auth[7:]
            try:
                payload = _decodificar_token(token)
            except pyjwt.ExpiredSignatureError:
                return jsonify({"erro": "Sessão expirada"}), 401
            except pyjwt.InvalidTokenError:
                return jsonify({"erro": "Token inválido"}), 401

            perfil_ok = not perfis_permitidos or payload["perfil"] in perfis_permitidos
            _mod = next((m for pre, m in MODULO_POR_ROTA if request.path.startswith(pre)), None)
            if _mod:
                try:
                    _r = get_db().execute("SELECT permissoes FROM usuarios WHERE id=?", (int(payload["sub"]),)).fetchone()
                    _perm = _perm_lista(_r["permissoes"]) if _r else None
                except Exception:
                    _perm = None
                if _perm is not None:
                    if _mod not in _perm:
                        return jsonify({"erro": "O administrador desligou o seu acesso a esta área."}), 403
                    if not perfil_ok and request.method == "GET":   # liberado pelo administrador: só consulta
                        perfil_ok = True
            if not perfil_ok:
                return jsonify({"erro": "Acesso negado para este perfil"}), 403

            g.usuario_id  = int(payload["sub"])
            g.perfil      = payload["perfil"]
            try:   # marca o uso do sistema (para avisar o gerente de quem não abriu); consulta automática de fundo não conta como uso
                if request.headers.get("X-Fundo") != "1":
                    mensagens.registrar_atividade(get_db(), g.usuario_id)
            except Exception:
                pass
            return f(*args, **kwargs)
        return wrapped
    return decorator


def usuario_atual(db):
    row = db.execute(
        "SELECT u.*, p.slug as perfil_slug, p.nome as perfil_nome "
        "FROM usuarios u JOIN perfis p ON p.id = u.perfil_id "
        "WHERE u.id = ?", (g.usuario_id,)
    ).fetchone()
    return dict(row) if row else None


def logar(db, acao, tabela=None, registro_id=None, detalhes=None):
    db.execute(
        "INSERT INTO log_atividades (usuario_id, acao, tabela, registro_id, detalhes) VALUES (?,?,?,?,?)",
        (g.get("usuario_id"), acao, tabela, registro_id, json.dumps(detalhes) if detalhes else None)
    )

# ─── Utils ────────────────────────────────────────────────────────────────────
def row_to_dict(row):
    return dict(row) if row else None

def rows_to_list(rows):
    return [dict(r) for r in rows]

def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def hoje():
    return datetime.now().strftime("%Y-%m-%d")

# ─── Rotas de autenticação ─────────────────────────────────────────────────────
LOGIN_MAX_FALHAS = 5
LOGIN_JANELA_MIN = 15


def _ip_cliente():
    xff = request.headers.get("X-Forwarded-For", "")
    return (xff.split(",")[0].strip() if xff else request.remote_addr) or "?"


def _login_bloqueado(db, chave):
    db.execute("CREATE TABLE IF NOT EXISTS login_falhas (chave TEXT NOT NULL, em TEXT NOT NULL)")
    limite = (datetime.now(tz=timezone.utc) - timedelta(minutes=LOGIN_JANELA_MIN)).strftime("%Y-%m-%d %H:%M:%S")
    db.execute("DELETE FROM login_falhas WHERE em < ?", (limite,))
    n = db.execute("SELECT COUNT(*) FROM login_falhas WHERE chave = ? AND em >= ?", (chave, limite)).fetchone()[0]
    return n >= LOGIN_MAX_FALHAS


def _login_registrar_falha(db, chave):
    db.execute("INSERT INTO login_falhas (chave, em) VALUES (?, ?)",
               (chave, datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")))
    db.commit()


@app.route("/api/auth/login", methods=["POST"])
def login():
    data     = request.get_json() or {}
    usuario  = (data.get("usuario") or "").strip().lower()
    senha    = data.get("senha") or ""

    if not usuario or not senha:
        return jsonify({"erro": "Usuário e senha obrigatórios"}), 400

    db  = get_db()
    chave_falha = usuario + "|" + _ip_cliente()
    if _login_bloqueado(db, chave_falha):
        return jsonify({"erro": "Muitas tentativas. Aguarde %d minutos e tente de novo." % LOGIN_JANELA_MIN}), 429
    row = db.execute(
        "SELECT u.*, p.slug as perfil_slug, p.nome as perfil_nome "
        "FROM usuarios u JOIN perfis p ON p.id = u.perfil_id "
        "WHERE lower(u.usuario) = ? AND u.ativo = 1", (usuario,)
    ).fetchone()

    if not row:
        _login_registrar_falha(db, chave_falha)
        return jsonify({"erro": "Usuário ou senha incorretos"}), 401

    u = dict(row)
    h = _hash_senha(senha, u["salt"])
    if not secrets.compare_digest(h, u["senha_hash"]):
        _login_registrar_falha(db, chave_falha)
        return jsonify({"erro": "Usuário ou senha incorretos"}), 401
    db.execute("DELETE FROM login_falhas WHERE chave = ?", (chave_falha,))

    token = gerar_token(u["id"], u["perfil_slug"])
    g.usuario_id = u["id"]
    logar(db, "login")
    db.commit()

    return jsonify({
        "token":          token,
        "usuario_id":     u["id"],
        "nome":           u["nome"],
        "perfil":         u["perfil_slug"],
        "perfil_nome":    u["perfil_nome"],
        "primeiro_acesso": bool(u["primeiro_acesso"]),
        "permissoes":     _perm_lista(u.get("permissoes")),
    })


@app.route("/api/backup/ultimo", methods=["GET"])
@requer_auth("admin")
def baixar_ultimo_backup():
    """Entrega a cópia de segurança mais recente (só admin), para guardar fora do servidor."""
    import backup_db
    pasta = backup_db.DESTINO
    try:
        arquivos = sorted(f for f in os.listdir(pasta) if f.startswith("operacional-") and f.endswith(".db.gz"))
    except OSError:
        arquivos = []
    if not arquivos:
        return jsonify({"erro": "Ainda não há cópia de segurança. Ela é criada no primeiro acesso do dia."}), 404
    caminho = os.path.join(pasta, arquivos[-1])
    logar(get_db(), "baixou_backup")
    get_db().commit()
    return send_file(caminho, as_attachment=True, download_name=arquivos[-1], mimetype="application/gzip")


@app.route("/api/auth/trocar-senha", methods=["POST"])
@requer_auth()
def trocar_senha():
    data        = request.get_json() or {}
    senha_atual = data.get("senha_atual") or ""
    senha_nova  = data.get("senha_nova")  or ""

    if len(senha_nova) < 8:
        return jsonify({"erro": "A nova senha deve ter pelo menos 8 caracteres"}), 400

    db  = get_db()
    u   = db.execute("SELECT * FROM usuarios WHERE id = ?", (g.usuario_id,)).fetchone()
    u   = dict(u)
    h   = _hash_senha(senha_atual, u["salt"])
    if h != u["senha_hash"]:
        return jsonify({"erro": "Senha atual incorreta"}), 400

    salt     = secrets.token_hex(16)
    novo_hash = _hash_senha(senha_nova, salt)
    db.execute(
        "UPDATE usuarios SET senha_hash=?, salt=?, primeiro_acesso=0 WHERE id=?",
        (novo_hash, salt, g.usuario_id)
    )
    logar(db, "trocar_senha")
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/auth/me", methods=["GET"])
@requer_auth()
def me():
    db = get_db()
    u  = usuario_atual(db)
    if not u:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    u.pop("senha_hash", None)
    u.pop("salt", None)
    u["permissoes"] = _perm_lista(u.get("permissoes"))
    return jsonify(u)

# ─── Rotas de tarefas ─────────────────────────────────────────────────────────
STATUS_VALIDOS    = ["Pendente","Em andamento","Aguardando peça","Aguardando cliente",
                     "Aguardando agendamento","Agendado","Concluído","Atrasado"]
PRIORIDADE_VALIDA = ["Normal","Alta","Urgente"]

@app.route("/api/tarefas", methods=["GET"])
@requer_auth()
def listar_tarefas():
    db     = get_db()
    perfil = g.perfil

    # Admin vê todas; outros só as próprias
    if perfil == "admin":
        rows = db.execute("""
            SELECT t.*, u.nome as responsavel_nome, p.slug as responsavel_perfil,
                   o.numero_gspn, o.tipo as os_tipo
            FROM tarefas t
            JOIN usuarios u ON u.id = t.responsavel_id
            JOIN perfis p ON p.id = u.perfil_id
            LEFT JOIN ordens o ON o.id = t.ordem_id
            ORDER BY
                CASE t.prioridade WHEN 'Urgente' THEN 1 WHEN 'Alta' THEN 2 ELSE 3 END,
                t.data_vencimento ASC NULLS LAST,
                t.criado_em DESC
        """).fetchall()
    else:
        rows = db.execute("""
            SELECT t.*, u.nome as responsavel_nome, p.slug as responsavel_perfil,
                   o.numero_gspn, o.tipo as os_tipo
            FROM tarefas t
            JOIN usuarios u ON u.id = t.responsavel_id
            JOIN perfis p ON p.id = u.perfil_id
            LEFT JOIN ordens o ON o.id = t.ordem_id
            WHERE t.responsavel_id = ?
            ORDER BY
                CASE t.prioridade WHEN 'Urgente' THEN 1 WHEN 'Alta' THEN 2 ELSE 3 END,
                t.data_vencimento ASC NULLS LAST,
                t.criado_em DESC
        """, (g.usuario_id,)).fetchall()

    tarefas = rows_to_list(rows)

    # Marcar atrasadas automaticamente
    hoje_str = hoje()
    for t in tarefas:
        if (t["data_vencimento"] and t["data_vencimento"] < hoje_str
                and t["status"] not in ("Concluído",)):
            t["atrasada"] = True
        else:
            t["atrasada"] = False

    return jsonify(tarefas)


@app.route("/api/tarefas", methods=["POST"])
@requer_auth("admin", "balcao", "inhome", "estoque", "dtv", "mx", "administrativo")
def criar_tarefa():
    data = request.get_json() or {}
    db   = get_db()

    titulo = (data.get("titulo") or "").strip()
    if not titulo:
        return jsonify({"erro": "Título obrigatório"}), 400
    _e = validacao.tarefa(titulo, data.get("data_vencimento"))
    if _e:
        return jsonify({"erro": _e}), 400

    # Responsável: admin pode atribuir a qualquer um; outros só a si mesmo
    responsavel_id = data.get("responsavel_id") or g.usuario_id
    if g.perfil != "admin":
        responsavel_id = g.usuario_id

    cur = db.execute("""
        INSERT INTO tarefas
            (titulo, descricao, proxima_acao, status, prioridade,
             responsavel_id, ordem_id, data_vencimento)
        VALUES (?,?,?,?,?,?,?,?)
    """, (
        titulo,
        data.get("descricao"),
        data.get("proxima_acao"),
        data.get("status", "Pendente"),
        data.get("prioridade", "Normal"),
        responsavel_id,
        data.get("ordem_id"),
        data.get("data_vencimento"),
    ))
    db.commit()
    logar(db, "criar_tarefa", "tarefas", cur.lastrowid)
    db.commit()

    tarefa = row_to_dict(db.execute("SELECT * FROM tarefas WHERE id=?", (cur.lastrowid,)).fetchone())
    return jsonify(tarefa), 201


@app.route("/api/tarefas/<int:tid>", methods=["PATCH"])
@requer_auth()
def atualizar_tarefa(tid):
    db    = get_db()
    t     = db.execute("SELECT * FROM tarefas WHERE id=?", (tid,)).fetchone()
    if not t:
        return jsonify({"erro": "Tarefa não encontrada"}), 404

    # Verificar acesso
    if g.perfil != "admin" and t["responsavel_id"] != g.usuario_id:
        return jsonify({"erro": "Acesso negado"}), 403

    data     = request.get_json() or {}
    campos   = {}
    if "titulo"         in data: campos["titulo"]         = data["titulo"]
    if "descricao"      in data: campos["descricao"]      = data["descricao"]
    if "proxima_acao"   in data: campos["proxima_acao"]   = data["proxima_acao"]
    if "status"         in data: campos["status"]         = data["status"]
    if "prioridade"     in data: campos["prioridade"]     = data["prioridade"]
    if "data_vencimento"in data: campos["data_vencimento"]= data["data_vencimento"]
    if "ordem_id"       in data and g.perfil == "admin":
        campos["ordem_id"] = data["ordem_id"]

    if data.get("status") == "Concluído":
        campos["concluida_em"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if not campos:
        return jsonify({"erro": "Nenhum campo para atualizar"}), 400

    campos["atualizado_em"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    set_clause = ", ".join(f"{k}=?" for k in campos)
    db.execute(f"UPDATE tarefas SET {set_clause} WHERE id=?", (*campos.values(), tid))
    logar(db, "atualizar_tarefa", "tarefas", tid, campos)
    db.commit()

    tarefa = row_to_dict(db.execute("SELECT * FROM tarefas WHERE id=?", (tid,)).fetchone())
    return jsonify(tarefa)


@app.route("/api/tarefas/<int:tid>", methods=["DELETE"])
@requer_auth("admin")
def deletar_tarefa(tid):
    db = get_db()
    db.execute("DELETE FROM tarefas WHERE id=?", (tid,))
    logar(db, "deletar_tarefa", "tarefas", tid)
    db.commit()
    return jsonify({"ok": True})

# ─── Rotas de OS ──────────────────────────────────────────────────────────────
TIPO_OS_VALIDOS  = ["balcao", "inhome", "dtv", "mx"]
PERFIL_TIPO_MAP  = {
    "balcao":  ["balcao", "admin"],
    "inhome":  ["inhome", "admin"],
    "dtv":     ["dtv",    "admin"],
    "mx":      ["mx",     "admin"],
    "estoque": ["balcao", "inhome", "dtv", "mx", "admin"],  # estoque vê todas
}

@app.route("/api/ordens", methods=["GET"])
@requer_auth()
def listar_ordens():
    db     = get_db()
    perfil = g.perfil

    if perfil == "admin":
        rows = db.execute("""
            SELECT o.*,
                   u1.nome as tecnico_nome,
                   u2.nome as atendente_nome
            FROM ordens o
            LEFT JOIN usuarios u1 ON u1.id = o.tecnico_id
            LEFT JOIN usuarios u2 ON u2.id = o.atendente_id
            ORDER BY o.data_entrada DESC
        """).fetchall()
    elif perfil == "estoque":
        rows = db.execute("""
            SELECT o.*,
                   u1.nome as tecnico_nome,
                   u2.nome as atendente_nome
            FROM ordens o
            LEFT JOIN usuarios u1 ON u1.id = o.tecnico_id
            LEFT JOIN usuarios u2 ON u2.id = o.atendente_id
            ORDER BY o.data_entrada DESC
        """).fetchall()
    elif perfil in ("balcao", "inhome"):
        rows = db.execute("""
            SELECT o.*,
                   u1.nome as tecnico_nome,
                   u2.nome as atendente_nome
            FROM ordens o
            LEFT JOIN usuarios u1 ON u1.id = o.tecnico_id
            LEFT JOIN usuarios u2 ON u2.id = o.atendente_id
            WHERE o.tipo = ? OR o.atendente_id = ?
            ORDER BY o.data_entrada DESC
        """, (perfil, g.usuario_id)).fetchall()
    elif perfil in ("dtv", "mx"):
        rows = db.execute("""
            SELECT o.*,
                   u1.nome as tecnico_nome,
                   u2.nome as atendente_nome
            FROM ordens o
            LEFT JOIN usuarios u1 ON u1.id = o.tecnico_id
            LEFT JOIN usuarios u2 ON u2.id = o.atendente_id
            WHERE o.tipo = ?
            ORDER BY o.data_entrada DESC
        """, (perfil,)).fetchall()
    else:
        rows = []

    ordens = rows_to_list(rows)
    hoje_str = hoje()
    for o in ordens:
        if o["data_prazo"] and o["data_prazo"] < hoje_str and o["status"] not in ("Concluído",):
            o["atrasada"] = True
        else:
            o["atrasada"] = False
        dias = None
        if o["data_entrada"]:
            try:
                d = datetime.strptime(o["data_entrada"], "%Y-%m-%d")
                dias = (datetime.now() - d).days
            except:
                pass
        o["dias_em_aberto"] = dias

    return jsonify(ordens)


@app.route("/api/ordens", methods=["POST"])
@requer_auth("admin", "balcao", "inhome", "dtv", "mx")
def criar_ordem():
    data = request.get_json() or {}
    db   = get_db()

    numero_gspn = (data.get("numero_gspn") or "").strip()
    if not numero_gspn:
        return jsonify({"erro": "Número GSPN obrigatório"}), 400
    _e = validacao.ordem(numero_gspn, data.get("cliente_tel"))
    if _e:
        return jsonify({"erro": _e}), 400

    tipo = (data.get("tipo") or "balcao").lower()
    if tipo not in TIPO_OS_VALIDOS:
        return jsonify({"erro": f"Tipo inválido. Use: {TIPO_OS_VALIDOS}"}), 400

    # Calcular prazo
    prazo_dias = data.get("prazo_dias")
    if prazo_dias is None:
        prazo_dias = 7 if tipo == "inhome" else 3
    data_prazo = None
    try:
        data_prazo = (datetime.now() + timedelta(days=int(prazo_dias))).strftime("%Y-%m-%d")
    except:
        pass

    cur = db.execute("""
        INSERT INTO ordens
            (numero_gspn, numero_ssam, cliente_nome, cliente_tel, cliente_end,
             produto, defeito, tipo, status, prioridade, prazo_dias, data_prazo,
             tecnico_id, atendente_id, observacoes)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (
        numero_gspn,
        data.get("numero_ssam"),
        data.get("cliente_nome"),
        data.get("cliente_tel"),
        data.get("cliente_end"),
        data.get("produto"),
        data.get("defeito"),
        tipo,
        data.get("status", "Pendente"),
        data.get("prioridade", "Normal"),
        prazo_dias,
        data_prazo,
        data.get("tecnico_id"),
        data.get("atendente_id") or g.usuario_id,
        data.get("observacoes"),
    ))
    db.commit()
    logar(db, "criar_ordem", "ordens", cur.lastrowid, {"numero_gspn": numero_gspn})
    db.commit()

    ordem = row_to_dict(db.execute("SELECT * FROM ordens WHERE id=?", (cur.lastrowid,)).fetchone())
    return jsonify(ordem), 201


@app.route("/api/ordens/<int:oid>", methods=["PATCH"])
@requer_auth()
def atualizar_ordem(oid):
    db = get_db()
    o  = db.execute("SELECT * FROM ordens WHERE id=?", (oid,)).fetchone()
    if not o:
        return jsonify({"erro": "OS não encontrada"}), 404

    # Verificar acesso por tipo
    perfil = g.perfil
    o      = dict(o)
    if perfil not in ("admin", "estoque"):
        tipo_map = {"balcao": "balcao", "inhome": "inhome", "dtv": "dtv", "mx": "mx"}
        if perfil in tipo_map and o["tipo"] != tipo_map[perfil]:
            return jsonify({"erro": "Acesso negado para esta OS"}), 403

    data   = request.get_json() or {}
    campos = {}
    for f in ("numero_ssam","cliente_nome","cliente_tel","cliente_end",
              "produto","defeito","status","prioridade","observacoes","data_prazo"):
        if f in data:
            campos[f] = data[f]
    if "tecnico_id" in data and perfil == "admin":
        campos["tecnico_id"] = data["tecnico_id"]

    if not campos:
        return jsonify({"erro": "Nenhum campo para atualizar"}), 400

    campos["atualizado_em"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    set_clause = ", ".join(f"{k}=?" for k in campos)
    db.execute(f"UPDATE ordens SET {set_clause} WHERE id=?", (*campos.values(), oid))
    logar(db, "atualizar_ordem", "ordens", oid, campos)
    db.commit()

    ordem = row_to_dict(db.execute("SELECT * FROM ordens WHERE id=?", (oid,)).fetchone())
    return jsonify(ordem)

# ─── Rotas de peças (estoque) ─────────────────────────────────────────────────
@app.route("/api/pecas", methods=["GET"])
@requer_auth("admin", "estoque")
def listar_pecas():
    db   = get_db()
    rows = db.execute("""
        SELECT p.*, o.numero_gspn, uc.nome AS conferida_por_nome
        FROM pecas p
        LEFT JOIN ordens o ON o.id = p.ordem_id
        LEFT JOIN usuarios uc ON uc.id = p.conferida_por
        WHERE p.saiu_gspn_em IS NULL OR ? = '1'
        ORDER BY p.data_entrada ASC
    """, (request.args.get("saidas", ""),)).fetchall()
    pecas    = rows_to_list(rows)
    ult = {r["peca_id"]: r for r in rows_to_list(db.execute("""
        SELECT m.peca_id, m.acao, m.criado_em, u.nome AS por FROM pecas_mov m
        LEFT JOIN usuarios u ON u.id = m.usuario_id
        WHERE m.id IN (SELECT MAX(id) FROM pecas_mov GROUP BY peca_id)""").fetchall())}
    hoje_str = hoje()
    tec = {}
    for r in db.execute("SELECT codigo, tecnico, quantidade FROM pecas_tecnico ORDER BY tecnico").fetchall():
        tec.setdefault(r["codigo"], []).append({"nome": r["tecnico"], "quantidade": r["quantidade"]})
    # estoque do técnico lido do GSPN por pessoa (Estoque Geral > Estoque do técnico): também conta como "com nome"
    for r in db.execute("SELECT codigo, tecnico, quantidade FROM pecas_tecnico_gspn WHERE quantidade > 0 ORDER BY tecnico").fetchall():
        lst = tec.setdefault(r["codigo"], [])
        if not any(x["nome"] == r["tecnico"] for x in lst):
            lst.append({"nome": r["tecnico"], "quantidade": r["quantidade"]})
    cus = {}
    for r in db.execute("SELECT codigo, pedido, data_pedido, valor_unit FROM pecas_custo ORDER BY COALESCE(data_pedido,'') ASC, id ASC").fetchall():
        cus[r["codigo"]] = r   # o último pedido por data fica
    for peca in pecas:
        peca["tecnicos"] = tec.get(peca["codigo"], [])
        c_ = cus.get(peca["codigo"])
        peca["custo_real"] = c_["valor_unit"] if c_ else None
        peca["custo_real_pedido"] = c_["pedido"] if c_ else None
        peca["custo_real_data"] = c_["data_pedido"] if c_ else None
        try:
            d    = datetime.strptime(peca["data_entrada"], "%Y-%m-%d")
            dias = (datetime.now() - d).days
            peca["dias_em_estoque"] = dias
            if dias > 90:
                peca["alerta"] = "critico"
            elif dias > 60:
                peca["alerta"] = "alto"
            elif dias > 45:
                peca["alerta"] = "atencao"
            else:
                peca["alerta"] = None
        except:
            peca["dias_em_estoque"] = None
            peca["alerta"]          = None

        u_ = ult.get(peca["id"])
        peca["ultima_acao"] = ACOES_MOV.get(u_["acao"], u_["acao"]) if u_ else None
        peca["ultima_por"]  = u_["por"] if u_ else None
        peca["ultima_em"]   = u_["criado_em"] if u_ else None
        if peca["prazo_devolucao"] and peca["prazo_devolucao"] < hoje_str:
            peca["devolucao_atrasada"] = True
        else:
            peca["devolucao_atrasada"] = False

    return jsonify(pecas)


@app.route("/api/pecas", methods=["POST"])
@requer_auth("admin", "estoque")
def criar_peca():
    data = request.get_json() or {}
    db   = get_db()

    codigo = (data.get("codigo") or "").strip()
    desc   = (data.get("descricao") or "").strip()
    if not codigo or not desc:
        return jsonify({"erro": "Código e descrição obrigatórios"}), 400
    _e = validacao.peca(codigo, desc, data.get("quantidade") or 1, data.get("data_entrada"), data.get("prazo_devolucao"))
    if _e:
        return jsonify({"erro": _e}), 400

    cur = db.execute("""
        INSERT INTO pecas (codigo, descricao, quantidade, data_entrada, ordem_id,
                           status, prazo_devolucao, observacoes)
        VALUES (?,?,?,?,?,?,?,?)
    """, (
        codigo, desc,
        data.get("quantidade", 1),
        data.get("data_entrada", hoje()),
        data.get("ordem_id"),
        data.get("status", "disponivel"),
        data.get("prazo_devolucao"),
        data.get("observacoes"),
    ))
    db.execute("INSERT INTO pecas_mov (peca_id, acao, quantidade, obs, usuario_id) VALUES (?,?,?,?,?)",
               (cur.lastrowid, "recebida", data.get("quantidade", 1), "Registro da peça no estoque", g.usuario_id))
    db.commit()
    logar(db, "criar_peca", "pecas", cur.lastrowid)
    db.commit()
    peca = row_to_dict(db.execute("SELECT * FROM pecas WHERE id=?", (cur.lastrowid,)).fetchone())
    return jsonify(peca), 201


@app.route("/api/pecas/<int:pid>", methods=["PATCH"])
@requer_auth("admin", "estoque")
def atualizar_peca(pid):
    db   = get_db()
    data = request.get_json() or {}

    campos = {}
    for f in ("status","prazo_devolucao","quantidade","observacoes","ordem_id"):
        if f in data:
            campos[f] = data[f]
    if "contigo" in data:
        campos["contigo"] = 1 if data["contigo"] else 0
        campos["contigo_em"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S") if campos["contigo"] else None
        campos["contigo_por"] = g.usuario_id if campos["contigo"] else None
    if not campos:
        return jsonify({"erro": "Nenhum campo"}), 400

    set_clause = ", ".join(f"{k}=?" for k in campos)
    db.execute(f"UPDATE pecas SET {set_clause} WHERE id=?", (*campos.values(), pid))
    _acao = {"devolver": "separada_devolucao", "devolvida": "devolvida"}.get(campos.get("status"))
    if _acao:
        db.execute("INSERT INTO pecas_mov (peca_id, acao, usuario_id, obs) VALUES (?,?,?,?)",
                   (pid, _acao, g.usuario_id, "Status alterado na lista do estoque"))
    logar(db, "atualizar_peca", "pecas", pid, campos)
    db.commit()
    peca = row_to_dict(db.execute("SELECT * FROM pecas WHERE id=?", (pid,)).fetchone())
    return jsonify(peca)

def _gravar_tecnicos(db, cod, it):
    """Estoque técnico por pessoa. Só mexe quando a leitura trouxe a lista 'tecnicos' (nunca apaga por omissão)."""
    if not isinstance(it.get("tecnicos"), list):
        return
    db.execute("DELETE FROM pecas_tecnico WHERE codigo=?", (cod,))
    for t in it["tecnicos"]:
        nome = (t.get("nome") or "").strip()
        q = int(t.get("quantidade") or 0)
        if nome and q > 0:
            db.execute("INSERT OR REPLACE INTO pecas_tecnico (codigo, tecnico, quantidade, lida_em) VALUES (?,?,?,datetime('now'))",
                       (cod, nome, q))


def _custos_ingest(corpo):
    """Custo real = valor lido DENTRO do pedido (com imposto). Fica gravado por pedido e nunca é alterado depois."""
    novos = ignorados = 0
    db = get_db()
    for it in (corpo.get("itens") or []):
        cod = (it.get("codigo") or "").strip()
        ped = (it.get("pedido") or "").strip()
        try:
            val = float(it.get("valor_unit"))
        except (TypeError, ValueError):
            continue
        if not cod or not ped or val <= 0:
            continue
        dp = it.get("data_pedido") or None
        if dp and "." in dp:
            p = dp.split(".")
            dp = f"{p[2]}-{p[0]}-{p[1]}" if len(p) == 3 else None
        cur = db.execute("INSERT OR IGNORE INTO pecas_custo (codigo, pedido, data_pedido, valor_unit, quantidade) VALUES (?,?,?,?,?)",
                         (cod, ped, dp, val, it.get("quantidade")))
        if cur.rowcount:
            novos += 1
        else:
            ignorados += 1
    db.commit()
    return {"ok": True, "novos": novos, "ja_existiam": ignorados}, 200


@app.route("/api/pecas/tecnicos", methods=["POST"])
@requer_auth("admin")
def importar_estoque_tecnico():
    """Estoque dos técnicos lido do GSPN (Estoque Geral > Estoque do técnico), uma lista por técnico.
    Só substitui o estoque de um técnico quando ele vem em 'consultados' (consulta completa dele); os demais ficam como estavam."""
    b = getattr(g, "_corpo", None) or request.get_json(silent=True) or {}
    itens = b.get("itens") or []
    consultados = [str(x) for x in (b.get("consultados") or [])]
    if not isinstance(itens, list) or not consultados:
        return jsonify({"erro": "Envie 'itens' e 'consultados' (códigos dos técnicos lidos por inteiro)."}), 400
    db = get_db()
    for ct in consultados:
        db.execute("DELETE FROM pecas_tecnico_gspn WHERE cod_tecnico=?", (ct,))
    n = 0
    for it in itens:
        cod, ct, nome = (it.get("codigo") or "").strip(), str(it.get("cod_tec") or "").strip(), (it.get("tecnico") or "").strip()
        if not cod or not ct or not nome or ct not in consultados:
            continue
        db.execute("""INSERT OR REPLACE INTO pecas_tecnico_gspn (codigo, descricao, tecnico, cod_tecnico, quantidade, custo_medio, lida_em)
                      VALUES (?,?,?,?,?,?,datetime('now'))""",
                   (cod, (it.get("descricao") or "").strip(), nome, ct, int(it.get("quantidade") or 0), it.get("map")))
        n += 1
    db.commit()
    return jsonify({"ok": True, "linhas": n, "tecnicos": len(consultados)})


@app.route("/api/pecas/tecnicos", methods=["GET"])
@requer_auth("admin", "estoque")
def listar_estoque_tecnico():
    db = get_db()
    rows = rows_to_list(db.execute("""SELECT codigo, descricao, tecnico, quantidade, custo_medio, lida_em
                                      FROM pecas_tecnico_gspn WHERE quantidade > 0 ORDER BY tecnico, codigo""").fetchall())
    return jsonify(rows)


@app.route("/api/pecas/custos", methods=["POST"])
@requer_auth("admin")
def importar_custos_pecas():
    b = getattr(g, "_corpo", None) or request.get_json(silent=True) or {}
    r = _custos_ingest(b)
    return jsonify(r[0]), r[1]


@app.route("/api/pecas/importar-gspn", methods=["POST"])
@requer_auth("admin")
def importar_pecas_gspn():
    """Recebe o estoque JÁ LIDO do GSPN (somente leitura lá). Marca origem=GSPN e não conferido fisicamente.
    Chave única: código da peça. Reimportar só atualiza os dados do GSPN; nunca apaga nem duplica."""
    b = getattr(g, "_corpo", None) or request.get_json(silent=True) or {}
    itens = b.get("itens") or []
    db = get_db()
    novos = atualizados = 0
    vistos = set()
    for it in itens:
        cod = (it.get("codigo") or "").strip()
        if not cod:
            continue
        vistos.add(cod)
        desc = (it.get("descricao") or "").strip() or cod
        if "JIG" in desc.upper():   # JIGs (ferramentas) não entram no estoque de peças
            continue
        total = int(it.get("qtd_total") or 0)
        tec = int(it.get("qtd_tecnico") or 0)
        loc = (it.get("localizacao") or "").strip() or None
        val = it.get("valor_unit")
        mod = it.get("modificado") or None
        ex = db.execute("SELECT id, saiu_gspn_em FROM pecas WHERE codigo=? AND origem='GSPN'", (cod,)).fetchone()
        if ex:
            mexiu = db.execute("SELECT COUNT(*) FROM pecas_mov WHERE peca_id=? AND acao NOT IN ('conferida','saiu_gspn','voltou_gspn')", (ex["id"],)).fetchone()[0]
            if ex["saiu_gspn_em"]:   # tinha saído do GSPN e voltou a aparecer: volta ao estoque com a quantidade que o GSPN diz
                db.execute("UPDATE pecas SET saiu_gspn_em=NULL, quantidade=? WHERE id=?", (total, ex["id"]))
                db.execute("INSERT INTO pecas_mov (peca_id, acao, quantidade, obs, usuario_id) VALUES (?,?,?,?,?)",
                           (ex["id"], "voltou_gspn", total, "Voltou a aparecer no Estoque Geral do GSPN.", g.usuario_id))
            if mexiu:   # funcionário já mexeu: só atualiza o que o GSPN diz, sem sobrescrever a quantidade do sistema
                db.execute("UPDATE pecas SET qtd_gspn=?, qtd_tecnico=?, localizacao=?, valor_unit=?, gspn_modificado=? WHERE id=?",
                           (total, tec, loc, val, mod, ex["id"]))
            else:
                db.execute("UPDATE pecas SET descricao=?, quantidade=?, qtd_gspn=?, qtd_tecnico=?, localizacao=?, valor_unit=?, gspn_modificado=? WHERE id=?",
                           (desc, total, total, tec, loc, val, mod, ex["id"]))
            atualizados += 1
            _gravar_tecnicos(db, cod, it)
        else:
            db.execute("""INSERT INTO pecas (codigo, descricao, quantidade, data_entrada, status, origem, qtd_gspn, qtd_tecnico,
                                             localizacao, valor_unit, gspn_modificado, observacoes)
                          VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (cod, desc, total, mod or hoje(), "disponivel", "GSPN", total, tec, loc, val, mod,
                        "Lido do Estoque Geral do GSPN. Ainda não conferido fisicamente."))
            novos += 1
            _gravar_tecnicos(db, cod, it)
    # Regra do gerente (03/12/2026): peça que não existe mais no Estoque Geral do GSPN foi usada, então sai do estoque do painel.
    # Só vale quando a leitura é COMPLETA (leu exatamente o total que o GSPN mostra): leitura parcial nunca tira peça.
    # Nada é apagado: a peça fica com quantidade 0, marcada com a data da saída, e o histórico guarda quanto havia.
    saidas, saidas_bloqueadas = 0, 0
    if b.get("escopo_completo") and vistos:
        ativas = db.execute("SELECT id, codigo, quantidade FROM pecas WHERE origem='GSPN' AND saiu_gspn_em IS NULL").fetchall()
        fora = [r for r in ativas if r["codigo"] not in vistos]
        if ativas and len(fora) > 0.5 * len(ativas):
            saidas_bloqueadas = len(fora)   # mais da metade sumiria de uma vez: parece leitura errada, não tira nada
        else:
            for r in fora:
                db.execute("UPDATE pecas SET quantidade=0, qtd_gspn=0, qtd_tecnico=0, saiu_gspn_em=datetime('now','-3 hours') WHERE id=?", (r["id"],))
                db.execute("INSERT INTO pecas_mov (peca_id, acao, quantidade, obs, usuario_id) VALUES (?,?,?,?,?)",
                           (r["id"], "saiu_gspn", r["quantidade"], "Não aparece mais no Estoque Geral do GSPN: considerada usada (havia %s no painel)." % r["quantidade"], g.usuario_id))
                saidas += 1
    logar(db, "importar_estoque_gspn", "pecas", None, {"novos": novos, "atualizados": atualizados, "saidas": saidas, "saidas_bloqueadas": saidas_bloqueadas})
    db.commit()
    return jsonify({"ok": True, "novos": novos, "atualizados": atualizados, "saidas": saidas, "saidas_bloqueadas": saidas_bloqueadas})


@app.route("/api/pecas/<int:pid>/mov", methods=["GET"])
@requer_auth("admin", "estoque")
def listar_mov_peca(pid):
    db = get_db()
    rows = db.execute("""SELECT m.id, m.acao, m.quantidade, m.obs, m.criado_em, u.nome AS por
                         FROM pecas_mov m LEFT JOIN usuarios u ON u.id = m.usuario_id
                         WHERE m.peca_id=? ORDER BY m.id DESC""", (pid,)).fetchall()
    out = rows_to_list(rows)
    for r in out:
        r["acao_nome"] = ACOES_MOV.get(r["acao"], r["acao"])
    return jsonify(out)


@app.route("/api/pecas/<int:pid>/mov", methods=["POST"])
@requer_auth("admin", "estoque")
def anotar_mov_peca(pid):
    """Anotação física do estoque: quem fez, o quê, quanto e quando (data/hora de Brasília)."""
    data = request.get_json() or {}
    db   = get_db()
    peca = db.execute("SELECT * FROM pecas WHERE id=?", (pid,)).fetchone()
    if not peca:
        return jsonify({"erro": "Peça não encontrada"}), 404
    acao = data.get("acao")
    if acao not in ACOES_MOV:
        return jsonify({"erro": "Ação inválida"}), 400
    try:
        qtd = int(data.get("quantidade")) if data.get("quantidade") not in (None, "") else None
    except (TypeError, ValueError):
        return jsonify({"erro": "Quantidade inválida"}), 400
    if qtd is not None and qtd < 0:
        return jsonify({"erro": "Quantidade inválida"}), 400
    atual = peca["quantidade"]
    novo  = atual
    if acao in ("usada", "devolvida", "separada_devolucao"):
        if not qtd or qtd > atual:
            return jsonify({"erro": f"Informe uma quantidade de 1 a {atual}"}), 400
    if acao == "usada":
        novo = atual - qtd
    elif acao == "recebida":
        if not qtd:
            return jsonify({"erro": "Informe a quantidade recebida"}), 400
        novo = atual + qtd
    elif acao == "ajuste":
        if qtd is None:
            return jsonify({"erro": "Informe a quantidade correta"}), 400
        novo = qtd
    obs = (data.get("obs") or "").strip()[:500] or None
    if acao in ("ajuste",) and not obs:
        return jsonify({"erro": "Explique o motivo do ajuste"}), 400

    campos = {"quantidade": novo}
    if acao == "conferida":
        campos.update({"conferida_qtd": qtd, "conferida_em": (datetime.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S"),
                       "conferida_por": g.usuario_id})
    if acao == "separada_devolucao":
        campos["status"] = "devolver"
    elif acao == "devolvida":
        campos["status"] = "devolvida"
    db.execute(f"UPDATE pecas SET {', '.join(k + '=?' for k in campos)} WHERE id=?", (*campos.values(), pid))
    db.execute("INSERT INTO pecas_mov (peca_id, acao, quantidade, obs, usuario_id) VALUES (?,?,?,?,?)",
               (pid, acao, qtd, obs, g.usuario_id))
    logar(db, "anotar_estoque", "pecas", pid, {"acao": acao, "quantidade": qtd})
    db.commit()
    return jsonify({"ok": True, "quantidade": novo})


# ─── Rotas de usuários (admin) ────────────────────────────────────────────────
@app.route("/api/usuarios", methods=["GET"])
@requer_auth("admin")
def listar_usuarios():
    db   = get_db()
    rows = db.execute("""
        SELECT u.id, u.nome, u.usuario, u.perfil_id, u.ativo,
               u.primeiro_acesso, u.criado_em, u.categorias, u.permissoes,
               p.nome as perfil_nome, p.slug as perfil_slug
        FROM usuarios u JOIN perfis p ON p.id = u.perfil_id
        ORDER BY u.perfil_id, u.nome
    """).fetchall()
    lista = rows_to_list(rows)
    for x in lista:
        x["permissoes"] = _perm_lista(x.get("permissoes"))
    return jsonify(lista)


def _senha_provisoria():
    """Senha provisória aleatória (sem caracteres confusos) para usuário novo ou redefinição."""
    alfabeto = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alfabeto) for _ in range(10))


@app.route("/api/usuarios", methods=["POST"])
@requer_auth("admin")
def criar_usuario():
    data     = request.get_json() or {}
    db       = get_db()
    nome     = (data.get("nome") or "").strip()
    usuario  = (data.get("usuario") or "").strip().lower()
    perfil_id= data.get("perfil_id")

    if not nome or not usuario or not perfil_id:
        return jsonify({"erro": "Nome, usuário e perfil obrigatórios"}), 400
    _e = validacao.usuario(nome, usuario)
    if _e:
        return jsonify({"erro": _e}), 400

    # Senha provisória aleatória, mostrada uma única vez a quem cria; o usuário troca no 1º acesso
    senha    = _senha_provisoria()
    salt     = secrets.token_hex(16)
    hash_    = _hash_senha(senha, salt)

    try:
        cur = db.execute(
            "INSERT INTO usuarios (nome, usuario, senha_hash, salt, perfil_id, primeiro_acesso, categorias) VALUES (?,?,?,?,?,1,?)",
            (nome, usuario, hash_, salt, perfil_id, (data.get("categorias") or None))
        )
        db.commit()
        logar(db, "criar_usuario", "usuarios", cur.lastrowid)
        db.commit()
    except sqlite3.IntegrityError:
        return jsonify({"erro": "Usuário já existe"}), 409

    return jsonify({"id": cur.lastrowid, "nome": nome, "usuario": usuario, "senha_provisoria": senha}), 201


@app.route("/api/usuarios/<int:uid>", methods=["PATCH"])
@requer_auth("admin")
def atualizar_usuario(uid):
    data  = request.get_json() or {}
    db    = get_db()
    campos = {}
    if "nome"      in data: campos["nome"]      = data["nome"]
    if "ativo"     in data: campos["ativo"]     = int(data["ativo"])
    if "perfil_id" in data:
        try:
            novo_perfil = int(data["perfil_id"])
        except (TypeError, ValueError):
            return jsonify({"erro": "Setor inválido"}), 400
        if not db.execute("SELECT 1 FROM perfis WHERE id=?", (novo_perfil,)).fetchone():
            return jsonify({"erro": "Setor inválido"}), 400
        alvo = db.execute("SELECT perfil_id, ativo FROM usuarios WHERE id=?", (uid,)).fetchone()
        if not alvo:
            return jsonify({"erro": "Usuário não encontrado"}), 404
        if novo_perfil != 1 and alvo["perfil_id"] == 1:
            if str(uid) == str(getattr(g, "usuario_id", "")):
                return jsonify({"erro": "Você não pode tirar o seu próprio acesso de administrador."}), 400
            outros = db.execute("SELECT COUNT(*) FROM usuarios WHERE perfil_id=1 AND ativo=1 AND id<>?", (uid,)).fetchone()[0]
            if outros < 1:
                return jsonify({"erro": "É preciso manter pelo menos um administrador ativo."}), 400
        campos["perfil_id"] = novo_perfil
    if "categorias" in data: campos["categorias"] = data["categorias"] or None
    if "permissoes" in data:
        p = data["permissoes"]
        if p is None:
            campos["permissoes"] = None
        elif isinstance(p, list) and all(isinstance(m, str) and m in MODULOS_VALIDOS for m in p):
            alvo2 = db.execute("SELECT perfil_id FROM usuarios WHERE id=?", (uid,)).fetchone()
            if alvo2 and alvo2["perfil_id"] == 1 and "usuarios" not in p:
                return jsonify({"erro": "Um administrador precisa manter o acesso à tela de Usuários."}), 400
            campos["permissoes"] = json.dumps(sorted(set(p)))
        else:
            return jsonify({"erro": "Lista de acessos inválida"}), 400

    nova_provisoria = None
    if data.get("reset_senha"):
        nova_provisoria = _senha_provisoria()
        salt           = secrets.token_hex(16)
        hash_          = _hash_senha(nova_provisoria, salt)
        campos["senha_hash"]     = hash_
        campos["salt"]           = salt
        campos["primeiro_acesso"]= 1

    if not campos:
        return jsonify({"erro": "Nada para atualizar"}), 400

    set_clause = ", ".join(f"{k}=?" for k in campos)
    db.execute(f"UPDATE usuarios SET {set_clause} WHERE id=?", (*campos.values(), uid))
    logar(db, "atualizar_usuario", "usuarios", uid)
    db.commit()
    resp = {"ok": True}
    if nova_provisoria:
        resp["senha_provisoria"] = nova_provisoria
    return jsonify(resp)

# ─── Dashboard de resumo (admin) ──────────────────────────────────────────────
@app.route("/api/dashboard", methods=["GET"])
@requer_auth("admin")
def dashboard():
    db    = get_db()
    hoje_ = hoje()

    total_os       = db.execute("SELECT COUNT(*) FROM ordens").fetchone()[0]
    os_atrasadas   = db.execute("SELECT COUNT(*) FROM ordens WHERE data_prazo < ? AND status != 'Concluído'", (hoje_,)).fetchone()[0]
    tarefas_hoje   = db.execute("SELECT COUNT(*) FROM tarefas WHERE data_vencimento = ? AND status != 'Concluído'", (hoje_,)).fetchone()[0]
    tarefas_atraso = db.execute("SELECT COUNT(*) FROM tarefas WHERE data_vencimento < ? AND status != 'Concluído'", (hoje_,)).fetchone()[0]
    pecas_criticas = db.execute("SELECT COUNT(*) FROM pecas WHERE date(data_entrada) <= date(?, '-90 days')", (hoje_,)).fetchone()[0]
    pecas_devolver = db.execute("SELECT COUNT(*) FROM pecas WHERE prazo_devolucao < ? AND status != 'devolvida'", (hoje_,)).fetchone()[0]

    por_status = db.execute("""
        SELECT status, COUNT(*) as qtd FROM ordens GROUP BY status
    """).fetchall()

    # Resumo da última consulta ao GSPN (somente leitura; vem das tabelas gspn_*)
    brt  = (datetime.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%d")
    ult  = db.execute("SELECT * FROM gspn_execucoes WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
    gspn = None
    if ult:
        ativas = db.execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1").fetchone()[0]
        atras  = db.execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1 AND app_data IS NOT NULL AND app_data < ?", (brt,)).fetchone()[0]
        gspn = {
            "ultima":       dict(ult),
            "ativas":       ativas,
            "atrasadas":    atras,
            "por_status":   rows_to_list(db.execute("SELECT COALESCE(status,'Sem status') AS status, COUNT(*) AS qtd FROM gspn_os WHERE ativa=1 GROUP BY 1 ORDER BY 2 DESC").fetchall()),
            "por_setor":    rows_to_list(db.execute(f"SELECT {sync_gspn.SETOR_SQL} AS setor, COUNT(*) AS qtd, SUM(CASE WHEN o.app_data IS NOT NULL AND o.app_data < ? THEN 1 ELSE 0 END) AS atrasadas FROM gspn_os o WHERE o.ativa=1 GROUP BY 1 ORDER BY 2 DESC", (brt,)).fetchall()),
            "por_tipo":     rows_to_list(db.execute("SELECT COALESCE(tipo_servico,'Sem tipo') AS tipo, COUNT(*) AS qtd FROM gspn_os WHERE ativa=1 GROUP BY 1 ORDER BY 2 DESC").fetchall()),
            "mais_atrasadas": rows_to_list(db.execute("SELECT so_nro, cliente, modelo, status, app_data FROM gspn_os WHERE ativa=1 AND app_data IS NOT NULL AND app_data < ? ORDER BY app_data LIMIT 8", (brt,)).fetchall()),
        }

    # Totais e status passam a somar as OS cadastradas aqui + as OS pendentes lidas do GSPN
    por_status_d = {r["status"]: r["qtd"] for r in rows_to_list(por_status)}
    if gspn:
        total_os     += gspn["ativas"]
        os_atrasadas += gspn["atrasadas"]
        for r in gspn["por_status"]:
            por_status_d[r["status"]] = por_status_d.get(r["status"], 0) + r["qtd"]
    por_status = [{"status": k, "qtd": v} for k, v in sorted(por_status_d.items(), key=lambda kv: -kv[1])]

    # Quatro números de topo do painel (vencidas, vencem hoje, aguardando peça, balcão sem GSPN)
    vencem_hoje = db.execute("SELECT COUNT(*) FROM ordens WHERE data_prazo = ? AND status != 'Concluído'", (hoje_,)).fetchone()[0]
    aguard_peca = db.execute("SELECT COUNT(*) FROM ordens WHERE status LIKE 'Aguardando pe%'").fetchone()[0]
    if gspn:
        vencem_hoje += db.execute("SELECT COUNT(*) FROM gspn_os WHERE ativa=1 AND app_data = ?", (brt,)).fetchone()[0]
        aguard_peca += db.execute(f"SELECT COUNT(*) FROM gspn_os o WHERE o.ativa=1 AND {sync_gspn.SETOR_SQL}='pecas_chegada'").fetchone()[0]
    try:
        balcao_sem = db.execute("""SELECT COUNT(*) FROM ssam_os WHERE aberta=1 AND situacao<>? AND gspn_checagem='ausente'
            AND date(COALESCE(substr(entrada,1,10), substr(primeira_leitura,1,10))) >= date(?, '-30 days')""",
            (sync_gspn.SSAM_NO_GSPN, brt)).fetchone()[0]
    except Exception:
        balcao_sem = 0

    return jsonify({
        "vencem_hoje":    vencem_hoje,
        "aguardando_peca": aguard_peca,
        "balcao_sem_gspn": balcao_sem,
        "gspn":           gspn,
        "total_os":       total_os,
        "os_atrasadas":   os_atrasadas,
        "tarefas_hoje":   tarefas_hoje,
        "tarefas_atraso": tarefas_atraso,
        "pecas_criticas": pecas_criticas,
        "pecas_devolver": pecas_devolver,
        "os_por_status":  por_status,
    })

@app.route("/api/busca", methods=["GET"])
@requer_auth()
def busca_global():
    return jsonify(busca.buscar(get_db(), request.args.get("q", ""), g.perfil, sync_gspn.SETOR_SQL))

_SEP_PERGUNTAS = re.compile(r"\?\s+(?=\S)|\s+(?:e tamb[eé]m|e depois|al[eé]m disso|e ainda)\s+|\s+e (?=(?:quantas|quantos|quais|qual|quem|quando|onde|me (?:diga|mostre|fale|fala|mostra)))", re.I)


def _dividir_perguntas(texto):
    if re.match(r"^\s*(ensine|aprenda|memorize|errado|errou|incorreto|corre)", texto, re.I):
        return [texto]
    partes = [x.strip(" ?") for x in _SEP_PERGUNTAS.split(texto) if x and x.strip(" ?")]
    partes = [x for x in partes if len(x.split()) >= 2]
    return partes[:3] if 2 <= len(partes) <= 3 else [texto]


@app.route("/api/pergunta", methods=["POST"])
@requer_auth()
def pergunta():
    """Morgana: entende perguntas soltas (erros de digitação, duas perguntas numa) e delega para _pergunta_um."""
    db = get_db(); assistente.garantir_tabelas(db)
    texto = (request.get_json(silent=True) or {}).get("texto", "")[:300]
    try:
        nomes = [r[0].split()[0] for r in db.execute("SELECT nome FROM usuarios").fetchall() if r[0]]
        texto = previsao.corrigir(texto, nomes)
    except Exception:
        pass
    try:
        sg = previsao.seguimento(db, g.usuario_id, texto)
        if sg:
            return jsonify(sg)
    except Exception:
        pass
    partes = _dividir_perguntas(texto)
    if len(partes) == 1:
        resp = _pergunta_um(partes[0])
        try:
            j = resp.get_json()
            if j and j.get("ok") and j.get("resposta"):
                previsao.salvar_ultima(db, g.usuario_id, partes[0], j["resposta"], [x for x in (j.get("linhas") or []) if isinstance(x, str)][:25]); db.commit()
        except Exception:
            pass
        return resp
    rs = [_pergunta_um(t).get_json() for t in partes]
    linhas = []
    for i, r in enumerate(rs, 1):
        linhas.append(f"{i}) {r.get('resposta') or 'Não consegui responder esta parte.'}")
        linhas += [f"    • {x}" for x in (r.get("linhas") or []) if isinstance(x, str)][:6]
    return jsonify({"ok": any(r.get("ok") for r in rs), "tipo": "multi", "resposta": f"Você fez {len(partes)} perguntas numa só. Respondi uma por uma:", "linhas": linhas, "id": rs[-1].get("id")})


def _pergunta_um(texto):
    db = get_db(); assistente.garantir_tabelas(db)
    brt = (datetime.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%d")
    try:
        evolucao.garantir(db); equivalente = evolucao.sinonimo_aprovado(db, texto)
    except Exception:
        equivalente = None
    _u = db.execute("SELECT nome FROM usuarios WHERE id=?", (g.usuario_id,)).fetchone()
    nome = (_u["nome"] if _u else "") or ""
    hora_brt = (datetime.utcnow() - timedelta(hours=3)).hour
    conv = morgana_voz.conversar(texto, nome, g.perfil, hora_brt, brt)
    if conv:
        if conv.get("saudacao"):
            try:
                _obs = [o for o in observador.observar(db, g.perfil, g.usuario_id, brt, hoje(), sync_gspn.SSAM_NO_GSPN, sync_gspn.SETOR_SQL) if o["titulo"] != "Nada urgente agora"]
                if _obs:
                    conv["resposta"] += f" Já que está aqui: o mais importante agora é \"{_obs[0]['titulo']}\"."
            except Exception:
                pass
        conv["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, True, False)
        db.commit()
        return jsonify(conv)
    try:
        import movimento
        mv = movimento.responder(db, texto, brt) if g.perfil in ("admin", "estoque", "balcao") else None
        if mv:
            mv["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, True, False)
            db.commit()
            return jsonify(mv)
    except Exception:
        pass
    try:   # só vai direto ao informativo quando a pessoa fala de documento; o resto é tentado depois dos dados do painel
        import biblioteca
        bb = biblioteca.responder(db, texto) if biblioteca.fala_de_documento(texto) else None
        if bb:
            bb["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, True, False)
            try:
                inteligencia.marcar_resposta_biblioteca(db, bb["id"])
            except Exception:
                pass
            db.commit()
            return jsonify(bb)
    except Exception:
        pass
    try:
        import saber
        sb = saber.responder_fixo(db, texto) or saber.responder_playbook(db, texto, g.perfil)
        if sb:
            sb["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, True, False)
            db.commit()
            return jsonify(sb)
    except Exception:
        pass
    try:   # conversa sobre as 5 automações (só gerente)
        if g.perfil == "admin":
            import tarefas
            rt = tarefas.responder(db, texto, datetime.utcnow() - timedelta(hours=3))
            if rt:
                rt["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, True, False)
                db.commit()
                return jsonify(rt)
    except Exception:
        pass
    try:   # ela conta do próprio diário, lições, objetivos, limitações e história
        import vida
        vv = vida.responder(db, texto, g.perfil, brt)
        if vv:
            vv["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, True, False)
            db.commit()
            return jsonify(vv)
    except Exception:
        pass
    if g.perfil == "admin":
        try:
            import reflexao
            rr = reflexao.responder(db, texto, brt)
            if rr:
                rr["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, True, False)
                db.commit()
                return jsonify(rr)
        except Exception:
            pass
    # Comando do gerente: "ensine: pergunta = resposta" (já vale na hora, só para admin)
    mt = re.match(r"^\s*(?:ensine|aprenda|memorize)\s*:?\s*(.{4,200}?)\s*(?:=>|->|=)\s*(.{4,700})$", texto, re.I | re.S)
    if mt:
        if g.perfil != "admin":
            return jsonify({"ok": False, "resposta": "Só o gerente pode me ensinar direto. Você pode marcar Não ajudou e sugerir a resposta certa: ela vai para aprovação."})
        rid = assistente.propor_regra(db, g.usuario_id, mt.group(1), mt.group(2))
        if rid:
            assistente.decidir_regra(db, rid, "aprovar", g.usuario_id)
            db.commit()
            return jsonify({"ok": True, "tipo": "conversa", "resposta": f"Aprendi, {nome.split(' ')[0] or 'chefe'}! Daqui para frente, quando perguntarem \"{mt.group(1).strip()}\", eu respondo isso. Você pode desfazer em Memória da Morgana."})
        return jsonify({"ok": False, "resposta": "Não consegui guardar. Escreva assim: ensine: pergunta = resposta."})
    # Correção: "errado, o certo é ..." -> guarda como resposta para a última pergunta (gerente vale na hora; os outros vão para aprovação)
    mc = re.match(r"^\s*(?:errado|errou|incorreto|n[ãa]o [ée] isso|corre[çc][ãa]o)\s*[,:;.\-–]*\s*(?:o certo [ée]|a resposta (?:certa )?[ée]|na verdade [ée]|certo [ée])?\s*[:,\-–]?\s*(.{6,600})$", texto, re.I | re.S)
    if mc:
        ant = db.execute("SELECT texto FROM ia_perguntas WHERE usuario_id=? AND entendeu=1 AND em >= datetime('now','-30 minutes') ORDER BY id DESC LIMIT 1", (g.usuario_id,)).fetchone()
        if not ant:
            return jsonify({"ok": False, "resposta": "Não encontrei a pergunta que você quer corrigir. Faça a pergunta de novo e depois me diga: errado, o certo é ..."})
        rid = assistente.propor_regra(db, g.usuario_id, ant["texto"], mc.group(1))
        if not rid:
            return jsonify({"ok": False, "resposta": "Não consegui guardar a correção."})
        if g.perfil == "admin":
            assistente.decidir_regra(db, rid, "aprovar", g.usuario_id); db.commit()
            return jsonify({"ok": True, "tipo": "conversa", "resposta": f"Anotado, {nome.split(' ')[0] or 'chefe'}! Da próxima vez que perguntarem \"{ant['texto'][:80]}\", respondo assim."})
        mensagens.garantir(db)
        for a in db.execute("SELECT u.id FROM usuarios u JOIN perfis p ON p.id=u.perfil_id WHERE p.slug='admin' AND u.ativo=1").fetchall():
            db.execute("""INSERT OR IGNORE INTO ia_mensagens (usuario_id, chave, tipo, gravidade, titulo, corpo, passos, linhas, pagina, sub, feitos)
                          VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                       (a["id"], f"regra:{rid}", "sugestao_resposta", "info", f"{nome.split(' ')[0] or 'Alguém'} sugeriu uma resposta melhor",
                        f"Pergunta: \"{ant['texto'][:120]}\". Resposta sugerida abaixo. Aprovando, eu passo a responder assim para todos.",
                        json.dumps([], ensure_ascii=False), json.dumps([mc.group(1)[:300]], ensure_ascii=False), "mensagens", "", "[]"))
        db.commit()
        return jsonify({"ok": True, "tipo": "conversa", "resposta": "Obrigada pela correção! Mandei para o gerente aprovar. Quando ele aprovar, eu passo a responder assim."})
    # Contas e datas
    cd = cerebro.conta(texto) or cerebro.datas(texto, brt)
    if cd:
        cd["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, True, False); db.commit()
        return jsonify(morgana_voz.temperar(cd, nome, brt))
    # Diagnóstico do sistema
    if any(x in morgana_voz._n(texto) for x in [morgana_voz._n(y) for y in cerebro.GATILHOS_DIAGNOSTICO]):
        d = cerebro.diagnostico(db, brt, sync_gspn.SETOR_SQL, g.perfil)
        d["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, True, False); db.commit()
        return jsonify(d)
    # Previsão, equipe e "o que mudou": inteligência avançada
    try:
        pv = previsao.responder(db, texto, g.perfil, g.usuario_id, brt, sync_gspn.SETOR_SQL)
        if pv:
            pv["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, True, False); db.commit()
            return jsonify(morgana_voz.temperar(pv, nome, brt))
    except Exception:
        pass
    # Perguntas de "como/por que/o que fazer": a base de conhecimento vem antes dos números
    if re.match(r"^\s*(como|por que|porque|pq|o que (e|eh|significa|faco|fazer|devo|fazemos)|o que e|quando|posso|devo|qual a diferenca|quem (pode|ve|acessa)|onde)\b", morgana_voz._n(texto)):
        kb, _sug = cerebro.responder_conhecimento(texto)
        if kb and not observador.pede_resumo(texto):
            kb["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, True, False); db.commit()
            return jsonify(kb)
    # Pergunta de continuação ("e no MX?"): reaproveita a pergunta anterior desta pessoa, trocando só o setor
    try:
        tn = morgana_voz._n(texto)
        if len(tn) <= 24 and re.match(r"^(e|e o|e a|e no|e na|e em|e do|e da)\b", tn):
            ant = db.execute("SELECT texto FROM ia_perguntas WHERE usuario_id=? AND entendeu=1 AND em >= datetime('now','-15 minutes') ORDER BY id DESC LIMIT 1", (g.usuario_id,)).fetchone()
            setor = next((chave for chave, _ in assistente.SETOR_PALAVRAS if chave in tn), None)
            if ant and setor:
                base = morgana_voz._n(ant["texto"])
                for chave, _ in assistente.SETOR_PALAVRAS:
                    base = base.replace(" no " + chave, "").replace(" na " + chave, "").replace(" " + chave, "")
                texto_cont = f"{base} {setor}"
                equivalente = texto_cont
    except Exception:
        pass
    if observador.pede_resumo(equivalente or texto):
        r = observador.resumo_do_dia(observador.observar(db, g.perfil, g.usuario_id, brt, hoje(), sync_gspn.SSAM_NO_GSPN, sync_gspn.SETOR_SQL))
        r["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, True, False)
        db.commit()
        return jsonify(r)
    r = assistente.responder(db, equivalente or texto, g.perfil, g.usuario_id, brt, hoje(), sync_gspn.SSAM_NO_GSPN, sync_gspn.SETOR_SQL)
    via_regra = False
    if not r.get("ok"):
        regra = assistente.regra_aprovada(db, texto)
        if regra:
            r, via_regra = {"ok": True, "resposta": regra["resposta"], "regra": True}, True
    if not r.get("ok"):   # os dados do painel não responderam: tenta os informativos da Samsung
        try:
            import biblioteca
            bb = biblioteca.responder(db, texto)
            if bb:
                bb["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, True, False)
                try:
                    inteligencia.marcar_resposta_biblioteca(db, bb["id"])
                except Exception:
                    pass
                db.commit()
                return jsonify(bb)
        except Exception:
            pass
    if not r.get("ok"):
        try:
            r["quis_dizer"] = evolucao.parecidas(db, texto)
        except Exception:
            pass
    usou_ia = False
    if not r.get("ok") and r.get("resposta", "").startswith("Ainda não entendi"):
        try:   # raciocínio com IA gratuita, só quando a Morgana não entendeu (e só se o gerente configurou)
            import llm
            txt, _motivo = llm.perguntar(db, texto, g.perfil, brt)
            if txt:
                r, usou_ia = {"ok": True, "tipo": "ia", "resposta": txt, "ia": True}, True
        except Exception:
            pass
    if not r.get("ok") and r.get("resposta", "").startswith("Ainda não entendi"):
        r["resposta"] = morgana_voz.mensagem_nao_entendi(nome, assistente.SUGESTOES)
    if not usou_ia:
        r = morgana_voz.temperar(r, nome, brt)
    r["id"] = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, texto, r.get("ok"), via_regra)
    if usou_ia:
        try:
            import llm
            llm.guardar(db, r["id"], texto, r["resposta"])
        except Exception:
            pass
    db.commit()
    return jsonify(r)

@app.route("/api/morgana/mensagens", methods=["GET"])
@requer_auth("admin", "balcao", "inhome", "estoque", "dtv", "mx", "administrativo")
def morgana_mensagens():
    """Avisos pessoais da Morgana (graves primeiro). A cada abertura ela reconfere os dados da pessoa."""
    db = get_db()
    u = db.execute("SELECT nome FROM usuarios WHERE id=?", (g.usuario_id,)).fetchone()
    brt = (datetime.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%d")
    lista, resolvidas = mensagens.gerar(db, g.usuario_id, g.perfil, (u["nome"] if u else ""), brt, sync_gspn.SETOR_SQL)
    abertas = [m for m in lista if m["status"] in mensagens.ABERTAS and m["status"] != "adiada"]
    return jsonify({"mensagens": lista, "resolvidas_agora": resolvidas,
                    "pendentes": len(abertas), "graves": sum(1 for m in abertas if m["gravidade"] == "grave")})

@app.route("/api/morgana/mensagens/<int:mid>", methods=["POST"])
@requer_auth("admin", "balcao", "inhome", "estoque", "dtv", "mx", "administrativo")
def morgana_mensagem_acao(mid):
    db = get_db(); mensagens.garantir(db)
    b = request.get_json(silent=True) or {}
    u = db.execute("SELECT nome FROM usuarios WHERE id=?", (g.usuario_id,)).fetchone()
    resp, st = mensagens.agir(db, mid, g.usuario_id, str(b.get("acao") or ""), b.get("valor"), (u["nome"] if u else ""), (datetime.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%d"))
    return jsonify(resp), st

@app.route("/api/morgana/hoje", methods=["GET"])
@requer_auth("admin", "balcao", "inhome", "estoque", "dtv", "mx", "administrativo")
def morgana_hoje():
    """Resumo do dia: as 3 prioridades da pessoa; para o gerente, também a equipe, o que mudou e os modelos que atrasam."""
    db = get_db(); brt = (datetime.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%d")
    r = {"prioridades": previsao.prioridades(db, g.usuario_id, brt)}
    if g.perfil == "admin":
        r.update(previsao.resumo_equipe(db, brt))
    return jsonify(r)

@app.route("/api/morgana/perfil", methods=["GET"])
@requer_auth("admin", "balcao", "inhome", "estoque", "dtv", "mx", "administrativo")
def morgana_perfil_api():
    import morgana_perfil
    db = get_db(); brt = (datetime.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%d")
    u = db.execute("SELECT nome FROM usuarios WHERE id=?", (g.usuario_id,)).fetchone()
    return jsonify(morgana_perfil.perfil(db, g.usuario_id, (u["nome"] if u else ""), brt))

@app.route("/api/morgana/carinho", methods=["POST"])
@requer_auth("admin", "balcao", "inhome", "estoque", "dtv", "mx", "administrativo")
def morgana_carinho():
    import morgana_perfil
    db = get_db(); u = db.execute("SELECT nome FROM usuarios WHERE id=?", (g.usuario_id,)).fetchone()
    r, st = morgana_perfil.carinho(db, g.usuario_id, g.perfil, (u["nome"] if u else ""), (request.get_json(silent=True) or {}).get("texto"))
    return jsonify(r), st

def _hoje_brt():
    return (datetime.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%d")

@app.route("/api/morgana/rotinas", methods=["GET"])
@requer_auth("admin")
def morgana_rotinas():
    """As 5 automações do ABC SAM: horário, próxima execução, última, resultado conferido por dados, histórico e falhas."""
    import tarefas
    db = get_db(); agora = datetime.utcnow() - timedelta(hours=3)
    p = tarefas.painel(db, agora); db.commit()
    return jsonify(p)

@app.route("/api/morgana/vida", methods=["GET"])
@requer_auth("admin")
def morgana_vida():
    """Diário, objetivos, lições e limitações da Morgana. Se algo mudou desde o último ciclo, ela roda um agora."""
    import vida
    db = get_db(); hoje = _hoje_brt()
    try:
        vida.ciclo(db, hoje, "painel")
    except Exception:
        pass
    return jsonify(vida.painel(db, hoje))

@app.route("/api/morgana/vida/pensar", methods=["POST"])
@requer_auth("admin")
def morgana_vida_pensar():
    import vida
    db = get_db(); hoje = _hoje_brt()
    r = vida.ciclo(db, hoje, "pedido", forcar=True)
    return jsonify({"ok": True, "ciclo": r, **vida.painel(db, hoje)})

@app.route("/api/morgana/objetivos", methods=["POST"])
@requer_auth("admin")
def morgana_objetivo_criar():
    import vida
    b = request.get_json(silent=True) or {}
    db = get_db(); hoje = _hoje_brt(); vida.garantir(db)
    oid = vida.criar_objetivo(db, hoje, b.get("titulo"), b.get("metrica") or None, b.get("alvo"), b.get("prazo") or None, b.get("descricao"), uid=g.usuario_id)
    if not oid:
        return jsonify({"erro": "Preencha o objetivo. Se escolher um número, informe um alvo diferente do valor de hoje (se já está no alvo, não precisa de objetivo)."}), 400
    db.commit()
    return jsonify({"ok": True, "id": oid, **vida.painel(db, hoje)})

@app.route("/api/morgana/objetivos/<int:oid>", methods=["POST"])
@requer_auth("admin")
def morgana_objetivo_decidir(oid):
    import vida
    db = get_db(); hoje = _hoje_brt(); vida.garantir(db)
    if not vida.decidir_objetivo(db, oid, (request.get_json(silent=True) or {}).get("acao"), g.usuario_id, hoje):
        return jsonify({"erro": "Objetivo ou ação inválida"}), 400
    db.commit()
    return jsonify({"ok": True, **vida.painel(db, hoje)})

@app.route("/api/morgana/achados/<int:aid>", methods=["POST"])
@requer_auth("admin")
def morgana_achado_silenciar(aid):
    import vida
    db = get_db(); hoje = _hoje_brt(); vida.garantir(db)
    if not vida.silenciar_achado(db, aid, hoje):
        return jsonify({"erro": "Não encontrado"}), 404
    db.commit()
    return jsonify({"ok": True, **vida.painel(db, hoje)})

@app.route("/api/morgana/reflexoes", methods=["GET"])
@requer_auth("admin")
def morgana_reflexoes():
    import reflexao
    return jsonify(reflexao.painel(get_db(), _hoje_brt()))

@app.route("/api/morgana/reflexoes/executar", methods=["POST"])
@requer_auth("admin")
def morgana_reflexoes_executar():
    import reflexao
    db = get_db(); n = reflexao.rotina(db, _hoje_brt()); db.commit()
    return jsonify({"ok": True, "novas": len(n), **reflexao.painel(db, _hoje_brt())})

@app.route("/api/morgana/reflexoes/<int:rid>", methods=["POST"])
@requer_auth("admin")
def morgana_reflexao_decidir(rid):
    import reflexao
    b = request.get_json(silent=True) or {}
    db = get_db(); reflexao.garantir(db)
    if not reflexao.decidir(db, rid, b.get("acao"), b.get("resposta"), g.usuario_id):
        return jsonify({"erro": "Reflexão ou ação inválida."}), 400
    db.commit(); return jsonify({"ok": True})

@app.route("/api/morgana/duvidas", methods=["GET"])
@requer_auth()
def morgana_duvidas():
    import saber
    db = get_db(); saber.gerar_duvidas(db, _hoje_brt()); db.commit()
    return jsonify(saber.listar(db, g.perfil))

@app.route("/api/morgana/duvidas/<int:did>", methods=["POST"])
@requer_auth()
def morgana_duvida_responder(did):
    import saber
    b = request.get_json(silent=True) or {}
    db = get_db(); assistente.garantir_tabelas(db)
    if not saber.responder_duvida(db, did, b.get("acao"), b.get("resposta"), g.usuario_id, g.perfil):
        return jsonify({"erro": "Pergunta não encontrada, fora do seu setor ou resposta curta demais."}), 400
    db.commit(); return jsonify({"ok": True})

@app.route("/api/morgana/top", methods=["GET"])
@requer_auth("admin", "estoque", "balcao")
def morgana_top():
    import movimento
    return jsonify(movimento.painel(get_db(), _hoje_brt(), int(request.args.get("dias", 90) or 90)))

# ─── Biblioteca Samsung (informativos IT / ESI do GSPN, com versões) ─────────────────────────────
@app.route("/api/biblioteca", methods=["GET"])
@requer_auth()
def biblioteca_listar():
    import biblioteca
    db = get_db()
    return jsonify({"docs": biblioteca.listar(db, g.perfil == "admin")})


@app.route("/api/biblioteca", methods=["POST"])
@requer_auth("admin")
def biblioteca_enviar():
    import biblioteca
    db = get_db()
    arqs = request.files.getlist("arquivo")
    if not arqs:
        return jsonify({"erro": "Escolha um arquivo (PDF, Word ou texto)."}), 400
    campos = {k: (request.form.get(k) or "").strip() or None for k in ("tipo", "codigo", "versao", "titulo")}
    if len(arqs) > 1:
        campos = {}
    ok, erros = [], []
    for f in arqs[:20]:
        did, erro = biblioteca.adicionar(db, f.filename, f.read(), g.usuario_id, **campos)
        (erros.append(f"{f.filename}: {erro}") if erro else ok.append(did))
    db.commit()
    if not ok:
        return jsonify({"erro": "; ".join(erros) or "Não consegui ler o arquivo."}), 400
    return jsonify({"ok": True, "enviados": len(ok), "erros": erros, "docs": biblioteca.listar(db, True)})


@app.route("/api/biblioteca/<int:did>", methods=["PATCH"])
@requer_auth("admin")
def biblioteca_corrigir(did):
    import biblioteca
    db = get_db()
    if not biblioteca.corrigir(db, did, request.get_json(silent=True) or {}):
        return jsonify({"erro": "Documento não encontrado."}), 404
    db.commit()
    return jsonify({"ok": True, "docs": biblioteca.listar(db, True)})


@app.route("/api/biblioteca/<int:did>", methods=["DELETE"])
@requer_auth("admin")
def biblioteca_remover(did):
    import biblioteca
    db = get_db()
    if not biblioteca.remover(db, did):
        return jsonify({"erro": "Documento não encontrado."}), 404
    db.commit()
    return jsonify({"ok": True, "docs": biblioteca.listar(db, True)})


@app.route("/api/biblioteca/<int:did>/arquivo", methods=["GET"])
@requer_auth()
def biblioteca_arquivo(did):
    import biblioteca
    import biblioteca
    db = get_db(); biblioteca.garantir(db)
    r = db.execute("SELECT d.arquivo_nome, d.oficial, a.dados, a.mime FROM bib_docs d JOIN bib_arquivos a ON a.doc_id=d.id WHERE d.id=? AND d.ativo=1", (did,)).fetchone()
    if not r or (g.perfil != "admin" and not r["oficial"]):
        return jsonify({"erro": "Documento não encontrado."}), 404
    from flask import Response
    nome = re.sub(r"[^A-Za-z0-9._-]", "_", r["arquivo_nome"] or "documento")
    return Response(bytes(r["dados"]), mimetype=r["mime"] or "application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{nome}"'})


@app.route("/api/pecas/compat/pendentes", methods=["GET"])
@requer_auth("admin")
def compat_pendentes():
    """Para a rotina diária: peças do top-50 que ainda precisam da conferência de modelos no GSPN. Lista vazia = não consultar o GSPN hoje."""
    import movimento
    return jsonify(movimento.pendentes_compat(get_db(), _hoje_brt(), int(request.args.get("limite", 5) or 5)))


@app.route("/api/pecas/compat", methods=["POST"])
@requer_auth("admin")
def compat_gravar():
    import movimento
    b = getattr(g, "_corpo", None) or request.get_json(silent=True) or {}
    db = get_db()
    r = movimento.gravar_compat(db, b)
    if not r:
        return jsonify({"erro": "Envie o código da peça."}), 400
    db.commit()
    return jsonify({"ok": True, **r})


@app.route("/api/morgana/cobranca", methods=["POST"])
@requer_auth("admin")
def morgana_cobranca():
    import iniciativa
    b = request.get_json(silent=True) or {}
    db = get_db(); iniciativa.garantir(db)
    if not iniciativa.salvar_cobranca(db, bool(b.get("ativa")), b.get("tom")):
        return jsonify({"erro": "O texto precisa conter {os} para indicar qual OS está parada."}), 400
    db.commit(); return jsonify({"ok": True, "exemplo": iniciativa.exemplo(db)})

@app.route("/api/morgana/semana", methods=["GET"])
@requer_auth("admin")
def morgana_semana():
    import iniciativa
    db = get_db(); t, l = iniciativa.resumo_semanal(db, _hoje_brt())
    return jsonify({"titulo": t, "linhas": l})

@app.route("/api/morgana/metas", methods=["POST"])
@requer_auth("admin")
def morgana_metas():
    import reflexao
    b = request.get_json(silent=True) or {}
    db = get_db()
    try:
        ok = reflexao.definir_meta(db, b.get("chave"), b.get("alvo"))
    except (TypeError, ValueError):
        ok = False
    if not ok:
        return jsonify({"erro": "Meta inválida."}), 400
    db.commit(); return jsonify({"ok": True})

@app.route("/api/morgana/ia", methods=["GET", "POST", "DELETE"])
@requer_auth("admin")
def morgana_ia_config():
    import llm
    db = get_db()
    if request.method == "GET":
        return jsonify(llm.estado(db))
    if request.method == "DELETE":
        llm.remover(db); return jsonify({"ok": True})
    b = request.get_json(silent=True) or {}
    ok, msg = llm.salvar(db, b.get("provedor"), b.get("chave"), b.get("modelo"))
    if not ok:
        return jsonify({"erro": msg}), 400
    return jsonify({"ok": True, **llm.estado(db)})

@app.route("/api/morgana/ia/testar", methods=["POST"])
@requer_auth("admin")
def morgana_ia_testar():
    import llm
    db = get_db(); brt = (datetime.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%d")
    txt, motivo = llm.perguntar(db, "Em uma frase, como você pode ajudar a equipe da loja hoje?", "admin", brt)
    if not txt:
        return jsonify({"ok": False, "mensagem": motivo or "Sem resposta."}), 502
    return jsonify({"ok": True, "mensagem": txt})

@app.route("/api/morgana/teams", methods=["GET"])
@requer_auth("admin")
def teams_estado():
    return jsonify(notificacoes.estado(get_db()))

@app.route("/api/morgana/teams", methods=["POST"])
@requer_auth("admin")
def teams_configurar():
    db = get_db(); b = request.get_json(silent=True) or {}
    url = (b.get("url") or "").strip()
    if not notificacoes.url_valida(url):
        return jsonify({"erro": "Link não aceito. Cole o endereço do webhook do canal do Teams (Workflows)."}), 400
    notificacoes.put(db, "teams_webhook", url)
    return jsonify({"ok": True, **notificacoes.estado(db)})

@app.route("/api/morgana/teams", methods=["DELETE"])
@requer_auth("admin")
def teams_remover():
    db = get_db(); notificacoes.put(db, "teams_webhook", None); notificacoes.put(db, "teams_ultimo_envio", None)
    return jsonify({"ok": True})

@app.route("/api/morgana/teams/testar", methods=["POST"])
@requer_auth("admin")
def teams_testar():
    db = get_db(); brt = (datetime.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%d")
    b = request.get_json(silent=True) or {}
    url = notificacoes.get(db, "teams_webhook")
    if not url:
        return jsonify({"erro": "Configure o Teams primeiro."}), 400
    if b.get("resumo"):
        ok, msg = notificacoes.enviar_resumo_diario(db, brt, sync_gspn.SETOR_SQL, forcar=True)
    else:
        ok, msg = notificacoes.enviar_teams(url, "Morgana · teste de conexão", ["Se você está vendo esta mensagem, o Teams está conectado ao ABC SAM."], "Mensagem de teste.")
    return jsonify({"ok": ok, "mensagem": msg}), (200 if ok else 502)

@app.route("/api/morgana/teams/pessoas", methods=["GET"])
@requer_auth("admin")
def teams_pessoas():
    return jsonify({"pessoas": notificacoes.pessoas(get_db())})

@app.route("/api/morgana/teams/pessoas/<int:uid>", methods=["POST", "DELETE"])
@requer_auth("admin")
def teams_pessoa(uid):
    db = get_db()
    if not db.execute("SELECT 1 FROM usuarios WHERE id=?", (uid,)).fetchone():
        return jsonify({"erro": "Pessoa não encontrada."}), 404
    if request.method == "DELETE":
        notificacoes.put(db, notificacoes._chave(uid), None); notificacoes.put(db, notificacoes._chave(uid) + "_envio", None)
        return jsonify({"ok": True})
    url = ((request.get_json(silent=True) or {}).get("url") or "").strip()
    if not notificacoes.url_valida(url):
        return jsonify({"erro": "Link não aceito. Cole o endereço do webhook do Workflows."}), 400
    notificacoes.put(db, notificacoes._chave(uid), url)
    return jsonify({"ok": True})

@app.route("/api/morgana/teams/pessoas/<int:uid>/testar", methods=["POST"])
@requer_auth("admin")
def teams_pessoa_testar(uid):
    db = get_db(); brt = (datetime.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%d")
    url = notificacoes.get(db, notificacoes._chave(uid))
    if not url:
        return jsonify({"erro": "Configure o link desta pessoa primeiro."}), 400
    b = request.get_json(silent=True) or {}
    if b.get("avisos"):
        ok, msg = notificacoes.enviar_pessoal(db, uid, brt, sync_gspn.SETOR_SQL, forcar=True)
    else:
        ok, msg = notificacoes.enviar_teams(url, "Morgana · teste de conexão", ["Se você está vendo esta mensagem, seus avisos da Morgana vão chegar aqui."], "Mensagem de teste.")
    return jsonify({"ok": ok, "mensagem": msg}), (200 if ok else 502)

@app.route("/api/pergunta/deixar", methods=["POST"])
@requer_auth()
def pergunta_deixar():
    """A pessoa deixa para a Morgana pesquisar uma pergunta que ela não entendeu (o Cérebro responde na manhã seguinte)."""
    db = get_db()
    r, st = evolucao.deixar_pergunta(db, g.usuario_id, (request.get_json(silent=True) or {}).get("texto"))
    db.commit()
    return jsonify(r), st

@app.route("/api/pergunta/deixadas", methods=["GET"])
@requer_auth()
def pergunta_deixadas():
    db = get_db()
    r = evolucao.minhas_deixadas(db, g.usuario_id, marcar_vistas=request.args.get("ver") == "1")
    db.commit()
    return jsonify(r)

@app.route("/api/ia/observacoes")
@requer_auth()
def ia_observacoes():
    """Morgana observa os dados sozinha e sugere o que fazer (somente leitura, por perfil)."""
    db = get_db()
    brt = (datetime.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%d")
    return jsonify(observador.observar(db, g.perfil, g.usuario_id, brt, hoje(), sync_gspn.SSAM_NO_GSPN, sync_gspn.SETOR_SQL))

@app.route("/api/ia/problema", methods=["POST"])
@requer_auth("admin", "balcao", "inhome", "estoque", "dtv", "mx", "administrativo")
def ia_problema():
    """Qualquer usuário avisa de um erro ou dúvida; o gerente lê junto com as sugestões da Morgana."""
    b = request.get_json(silent=True) or {}
    texto = str(b.get("texto") or "").strip()
    tela = str(b.get("tela") or "").strip()[:40]
    if len(texto) < 5:
        return jsonify({"erro": "Descreva o problema em pelo menos 5 letras."}), 400
    db = get_db(); assistente.garantir_tabelas(db)
    assistente.registrar_retorno(db, g.usuario_id, g.perfil, "problema", (f"[{tela}] " if tela else "") + texto[:450])
    db.commit()
    return jsonify({"ok": True}), 201

@app.route("/api/ia/retornos", methods=["GET", "PATCH"])
@requer_auth("admin")
def ia_retornos():
    """Elogios e sugestões dos usuários para a Morgana (só gerente lê)."""
    db = get_db(); assistente.garantir_tabelas(db)
    if request.method == "PATCH":
        db.execute("UPDATE ia_retornos SET status='visto' WHERE status='novo'"); db.commit()
        return jsonify({"ok": True})
    rows = db.execute("""SELECT r.id, r.tipo, r.texto, r.status, r.em, COALESCE(u.nome,'—') nome FROM ia_retornos r
        LEFT JOIN usuarios u ON u.id=r.usuario_id ORDER BY (r.status='novo') DESC, r.id DESC LIMIT 30""").fetchall()
    return jsonify([dict(r) for r in rows])

@app.route("/api/ia/cores", methods=["GET", "POST"])
@requer_auth("admin")
def ia_cores():
    """Cores dos aparelhos (sufixo do código SM-XXXXYCCCZZZ). GET: o que falta ensinar. POST: lista de {modelo, sufixo, cor, fonte}."""
    db = get_db(); assistente.garantir_tabelas(db)
    if request.method == "POST":
        itens = (request.get_json(silent=True) or {}).get("itens", [])[:300]
        ok = sum(1 for i in itens if assistente.ensinar_cor(db, i.get("modelo"), i.get("sufixo"), i.get("cor"), g.usuario_id, i.get("fonte") or "gerência"))
        db.commit()
        return jsonify({"ok": True, "gravadas": ok})
    return jsonify({"faltam": assistente.cores_para_ensinar(db, 12),
                    "total_ensinadas": db.execute("SELECT COUNT(*) FROM ia_cores").fetchone()[0]})

@app.route("/api/pergunta/<int:pid>/avaliar", methods=["POST"])
@requer_auth()
def pergunta_avaliar(pid):
    db = get_db(); assistente.garantir_tabelas(db)
    util = 1 if (request.get_json(silent=True) or {}).get("util") else 0
    db.execute("UPDATE ia_perguntas SET util=? WHERE id=? AND usuario_id=?", (util, pid, g.usuario_id))
    if util:
        try:
            import llm
            llm.promover(db, pid, g.usuario_id)
        except Exception:
            pass
    db.commit()
    return jsonify({"ok": True})

@app.route("/api/ia/regras", methods=["GET", "POST"])
@requer_auth()
def ia_regras():
    db = get_db(); assistente.garantir_tabelas(db)
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        rid = assistente.propor_regra(db, g.usuario_id, d.get("pergunta"), d.get("resposta"))
        if not rid:
            return jsonify({"erro": "Escreva a pergunta e a resposta correta."}), 400
        db.commit()
        return jsonify({"ok": True, "id": rid, "status": "pendente"}), 201
    if g.perfil != "admin":
        return jsonify({"erro": "Acesso negado para este perfil"}), 403
    return jsonify(rows_to_list(db.execute("""SELECT r.*, u.nome AS proposta_por_nome FROM ia_regras r LEFT JOIN usuarios u ON u.id=r.proposta_por
        WHERE r.status IN ('pendente','aprovada') ORDER BY (r.status='pendente') DESC, r.id DESC LIMIT 100""").fetchall()))

@app.route("/api/ia/regras/<int:rid>", methods=["PATCH"])
@requer_auth("admin")
def ia_regra_decidir(rid):
    db = get_db(); assistente.garantir_tabelas(db)
    novo = assistente.decidir_regra(db, rid, (request.get_json(silent=True) or {}).get("acao"), g.usuario_id)
    if not novo:
        return jsonify({"erro": "Regra ou ação inválida"}), 400
    db.commit()
    return jsonify({"ok": True, "status": novo})

@app.route("/api/ia/evolucao", methods=["GET"])
@requer_auth("admin")
def ia_evolucao():
    """Painel Evolução da IA. Se o último ciclo estiver atrasado, roda um agora (continuidade sem tarefa agendada)."""
    db = get_db(); assistente.garantir_tabelas(db); evolucao.garantir(db)
    try:
        evolucao.rodar_se_atrasado(db)
    except Exception:
        pass
    return jsonify(evolucao.painel(db))

@app.route("/api/ia/ciclo", methods=["POST"])
@requer_auth("admin")
def ia_ciclo():
    db = get_db()
    return jsonify(evolucao.rodar_ciclo(db, origem="manual"))

@app.route("/api/ia/propostas/<int:pid>", methods=["PATCH"])
@requer_auth("admin")
def ia_proposta_decidir(pid):
    db = get_db(); evolucao.garantir(db)
    d = request.get_json(silent=True) or {}
    novo = evolucao.decidir_proposta(db, pid, d.get("acao"), g.usuario_id, d.get("resposta"))
    if not novo:
        return jsonify({"erro": "Proposta ou ação inválida"}), 400
    db.commit()
    return jsonify({"ok": True, "estado": novo})

@app.route("/api/biblioteca/<int:did>/texto", methods=["GET"])
@requer_auth("admin")
def biblioteca_texto(did):
    import biblioteca
    db = get_db(); biblioteca.garantir(db)
    r = db.execute("SELECT id, tipo, codigo, versao, titulo, texto FROM bib_docs WHERE id=?", (did,)).fetchone()
    if not r:
        return jsonify({"erro": "Não encontrado"}), 404
    ini = max(int(request.args.get("ini", 0) or 0), 0); n = min(int(request.args.get("n", 6000) or 6000), 12000)
    t = r["texto"] or ""
    return jsonify({"id": r["id"], "tipo": r["tipo"], "codigo": r["codigo"], "versao": r["versao"], "titulo": r["titulo"], "total": len(t), "ini": ini, "texto": t[ini:ini + n]})

@app.route("/api/biblioteca/regras", methods=["GET"])
@requer_auth("admin")
def biblioteca_regras():
    import biblioteca
    db = get_db(); biblioteca.garantir(db)
    return jsonify(biblioteca.regras_samsung(db))

@app.route("/api/ia/cerebro/dados", methods=["GET"])
@requer_auth("admin")
def ia_cerebro_dados():
    db = get_db()
    return jsonify(evolucao.dados_para_cerebro(db))

@app.route("/api/ia/cerebro/propostas", methods=["POST"])
@requer_auth("admin")
def ia_cerebro_propostas():
    db = get_db()
    r = evolucao.receber_do_cerebro(db, (request.get_json(silent=True) or {}).get("itens", []))
    db.commit()
    return jsonify({"ok": True, **r})

@app.route("/api/ia/quis-dizer", methods=["POST"])
@requer_auth()
def ia_quis_dizer():
    db = get_db(); d = request.get_json(silent=True) or {}
    ok = evolucao.registrar_sinonimo(db, d.get("original", ""), d.get("escolhido", ""))
    db.commit()
    return jsonify({"ok": ok})

@app.route("/api/ia/aviso-feedback", methods=["POST"])
@requer_auth()
def ia_aviso_feedback():
    db = get_db(); d = request.get_json(silent=True) or {}
    evolucao.registrar_feedback_aviso(db, g.usuario_id, d.get("titulo", ""), d.get("util"))
    db.commit()
    return jsonify({"ok": True})

@app.route("/api/ia/metricas", methods=["GET"])
@requer_auth("admin")
def ia_metricas():
    db = get_db(); assistente.garantir_tabelas(db)
    return jsonify(assistente.metricas(db))

sync_gspn.registrar(app, get_db, requer_auth, rows_to_list)
fechamento.registrar(app, get_db, requer_auth, rows_to_list)
indicadores.registrar(app, get_db, requer_auth, rows_to_list)


def _chat_morgana(db, texto, cid):
    """Pergunta direta à Morgana dentro do chat: usa a mesma Morgana do painel, com as permissões de quem perguntou."""
    pergunta = re.sub(r"(^|\s)@?morgana[,:]?", " ", texto, flags=re.I).strip()
    if len(pergunta) < 3:
        return "Oi! Pode perguntar. Eu respondo aqui para todos da conversa verem."
    brt = (datetime.utcnow() - timedelta(hours=3)).strftime("%Y-%m-%d")
    try:
        r = None
        try:
            r = previsao.responder(db, pergunta, g.perfil, g.usuario_id, brt, sync_gspn.SETOR_SQL)
        except Exception:
            r = None
        if not r:
            r = assistente.responder(db, pergunta, g.perfil, g.usuario_id, brt, hoje(), sync_gspn.SSAM_NO_GSPN, sync_gspn.SETOR_SQL)
        if not (r or {}).get("ok"):
            import biblioteca
            r = biblioteca.responder(db, pergunta) or r
        try:   # pergunta feita no chat também conta nos meus números (antes ficava de fora)
            assistente.garantir_tabelas(db)
            pid = assistente.registrar_pergunta(db, g.usuario_id, g.perfil, pergunta, bool((r or {}).get("ok")), False)
            if (r or {}).get("tipo") == "biblioteca":
                inteligencia.marcar_resposta_biblioteca(db, pid)
        except Exception:
            pass
        if not (r or {}).get("ok"):
            return None
        txt = r.get("resposta") or ""
        extra = r.get("linhas") or [f"{i.get('so_nro', '')} · {i.get('cliente') or '—'} · {i.get('status') or ''}" for i in (r.get("itens") or [])]
        return (txt + ("\n" + "\n".join("• " + x for x in extra[:8]) if extra else "")) or None
    except Exception:
        return None


chat.registrar(app, get_db, requer_auth, rows_to_list, os.path.join(os.path.dirname(DB_PATH), "chat_arquivos"), _chat_morgana)
inteligencia.registrar(app, get_db, requer_auth, DB_PATH)
import cobrancas
cobrancas.registrar(app, get_db, requer_auth)
import casos
casos.registrar(app, get_db, requer_auth)

# ─── Health check ─────────────────────────────────────────────────────────────
@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({"ok": True, "sistema": "ABC SAM Operacional", "versao": "1.0.0"})

# Painel servido também por aqui (alternativa gratuita enquanto o Netlify estiver com deploys pausados)
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def _versao_painel():
    try:
        return str(int(os.path.getmtime(os.path.join(_BASE_DIR, "operacional.html"))))
    except Exception:
        return "0"

@app.route("/api/versao", methods=["GET"])
def api_versao():
    r = jsonify({"versao": _versao_painel()}); r.headers["Cache-Control"] = "no-store"
    return r

@app.route("/painel", methods=["GET"])
@app.route("/operacional.html", methods=["GET"])
def painel_html():
    with open(os.path.join(_BASE_DIR, "operacional.html"), encoding="utf-8") as f:
        h = f.read().replace("@@VERSAO@@", _versao_painel())
    r = Response(h, mimetype="text/html")
    r.headers["Cache-Control"] = "no-store"
    return r

@app.route("/morgana", methods=["GET"])
@app.route("/morgana/", methods=["GET"])
def morgana_html():
    """A mesma Morgana e o mesmo servidor do painel, só que abrindo direto nela (aplicativo só da Morgana)."""
    with open(os.path.join(_BASE_DIR, "operacional.html"), encoding="utf-8") as f:
        h = f.read().replace("@@VERSAO@@", _versao_painel())
    h = h.replace('href="/manifest.webmanifest"', 'href="/morgana.webmanifest"').replace('content="#1f3a5f"', 'content="#1E1530"').replace('href="/pwa/icone-180.png"', 'href="/pwa/morgana-180.png"')
    h = h.replace("<head>", "<head>\n<script>window.MODO_MORGANA = true;</script>", 1)
    r = Response(h, mimetype="text/html"); r.headers["Cache-Control"] = "no-store"
    return r

@app.route("/morgana.webmanifest", methods=["GET"])
def pwa_manifest_morgana():
    r = send_from_directory(os.path.join(_BASE_DIR, "static_pwa"), "morgana.webmanifest", mimetype="application/manifest+json")
    r.headers["Cache-Control"] = "no-cache"
    return r

@app.route("/manifest.webmanifest", methods=["GET"])
def pwa_manifest():
    r = send_from_directory(os.path.join(_BASE_DIR, "static_pwa"), "manifest.webmanifest", mimetype="application/manifest+json")
    r.headers["Cache-Control"] = "no-cache"
    return r

@app.route("/sw.js", methods=["GET"])
def pwa_sw():
    r = send_from_directory(os.path.join(_BASE_DIR, "static_pwa"), "sw.js", mimetype="application/javascript")
    r.headers["Cache-Control"] = "no-cache"; r.headers["Service-Worker-Allowed"] = "/"
    return r

@app.route("/pwa/<path:nome>", methods=["GET"])
def pwa_arquivo(nome):
    if nome not in ("icone-192.png", "icone-512.png", "icone-180.png", "morgana-192.png", "morgana-512.png", "morgana-180.png"):
        return jsonify({"erro": "não encontrado"}), 404
    return send_from_directory(os.path.join(_BASE_DIR, "static_pwa"), nome)

@app.route("/index.html", methods=["GET"])
def fechamento_html():
    r = send_from_directory(_BASE_DIR, "index.html")
    r.headers["Cache-Control"] = "no-cache"
    return r

@app.route("/", methods=["GET"])
def root():
    return jsonify({"sistema": "ABC SAM — API Operacional", "docs": "/api/health"})

# ─── Init ─────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", 5001))
    print(f"✅ ABC SAM Backend rodando na porta {port}")
    app.run(host="0.0.0.0", port=port, debug=False)
