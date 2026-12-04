// Coletor da Morgana: agenda as leituras de hora em hora e envia ao painel. Só leitura no GSPN.
const PAINEL = 'https://abcsam.pythonanywhere.com/api/coletor/leitura';
const VERSAO = '1.6.11', INTERVALO_MIN = 30, TENTAR_MIN = 5, MAX_TENTATIVAS = 6;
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
      else if (!(await rodar(abasS.find(t => !t.discarded) || abasS[0], ROTINAS_SSAM, partes, 'SSAM'))) tudoOk = false;   // prefere uma aba viva (o Chrome descarta as paradas)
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
async function provaDireta(aba, so) {
  const d = { em: new Date().toISOString(), v: 2 };
  try {
    // o que a aba sabe: o endereço-base das consultas e que pedidos de rede a tela fez (só nomes de endereço, sem dados)
    const out = await chrome.scripting.executeScript({ target: { tabId: aba.id }, world: 'MAIN', func: () => {
      const r = { rede: [] };
      try { const a = window.frames[1]; r.base = (a.urlPatternGZIP ? new URL(String(a.urlPatternGZIP), a.location.href) : new URL('/gspn/operate.do', a.location.href)).href; } catch (e) { r.erroBase = String(e && e.message || e); }
      const ver = w => { try { for (const e of w.performance.getEntriesByType('resource').slice(-40)) { if (/operate|\.do|cmd=/i.test(e.name)) r.rede.push(e.initiatorType + ' ' + e.name.replace(/^https?:\/\/[^/]+/, '').slice(0, 110)); } } catch (e) {} let n = 0; try { n = w.frames.length; } catch (e) {} for (let i = 0; i < n; i++) { try { ver(w.frames[i]); } catch (e) {} } };
      ver(window); r.rede = [...new Set(r.rede)].slice(-14);
      r.vistos = (window.__abcsamReqs || []).map(x => x.m + ' ' + x.u.replace(/^https?:\/\/[^/]+/, '').slice(0, 90) + ' [' + x.corpo + '] n=' + x.n).slice(-4);
      return r; } });
    const r = (out && out[0] && out[0].result) || {};
    d.rede = r.rede; d.vistos = r.vistos;
    if (!r.base || !so) d.erro = 'sem endereço-base ou sem OS para testar (' + (r.erroBase || '') + ')';
    else {
      // a consulta mais simples que existe: abrir o detalhe de UMA OS (o mesmo endereço do clique na lista), só leitura, sem usar a aba
      const u = r.base + (r.base.includes('?') ? '&' : '?') + 'cmd=ServiceOrderDetailLiteCmd&objectID=' + encodeURIComponent(so);
      d.caminho = (new URL(r.base)).pathname;
      const t0 = Date.now();
      const resp = await fetch(u, { method: 'GET', credentials: 'include', cache: 'no-store', redirect: 'follow' });
      const txt = await resp.text(); d.status = resp.status; d.ms = Date.now() - t0; d.tam = txt.length; d.url_final = (new URL(resp.url)).pathname;
      d.tem_os = txt.includes(so); d.tem_pecas = /pe[çc]as no\s+reparo|parts in repair/i.test(txt); d.parece_login = /password|senha|login/i.test(txt.slice(0, 3000)) && !d.tem_os;
      d.codigos = [...new Set(txt.match(/\b[A-Z]{2}\d{2}-\d{5}[A-Z]\b/g) || [])].length;
      d.igual = !!(d.status === 200 && d.tem_os);
      if (!d.igual) d.inicio = txt.replace(/\s+/g, ' ').slice(0, 200);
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
    if (tipo === 'os' && !res.erro) { try { await provaDireta(aba, ((res.os || [])[0] || {}).so_nro); } catch (e) {} }
    if (!r.ok || res.erro) ok = false;
    partes.push(nome + ': ' + (res.erro && r.ok ? 'falhou (' + res.erro + ')' : r.texto));
  }
  return ok;
}
