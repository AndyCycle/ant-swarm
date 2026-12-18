const paths = {
  grid: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  layers: 'm2 7 10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  clock: 'M3 12a9 9 0 1 0 2-6L3 8m0-5v5h5m4-1v5l3 2',
  help: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M9 9a3 3 0 1 1 5 2.3c-1 .6-2 1.4-2 2.7m0 3h.01',
  save: 'M5 3h12l4 4v12q0 2-2 2H5q-2 0-2-2V5q0-2 2-2ZM8 3v6h8V3M7 21v-7h10v7',
  play: 'M6 4q0-1 1-.5l13 8q.8.5 0 1l-13 8q-1 .5-1-.5z',
  fit: 'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5',
  edit: 'M14 5l5 5m2-2L9 20l-6 1 1-6L16 3a2 2 0 0 1 3 0l2 2q1 1 0 3z',
  download: 'M4 15v5h16v-5M12 3v12m-5-5 5 5 5-5',
  right: 'm9 5 7 7-7 7',
  down: 'm6 9 6 6 6-6',
  flow: 'M3 6h16l-4-4m6 16H5l4 4M3 6l4 4m14 8-4-4',
  call: 'M13 2 3 14h8l-1 8 11-13h-9z',
  check: 'M9 12l2 2 7-8m2 5v7q0 2-2 2H6q-2 0-2-2V6q0-2 2-2h8',
  pulse: 'M2 12h5l3-8 4 16 3-8h5',
  doc: 'M5 3h10l4 4v14H5zM9 11h6m-6 4h6',
  stop: 'M5 5h14v14H5z',
  close: 'm6 6 12 12M6 18 18 6',
  copy: 'M8 8h12v13H8zM15 5V3H4v13h1',
  refresh: 'M20 7V2m0 5h-5m5 0a9 9 0 1 0 1 8',
}
function icon(name, size = 17) {
  return (
    '<svg width="' +
    size +
    '" height="' +
    size +
    '" viewBox="0 0 24 24" fill="' +
    (['play', 'stop'].includes(name) ? 'currentColor' : 'none') +
    '" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"><path d="' +
    paths[name] +
    '"/></svg>'
  )
}
const colors = [
  ['#39ca91', '#057f57', '#e0f6eb'],
  ['#6ca6ff', '#3566c9', '#e6f0ff'],
  ['#ffb748', '#d87b16', '#fff0d6'],
]
function ant(i, brand = false) {
  const [light, dark] = brand ? ['#263c32', '#15271e'] : colors[i]
  return `<svg viewBox="0 0 72 72" fill="none" aria-hidden="true">
 <path d="M28 23Q25 10 16 8M43 23Q48 10 56 8" stroke="#172f28" stroke-width="3" stroke-linecap="round"/>
 <g fill="#192e27"><circle cx="15" cy="8" r="4"/><circle cx="57" cy="8" r="4"/>
 <path d="M14 67Q15 50 36 50T58 67Z"/><rect x="8" y="28" width="56" height="29" rx="13"/>
 </g><path d="M23 54Q36 60 49 54L52 66H20Z" fill="${dark}"/><path d="M24 59H48L45 64H27Z" fill="${light}"/>
 <rect x="12" y="17" width="48" height="41" rx="19" fill="${dark}"/><rect x="12" y="15" width="48" height="40" rx="19" fill="${light}"/>
 <path d="M21 26Q25 19 36 19" stroke="white" stroke-opacity=".48" stroke-width="3" stroke-linecap="round"/>
 <rect x="15" y="28" width="42" height="26" rx="13" fill="#162620"/><path d="M20 38Q23 31 32 31H44" stroke="#384c43" stroke-width="2"/>
 <g fill="${brand ? '#94ffbb' : '#fff'}"><rect x="24" y="36" width="6" height="10" rx="3"/><rect x="42" y="36" width="6" height="10" rx="3"/></g></svg>`
}
function terrain() {
  let seed = 141
  function rand() {
    seed = (seed * 16807) % 2147483647
    return seed / 2147483647
  }
  let html =
    '<svg class="terrain" viewBox="0 0 900 420" preserveAspectRatio="none"><defs><pattern id="dots" width="19" height="19" patternUnits="userSpaceOnUse"><circle cx="5" cy="6" r=".85" fill="#568565" opacity=".21"/></pattern></defs><rect width="900" height="420" fill="url(#dots)"/>'
  for (let [cx, cy, scale] of [
    [-32, 318, 1],
    [896, 392, 1.1],
    [665, -128, 0.95],
    [67, -112, 0.82],
  ]) {
    for (let j = 0; j < 15; j++) {
      let d = ''
      for (let a = 0; a <= 160; a++) {
        let t = (a * Math.PI) / 80,
          r = (42 + j * 14) * scale * (1 + 0.12 * Math.cos(t * 3 + j * 0.07) + 0.06 * Math.sin(6 * t))
        d +=
          (a ? 'L' : 'M') +
          (cx + r * 1.38 * Math.cos(t)).toFixed(1) +
          ' ' +
          (cy + r * 0.84 * Math.sin(t)).toFixed(1)
      }
      html +=
        '<path d="' +
        d +
        'Z" fill="#8dcda4" fill-opacity="' +
        (j < 10 ? '.024' : '.006') +
        '" stroke="#78ad8e" stroke-opacity=".24" stroke-width=".85"/>'
    }
  }
  for (let k = 0; k < 96; k++) {
    let x = rand() * 900,
      y = rand() * 420
    if (x > 95 && x < 805 && y > 55 && y < 365 && rand() > 0.25) continue
    html += `<path d="M0 0q-6-2-6-6q6 0 6 6q2-8 7-8q0 7-7 8" fill="#79ad77" opacity=".52" transform="translate(${x} ${y}) scale(${0.5 + rand() * 0.6})"/>`
  }
  for (let [x, y, s] of [
    [77, 243, 1],
    [95, 256, 0.65],
    [124, 357, 0.74],
    [747, 325, 0.83],
    [776, 338, 1.18],
    [803, 319, 0.55],
    [609, 71, 0.56],
    [286, 55, 0.59],
    [858, 205, 0.83],
    [45, 273, 0.52],
  ]) {
    html += `<g transform="translate(${x} ${y}) scale(${s})"><ellipse rx="16" ry="5" fill="#7ea185" opacity=".2"/><path d="M0 0v-16" stroke="#9b7953" stroke-width="4"/><path d="M0-46 -10-24 -6-25 -15-10Q0-2 15-10L6-25 10-24Z" fill="#65a878"/><path d="M0-46 -10-24 -6-25 -15-10Q-6-6 0-6Z" fill="#9ccc8f"/></g>`
  }
  return html + '</svg>'
}
const hub = `<svg viewBox="0 0 180 140" class="hubsvg">
<defs><linearGradient id="face" x2="0.8" y2="1"><stop stop-color="#70ebbc"/><stop offset="1" stop-color="#13b57e"/></linearGradient></defs>
<ellipse cx="90" cy="88" rx="85" ry="46" fill="#8fdbaf" opacity=".26"/><ellipse cx="90" cy="88" rx="76" ry="40" stroke="#4cbb87" stroke-dasharray="3 5" fill="none"/>
${[36, 18, 0].map((off, i) => `<g transform="translate(0 ${off})" stroke-linejoin="round"><path d="M32 45v13l58 31 58-31V45" fill="#13855c"/><path d="M32 45v13l58 31V76" fill="#20af77"/><path d="M32 45 90 14l58 31-58 31Z" fill="${i === 2 ? 'url(#face)' : '#8eeac5'}" stroke="#c9ffe7" stroke-width="2"/><path d="M44 58l7 4" stroke="white" stroke-linecap="round" stroke-width="3"/></g>`).join('')}
<g stroke="white" stroke-width="3.6" fill="none"><path d="m90 34-18 15 36 0z"/></g><g fill="white"><ellipse cx="90" cy="34" rx="7" ry="5"/><ellipse cx="71" cy="49" rx="7" ry="5"/><ellipse cx="109" cy="49" rx="7" ry="5"/></g></svg>`
function trails(count) {
  const routes = [
    'M190 124 C210 241 320 122 450 167',
    'M710 124 C670 232 570 117 450 167',
    'M450 345 C550 310 360 270 450 167',
  ]
  return (
    '<svg class="terrain" viewBox="0 0 900 420" preserveAspectRatio="none">' +
    routes
      .slice(0, count)
      .map(
        (d, i) => `
 <path d="${d}" stroke="#fff" opacity=".85" stroke-width="8" fill="none"/>
 <path d="${d}" stroke="${colors[i][1]}" stroke-width="2.7" stroke-linecap="round" stroke-dasharray="3 8" fill="none"/>
 <g fill="#234739"><ellipse rx="5" ry="3.6" cx="-5"/><circle r="2.7" cx="1"/><circle r="3.2" cx="6"/><path d="M-3-6 2 0-3 6M3-6 2 0 3 6M10-4 7 0 10 4" stroke="#234739" stroke-width="1.3" fill="none"/><animateMotion dur="7s" begin="-3.5s" path="${d}" rotate="auto" repeatCount="indefinite"/></g>`,
      )
      .join('') +
    '</svg>'
  )
}
