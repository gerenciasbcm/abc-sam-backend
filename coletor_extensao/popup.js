const st = document.getElementById('st');
async function mostrar(extra) { const { ultimo, chave } = await chrome.storage.local.get(['ultimo', 'chave']); st.textContent = (extra ? extra + ' ' : '') + (chave ? '' : 'Sem chave ainda. ') + (ultimo ? `Última ação (${ultimo.em}): ${ultimo.texto}` : 'Nenhuma leitura feita ainda.'); }
document.getElementById('salvar').onclick = async () => {
  const v = document.getElementById('chave').value.trim(); if (!v) { mostrar('Cole a chave primeiro.'); return; }
  await chrome.storage.local.set({ chave: v }); document.getElementById('chave').value = ''; st.textContent = 'Conferindo a chave com o painel…';
  chrome.runtime.sendMessage({ tipo: 'testar-chave' }, r => mostrar(r && r.ok ? '✔ Chave conferida pelo painel.' : '✖ Chave não aceita: ' + ((r && r.texto) || 'sem resposta') + '.'));
};
document.getElementById('agora').onclick = () => { st.textContent = 'Lendo o GSPN… leva cerca de 1 minuto. Pode fechar esta janelinha; o resultado aparece aqui e no painel.'; chrome.runtime.sendMessage({ tipo: 'ler-agora' }, () => mostrar()); };
mostrar(); setInterval(() => mostrar(), 3000);
