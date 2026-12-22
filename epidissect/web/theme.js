// Thème et barre latérale avant le premier affichage : pas de flash (fichier à part, sans script en ligne : CSP).
/* thème avant le premier affichage : pas de flash */(() => { const t = localStorage.getItem('epimesh-theme') || 'auto';
  document.documentElement.classList.toggle('dark', t === 'dark' || (t === 'auto' && matchMedia('(prefers-color-scheme: dark)').matches));
  document.documentElement.classList.toggle('nav-collapsed', localStorage.getItem('epimesh-nav') === 'collapsed'); })();
