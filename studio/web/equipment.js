// Project each machine onto the same three cabinet faces. Dimensions are in SVG units.
const front = (x, d, z, content) =>
  `<g transform="matrix(1 .225 0 1 ${12 + x + d} ${124 + x * 0.225 - d * 0.5 - z})">${content}</g>`
const side = (x, d, z, content) =>
  `<g transform="matrix(1 -.5 0 1 ${12 + x + d} ${124 + x * 0.225 - d * 0.5 - z})">${content}</g>`
const top = (x, d, z, content) =>
  `<g transform="matrix(1 .225 1 -.5 ${12 + x + d} ${124 + x * 0.225 - d * 0.5 - z})">${content}</g>`
const rect = (x, y, w, h, fill, r = 0) =>
  `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${fill}"/>`
const path = (d, fill) => `<path d="${d}" fill="${fill}"/>`
const oval = (x, y, rx, ry, fill) => `<ellipse cx="${x}" cy="${y}" rx="${rx}" ry="${ry}" fill="${fill}"/>`
const repeat = (count, draw) => Array.from({ length: count }, (_, i) => draw(i)).join('')
const glass = '#132a49'
const graphite = '#253b5a'
const shade = '#526984'
const light = '#eaf2ff'
const trim = '#c9daef'
const cobalt = '#15635f'
const palettes = {
  white: ['#f0f6f8', '#d4e1e8', '#a6bcc5'],
  side: ['#9fb5d4', '#7290b5', '#5b779d'],
  blue: ['#54c1af', '#198c83', '#0b5959'],
  dark: ['#576e90', '#354b6d', '#283a53'],
  window: ['#0b213e', '#194571', '#102e50'],
  spindle: ['#3a5474', '#d4e8ff', '#7698bf', '#284162'],
}
let serial = 0

export function equipment(skills, status, id) {
  // The same device can be visible in a card and a dialog simultaneously.
  const prefix = `eq${++serial}-${String(id).replace(/[^a-zA-Z0-9_-]/g, '')}-`
  const ramps = Object.entries(palettes)
    .map(
      ([key, colors]) =>
        `<linearGradient id="${prefix}${key}" x2="${key === 'spindle' ? 1 : 0.3}" y2="${key === 'spindle' ? 0 : 1}">${colors
          .map((color, i) => `<stop offset="${i / (colors.length - 1)}" stop-color="${color}"/>`)
          .join('')}</linearGradient>`,
    )
    .join('')
  const paint = (key) => `url(#${prefix}${key})`
  const white = [light, paint('white'), paint('side')]
  const blue = ['#83d9c9', paint('blue'), cobalt]
  const base = ['#829bbb', paint('dark'), '#172b49']
  const metal = ['#cadcf2', '#7895b9', shade]
  const lamp = status === 'blocked' ? '#ff9140' : status === 'running' ? '#11e5a5' : '#a2c8e9'
  function box(x, d, z, w, depth, height, [lid, face, wall] = white) {
    const h = z + height
    return (
      side(x + w, d, h, rect(0, 0, depth, height, wall)) +
      front(x, d, h, rect(0, 0, w + 0.2, height, face) + rect(0, 0, w, 0.75, '#ffffff70')) +
      top(x, d, h, rect(0, 0, w, depth, lid))
    )
  }
  function shaft(x, d, z, w, h, fill = paint('spindle'), cap = trim) {
    const cx = 12 + x + d
    const cy = 124 + x * 0.225 - d / 2 - z
    return (
      oval(cx, cy, w / 2, w / 6, fill) +
      rect(cx - w / 2, cy - h, w, h, fill) +
      oval(cx, cy - h, w / 2, w / 6, cap)
    )
  }
  function tower(x, d, z) {
    return (
      top(x, d, z, oval(3, 0, 8, 6, '#48679530')) +
      shaft(x, d, z, 9, 3, graphite, shade) +
      shaft(x, d, z + 2, 3, 7) +
      shaft(x, d, z + 9, 7, 11, graphite) +
      shaft(x, d, z + 11, 7, 7, lamp, lamp) +
      shaft(x - 1.5, d, z + 13, 1, 4, '#ffffffa0', '#ffffffa0')
    )
  }
  function consolePanel(x, d, z) {
    return (
      box(x, d, z, 21, 4, 36, base) +
      front(
        x,
        d,
        z + 36,
        rect(0, 0, 21, 31, graphite, 1) +
          rect(2, 2, 17, 13, glass, 1) +
          rect(3, 3, 15, 11, '#78deff') +
          path('M3 4h15v2H3zM4 7h7v1H4zM4 9h6v1H4zM4 11h9v1H4zM14 7h3v4h-3z', '#2478c7') +
          repeat(3, (j) => repeat(4, (i) => rect(3 + i * 3, 17 + 2.8 * j, 1.8, 1.6, trim, 0.3))) +
          rect(16, 17, 2, 7, '#619ac6', 0.4) +
          oval(5, 29, 2.2, 2.2, lamp) +
          oval(10.5, 29, 1.6, 1.6, glass) +
          oval(16, 29, 2.7, 2.7, '#ffbf59') +
          oval(16, 29, 1.8, 1.8, '#ed584b') +
          rect(0, 34.5, 21, 1.5, glass),
      )
    )
  }
  const vents = (x, y, w, count) => repeat(count, (i) => rect(x, y + i * 3.3, w, 1.6, '#263f66aa', 0.5))

  function plinth(x, width, depth) {
    return (
      top(
        x - 7,
        -7,
        0,
        rect(0, 0, width + 15, depth + 13, '#4a6cac12', 6) +
          rect(3, 3, width + 8, depth + 8, '#4a6cac22', 4) +
          rect(6, 6, width + 2, depth + 2, '#22457945', 3),
      ) +
      box(x + 4, 3, 0, width - 8, depth - 6, 5, base) +
      box(x, 0, 4, width, depth, 10, base) +
      front(
        x,
        0,
        13,
        rect(0, 0, width, 1, '#a0bada') + rect(5, 3, 13, 2, glass) + rect(width - 18, 3, 13, 2, glass),
      )
    )
  }

  function enclosure(combined, turning) {
    const h = turning ? 72 : 89
    const pane = turning
      ? rect(6, 6, 55, 25, paint('window'), 2) +
        rect(8, 9, 8, 18, paint('spindle')) +
        rect(16, 15, 31, 5, '#75a4d1') +
        rect(46, 11, 12, 14, '#4b688e') +
        path('M13 6h9L8 31H6V19zM31 6h14L31 31H17z', '#bcfaff33')
      : repeat(2, (i) => {
          const left = 5 + i * 33
          return (
            rect(left - 1, 6, 26, 35, '#6daaff', 2) +
            rect(left - 1, 5, 26, 35, glass, 2) +
            rect(left + 1, 7, 22, 31, paint('window'), 1) +
            rect(left + 1, 33, 22, 2, '#5682ae') +
            rect(left + 1, 8, 22, 2, status === 'running' ? '#72f7ed' : '#5376a5') +
            path(`M${left + 14} 7h9v4l-13 27h-9v-4z`, '#b6e9ff30')
          )
        }) + rect(33, 0, 1, h - 32, '#174693')
    const body =
      plinth(0, 114, 42) +
      box(1, 2, 14, 112, 39, h - 14) +
      side(
        113,
        2,
        h,
        rect(0, 0, 2, h - 14, '#bcd2ef') +
          rect(24, 0, 0.8, h - 14, '#587193') +
          rect(6, 8, 14, h - 30, '#b0c6e181', 1) +
          vents(8, 12, 10, 4) +
          vents(27, h - 34, 9, 4) +
          rect(16, h * 0.45, 2.5, 7, shade, 0.5),
      ) +
      front(
        1,
        2,
        h,
        rect(0, 12, 112, 1, '#a2badb') +
          rect(0, h - 18, 112, 4, cobalt) +
          rect(4, 4, 16, 3, cobalt) +
          rect(21, 4, 4, 3, '#58c7ad') +
          vents(90, h - 33, 15, 3),
      ) +
      box(9, 0, 20, 70, 2, h - 31, base) +
      box(10, -2, 21, 68, 3, h - 32, blue) +
      front(
        10,
        -2,
        h - 11,
        pane +
          repeat(turning ? 1 : 2, (i) => {
            const x = turning ? 63 : 30 + i * 5
            return rect(x, 14, 2.7, 19, glass, 1) + rect(x, 15, 1.4, 16, trim, 0.6)
          }),
      ) +
      front(85, 2, h - 54, rect(2, -31, 22, 35, '#1f446a35', 1)) +
      box(86, -1, h - 50, 18, 4, 29, metal) +
      consolePanel(85, -4, h - 53) +
      tower(97, 16, h)
    return (
      body +
      (combined
        ? box(19, 13, h, 30, 20, 8, metal) +
          shaft(34, 23, h + 8, 22, 8, graphite, shade) +
          shaft(34, 23, h + 16, 14, 2, cobalt, '#72acff')
        : top(15, 22, h, rect(0, 0, 43, 14, '#cdddf4', 2) + rect(1, 1, 41, 12, '#ddeafd', 1)))
    )
  }

  const workpiece = () => box(36, 10, 33, 21, 12, 6, metal) + shaft(47, 16, 39, 12, 3)
  function drill(multi) {
    return (
      plinth(14, 85, 40) +
      box(16, 2, 14, 81, 36, 10, white) +
      box(18, 3, 24, 77, 34, 3, blue) +
      box(26, 27, 27, 32, 11, 72) +
      front(26, 27, 99, rect(7, 0, 18, 72, paint('spindle')) + rect(14, 0, 4, 72, graphite)) +
      box(21, 2, 27, 60, 23, 6, base) +
      top(
        21,
        2,
        33,
        repeat(4, (i) => rect(2, 2 + 5 * i, 56, 2.5, graphite)),
      ) +
      workpiece() +
      (multi
        ? repeat(3, (i) => {
            const x = 34 + i * 13
            return (
              shaft(x, 16, 44, 2, 11, glass) + shaft(x, 16, 53, 6, 9, graphite) + shaft(x, 16, 60, 10, 14)
            )
          }) + box(26, 7, 68, 43, 17, 6, base)
        : shaft(47, 16, 45, 2.4, 13, glass) +
          shaft(47, 16, 54, 10, 9, graphite) +
          shaft(47, 16, 61, 16, 14)) +
      box(24, 3, 72, 47, 37, 24) +
      box(23, 2, 90, 49, 39, 8, blue) +
      box(31, 11, 98, 24, 22, 6, base) +
      front(24, 3, 90, vents(5, 3, 14, 3) + rect(26, 4, 16, 4, cobalt)) +
      tower(63, 18, 98) +
      box(71, 22, 67, 15, 5, 6, base) +
      box(82, 10, 67, 5, 15, 6, metal) +
      consolePanel(75, 6, 46)
    )
  }

  // Stylised cabinet silhouettes distinguish the skill groups, not measured factory dimensions.
  function finishing() {
    const beacon = status === 'running' ? '#60ffde' : '#77a4c3'
    return (
      plinth(5, 102, 43) +
      box(10, 4, 14, 93, 38, 78) +
      box(5, 0, 14, 102, 43, 16, blue) +
      box(8, 1, 30, 97, 41, 5, metal) +
      box(11, 2, 35, 91, 39, 49, base) +
      box(7, 1, 84, 99, 42, 10) +
      top(
        12,
        7,
        94,
        rect(0, 0, 34, 17, '#cfdeef', 1) + repeat(7, (i) => rect(2 + 4.4 * i, 2, 2.6, 13, '#a2bdd6', 0.5)),
      ) +
      front(
        11,
        2,
        84,
        rect(0, 0, 70, 48, paint('window'), 2) +
          rect(5, 4, 60, 1.5, beacon) +
          rect(7, 39, 52, 2, shade) +
          rect(12, 32, 40, 6, '#71aece', 1) +
          rect(15, 30, 34, 3, trim) +
          rect(24, 7, 17, 13, paint('spindle')) +
          rect(29, 19, 7, 5, shade) +
          rect(22, 23, 21, 4, paint('spindle'), 2) +
          path('M20 0h13L13 48H0zM43 0h17L40 48H23z', '#d8f8ff24') +
          rect(65, 11, 2, 24, trim, 1),
      ) +
      side(
        102,
        3,
        84,
        rect(0, 1, 37, 46, paint('side')) +
          rect(5, 5, 26, 33, '#a6bfdc87', 1) +
          vents(11, 10, 15, 5) +
          rect(6, 25, 3, 8, shade),
      ) +
      box(82, 0, 35, 22, 5, 49) +
      consolePanel(82, -4, 43) +
      front(
        7,
        1,
        94,
        rect(7, 3, 14, 3, cobalt) + rect(23, 3, 3, 3, '#7cccb5') + rect(47, 4, 25, 2, lamp, 1),
      ) +
      front(6, 0, 30, rect(0, 0, 99, 2, '#08375450') + vents(8, 5, 23, 2) + rect(56, 5, 32, 5, glass, 1)) +
      tower(91, 17, 94)
    )
  }

  function inspection() {
    return (
      plinth(4, 108, 41) +
      box(7, 3, 14, 102, 35, 11) +
      box(4, 0, 25, 108, 41, 8, base) +
      top(
        4,
        0,
        33,
        repeat(5, (i) => repeat(6, (j) => oval(14 * j + 20, 5 + 8 * i, 1.1, 1.1, graphite))),
      ) +
      workpiece() +
      repeat(2, (i) => {
        const x = i ? 87 : 6
        return (
          box(x, 1, 33, 13, 39, 4, metal) + box(x - 1, 11, 37, 15, 17, 8, blue) + box(x, 12, 45, 13, 15, 38)
        )
      }) +
      box(6, 12, 83, 94, 15, 14) +
      box(6, 12, 94, 94, 15, 4, blue) +
      box(37, 8, 80, 19, 8, 20, base) +
      box(39, 5, 59, 12, 5, 50) +
      shaft(45, 8, 52, 8, 8, graphite) +
      shaft(45, 8, 44, 2, 8) +
      shaft(45, 8, 44, 3, 2, '#e6603c', '#ed7157') +
      tower(93, 19, 98) +
      consolePanel(85, 7, 39)
    )
  }
  const art = skills.includes('inspection')
    ? inspection()
    : skills.includes('drilling') && !skills.includes('milling')
      ? drill(id === 'M06')
      : skills.includes('finishing')
        ? finishing()
        : enclosure(skills.includes('drilling'), skills.includes('turning'))
  return `<svg class="equipment" viewBox="0 0 180 162" aria-hidden="true"><defs>${ramps}</defs>${art}</svg>`
}
