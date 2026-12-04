// Espera que não depende do relógio da aba. Com a aba do GSPN em segundo plano por mais de 5 minutos, o Chrome passa a acordar
// os temporizadores da página só 1 vez por minuto, e as esperas estouravam o prazo (falha real de 03/12 19:37: custo real e
// compatibilidade). O temporizador de um Worker não sofre esse freio; se o Worker não puder ser criado, cai no setTimeout.
window.__abcsamDorme = (() => {
  let w = null, n = 0; const fila = {};
  try { w = new Worker(URL.createObjectURL(new Blob(['onmessage = e => setTimeout(() => postMessage(e.data[0]), e.data[1]);'], { type: 'text/javascript' })));
    w.onmessage = e => { const f = fila[e.data]; delete fila[e.data]; if (f) f(); }; w.onerror = () => { w = null; Object.values(fila).forEach(f => f()); }; } catch (e) { w = null; }
  return ms => new Promise(r => { if (!w) return setTimeout(r, ms); const id = ++n; fila[id] = r; try { w.postMessage([id, ms]); } catch (e) { delete fila[id]; setTimeout(r, ms); } });
})();
// espera até a condição valer; confere uma última vez depois do prazo (a resposta pode ter chegado enquanto a aba dormia)
window.__abcsamAte = async (cond, ms) => { const t = Date.now(); const ok = () => { try { return !!cond(); } catch (e) { return false; } }; while (Date.now() - t < ms) { if (ok()) return true; await window.__abcsamDorme(250); } return ok(); };

// Prova de conceito da "consulta direta" (só observa): anota qual pedido de rede a própria tela do GSPN faz ao pesquisar as OS,
// para a extensão tentar repetir a MESMA consulta sem depender da aba. Não muda nenhum pedido; guarda só os 6 últimos, na memória da aba.
window.__abcsamGravar = function (w) {
  try {
    if (!w || w.__abcsamGravando) return; w.__abcsamGravando = true;
    const topo = window; topo.__abcsamReqs = topo.__abcsamReqs || [];
    const P = w.XMLHttpRequest && w.XMLHttpRequest.prototype; if (!P) return;
    const o = P.open, sd = P.send, sh = P.setRequestHeader;
    P.open = function (m, u) { try { this.__r = { m: String(m || 'GET').toUpperCase(), u: new URL(u, w.location.href).href, h: {} }; } catch (e) {} return o.apply(this, arguments); };
    P.setRequestHeader = function (k, v) { try { if (this.__r) this.__r.h[k] = String(v); } catch (e) {} return sh.apply(this, arguments); };
    P.send = function (b) {
      try { const r = this.__r; if (r) { r.b = b == null ? null : (typeof b === 'string' ? b : (b instanceof w.URLSearchParams ? b.toString() : null)); r.corpo = b == null ? 'vazio' : typeof b === 'string' ? 'texto' : (b.constructor && b.constructor.name) || 'outro';
        this.addEventListener('load', () => { try { r.st = this.status; const t = String(this.responseText || ''); r.len = t.length; let n = null; try { const j = JSON.parse(t); if (j && j.etSvcInfo !== undefined) n = (j.etSvcInfo || []).length; } catch (e) {} r.n = n; topo.__abcsamReqs.push(r); if (topo.__abcsamReqs.length > 6) topo.__abcsamReqs.shift(); } catch (e) {} }); } } catch (e) {}
      return sd.apply(this, arguments);
    };
  } catch (e) {}
};

// Coletor da Morgana — leitura das OS abertas do GSPN. SOMENTE LEITURA.
// Faz exatamente o que a rotina das 09:40 já fazia: abre a lista de Service Orders pelo menu interno, pesquisa por status
// e lê o resultado que a própria tela carrega (jsonObj.etSvcInfo). Não preenche nem envia nenhum formulário de alteração.
window.__abcsamColetar = async function (op) {
  op = Object.assign({ esperaMenu: 5000, esperaBusca: 25000, pausa: 1500 }, op || {});
  const dorme = window.__abcsamDorme;
  const ate = window.__abcsamAte;
  const dataISO = v => { const m = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(String(v || '').trim()); return m && m[3] !== '0000' ? `${m[3]}-${m[1]}-${m[2]}` : null; };
  const hoje = new Date(); const p2 = n => String(n).padStart(2, '0');
  const fim = `${p2(hoje.getMonth() + 1)}.${p2(hoje.getDate())}.${hoje.getFullYear()}`, ini = `01.01.${hoje.getFullYear()}`;
  try {
    if (!window.frames || window.frames.length < 2) return { erro: 'GSPN sem menu (deslogado ou em branco)' };
    const menu = () => window.frames[0].frames[0].document;
    const abrir = caminho => { const td = [...menu().querySelectorAll('td[onclick]')].find(e => (e.getAttribute('onclick') || '').includes(caminho)); if (!td) return false; td.click(); return true; };
    const area = () => window.frames[1];
    const campo = n => { const d = area().document; return (d.getElementsByName(n)[0]) || d.getElementById(n); };
    if (!abrir('/svctracking/lite/ServiceOrderListLite.jsp')) return { erro: 'não achei a tela de Service Orders no menu do GSPN' };
    await dorme(op.esperaMenu);
    // espera a tela CERTA: a anterior (ex.: Estoque) também tem displaySearch e enganava a leitura (falha real de 03/12)
    if (!(await ate(() => area().location.pathname.includes('ServiceOrderListLite') && typeof area().displaySearch === 'function' && !!campo('status1'), 20000))) return { erro: 'a tela de Service Orders não carregou' };
    try { window.__abcsamReqs = []; window.__abcsamGravar(area()); window.__abcsamGravar(window); } catch (e) {}
    const todas = {}; const porStatus = {};
    for (const st of [null, 'ST010', 'ST015', 'ST025', 'ST030', 'ST035']) {
      if (st) { const s = campo('status1'); if (!s) return { erro: 'campo de status não encontrado' }; s.value = st; }
      // regra do GSPN: sempre a data final primeiro, depois a inicial
      for (const [n, v] of [['req_date_to1', fim], ['dateType_to', fim], ['req_date_from1', ini], ['dateType_from', ini]]) { const c = campo(n); if (c) c.value = v; }
      area().jsonObj = null;
      area().displaySearch(0, 0);
      const veio = await ate(() => area().jsonObj && area().jsonObj.etSvcInfo !== undefined, op.esperaBusca);
      if (!veio && !area().jsonObj) return { erro: 'a busca do status ' + (st || 'padrão') + ' não respondeu' };
      const linhas = (area().jsonObj && area().jsonObj.etSvcInfo) || [];
      porStatus[st || 'padrao'] = linhas.length;
      for (const r of linhas) {
        const so = String(r.service_order_no || '').trim(); if (!so) continue;
        const status = String(r.status_desc || '').trim();
        if (/entregue|cancel/i.test(status)) continue;
        const nova = { so_nro: so, asc_job: String(r.asc_job_no || '').trim() || null, criado: dataISO(r.request_date), modelo: r.model || null, serie: r.serial_no || null,
          cliente: String(r.customer_name || '').trim() || null, cidade: r.city_name || null, tipo_servico: r.service_type_desc || null, status, motivo: r.reason_desc || null,
          app_data: dataISO(r.anticipated_date), garantia: r.wty_type || null };
        // a mesma OS pode vir em mais de uma busca: junta sem perder campo já lido
        const velha = todas[so] || {}; for (const k in nova) if (nova[k] === null || nova[k] === '') nova[k] = velha[k] !== undefined ? velha[k] : nova[k];
        todas[so] = nova;
      }
      await dorme(op.pausa);
    }
    // conferência: total de OS abertas no Monitoramento (melhor esforço; se não der para ler, vai nulo e o painel decide)
    let total = null, totalTexto = null;
    try {
      if (abrir('/svctracking/monitor/SVCJobSummarybyStatus.jsp')) {
        await dorme(op.esperaMenu);
        if (await ate(() => area().location.pathname.includes('SVCJobSummarybyStatus') && typeof area().displaySearch === 'function', 15000)) {
          area().displaySearch(); await dorme(op.esperaMenu);
          // a tabela do topo tem uma linha de títulos que começa com "Total" e, logo abaixo, a linha dos números: o total é a 1ª célula dela
          const trs = [...area().document.querySelectorAll('tr')].filter(t => t.cells && t.cells.length > 1);
          const i = trs.findIndex(t => /^total$/i.test((t.cells[0].innerText || '').trim()));
          const linha = i >= 0 ? trs[i + 1] : null;
          if (linha) { totalTexto = linha.innerText.replace(/\s+/g, ' ').slice(0, 80); const n = parseInt((linha.cells[0].innerText || '').replace(/[^\d]/g, ''), 10); if (!isNaN(n)) total = n; }
        }
      }
    } catch (e) {}
    return { os: Object.values(todas), total_monitor: total, total_texto: totalTexto, por_status: porStatus, versao: '1.6.11' };
  } catch (e) { return { erro: 'falha na leitura: ' + (e && e.message ? e.message : e) }; }
};

// Estoque Geral do GSPN (somente leitura): pesquisa, percorre as páginas e só devolve se leu exatamente o "Total Search" da tela.
window.__abcsamEstoque = async function (op) {
  op = Object.assign({ esperaMenu: 6000, esperaBusca: 20000 }, op || {});
  const dorme = window.__abcsamDorme;
  const ate = window.__abcsamAte;
  const num = v => { const n = parseFloat(String(v || '').replace(/,/g, '')); return isNaN(n) ? null : n; };   // GSPN: vírgula é milhar, ponto é decimal
  const dataISO = v => { const m = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(String(v || '').trim()); return m && m[3] !== '0000' ? `${m[3]}-${m[1]}-${m[2]}` : null; };
  try {
    if (!window.frames || window.frames.length < 2) return { erro: 'GSPN sem menu (deslogado ou em branco)' };
    const td = [...window.frames[0].frames[0].document.querySelectorAll('td[onclick]')].find(e => (e.getAttribute('onclick') || '').includes('/invmgnt/inv/StockOverview.jsp'));
    if (!td) return { erro: 'não achei a tela de Estoque Geral no menu do GSPN' };
    td.click(); await dorme(op.esperaMenu);
    const area = () => window.frames[1];
    if (!(await ate(() => area().location.pathname.includes('StockOverview') && typeof area().displaySearch === 'function' && typeof area().gridDraw === 'function', 20000))) return { erro: 'a tela de Estoque Geral não carregou' };
    const linhas = () => [...area().document.querySelectorAll('tr')].filter(t => t.cells && t.cells.length === 16 && /^\d{2}\.\d{2}\.\d{4}$/.test((t.cells[15].innerText || '').trim()));
    const total = () => { const m = /Total Search\s*:\s*([\d,]+)/.exec(area().document.body.innerText || ''); return m ? parseInt(m[1].replace(/,/g, ''), 10) : null; };
    // garante a visão "Estoque" (a da loja), caso a tela tenha ficado em "Estoque do técnico"
    const rEst = [...area().document.getElementsByName('stock')].find(r => r.value === '2'); if (rEst && !rEst.checked) { rEst.checked = true; if (typeof area().showHide === 'function') area().showHide(); await dorme(400); }
    area().displaySearch(0, 0);
    if (!(await ate(() => total() !== null && (total() === 0 || linhas().length > 0), op.esperaBusca))) return { erro: 'a busca do estoque não respondeu' };
    const n = total(); const itens = {}; const paginas = Math.ceil(n / 100);
    for (let p = 0; p < paginas; p++) {
      if (p > 0) { const antes = linhas().length ? linhas()[0].cells[2].innerText : ''; area().gridDraw(p, 0); if (!(await ate(() => linhas().length > 0 && linhas()[0].cells[2].innerText !== antes, op.esperaBusca))) return { erro: 'a página ' + (p + 1) + ' do estoque não carregou' }; }
      for (const t of linhas()) { const c = [...t.cells].map(x => (x.innerText || '').trim()); if (!c[2]) continue;
        itens[c[2]] = { codigo: c[2], descricao: c[3], qtd_total: num(c[4]), qtd_tecnico: num(c[6]), localizacao: c[9] || c[7] || c[8] || null, valor_unit: num(c[12]), modificado: dataISO(c[15]) }; }
    }
    const lista = Object.values(itens);
    if (lista.length !== n) return { erro: `estoque incompleto: li ${lista.length} de ${n} peças` };
    return { itens: lista, total: n, versao: '1.6.11' };
  } catch (e) { return { erro: 'falha na leitura do estoque: ' + (e && e.message ? e.message : e) }; }
};


// Estoque dos técnicos (somente leitura): mesma tela do Estoque Geral, opção "Estoque do técnico", técnico "-- All --".
// Só devolve se leu exatamente o "Total Search" da tela.
window.__abcsamTecnicos = async function (op) {
  op = Object.assign({ esperaMenu: 6000, esperaBusca: 20000 }, op || {});
  const dorme = window.__abcsamDorme;
  const ate = window.__abcsamAte;
  const num = v => { const n = parseFloat(String(v || '').replace(/,/g, '')); return isNaN(n) ? null : n; };
  try {
    if (!window.frames || window.frames.length < 2) return { erro: 'GSPN sem menu (deslogado ou em branco)' };
    const td = [...window.frames[0].frames[0].document.querySelectorAll('td[onclick]')].find(e => (e.getAttribute('onclick') || '').includes('/invmgnt/inv/StockOverview.jsp'));
    if (!td) return { erro: 'não achei a tela de Estoque Geral no menu do GSPN' };
    td.click(); await dorme(op.esperaMenu);
    const area = () => window.frames[1];
    if (!(await ate(() => area().location.pathname.includes('StockOverview') && typeof area().displaySearch === 'function' && typeof area().showHide === 'function' && area().document.getElementsByName('engineer').length > 0, 20000))) return { erro: 'a tela de Estoque Geral não carregou' };
    const d = () => area().document;
    const rTec = [...d().getElementsByName('stock')].find(r => r.value === '1');
    if (!rTec) return { erro: 'não achei a opção "Estoque do técnico"' };
    rTec.checked = true; area().showHide(); await dorme(500);
    d().getElementsByName('engineer')[0].value = '';   // -- All --: todos os técnicos de uma vez
    const visivel = e => !!(e.offsetWidth || e.offsetHeight);
    // linha de dado: 8 colunas, a 1ª é o número da linha e a 5ª o código do técnico
    const linhas = () => [...d().querySelectorAll('tr')].filter(t => t.cells && t.cells.length === 8 && visivel(t) && /^\d+$/.test((t.cells[0].innerText || '').trim()) && /^\d{6,}$/.test((t.cells[4].innerText || '').trim()));
    const total = () => { const m = /Total Search\s*:\s*([\d,]+)/.exec(d().body.innerText || ''); return m ? parseInt(m[1].replace(/,/g, ''), 10) : null; };
    area().displaySearch(0, 0);
    await dorme(1500);
    if (!(await ate(() => total() !== null && (total() === 0 ? linhas().length === 0 : linhas().length > 0), op.esperaBusca))) return { erro: 'a busca do estoque dos técnicos não respondeu' };
    await dorme(800);
    const n = total(); const itens = {}; const paginas = Math.ceil(n / 100);
    for (let p = 0; p < paginas; p++) {
      if (p > 0) { const antes = linhas().length ? linhas()[0].cells[0].innerText : ''; area().gridDraw(p, 0); if (!(await ate(() => linhas().length > 0 && linhas()[0].cells[0].innerText !== antes, op.esperaBusca))) return { erro: 'a página ' + (p + 1) + ' do estoque dos técnicos não carregou' }; }
      for (const t of linhas()) { const c = [...t.cells].map(x => (x.innerText || '').trim()); if (!c[2]) continue;
        itens[c[2] + '|' + c[4]] = { codigo: c[2], descricao: c[3], cod_tec: c[4], tecnico: c[5], quantidade: num(c[6]), map: num(c[7]) }; }
    }
    const lista = Object.values(itens);
    if (lista.length !== n) return { erro: `estoque dos técnicos incompleto: li ${lista.length} de ${n} linhas` };
    return { itens: lista, total: n, versao: '1.6.11' };
  } catch (e) { return { erro: 'falha na leitura do estoque dos técnicos: ' + (e && e.message ? e.message : e) }; }
};


// Peças pendentes (somente leitura): "Lista de pedidos pendentes", 12 janelas de 30 dias (o GSPN recusa mais de 31).
// Regra do GSPN: preencher primeiro a data final e depois a inicial. Nunca passa de 31 dias, para a tela não abrir aviso.
window.__abcsamPecas = async function (op) {
  op = Object.assign({ esperaMenu: 6000, esperaBusca: 25000, pausa: 1200, janelas: 12 }, op || {});
  const dorme = window.__abcsamDorme;
  const ate = window.__abcsamAte;
  const f = x => String(x.getMonth() + 1).padStart(2, '0') + '.' + String(x.getDate()).padStart(2, '0') + '.' + x.getFullYear();
  const iso = x => x.getFullYear() + '-' + String(x.getMonth() + 1).padStart(2, '0') + '-' + String(x.getDate()).padStart(2, '0');
  try {
    if (!window.frames || window.frames.length < 2) return { erro: 'GSPN sem menu (deslogado ou em branco)' };
    const td = [...window.frames[0].frames[0].document.querySelectorAll('td[onclick]')].find(e => (e.getAttribute('onclick') || '').includes('/po/POPendingList.jsp'));
    if (!td) return { erro: 'não achei a Lista de pedidos pendentes no menu do GSPN' };
    td.click(); await dorme(op.esperaMenu);
    const area = () => window.frames[1]; const campo = n => area().document.getElementsByName(n)[0];
    if (!(await ate(() => area().location.pathname.includes('POPendingList') && typeof area().displaySearch === 'function' && !!campo('fromDate') && !!campo('toDate'), 20000))) return { erro: 'a Lista de pedidos pendentes não carregou' };
    const rP = [...area().document.getElementsByName('flag')].find(r => r.value === 'P'); if (rP) rP.checked = true;   // Pendência (não "Rejected")
    const itens = {}; let ok = 0, fim = new Date(), ini = fim;
    for (let i = 0; i < op.janelas; i++) {
      ini = new Date(fim); ini.setDate(ini.getDate() - 29);
      campo('toDate').value = f(fim); campo('fromDate').value = f(ini);
      area().jsonObj = null; area().displaySearch(0, 0);
      if (!(await ate(() => area().jsonObj && area().jsonObj.returnCode !== undefined, op.esperaBusca))) break;
      const j = area().jsonObj; const L = j.ptDataList || [];
      if (!L.length && String(j.returnCode) !== '4' && !/no data/i.test(j.returnMessage || '')) break;   // resposta estranha: não conta como janela lida
      if (/Próximo/.test(area().document.body.innerText) && /Anterior\s*1\s*2/.test(area().document.body.innerText)) return { erro: 'uma janela de peças pendentes veio com mais de uma página; preciso aprender a paginar' };
      for (const r of L) { const ped = String(r.poNo || '').trim(), it = String(r.soItemNo || '').trim(); if (!ped || !it) continue;
        itens[ped + '|' + it] = { pedido: ped, item: it, codigo: r.part || null, descricao: r.partDesc || null, quantidade: Number(r.poQty) || null, pendente: Number(r.pendingQty) || null,
          status: r.statusDesc || null, previsao: r.etd || null, status_pecas: (r.remark2 || '') + ':' + (r.backOrdReasonDesc || ''), data_pedido: r.poDate || null, dias: r.pendingAging, confirmacao: r.soNo || null }; }
      ok++; fim = new Date(ini); fim.setDate(fim.getDate() - 1); await dorme(op.pausa);
    }
    if (ok !== op.janelas) return { erro: `peças pendentes: só ${ok} de ${op.janelas} janelas do GSPN responderam` };
    return { itens: Object.values(itens), total: Object.keys(itens).length, janelas: op.janelas, janelas_ok: ok, janela_de: iso(ini), versao: '1.6.11' };
  } catch (e) { return { erro: 'falha na leitura das peças pendentes: ' + (e && e.message ? e.message : e) }; }
};

// OS entregues e canceladas (somente leitura): Service Order Management Light, aba "Opção secundária", janelas de 7 dias
// (o GSPN só aceita 7), últimos 35 dias. Data final sempre antes da inicial.
window.__abcsamEntradas = async function (op) {
  op = Object.assign({ esperaMenu: 5000, esperaBusca: 30000, pausa: 1000, janelas: 5, status: ['ST040', 'ST051', 'ST052'] }, op || {});
  const dorme = window.__abcsamDorme;
  const ate = window.__abcsamAte;
  const f = x => String(x.getMonth() + 1).padStart(2, '0') + '.' + String(x.getDate()).padStart(2, '0') + '.' + x.getFullYear();
  const dataISO = v => { const m = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(String(v || '').trim()); return m && m[3] !== '0000' ? `${m[3]}-${m[1]}-${m[2]}` : null; };
  try {
    if (!window.frames || window.frames.length < 2) return { erro: 'GSPN sem menu (deslogado ou em branco)' };
    const td = [...window.frames[0].frames[0].document.querySelectorAll('td[onclick]')].find(e => (e.getAttribute('onclick') || '').includes('/svctracking/lite/ServiceOrderListLite.jsp'));
    if (!td) return { erro: 'não achei a tela de Service Orders no menu do GSPN' };
    td.click(); await dorme(op.esperaMenu);
    const area = () => window.frames[1]; const campo = n => area().document.getElementsByName(n)[0];
    if (!(await ate(() => area().location.pathname.includes('ServiceOrderListLite') && typeof area().displaySearch === 'function' && typeof area().setTab === 'function' && !!campo('status2'), 20000))) return { erro: 'a tela de Service Orders não carregou' };
    area().setTab('2'); await dorme(400);
    const todas = {}; let ok = 0; const consultas = op.janelas * op.status.length;
    let fim = new Date();
    fora: for (let i = 0; i < op.janelas; i++) {
      const ini = new Date(fim); ini.setDate(ini.getDate() - 6);
      for (const st of op.status) {
        campo('status2').value = st; if (campo('reason2')) campo('reason2').value = '';
        campo('req_date_to1').value = f(fim); campo('req_date_from1').value = f(ini);
        area().jsonObj = null; area().displaySearch(0, 0);
        if (!(await ate(() => area().jsonObj && (area().jsonObj.etSvcInfo !== undefined || area().jsonObj.returnCode !== undefined), op.esperaBusca))) break fora;
        for (const r of (area().jsonObj.etSvcInfo || [])) { const so = String(r.service_order_no || '').trim(); if (!so) continue;
          todas[so] = { so_nro: so, asc_job: String(r.asc_job_no || '').trim() || null, criado: dataISO(r.request_date), status: String(r.status_desc || '').trim(), cliente: String(r.customer_name || '').trim() || null, modelo: r.model || null, serie: r.serial_no || null }; }
        ok++; await dorme(op.pausa);
      }
      fim = new Date(ini); fim.setDate(fim.getDate() - 1);
    }
    try { area().setTab('1'); } catch (e) {}
    if (ok !== consultas) return { erro: `entregues/canceladas: só ${ok} de ${consultas} consultas do GSPN responderam` };
    return { os: Object.values(todas), total: Object.keys(todas).length, janelas: consultas, janelas_ok: ok, versao: '1.6.11' };
  } catch (e) { return { erro: 'falha na leitura de entregues/canceladas: ' + (e && e.message ? e.message : e) }; }
};


// Custo real das peças (somente leitura): "Visualizar/Alterar Pedido", últimos 20 dias. Para cada pedido ainda não lido, abre o
// nº de confirmação (displayDetail = só consulta) e lê o preço de dentro do pedido, que é o valor com imposto.
// NUNCA chama goChange, poChange nem poChangeVerify (são as funções de alterar pedido).
window.__abcsamCustos = async function (op) {
  op = Object.assign({ esperaMenu: 6000, esperaBusca: 30000, pausa: 700, dias: 20, maximo: 25, conhecidos: [] }, op || {});
  const dorme = window.__abcsamDorme;
  const ate = window.__abcsamAte;
  const f = x => String(x.getMonth() + 1).padStart(2, '0') + '.' + String(x.getDate()).padStart(2, '0') + '.' + x.getFullYear();
  const num = v => { const n = parseFloat(String(v == null ? '' : v).replace(/,/g, '')); return isNaN(n) ? null : n; };
  const dataISO = v => { v = String(v || '').trim(); let m = /^(\d{4})(\d{2})(\d{2})$/.exec(v); if (m) return `${m[1]}-${m[2]}-${m[3]}`; m = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(v); return m ? `${m[3]}-${m[1]}-${m[2]}` : null; };
  try {
    if (!window.frames || window.frames.length < 2) return { erro: 'GSPN sem menu (deslogado ou em branco)' };
    const td = [...window.frames[0].frames[0].document.querySelectorAll('td[onclick]')].find(e => (e.getAttribute('onclick') || '').includes('/po/POStatus.jsp'));
    if (!td) return { erro: 'não achei a tela Visualizar Pedido no menu do GSPN' };
    td.click(); await dorme(op.esperaMenu);
    const area = () => window.frames[1]; const campo = n => area().document.getElementsByName(n)[0];
    if (!(await ate(() => area().location.pathname.includes('POStatus') && typeof area().displaySearch === 'function' && typeof area().displayDetail === 'function' && !!campo('fromDate'), 20000))) return { erro: 'a tela Visualizar Pedido não carregou' };
    const fim = new Date(), ini = new Date(); ini.setDate(ini.getDate() - Math.min(op.dias, 55));
    campo('toDate').value = f(fim); campo('fromDate').value = f(ini);
    area().jsonObj = null; area().displaySearch(0, 0);
    if (!(await ate(() => area().jsonObj && (area().jsonObj.soList !== undefined || area().jsonObj.success !== undefined), op.esperaBusca))) return { erro: 'a busca de pedidos não respondeu' };
    const ja = new Set(op.conhecidos || []);
    const todos = (area().jsonObj.soList || []).filter(o => o.soNo && o.poNo && num(o.amount) > 0);
    const fila = todos.filter(o => !ja.has(o.soNo)).slice(0, op.maximo);
    const itens = [], lidos = [];
    for (const o of fila) {
      area().jsonDetailObj = null; area().displayDetail(o.soNo);
      if (!(await ate(() => area().jsonDetailObj && area().jsonDetailObj.success !== undefined, op.esperaBusca))) break;
      await dorme(300);
      const L = area().jsonDetailObj.soList || [];
      if (L.some(x => x.soNo !== o.soNo || x.poNo !== o.poNo)) return { erro: 'o GSPN devolveu o detalhe de outro pedido; parei para não gravar custo errado' };
      for (const x of L) { const v = num(x.price), cod = String(x.soPart || x.poPart || '').trim(); if (!cod || !(v > 0)) continue;
        itens.push({ codigo: cod, pedido: o.poNo, valor_unit: v, quantidade: num(x.poQty), data_pedido: dataISO(x.poDate) || dataISO(o.poDate), confirmacao: o.soNo }); }
      lidos.push({ confirmacao: o.soNo, pedido: o.poNo });
      await dorme(op.pausa);
    }
    try { area().goList(); } catch (e) {}
    if (lidos.length !== fila.length) return { erro: `custo real: só ${lidos.length} de ${fila.length} pedidos responderam` };
    return { itens, lidos, total: lidos.length, faltam: todos.filter(o => !ja.has(o.soNo)).length - lidos.length, versao: '1.6.11' };
  } catch (e) { return { erro: 'falha na leitura do custo real: ' + (e && e.message ? e.message : e) }; }
};


// Compatibilidade de peças (somente leitura): para UMA peça do radar por vez.
// 1) "Lista de modelos por peça": quais modelos usam a peça. 2) "Lista de peças por Modelo": para cada modelo, as versões;
// para cada versão, confere se a peça está na lista de peças daquela versão. No máximo `maximo` versões por leitura
// (continua na leitura seguinte). NUNCA chama addToCart nem createPo (carrinho e pedido).
window.__abcsamCompat = async function (op) {
  op = Object.assign({ esperaMenu: 6000, esperaBusca: 30000, pausa: 500, maximo: 15, peca: null }, op || {});
  const dorme = window.__abcsamDorme;
  const ate = window.__abcsamAte;
  const so = v => String(v || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
  try {
    if (!op.peca || !op.peca.codigo) return { nada_pendente: true, total: 0, itens: [], versao: '1.6.11' };
    const cod = String(op.peca.codigo).trim().toUpperCase();
    if (cod.replace(/\*/g, '').length < 5 || cod.includes('*')) return { erro: 'código de peça inválido para consulta: ' + cod };   // a tela abriria um aviso
    if (!window.frames || window.frames.length < 2) return { erro: 'GSPN sem menu (deslogado ou em branco)' };
    const abrir = async (caminho, pronto) => { const td = [...window.frames[0].frames[0].document.querySelectorAll('td[onclick]')].find(e => (e.getAttribute('onclick') || '').includes(caminho)); if (!td) return false; td.click(); await dorme(op.esperaMenu); return await ate(pronto, 20000); };
    const area = () => window.frames[1]; const campo = n => area().document.getElementsByName(n)[0];
    // 1) modelos que usam a peça
    if (!(await abrir('/part/ModelByPartNo.jsp', () => area().location.pathname.includes('ModelByPartNo') && typeof area().displaySearch === 'function' && !!campo('material')))) return { erro: 'a Lista de modelos por peça não carregou' };
    campo('material').value = cod; area().jsonObj = null; area().displaySearch(0, 0);
    if (!(await ate(() => area().jsonObj && area().jsonObj.success !== undefined, op.esperaBusca))) return { erro: 'a busca de modelos da peça não respondeu' };
    const visto = {}; const modelos = [];
    for (const m of (area().jsonObj.ptModelList || [])) { const mc = String(m.modelCode || '').trim().toUpperCase(); if (!mc || visto[mc]) continue; visto[mc] = 1; modelos.push({ modelo_cod: mc, modelo: String(m.modelName || '').trim().toUpperCase() || null }); }
    if (!modelos.length) return { codigo: cod, modelos: [], verificacoes: [], completa: true, nota: 'o GSPN não lista nenhum modelo para esta peça', total: 0, versao: '1.6.11' };
    // 2) versões de cada modelo e conferência da peça em cada uma
    if (!(await abrir('/part/PartListByModelVersion.jsp', () => area().location.pathname.includes('PartListByModelVersion') && typeof area().displayVersion === 'function' && typeof area().displayPart === 'function' && !!campo('Model')))) return { erro: 'a Lista de peças por Modelo não carregou' };
    const feitos = new Set((op.peca.versoes_ja_conferidas || []).map(x => so(x.modelo_cod) + '|' + so(x.versao)));
    const verificacoes = []; let completa = true, gasto = 0;
    fora: for (const m of modelos) {
      campo('Model').value = m.modelo_cod; campo('partNo').value = cod;
      area().jsonObj = null; area().displayVersion(0, 0);
      if (!(await ate(() => area().jsonObj && area().jsonObj.success !== undefined, op.esperaBusca))) { completa = false; break; }
      await dorme(400);
      const versoes = [...new Set((area().jsonObj.dataLists || []).map(v => String(v.version || '').trim().toUpperCase()).filter(Boolean))];
      for (const ver of versoes) {
        if (feitos.has(so(m.modelo_cod) + '|' + so(ver))) continue;
        if (gasto >= op.maximo) { completa = false; break fora; }
        area().jsonPartObj = null; area().displayPart(m.modelo_cod, ver, 0, 0);
        if (!(await ate(() => area().jsonPartObj && area().jsonPartObj.success !== undefined, op.esperaBusca))) { completa = false; break fora; }
        const pecas = area().jsonPartObj.dataLists;
        if (!Array.isArray(pecas)) { completa = false; break fora; }
        verificacoes.push({ modelo_cod: m.modelo_cod, versao: ver, compativel: pecas.some(x => so(x.matnr) === so(cod)) });
        gasto++;
        try { area().goBack(); } catch (e) {}
        await dorme(op.pausa);
      }
    }
    if (!verificacoes.length && !completa) return { erro: 'compatibilidade da peça ' + cod + ': nenhuma versão respondeu no GSPN' };
    return { codigo: cod, modelos, verificacoes, completa, total: verificacoes.length, nota: completa ? null : 'conferência em partes: continua na próxima leitura', versao: '1.6.11' };
  } catch (e) { return { erro: 'falha na leitura da compatibilidade: ' + (e && e.message ? e.message : e) }; }
};


// OSs Abertas do SSAM (somente leitura). Não mexe na tela: pede a página "OSs Abertas" e depois o arquivo que o próprio
// botão "Exportar para CSV" gera (2 pedidos, ~3 s, em vez de 238 páginas). Só devolve se o arquivo tem o total do rodapé.
window.__abcsamSsam = async function (op) {
  op = Object.assign({ pagina: '/lista-cs-oss-abertas' }, op || {});
  const dataISO = v => { const m = /^(\d{2})\/(\d{2})\/(\d{4})/.exec(String(v || '').trim()); return m ? `${m[3]}-${m[2]}-${m[1]}` : null; };
  // CSV com aspas: campos podem ter quebra de linha e o separador dentro das aspas
  const lerCsv = (txt, sep) => { const L = []; let lin = [], cel = '', asp = false;
    for (let i = 0; i < txt.length; i++) { const c = txt[i];
      if (asp) { if (c === '"') { if (txt[i + 1] === '"') { cel += '"'; i++; } else asp = false; } else cel += c; }
      else if (c === '"') asp = true; else if (c === sep) { lin.push(cel); cel = ''; }
      else if (c === '\n') { lin.push(cel); L.push(lin); lin = []; cel = ''; } else if (c !== '\r') cel += c; }
    if (cel !== '' || lin.length) { lin.push(cel); L.push(lin); } return L.filter(l => l.some(x => x.trim() !== '')); };
  try {
    const r1 = await fetch(op.pagina, { credentials: 'same-origin' });
    if (!r1.ok) return { erro: 'o SSAM não abriu a lista de OSs Abertas (código ' + r1.status + ')' };
    if (/\/login/i.test(r1.url)) return { erro: 'SSAM deslogado: entre no SSAM de novo' };
    const doc = new DOMParser().parseFromString(await r1.text(), 'text/html');
    const form = doc.forms[0]; const botao = [...doc.querySelectorAll('button, input')].find(x => /ExportToCsvButton$/.test(x.id || ''));
    if (!form || !botao || !botao.getAttribute('name')) return { erro: 'não achei o botão de exportar na lista de OSs Abertas do SSAM' };
    const mTot = /de\s+([\d.]+)\s*\.?\s*$/.exec(((doc.querySelector('.rgInfoPart') || {}).textContent || '').trim()); const total = mTot ? parseInt(mTot[1].replace(/\./g, ''), 10) : null;
    const fd = new URLSearchParams();
    for (const e of form.querySelectorAll('input, select, textarea')) { const n = e.getAttribute('name'); if (!n) continue; const t = (e.getAttribute('type') || '').toLowerCase(); if (['submit', 'button', 'image', 'file'].includes(t)) continue; if ((t === 'checkbox' || t === 'radio') && !e.hasAttribute('checked')) continue; fd.append(n, e.tagName === 'TEXTAREA' ? e.textContent : (e.getAttribute('value') || '')); }
    fd.set('__EVENTTARGET', botao.getAttribute('name')); fd.set('__EVENTARGUMENT', '');
    const r2 = await fetch(new URL(form.getAttribute('action') || op.pagina, r1.url).href, { method: 'POST', body: fd, credentials: 'same-origin' });
    if (!r2.ok || !/csv|xls|octet/i.test((r2.headers.get('content-type') || '') + (r2.headers.get('content-disposition') || ''))) return { erro: 'o SSAM não devolveu o arquivo das OSs Abertas' };
    const buf = await r2.arrayBuffer(); let txt = new TextDecoder('utf-8').decode(buf); if (txt.includes('�')) txt = new TextDecoder('windows-1252').decode(buf);
    txt = txt.replace(/^﻿/, '');
    const sep = [';', ',', '\t'].map(s => [s, (txt.slice(0, txt.indexOf('\n')).split(s).length)]).sort((a, b) => b[1] - a[1])[0][0];
    const L = lerCsv(txt, sep); const cab = L.shift().map(x => x.trim());
    const col = n => cab.indexOf(n); const iOS = col('OS'), iNome = col('Nome'), iMod = col('Modelo'), iEm = col('Emissão'), iSt = col('Status');
    if ([iOS, iNome, iMod, iEm, iSt].some(i => i < 0)) return { erro: 'o arquivo do SSAM veio com colunas diferentes: ' + cab.join(', ').slice(0, 120) };
    const os = {}; for (const l of L) { const n = String(l[iOS] || '').trim(); if (!n) continue; os[n] = { numero: n, cliente: (l[iNome] || '').trim() || null, modelo: (l[iMod] || '').trim() || null, entrada: dataISO(l[iEm]), status: (l[iSt] || '').trim() || null }; }
    const lista = Object.values(os);
    if (total === null) return { erro: 'não consegui ler o total de OSs Abertas no rodapé do SSAM' };
    if (L.length !== total) return { erro: `SSAM incompleto: o arquivo trouxe ${L.length} linhas e a tela diz ${total}` };
    return { os: lista, total, linhas: L.length, versao: '1.6.11' };
  } catch (e) { return { erro: 'falha na leitura do SSAM: ' + (e && e.message ? e.message : e) }; }
};

// Peças trocadas nas OS entregues (somente leitura): Service Order Management Light > "Opção secundária", status Produto Entregue (ST040),
// janela de 7 dias. Abre cada OS ainda não lida (só consulta) e lê "Informação de peças no reparo". Nunca clica em salvar, alterar ou enviar.
// Na primeira leitura também devolve um diagnóstico da tela (como a OS abre e quais campos existem) para a Morgana aprender o caminho.
window.__abcsamCasos = async function (op) {
  op = Object.assign({ esperaMenu: 5000, esperaBusca: 30000, esperaDetalhe: 20000, pausa: 1500, maximo: 8, conhecidos: [] }, op || {});
  const dorme = window.__abcsamDorme, ate = window.__abcsamAte;
  const f = x => String(x.getMonth() + 1).padStart(2, '0') + '.' + String(x.getDate()).padStart(2, '0') + '.' + x.getFullYear();
  const dataISO = v => { const m = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(String(v || '').trim()); return m && m[3] !== '0000' ? `${m[3]}-${m[1]}-${m[2]}` : null; };
  const COD = /^[A-Z]{2}\d{2}-\d{4,6}[A-Z]?$/;
  const diag = {};
  try {
    if (!window.frames || window.frames.length < 2) return { erro: 'GSPN sem menu (deslogado ou em branco)' };
    const td = [...window.frames[0].frames[0].document.querySelectorAll('td[onclick]')].find(e => (e.getAttribute('onclick') || '').includes('/svctracking/lite/ServiceOrderListLite.jsp'));
    if (!td) return { erro: 'não achei a tela de Service Orders no menu do GSPN' };
    td.click(); await dorme(op.esperaMenu);
    const area = () => window.frames[1]; const campo = n => area().document.getElementsByName(n)[0];
    if (!(await ate(() => area().location.pathname.includes('ServiceOrderListLite') && typeof area().displaySearch === 'function' && typeof area().setTab === 'function' && !!campo('status2'), 20000))) return { erro: 'a tela de Service Orders não carregou' };
    area().setTab('2'); await dorme(400);
    const fim = new Date(), ini = new Date(fim); ini.setDate(ini.getDate() - 6);
    campo('status2').value = 'ST040'; if (campo('reason2')) campo('reason2').value = '';
    campo('req_date_to1').value = f(fim); campo('req_date_from1').value = f(ini);
    area().jsonObj = null; area().displaySearch(0, 0);
    if (!(await ate(() => area().jsonObj && (area().jsonObj.etSvcInfo !== undefined || area().jsonObj.returnCode !== undefined), op.esperaBusca))) return { erro: 'a busca de entregues não respondeu' };
    const ja = new Set(op.conhecidos || []);
    const lista = (area().jsonObj.etSvcInfo || []).filter(r => r.service_order_no);
    const fila = lista.filter(r => !ja.has(String(r.service_order_no).trim())).slice(0, op.maximo);
    if (!fila.length) return { itens: [], lidos: [], total: 0, faltam: 0, versao: '1.6.11' };
    const itens = [], lidos = [];
    // endereço do detalhe: o mesmo que o clique na lista usa (svcOrderLinkLite) — só consulta
    let base = null; try { base = new URL(String(area().urlPatternGZIP), area().location.href).href; } catch (e) {}
    if (!base) return { erro: 'DESCOBERTA: não achei o endereço do detalhe da OS (urlPatternGZIP)', diag };
    const todasJanelas = () => { const out = []; const rec = w => { try { out.push(w.document); } catch (e) { return; } let n = 0; try { n = w.frames.length; } catch (e) {} for (let i = 0; i < n; i++) { try { rec(w.frames[i]); } catch (e) {} } }; rec(window); return out; };
    const valor = (d, n) => { const e = d.getElementsByName(n)[0]; if (!e) return ''; if (e.tagName === 'SELECT') { const o = e.options[e.selectedIndex]; return o ? String(o.text || '').trim() : ''; } return String(e.value || '').trim(); };
    const docDa = so => todasJanelas().find(d => { try { return d.readyState === 'complete' && /ServiceOrderDetailLiteCmd/.test(d.location.href) && d.location.href.includes(so) && !!d.querySelector('[name=MODEL_DESC],[name=SYMPTOM1_TEXT]'); } catch (e) { return false; } });
    for (const r of fila) {
      const so = String(r.service_order_no).trim();
      try { area().location.href = base + (base.includes('?') ? '&' : '?') + 'cmd=ServiceOrderDetailLiteCmd&objectID=' + encodeURIComponent(so); } catch (e) { return { erro: 'DESCOBERTA: não consegui abrir a OS ' + so, diag }; }
      if (!(await ate(() => !!docDa(so), op.esperaDetalhe))) {
        diag.textos = todasJanelas().map(d => { try { return d.location.pathname + d.location.search.slice(0, 60) + ' :: ' + d.readyState + ' :: ' + d.body.innerText.replace(/\s+/g, ' ').slice(0, 80); } catch (e) { return '?'; } }).slice(0, 5);
        return { erro: 'DESCOBERTA: o detalhe da OS ' + so + ' não carregou', diag };
      }
      await dorme(600);
      const alvo = docDa(so);
      const vistos = new Set(); const pecas = [];
      // parte de cada campo que contém um código de peça e sobe até a linha dele (funciona com tabela dentro de tabela)
      for (const inp of [...alvo.querySelectorAll('input')]) {
        const cod = String(inp.value || '').trim(); if (!COD.test(cod) || vistos.has(cod)) continue;
        const tr = inp.closest('tr'); if (!tr) continue; vistos.add(cod);
        const ins = [...tr.querySelectorAll('input')];
        const numeros = ins.map(x => String(x.value || '').trim()).filter(v => /^\d{1,3}$/.test(v));
        const desc = [...tr.querySelectorAll('td')].map(t => t.innerText.trim()).find(t => t && t.length > 3 && t.length < 60 && !COD.test(t) && !/^\d+$/.test(t) && /[A-Za-z]{3}/.test(t)) || null;
        pecas.push({ codigo: cod, quantidade: Number(numeros[numeros.length - 1]) || 1, descricao: desc });
      }
      if (!pecas.length) {   // a tela resume as peças no cabeçalho da seção ("You have 2 parts [ A, B ]"): usa essa lista quando os campos não trazem o código
        const txt = alvo.body.innerText.replace(/ /g, ' ');
        const m = /You\s+have\s+\d+\s+parts?\s*\[([^\]]*)\]/i.exec(txt);
        const cods = ((m ? m[1] : txt).match(/\b[A-Z]{2}\d{2}-\d{5}[A-Z]\b/g) || []);
        for (const cod of cods) { if (vistos.has(cod)) continue; vistos.add(cod); pecas.push({ codigo: cod, quantidade: 1, descricao: null }); }
        if (pecas.length && !diag.origem) diag.origem = m ? 'cabeçalho da seção' : 'texto da tela';
      }
      (diag.por_os = diag.por_os || []).push(so + ': ' + pecas.length + ' peça(s); códigos no texto: ' + ((alvo.body.innerText.match(/\b[A-Z]{2}\d{2}-\d{5}[A-Z]\b/g) || []).length) + '; "You have": ' + ((/You have[^\n]{0,40}/.exec(alvo.body.innerText) || [''])[0]));
      const defeito = [...new Set(['SYMPTOM1_TEXT', 'SYMPTOM2_TEXT', 'SYMPTOM3_TEXT'].map(n => valor(alvo, n)).filter(Boolean))].join(' > ') || null;
      const diagn = [...new Set([...alvo.querySelectorAll('input,select')].filter(e => /^(DEFECT|REPAIR|CONDITION|IRIS)\w*(TEXT|DESC)$/i.test(e.name || '')).map(e => valor(alvo, e.name)).filter(Boolean))].join(' | ').slice(0, 280) || null;
      if (!diag.campos) {
        diag.campos = [...alvo.querySelectorAll('input,textarea,select')].filter(e => /sympt|defect|cond|repair|iris|fault/i.test(e.name || '') && valor(alvo, e.name)).map(e => e.name + '=' + valor(alvo, e.name).slice(0, 30)).slice(0, 40);
        diag.exemplo = { defeito, diagn, pecas: pecas.length };
      }
      for (const p of pecas) itens.push({ so_nro: so, modelo: r.model || valor(alvo, 'MODEL_DESC').split(',')[1] || null, defeito, diagnostico: diagn, peca_codigo: p.codigo, peca_desc: p.descricao, quantidade: p.quantidade, concluida_em: dataISO(r.complete_date || r.request_date) });
      lidos.push(so);
      await dorme(op.pausa);
    }
    try { td.click(); } catch (e) {}   // volta para a lista pelo menu, como no começo
    return { itens, lidos, total: lidos.length, faltam: lista.filter(r => !ja.has(String(r.service_order_no).trim())).length - lidos.length, diag, versao: '1.6.11' };
  } catch (e) { return { erro: 'falha na leitura das peças trocadas: ' + (e && e.message ? e.message : e), diag }; }
};
