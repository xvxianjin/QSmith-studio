const studioShapes = {
  home: 'M3 3h7v8H3zM14 3h7v5h-7zM3 15h7v6H3zM14 12h7v9h-7z',
  help: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 5 2.2c-1.4 1.1-2 1.3-2 2.8m0 3v.15',
  chart: 'M3 3v18h18M8 16v-5m5 5V5m5 11V8',
  exit: 'M12 2v10M6.5 5a9 9 0 1 0 11 0',
  panel: 'M4 3h16a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1M9 3v18',
  table: 'M3 4h18v16H3zM3 10h18M3 15h18M10 10v10',
  edit: 'M4 16 17 3l4 4L8 20l-5 1zM14 6l4 4',
  books: 'M3 4h4v16H3zM10 4h4v16h-4zM16 5l4-1 3 15-4 1zM3 8h4m3 8h4',
  upload: 'M12 15V3m-5 5 5-5 5 5M4 14v5q0 2 2 2h12q2 0 2-2v-5',
  paper: 'M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-4M14 2v5h5zM8 10h4m-4 4h2m2 4 1-4 7-7 3 3-7 7z',
  history: 'M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v6l3 2',
  settings: 'M10 2h4l.7 2.7 2.2 1.2 2.7-.7 2 3.5-2 2v2.6l2 2-2 3.5-2.7-.7-2.2 1.2L14 22h-4l-.7-2.7-2.2-1.2-2.7.7-2-3.5 2-2v-2.6l-2-2 2-3.5 2.7.7 2.2-1.2zM15.4 12a3.4 3.4 0 1 1-6.8 0 3.4 3.4 0 1 1 6.8 0',
  search: 'M17.5 10.5a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM16 16l5 5',
  plus: 'M5 12h14M12 5v14',
  close: 'M6 6l12 12M6 18 18 6',
  switch: 'm8 8 4-4 4 4m0 8-4 4-4-4',
  down: 'm6 9 6 6 6-6',
  up: 'm6 15 6-6 6 6',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  back: 'M20 12H4m6 6-6-6 6-6',
  sort: 'M7 4v16l-4-4m14 4V4l4 4',
  list: 'M3 5h1m4 0h13M3 12h1m4 0h13M3 19h1m4 0h13',
  menu: 'M3 5h18M3 12h18M3 19h18',
  cards: 'M3 3h18v7H3zM3 14h18v7H3z',
  star: 'm12 2 3 6.5 7 1-5 5 .95 7L12 18l-6 3.5 1-7-5-5 7-1z',
  check: 'm4 12 5 5L20 6',
  tag: 'M3 4v8l9 9 9-9-9-9H4zM8.6 8a.6.6 0 1 1-1.2 0 .6.6 0 1 1 1.2 0',
  eye: 'M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Zm13 0a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  basket: 'M2 9h20l-3 11H5ZM6 9l4-6m8 6-4-6M10 13v3m4-3v3',
  filter: 'M3 7h4m4 0h10M3 17h10m4 0h4M11 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0M17 17a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
  folder: 'M2 7V5a2 2 0 0 1 2-2h6l3 3h7q2 0 2 2v10q0 2-2 2H4q-2 0-2-2zM2 10h20',
  print: 'M6 8V3h12v5M6 17H2v-7q0-2 2-2h16q2 0 2 2v7h-4M6 14h12v7H6zM17 11h1',
  save: 'M3 3h14l4 4v14H3ZM7 3v6h9V3M7 21v-8h10v8',
};

function studioIcon(name) {
  return `<svg class="icon studio-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="${studioShapes[name]}"/></svg>`;
}

document.querySelectorAll("[data-icon]").forEach(node => {
  if (Object.hasOwn(studioShapes, node.dataset.icon)) node.outerHTML = studioIcon(node.dataset.icon);
});

const studioContours = Array.from({ length: 34 }, (_, index) =>
  `<path d="M-10 ${56 + index * 3}C78 ${-16 + index * 4} 133 ${188 + index} 275 ${38 + index * 1.2}"/>` +
  `<path d="M-12 ${128 + index * 2.6}C88 ${167 + index} 147 ${-10 + index * 3.5} 251 ${32 + index * 3.3}"/>`
).join("");
document.querySelector(".hills").innerHTML = `<svg viewBox="0 0 240 220" fill="none" aria-hidden="true">
  <g stroke="#6fdfbf" stroke-width=".65" opacity=".32">${studioContours}</g>
  <path d="M28 98 108 33 193 64" stroke="#94daca" opacity=".45" stroke-dasharray="3 4"/>
  <g fill="#adf7dc"><circle cx="28" cy="98" r="2.5"/><circle cx="108" cy="33" r="3"/><circle cx="193" cy="64" r="2"/></g>
</svg>`;
