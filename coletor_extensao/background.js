// Coletor da Morgana: agenda a leitura de hora em hora e envia ao painel. Só leitura no GSPN.
const PAINEL = 'https://abcsam.pythonanywhere.com/api/coletor/leitura';
const INTERVALO_MIN = 60, TENTAR_MIN = 5, MAX_TENTATIVAS = 6;

chrome.runtime.onInstalled.addListener(agendar);
chrome.runtime.onStartup.addListener(agendar);
function agendar() { chrome.alarms.create('ler', { delayInMinutes: 1, periodInMinutes: INTERVALO_MIN }); }
chrome.alarms.onAlarm.addListener(a => { if (a.name === 'ler') ler(false, 0); if (a.name.startsWith('tentar:')) ler(false, parseInt(a.name.split(':')[1], 10) || 1); });
chrome.runtime.onMessage.addListener((m, _s, resp) => { if (m && m.tipo === 'ler-agora') { ler(true, 0).then(resp); return true; } });

function expediente() { const d = new Date(); return d.getDay() >= 1 && d.getDay() <= 6 && d.getHours() >= 8 && d.getHours() < 18; }
async function guardar(estado) { await chrome.storage.local.set({ ultimo: Object.assign({ em: new Date().toLocaleString('pt-BR') }, estado) }); return estado; }

async function enviar(corpo) {
  const { chave } = await chrome.storage.local.get('chave');
  if (!chave) return { ok: false, texto: 'Falta colar a chave do coletor (clique no ícone da extensão).' };
  try {
    const r = await fetch(PAINEL, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Coletor-Chave': chave }, body: JSON.stringify(corpo) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) return { ok: false, texto: 'Painel recusou: ' + (j.erro || r.status) };
    return { ok: true, texto: corpo.erro ? 'Falha avisada ao painel: ' + corpo.erro : `Enviei ${corpo.os.length} OS (${j.modo === 'oficial' ? (j.aceita ? 'leitura oficial' : j.motivo) : 'modo sombra'}).` };
  } catch (e) { return { ok: false, texto: 'Sem conexão com o painel.' }; }
}

async function ler(manual, tentativa) {
  if (!manual && !expediente()) return guardar({ ok: true, texto: 'Fora do expediente: não li.' });
  const abas = (await chrome.tabs.query({ url: 'https://biz6.samsungcsportal.com/*' })).filter(t => (t.url || '').includes('/gspn/'));
  if (!abas.length) return guardar(await enviar({ erro: 'GSPN não está aberto no Chrome da loja', versao: '1.0.0' }));
  const aba = abas[0];
  // não atrapalha quem está usando o GSPN: se a aba está na frente e a pessoa está mexendo, tenta de novo em 5 minutos
  if (!manual) {
    const estado = await chrome.idle.queryState(120);
    const janela = await chrome.windows.get(aba.windowId).catch(() => null);
    if (aba.active && janela && janela.focused && estado === 'active') {
      if (tentativa < MAX_TENTATIVAS) { chrome.alarms.create('tentar:' + (tentativa + 1), { delayInMinutes: TENTAR_MIN }); return guardar({ ok: true, texto: 'GSPN em uso; tento de novo em 5 minutos.' }); }
      return guardar(await enviar({ erro: 'GSPN em uso por mais de 30 minutos; leitura desta hora pulada', versao: '1.0.0' }));
    }
  }
  let res;
  try {
    await chrome.scripting.executeScript({ target: { tabId: aba.id }, world: 'MAIN', files: ['coleta.js'] });
    const out = await chrome.scripting.executeScript({ target: { tabId: aba.id }, world: 'MAIN', func: () => window.__abcsamColetar() });
    res = out && out[0] && out[0].result;
  } catch (e) { res = { erro: 'não consegui ler a aba do GSPN: ' + (e && e.message ? e.message : e) }; }
  if (!res) res = { erro: 'a leitura não devolveu resultado' };
  if (!res.erro && (!res.os || !res.os.length)) res = { erro: 'nenhuma OS lida', versao: '1.0.0' };
  return guardar(await enviar(res));
}
