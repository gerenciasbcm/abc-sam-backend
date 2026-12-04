// Coletor da Morgana: agenda as leituras de hora em hora e envia ao painel. Só leitura no GSPN.
const PAINEL = 'https://abcsam.pythonanywhere.com/api/coletor/leitura';
const VERSAO = '1.6.7', INTERVALO_MIN = 30, TENTAR_MIN = 5, MAX_TENTATIVAS = 6;
const ROTINAS_SSAM = [['ssam', '__abcsamSsam', 'OSs abertas do SSAM']];
// rotinas que ela já aprendeu, na ordem em que roda: [tipo, função em coleta.js, nome]
const ROTINAS = [['os', '__abcsamColetar', 'OS abertas'], ['estoque', '__abcsamEstoque', 'Estoque geral'], ['tecnicos', '__abcsamTecnicos', 'Estoque dos técnicos'],
  ['pecas', '__abcsamPecas', 'Peças pendentes'], ['entradas', '__abcsamEntradas', 'Entregues e canceladas'], ['custos', '__abcsamCustos', 'Custo real'], ['compat', '__abcsamCompat', 'Compatibilidade'], ['casos', '__abcsamCasos', 'Peças trocadas']];

chrome.runtime.onInstalled.addListener(agendar);
chrome.runtime.onStartup.addListener(agendar);
function agendar() { chrome.alarms.create('ler', { delayInMinutes: 1, periodInMinutes: INTERVALO_MIN }); }
chrome.alarms.onAlarm.addListener(a => { if (a.name === 'ler') ler(false, 0); if (a.name.startsWith('tentar:')) ler(false, parseInt(a.name.split(':')[1], 10) || 1); });
chrome.runtime.onMessage.addListener((m, _s, resp) => {
  if (m && m.tipo === 'ler-agora') { ler(true, 0).then(resp); return true; }
  if (m && m.tipo === 'testar-chave') { enviar({ ping: true, versao: VERSAO }).then(resp); return true; }
});

function expediente() { const d = new Date(); return d.getDay() >= 1 && d.getDay() <= 6 && d.getHours() >= 8 && d.getHours() < 18; }
async function guardar(texto, ok) { const e = { em: new Date().toLocaleString('pt-BR'), texto, ok: ok !== false }; await chrome.storage.local.set({ ultimo: e }); return e; }

async function consultar(corpo) {
  const { chave } = await chrome.storage.local.get('chave');
  try { const r = await fetch(PAINEL, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Coletor-Chave': chave || '' }, body: JSON.stringify(corpo) }); return r.ok ? await r.json() : null; } catch (e) { return null; }
}

async function enviar(corpo) {
  const { chave } = await chrome.storage.local.get('chave');
  if (!chave) return { ok: false, texto: 'Falta colar a chave do coletor.' };
  try {
    const r = await fetch(PAINEL, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Coletor-Chave': chave }, body: JSON.stringify(corpo) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) return { ok: false, texto: 'o painel recusou (' + (j.erro || r.status) + ')' };
    if (corpo.ping) return { ok: true, texto: 'Chave conferida pelo painel.' };
    if (corpo.erro) return { ok: true, texto: 'falha avisada ao painel: ' + corpo.erro };
    return { ok: true, texto: (corpo.os || corpo.itens || corpo.verificacoes || []).length + (j.modo === 'oficial' ? (j.aceita ? ' (leitura oficial)' : ' (' + j.motivo + ')') : ' (modo sombra)') };
  } catch (e) { return { ok: false, texto: 'sem conexão com o painel' }; }
}

// uma leitura por vez: duas ao mesmo tempo na mesma aba se atropelam (em 03/12 chegaram duas no mesmo segundo)
let lendoDesde = 0;
async function ler(manual, tentativa) {
  if (Date.now() - lendoDesde < 5 * 60000) return { em: new Date().toLocaleString('pt-BR'), texto: 'Já estou lendo; aguarde terminar.', ok: true };
  lendoDesde = Date.now();
  try { return await lerDeFato(manual, tentativa); } finally { lendoDesde = 0; }
}
async function lerDeFato(manual, tentativa) {
  if (!manual && !expediente()) return guardar('Fora do expediente: não li.');
  // o Chrome desliga a extensão depois de 30 s parada; a leitura leva mais que isso, então ela avisa que está viva a cada 20 s
  const vivo = setInterval(() => chrome.runtime.getPlatformInfo(() => {}), 20000);
  const partes = []; let tudoOk = true;
  selo('…', '#64748b');
  try {
    // 1) SSAM: não mexe na tela de ninguém (só pede o arquivo das OSs Abertas), então roda mesmo com o computador em uso
    if (tentativa === 0) {
      const abasS = await chrome.tabs.query({ url: 'https://ttquality.gvinci.app/*' });
      if (!abasS.length) { await enviar({ erro: 'SSAM não está aberto no Chrome da loja', tipo: 'ssam', versao: VERSAO }); partes.push('SSAM: não está aberto'); tudoOk = false; }
      else if (!(await rodar(abasS[0], ROTINAS_SSAM, partes, 'SSAM'))) tudoOk = false;
    }
    // 2) GSPN
    const abas = (await chrome.tabs.query({ url: 'https://biz6.samsungcsportal.com/*' })).filter(t => (t.url || '').includes('/gspn/'));
    if (!abas.length) { await enviar({ erro: 'GSPN não está aberto no Chrome da loja', tipo: 'os', versao: VERSAO }); partes.push('GSPN: não está aberto'); tudoOk = false; }
    else {
      // se houver mais de uma aba do GSPN, usa uma que esteja viva (o Chrome descarta as paradas e uma descartada não pode ser lida)
      const viva = abas.filter(t => !t.discarded);
      const aba = viva.find(t => t.active) || viva[0] || abas[0]; let ocupado = false;
      // não atrapalha quem está usando o GSPN: se a aba está na frente e a pessoa está mexendo, tenta de novo em 5 minutos
      if (!manual) {
        const estado = await chrome.idle.queryState(120);
        const janela = await chrome.windows.get(aba.windowId).catch(() => null);
        ocupado = !!(aba.active && janela && janela.focused && estado === 'active');
      }
      if (ocupado && tentativa < MAX_TENTATIVAS) { chrome.alarms.create('tentar:' + (tentativa + 1), { delayInMinutes: TENTAR_MIN }); partes.push('GSPN em uso; tento de novo em 5 minutos'); }
      else if (ocupado) { await enviar({ erro: 'GSPN em uso por mais de 30 minutos; leitura desta hora pulada', tipo: 'os', versao: VERSAO }); partes.push('GSPN em uso há 30 minutos: pulei esta hora'); tudoOk = false; }
      else if (!(await rodar(aba, ROTINAS, partes, 'GSPN'))) tudoOk = false;
    }
  } catch (e) { tudoOk = false; partes.push('erro geral: ' + (e && e.message ? e.message : e)); }
  clearInterval(vivo);
  selo(tudoOk ? '✓' : '!', tudoOk ? '#16a34a' : '#dc2626');
  return guardar(partes.join(' · '), tudoOk);
}

// sinal no próprio ícone da extensão: "…" lendo, "✓" terminou bem, "!" alguma rotina falhou (abra para ver qual)
function selo(texto, cor) { try { chrome.action.setBadgeText({ text: texto }); chrome.action.setBadgeBackgroundColor({ color: cor }); } catch (e) {} }

// Prova de conceito (não muda nada do que já funciona): repete, daqui da extensão e SEM usar a aba, a mesma consulta de OS que a tela
// acabou de fazer, e conta ao painel se a resposta veio igual. Se vier, a Morgana pode ler o GSPN sem depender de aba aberta.
async function provaDireta(aba) {
  const d = { em: new Date().toISOString() };
  try {
    const out = await chrome.scripting.executeScript({ target: { tabId: aba.id }, world: 'MAIN', func: () => (window.__abcsamReqs || []).filter(r => r && r.n != null).slice(-1)[0] || { vistos: (window.__abcsamReqs || []).map(r => r.m + ' ' + r.u.split('?')[0] + ' [' + r.corpo + ']').slice(-4) } });
    const r = out && out[0] && out[0].result;
    if (!r || !r.u) { d.erro = 'não vi o pedido de OS que a tela faz'; d.vistos = (r && r.vistos) || []; }
    else {
      const u = new URL(r.u); d.caminho = u.pathname; d.metodo = r.m; d.tipo_corpo = r.corpo; d.n_aba = r.n; d.tam_aba = r.len;
      d.parametros = [...new Set([...u.searchParams.keys(), ...(r.b ? [...new URLSearchParams(r.b).keys()] : [])])].slice(0, 60);
      d.cabecalhos = Object.keys(r.h || {});
      if (r.m !== 'GET' && r.b == null && r.corpo !== 'vazio') d.erro = 'o corpo do pedido não é texto; preciso aprender este formato';
      else {
        const h = {}; for (const k of Object.keys(r.h || {})) { if (!/^(cookie|host|origin|referer|content-length|user-agent)$/i.test(k)) h[k] = r.h[k]; }
        const t0 = Date.now();
        const resp = await fetch(r.u, { method: r.m, headers: h, body: r.m === 'GET' ? undefined : r.b, credentials: 'include', cache: 'no-store', redirect: 'follow' });
        const txt = await resp.text(); d.status = resp.status; d.ms = Date.now() - t0; d.tam_direto = txt.length; d.url_final = (new URL(resp.url)).pathname;
        try { const j = JSON.parse(txt); d.n_direto = j && j.etSvcInfo !== undefined ? (j.etSvcInfo || []).length : null; d.chaves = Object.keys(j || {}).slice(0, 12); } catch (e) { d.nao_json = txt.replace(/\s+/g, ' ').slice(0, 160); }
        d.igual = d.n_direto != null && d.n_direto === d.n_aba;
      }
    }
  } catch (e) { d.erro = 'falha na prova direta: ' + (e && e.message ? e.message : e); }
  await enviar({ ping: true, direto: d, versao: VERSAO });
}

async function rodar(aba, rotinas, partes, site) {
  let ok = true;
  try {
    await chrome.scripting.executeScript({ target: { tabId: aba.id }, world: 'MAIN', files: ['coleta.js'] });
  } catch (e) {   // diz exatamente em que página estava e se a extensão tem permissão, em vez de um "erro geral" sem pista
    let perm = '?'; try { perm = String(await chrome.permissions.contains({ origins: [(new URL(aba.url)).origin + '/*'] })); } catch (x) {}
    const msg = 'não consegui abrir a aba do ' + site + ' (' + (e && e.message ? e.message : e) + ') página: ' + String(aba.url || '').slice(0, 90) + ' · permissão: ' + perm + ' · aba ' + (aba.discarded ? 'descartada' : aba.status || '?');
    await enviar({ erro: msg.slice(0, 295), tipo: rotinas[0][0], versao: VERSAO });
    partes.push(site + ': ' + msg);
    return false;
  }
  for (const [tipo, fn, nome] of rotinas) {
    await guardar('Lendo ' + nome + ' no ' + site + '…');
    let res;
    try {
      let op = {};
      // custo real: pergunta ao painel quais pedidos ela já leu, para não abrir de novo; compatibilidade: qual é a próxima peça
      if (tipo === 'custos') { const c = await consultar({ consulta: 'custos_lidos', tipo }); op = { conhecidos: (c && c.lidos) || [] }; }
      if (tipo === 'casos') { const c = await consultar({ consulta: 'casos_lidos', tipo }); op = { conhecidos: (c && c.lidos) || [] }; }
      if (tipo === 'compat') { const c = await consultar({ consulta: 'compat_pendente', tipo }); op = { peca: (c && c.peca) || null }; }
      const out = await chrome.scripting.executeScript({ target: { tabId: aba.id }, world: 'MAIN', func: async (f, o) => { const r = await window[f](o); if (r && r.erro) r.oculta = document.hidden; return r; }, args: [fn, op] });
      res = out && out[0] && out[0].result;
    } catch (e) { res = { erro: 'não consegui ler a aba do ' + site + ': ' + (e && e.message ? e.message : e) }; }
    if (!res) res = { erro: 'a leitura não devolveu resultado' };
    if (res.erro && res.oculta) res.erro += ' [aba em segundo plano]';
    if (!res.erro && !((res.os || res.itens || []).length) && res.total !== 0 && tipo !== 'custos' && tipo !== 'compat' && tipo !== 'casos') res = { erro: 'nada lido' };
    res.tipo = tipo; res.versao = VERSAO;
    const r = await enviar(res);
    if (tipo === 'os' && !res.erro) { try { await provaDireta(aba); } catch (e) {} }
    if (!r.ok || res.erro) ok = false;
    partes.push(nome + ': ' + (res.erro && r.ok ? 'falhou (' + res.erro + ')' : r.texto));
  }
  return ok;
}
