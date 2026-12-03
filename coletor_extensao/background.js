// Coletor da Morgana: agenda as leituras de hora em hora e envia ao painel. Só leitura no GSPN.
const PAINEL = 'https://abcsam.pythonanywhere.com/api/coletor/leitura';
const VERSAO = '1.5.0', INTERVALO_MIN = 60, TENTAR_MIN = 5, MAX_TENTATIVAS = 6;
// rotinas que ela já aprendeu, na ordem em que roda: [tipo, função em coleta.js, nome]
const ROTINAS = [['os', '__abcsamColetar', 'OS abertas'], ['estoque', '__abcsamEstoque', 'Estoque geral'], ['tecnicos', '__abcsamTecnicos', 'Estoque dos técnicos'],
  ['pecas', '__abcsamPecas', 'Peças pendentes'], ['entradas', '__abcsamEntradas', 'Entregues e canceladas'], ['custos', '__abcsamCustos', 'Custo real'], ['compat', '__abcsamCompat', 'Compatibilidade']];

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
  const abas = (await chrome.tabs.query({ url: 'https://biz6.samsungcsportal.com/*' })).filter(t => (t.url || '').includes('/gspn/'));
  if (!abas.length) { const r = await enviar({ erro: 'GSPN não está aberto no Chrome da loja', versao: VERSAO }); return guardar('GSPN não está aberto. ' + r.texto, false); }
  const aba = abas[0];
  // não atrapalha quem está usando o GSPN: se a aba está na frente e a pessoa está mexendo, tenta de novo em 5 minutos
  if (!manual) {
    const estado = await chrome.idle.queryState(120);
    const janela = await chrome.windows.get(aba.windowId).catch(() => null);
    if (aba.active && janela && janela.focused && estado === 'active') {
      if (tentativa < MAX_TENTATIVAS) { chrome.alarms.create('tentar:' + (tentativa + 1), { delayInMinutes: TENTAR_MIN }); return guardar('GSPN em uso; tento de novo em 5 minutos.'); }
      await enviar({ erro: 'GSPN em uso por mais de 30 minutos; leitura desta hora pulada', versao: VERSAO }); return guardar('GSPN em uso há 30 minutos: pulei esta hora.', false);
    }
  }
  // o Chrome desliga a extensão depois de 30 s parada; a leitura leva mais que isso, então ela avisa que está viva a cada 20 s
  const vivo = setInterval(() => chrome.runtime.getPlatformInfo(() => {}), 20000);
  const partes = []; let tudoOk = true;
  try {
    await chrome.scripting.executeScript({ target: { tabId: aba.id }, world: 'MAIN', files: ['coleta.js'] });
    for (const [tipo, fn, nome] of ROTINAS) {
      await guardar('Lendo ' + nome + ' no GSPN…');
      let res;
      try {
        // custo real: pergunta ao painel quais pedidos ela já leu, para não abrir de novo
        let op = {};
        if (tipo === 'custos') { const c = await consultar({ consulta: 'custos_lidos', tipo }); op = { conhecidos: (c && c.lidos) || [] }; }
        if (tipo === 'compat') { const c = await consultar({ consulta: 'compat_pendente', tipo }); op = { peca: (c && c.peca) || null }; }
        const out = await chrome.scripting.executeScript({ target: { tabId: aba.id }, world: 'MAIN', func: (f, o) => window[f](o), args: [fn, op] });
        res = out && out[0] && out[0].result;
      } catch (e) { res = { erro: 'não consegui ler a aba do GSPN: ' + (e && e.message ? e.message : e) }; }
      if (!res) res = { erro: 'a leitura não devolveu resultado' };
      if (!res.erro && !((res.os || res.itens || []).length) && res.total !== 0 && tipo !== 'custos' && tipo !== 'compat') res = { erro: 'nada lido' };
      res.tipo = tipo; res.versao = VERSAO;
      const r = await enviar(res);
      if (!r.ok || res.erro) tudoOk = false;
      partes.push(nome + ': ' + (res.erro && r.ok ? 'falhou (' + res.erro + ')' : r.texto));
    }
  } catch (e) { tudoOk = false; partes.push('erro geral: ' + (e && e.message ? e.message : e)); }
  clearInterval(vivo);
  return guardar(partes.join(' · '), tudoOk);
}
