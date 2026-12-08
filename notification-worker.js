self.addEventListener("notificationclick",event=>{
 event.notification.close();
 event.waitUntil(self.clients.matchAll({type:"window",includeUncontrolled:true}).then(async clients=>{
  for(const client of clients){if(client.url.startsWith(self.registration.scope)){await client.focus();return;}}
  await self.clients.openWindow(self.registration.scope);
 }));
});
