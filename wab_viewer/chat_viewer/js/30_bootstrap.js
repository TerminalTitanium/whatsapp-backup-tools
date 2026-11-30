loadPrefs().then(() => loadChats());

// Avatar changes can be applied without re-importing or restarting the Viewer.
refreshLocalAvatars();
setInterval(() => {
  if (!document.hidden) refreshLocalAvatars();
}, 20000);
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) refreshLocalAvatars();
});
