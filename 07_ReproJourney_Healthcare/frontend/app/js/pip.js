// Pip the mascot, the risk flag and the journey illustrations (inline SVG, theme-aware via CSS variables).
export function pip(mood = 'happy') {
  const brow = mood === 'care' ? '<path d="M17 19l6 2M43 21l6-2" stroke="#6B4A3A" stroke-width="2.4" stroke-linecap="round"/>' : '';
  const mouth = mood === 'care'
    ? '<path d="M26 40q6-4 12 0" fill="none" stroke="#6B4A3A" stroke-width="2.6" stroke-linecap="round"/>'
    : '<path d="M25 38q7 8 14 0" fill="none" stroke="#6B4A3A" stroke-width="2.8" stroke-linecap="round"/>';
  const arm = mood === 'wave' ? '<path d="M52 40q10-4 8-14" fill="none" stroke="var(--skin)" stroke-width="7" stroke-linecap="round"/>' : '';
  return `<svg viewBox="0 0 64 64" aria-hidden="true"><path d="M32 12c0-6 5-9 10-8-1 6-4 9-10 8z" fill="var(--leaf)"/><path d="M32 12v6" stroke="#5DB58C" stroke-width="2.4" stroke-linecap="round"/><ellipse cx="32" cy="38" rx="25" ry="23" fill="var(--skin)"/>${arm}<ellipse cx="21" cy="40" rx="4.5" ry="3" fill="var(--cheek)" opacity=".75"/><ellipse cx="43" cy="40" rx="4.5" ry="3" fill="var(--cheek)" opacity=".75"/><ellipse cx="23.5" cy="33" rx="2.6" ry="3.4" fill="#4A3730"/><ellipse cx="40.5" cy="33" rx="2.6" ry="3.4" fill="#4A3730"/>${brow}${mouth}</svg>`;
}

export const flag = (c, size) => `<svg class="flagicon" ${size ? `style="width:${size}px;height:${size}px;vertical-align:-3px"` : ''} viewBox="0 0 26 26" aria-hidden="true"><path d="M6 3v21" stroke="${c}" stroke-width="2.6" stroke-linecap="round"/><path d="M7 4h14l-4 5 4 5H7z" fill="${c}"/></svg>`;

export const art = {
  1: '<svg viewBox="0 0 120 100"><rect x="30" y="10" width="52" height="68" rx="8" fill="#fff"/><path d="M40 28h32M40 40h32M40 52h20" stroke="#9CC9EC" stroke-width="4" stroke-linecap="round"/><circle cx="82" cy="70" r="16" fill="#8ED6B2"/><path d="M74 70l6 6 11-12" fill="none" stroke="#fff" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round"/><rect x="12" y="52" width="26" height="30" rx="6" fill="#FFD2BF"/><circle cx="25" cy="67" r="7" fill="#fff"/><rect x="18" y="48" width="14" height="6" rx="2" fill="#FFB8A3"/></svg>',
  2: '<svg viewBox="0 0 120 100"><path d="M14 16h50a8 8 0 0 1 8 8v22a8 8 0 0 1-8 8H36l-12 10V54h-10a8 8 0 0 1-8-8V24a8 8 0 0 1 8-8z" fill="#fff"/><text x="38" y="44" text-anchor="middle" font-family="Fredoka" font-weight="600" font-size="26" fill="#7457D6">?</text><rect x="66" y="48" width="42" height="40" rx="6" fill="#B9A5F0"/><path d="M72 58h30M72 67h30M72 76h18" stroke="#fff" stroke-width="3.5" stroke-linecap="round"/><path d="M92 20l3 7 8 1-6 5 2 8-7-4-7 4 2-8-6-5 8-1z" fill="#FFD66B"/></svg>',
  3: '<svg viewBox="0 0 120 100"><path d="M26 10v82" stroke="#fff" stroke-width="5" stroke-dasharray="1 9" stroke-linecap="round"/><circle cx="26" cy="22" r="8" fill="#fff"/><circle cx="26" cy="50" r="8" fill="#FFB8A3"/><circle cx="26" cy="78" r="8" fill="#fff"/><rect x="44" y="14" width="60" height="16" rx="8" fill="#fff"/><rect x="44" y="42" width="60" height="16" rx="8" fill="#fff"/><path d="M46 90l16-12 14 6 26-24" fill="none" stroke="#1B7F5E" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  4: '<svg viewBox="0 0 120 100"><path d="M60 8l38 12v28c0 24-16 38-38 46-22-8-38-22-38-46V20z" fill="#fff"/><path d="M60 30v28" stroke="#F0A93B" stroke-width="7" stroke-linecap="round"/><circle cx="60" cy="72" r="5" fill="#F0A93B"/></svg>',
  5: '<svg viewBox="0 0 120 100"><circle cx="40" cy="38" r="14" fill="#fff"/><path d="M14 90c0-20 12-30 26-30s26 10 26 30z" fill="#fff"/><circle cx="84" cy="34" r="12" fill="#FFB8A3"/><path d="M62 88c0-18 10-26 22-26s22 8 22 26z" fill="#FFB8A3"/><path d="M104 14c-6-6-14 2-8 8l8 8 8-8c6-6-2-14-8-8z" fill="#E5708F"/></svg>',
};
