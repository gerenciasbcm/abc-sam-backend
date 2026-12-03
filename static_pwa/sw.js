// Service worker do ABC SAM: o aplicativo é sempre o mesmo painel do servidor (nada é copiado aqui).
self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  if (e.request.method !== 'GET' || e.request.mode !== 'navigate') return;
  e.respondWith(fetch(e.request).catch(() => new Response('<meta charset="utf-8"><meta name="viewport" content="width=device-width"><body style="font-family:sans-serif;padding:24px"><h2>Sem conexão</h2><p>O ABC SAM precisa de internet. Tente de novo em instantes.</p>', { headers: { 'Content-Type': 'text/html; charset=utf-8' } })));
});
self.addEventListener('push', e => {
  let d = {}; try { d = e.data.json(); } catch (x) {}
  e.waitUntil(self.registration.showNotification(d.titulo || 'Morgana', { body: d.corpo || '', tag: 'abcsam-avisos', icon: '/pwa/icone-192.png' }));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: 'window' }).then(l => l.length ? l[0].focus() : self.clients.openWindow('/painel#mensagens')));
});
