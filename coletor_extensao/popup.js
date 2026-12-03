const st = document.getElementById('st');
async function mostrar() { const { ultimo, chave } = await chrome.storage.local.get(['ultimo', 'chave']); st.textContent = (chave ? 'Chave guardada. ' : 'Sem chave ainda. ') + (ultimo ? `Última ação (${ultimo.em}): ${ultimo.texto}` : 'Nenhuma leitura feita ainda.'); }
document.getElementById('salvar').onclick = async () => { const v = document.getElementById('chave').value.trim(); if (!v) return; await chrome.storage.local.set({ chave: v }); document.getElementById('chave').value = ''; mostrar(); };
document.getElementById('agora').onclick = () => { st.textContent = 'Lendo o GSPN… leva cerca de 1 minuto. Pode fechar esta janelinha.'; chrome.runtime.sendMessage({ tipo: 'ler-agora' }, () => mostrar()); };
mostrar();
