"""Laboratório de qualidade: abre TODAS as telas do painel em vários tamanhos, fotografa e mede defeitos visuais.

Uso:  python3 lab/inspecao.py [pasta_de_saida]
Roda o sistema numa cópia de teste (banco temporário com dados variados), nunca no banco real.
Saída: screenshots (.png) e relatorio.json com os defeitos por tela e por resolução.
"""
import datetime as dt, json, os, sys, threading, time

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RAIZ, "tests")); sys.path.insert(0, RAIZ)
SAIDA = sys.argv[1] if len(sys.argv) > 1 else os.path.join(RAIZ, "lab", "saida")
TAMANHOS = {"desktop": (1440, 900), "notebook": (1100, 700), "celular": (390, 844)}
PORTA = 5055

DETECTOR = r"""
() => {
  const W = window.innerWidth, out = { rolagem_lateral: 0, cortados: [], fora_da_tela: [], sobrepostos: [], contraste: [], alvo_pequeno: [], reticencias_sem_dica: 0 };
  const vis = el => { const r = el.getBoundingClientRect(), s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0'; };
  const raiz = [...document.querySelectorAll('.page.active, .sidebar, .mobile-bar, #ch-dock.aberto')].filter(vis);
  const nome = el => (el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.') : '')) + ' «' + (el.innerText || '').trim().slice(0, 40).replace(/\s+/g, ' ') + '»';
  if (document.documentElement.scrollWidth > W + 2) out.rolagem_lateral = document.documentElement.scrollWidth - W;
  const rolavel = el => { for (let p = el.parentElement; p; p = p.parentElement) { const s = getComputedStyle(p); if (/(auto|scroll)/.test(s.overflowX) && p.scrollWidth > p.clientWidth) return true; } return false; };
  const lum = c => { const m = c.match(/[\d.]+/g).map(Number); const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return [0.2126 * f(m[0]) + 0.7152 * f(m[1]) + 0.0722 * f(m[2]), m.length > 3 ? m[3] : 1]; };
  const fundo = el => { for (let p = el; p; p = p.parentElement) { const s = getComputedStyle(p); if (s.backgroundImage !== 'none') return null; const [l, a] = lum(s.backgroundColor); if (a > 0.9) return l; if (a > 0.05) return null; } return lum(getComputedStyle(document.body).backgroundColor)[0]; };
  const botoes = [];
  for (const r0 of raiz) for (const el of r0.querySelectorAll('*')) {
    if (!vis(el)) continue;
    const s = getComputedStyle(el), r = el.getBoundingClientRect();
    const texto = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim().length > 1);
    if (texto) {
      const corta = /(hidden|clip)/.test(s.overflowX) || /(hidden|clip)/.test(s.overflow);
      if (el.scrollWidth > el.clientWidth + 1 && corta) { if (s.textOverflow === 'ellipsis') { if (!el.title && !el.closest('[title]')) out.reticencias_sem_dica++; } else out.cortados.push(nome(el)); }
      if (el.scrollHeight > el.clientHeight + 3 && /(hidden|clip)/.test(s.overflowY) && el.clientHeight > 0 && !s.webkitLineClamp) out.cortados.push('altura: ' + nome(el));
      const fg = lum(s.color), bg = fundo(el);
      if (bg !== null && fg[1] > 0.9) { const c = (Math.max(fg[0], bg) + 0.05) / (Math.min(fg[0], bg) + 0.05); const grande = parseFloat(s.fontSize) >= 18; if (c < (grande ? 3 : 4.5) - 0.01) out.contraste.push(c.toFixed(1) + ':1 ' + nome(el)); }
    }
    if ((r.right > W + 2 || r.left < -2) && !rolavel(el) && s.position !== 'fixed' && r.width < W * 1.5 && !el.closest('.sidebar')) out.fora_da_tela.push(nome(el));
    if (el.matches('button, a.btn, .btn, input, select, textarea')) { botoes.push([el, r]); if (W < 500 && (r.height < 30 || r.width < 30) && el.matches('button, .btn')) out.alvo_pequeno.push(Math.round(r.width) + 'x' + Math.round(r.height) + ' ' + nome(el)); }
  }
  for (let i = 0; i < botoes.length; i++) for (let j = i + 1; j < botoes.length; j++) {
    const [a, ra] = botoes[i], [b, rb] = botoes[j]; if (a.contains(b) || b.contains(a)) continue;
    const x = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left), y = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
    if (x > 4 && y > 4) out.sobrepostos.push(nome(a) + ' × ' + nome(b));
  }
  for (const k of ['cortados', 'fora_da_tela', 'sobrepostos', 'contraste', 'alvo_pequeno']) out[k] = [...new Set(out[k])].slice(0, 12);
  return out;
}
"""


def semear(app):
    """Dados variados: nomes longos, campos vazios, muitas linhas."""
    hoje = dt.date.today(); d = lambda n: (hoje - dt.timedelta(days=n)).isoformat()
    with app.app.app_context():
        db = app.get_db()
        ex = db.execute("INSERT INTO gspn_execucoes (iniciada_em, concluida_em, status) VALUES (?,?,'ok')", (d(0) + " 09:40:00", d(0) + " 09:45:00")).lastrowid
        nomes = ["Maria Aparecida dos Santos Oliveira Albuquerque de Vasconcelos", "João", "", "CONDOMÍNIO EDIFÍCIO RESIDENCIAL JARDIM DAS ACÁCIAS LTDA ME", "Ana Lima"]
        sts = [("Reparo Completo", ""), ("Pendente", "Peça Indisponível (ASC)"), ("Pendente", "Aguardando confirmação de custo de reparo pelo consumidor"), ("Técnico designado", ""), ("Pendente", "Peça Disponível no Armazém (Samsung)"), ("Pendente SAW", "Aguardando SAW")]
        tipos = ["Balcão", "Em Domicílio", "Return Handling", "Balcão"]
        mods = ["SM-S928BZKKZTO", "QN65Q60DAGXZD", "SM-A556EZKSZTO", "", "NP750XGJ-KG2BR"]
        for i in range(70):
            st, mo = sts[i % len(sts)]
            so = str(4100000000 + i)
            db.execute("""INSERT OR REPLACE INTO gspn_os (so_nro, asc_job, criado, modelo, serie, cliente, cidade, tipo_servico, status, motivo, app_data, garantia, primeira_execucao, ultima_execucao, ativa)
                          VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
                       (so, str(186000 + i), d(i % 75), mods[i % 5], "R58X%05d" % i if i % 7 else "", nomes[i % 5], "São Bernardo do Campo", tipos[i % 4], st, mo, d(i % 9 - 3) if i % 4 else None, "LP" if i % 3 else "OW", ex, ex))
            db.execute("INSERT INTO gspn_os_hist (execucao_id, so_nro, status, motivo) VALUES (?,?,?,?)", (ex, so, st, mo))
        for i in range(12):
            db.execute("INSERT INTO tarefas (titulo, status, responsavel_id, data_vencimento) VALUES (?,?,1,?)", ("Tarefa de teste número %d com um título propositalmente comprido para ver se a tela aguenta" % i, "Pendente", d(i - 4)))
        db.commit()


def main():
    from test_seguranca import carregar_app
    from werkzeug.serving import make_server
    from playwright.sync_api import sync_playwright
    os.makedirs(SAIDA, exist_ok=True)
    app, _ = carregar_app()
    try:
        semear(app)
    except Exception as e:
        print("aviso: não consegui semear tudo:", e)
    c = app.app.test_client()
    lg = c.post("/api/auth/login", json={"usuario": "admin", "senha": "Teste#12345"}).get_json()
    h = {"Authorization": "Bearer " + lg["token"]}
    try:   # conteúdo para chat e inteligência
        n = c.post("/api/usuarios", headers=h, json={"nome": "Marcela Teste", "usuario": "lab.m", "perfil_id": 6}).get_json()
        with app.app.app_context():
            uid = app.get_db().execute("SELECT id FROM usuarios WHERE usuario='lab.m'").fetchone()["id"]
        cid = c.post("/api/chat/conversas", headers=h, json={"tipo": "grupo", "nome": "Grupo de teste com nome bem comprido para ver o corte", "membros": [uid]}).get_json()["id"]
        for t in ("Acho que tivemos R$ 5.000 de lucro nesse mês.", "Mas ainda temos custos de peças que não foram aportados.", "Mensagem bem longa " * 20):
            c.post(f"/api/chat/conversas/{cid}/mensagens", headers=h, json={"texto": t})
        c.post("/api/morgana/inteligencia/rodar", headers=h)
    except Exception as e:
        print("aviso:", e)
    srv = make_server("127.0.0.1", PORTA, app.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    sessao = json.dumps({"token": lg["token"], "usuario": {**lg, "primeiro_acesso": False}, "ultima": int(time.time() * 1000)})
    rel = {"quando": dt.datetime.now().isoformat(timespec="seconds"), "tamanhos": TAMANHOS, "telas": [], "erros_console": []}
    with sync_playwright() as p:
        br = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        for tema in ("claro", "escuro"):
            for tam, (w, hh) in TAMANHOS.items():
                if tema == "escuro" and tam != "desktop":
                    continue
                ctx = br.new_context(viewport={"width": w, "height": hh})
                ctx.add_init_script(f"try{{localStorage.setItem('abcsam_op_sessao', {json.dumps(sessao)});localStorage.setItem('abcsam_tema','{tema}');localStorage.setItem('abcsam_chat_aberto','0');['1','admin','Administrador'].forEach(k=>localStorage.setItem('abcsam_boasvindas_'+k,'1'));}}catch(e){{}}")
                def _local(route):   # o painel chama o endereço oficial; no laboratório isso é desviado para a cópia de teste
                    try:
                        r = route.fetch(url=route.request.url.replace("https://abcsam.pythonanywhere.com", f"http://127.0.0.1:{PORTA}"))
                        route.fulfill(response=r, headers={**r.headers, "access-control-allow-origin": f"http://127.0.0.1:{PORTA}", "access-control-allow-headers": "Content-Type, Authorization, X-Fundo"})
                    except Exception:
                        route.abort()
                ctx.route("https://abcsam.pythonanywhere.com/**", _local)
                ctx.route("https://fonts.g*/**", lambda route: route.abort())
                pg = ctx.new_page()
                pg.on("console", lambda m, tam=tam: rel["erros_console"].append({"tam": tam, "txt": m.text[:300]}) if m.type == "error" and "ERR_FAILED" not in m.text and "fonts" not in m.text else None)
                pg.on("pageerror", lambda e, tam=tam: rel["erros_console"].append({"tam": tam, "txt": "JS: " + str(e)[:300]}))
                pg.goto(f"http://127.0.0.1:{PORTA}/painel", wait_until="networkidle")
                pg.wait_for_timeout(1200)
                paginas = pg.evaluate("() => [...new Map([...document.querySelectorAll('.nav-item[data-page]')].map(e => [e.dataset.page + '|' + (e.dataset.sub || ''), [e.dataset.page, e.dataset.sub || '']])).values()]")
                paginas = [x for x in paginas if x[0] not in ("chat", "fechamento")] + [["__chat__", ""]]
                for pag, sub in paginas:
                    t0 = time.time()
                    try:
                        if pag == "__chat__":
                            pg.evaluate("async () => { navegarPara('dashboard'); chDock(true); await new Promise(r => setTimeout(r, 900)); if (CH.lista[0]) await chEntrar(CH.lista[0].id); }")
                        else:
                            pg.evaluate("([p, s]) => navegarPara(p, s)", [pag, sub])
                        pg.wait_for_load_state("networkidle", timeout=8000)
                    except Exception:
                        pass
                    pg.wait_for_timeout(500)
                    ms = int((time.time() - t0) * 1000)
                    nome = f"{pag.strip('_')}{('-' + sub) if sub else ''}"
                    try:
                        achados = pg.evaluate(DETECTOR)
                    except Exception as e:
                        achados = {"erro_detector": str(e)[:200]}
                    arq = f"{tema}-{tam}-{nome}.png"
                    try:
                        pg.screenshot(path=os.path.join(SAIDA, arq), full_page=False)
                    except Exception:
                        arq = None
                    vazio = pg.evaluate("() => { const a = document.querySelector('.page.active'); return a ? a.innerText.trim().length : -1 }") if pag != "__chat__" else 1
                    rel["telas"].append({"tela": nome, "tema": tema, "tam": tam, "ms": ms, "img": arq, "vazia": vazio == 0, **achados})
                    if pag == "__chat__":
                        pg.evaluate("() => chDock(false)")
                ctx.close()
        br.close()
    srv.shutdown()
    tot = {k: sum((len(t.get(k) or []) if isinstance(t.get(k), list) else int(bool(t.get(k)))) for t in rel["telas"]) for k in ("cortados", "fora_da_tela", "sobrepostos", "contraste", "alvo_pequeno", "rolagem_lateral", "vazia")}
    rel["resumo"] = {"telas_inspecionadas": len(rel["telas"]), "erros_console": len(rel["erros_console"]), **tot}
    json.dump(rel, open(os.path.join(SAIDA, "relatorio.json"), "w"), ensure_ascii=False, indent=1)
    print(json.dumps(rel["resumo"], ensure_ascii=False))


if __name__ == "__main__":
    main()
