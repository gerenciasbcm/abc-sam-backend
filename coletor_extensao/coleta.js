// Coletor da Morgana — leitura das OS abertas do GSPN. SOMENTE LEITURA.
// Faz exatamente o que a rotina das 09:40 já fazia: abre a lista de Service Orders pelo menu interno, pesquisa por status
// e lê o resultado que a própria tela carrega (jsonObj.etSvcInfo). Não preenche nem envia nenhum formulário de alteração.
window.__abcsamColetar = async function (op) {
  op = Object.assign({ esperaMenu: 5000, esperaBusca: 25000, pausa: 1500 }, op || {});
  const dorme = ms => new Promise(r => setTimeout(r, ms));
  const ate = async (cond, ms) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (cond()) return true; } catch (e) {} await dorme(250); } return false; };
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
    if (!(await ate(() => typeof area().displaySearch === 'function', 15000))) return { erro: 'a tela de Service Orders não carregou' };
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
        if (await ate(() => typeof area().displaySearch === 'function', 10000)) {
          area().displaySearch(); await dorme(op.esperaMenu);
          // a tabela do topo tem uma linha de títulos que começa com "Total" e, logo abaixo, a linha dos números: o total é a 1ª célula dela
          const trs = [...area().document.querySelectorAll('tr')].filter(t => t.cells && t.cells.length > 1);
          const i = trs.findIndex(t => /^total$/i.test((t.cells[0].innerText || '').trim()));
          const linha = i >= 0 ? trs[i + 1] : null;
          if (linha) { totalTexto = linha.innerText.replace(/\s+/g, ' ').slice(0, 80); const n = parseInt((linha.cells[0].innerText || '').replace(/[^\d]/g, ''), 10); if (!isNaN(n)) total = n; }
        }
      }
    } catch (e) {}
    return { os: Object.values(todas), total_monitor: total, total_texto: totalTexto, por_status: porStatus, versao: '1.0.1' };
  } catch (e) { return { erro: 'falha na leitura: ' + (e && e.message ? e.message : e) }; }
};
