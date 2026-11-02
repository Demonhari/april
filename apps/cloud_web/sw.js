const CACHE='april-shell-v2';
const SHELL=['/','/app.js','/style.css','/manifest.webmanifest','/icon.svg'];
self.addEventListener('install',event=>event.waitUntil(caches.open(CACHE).then(cache=>cache.addAll(SHELL))));
self.addEventListener('activate',event=>event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k.startsWith('april-shell-')&&k!==CACHE).map(k=>caches.delete(k))))));
self.addEventListener('fetch',event=>{const u=new URL(event.request.url);if(event.request.method==='GET'&&u.origin===self.location.origin&&SHELL.includes(u.pathname)){event.respondWith(fetch(event.request).catch(()=>caches.match(event.request)));}});
// Never cache API responses, credentials, audio or conversation content.
