import { $, $$ } from './ui.js'
import { redrawLinks } from './lanes.js'

// Animate only a change of verified placements. The DES clock never depends on transitions.
function geometry(chart) {
  const parent = chart.getBoundingClientRect()
  return new Map(
    $$('.xl-block', chart).map((btn) => {
      const rect = btn.getBoundingClientRect()
      return [btn.dataset.id, { btn, x: rect.left - parent.left, y: rect.top - parent.top, w: rect.width }]
    }),
  )
}
function reduced() {
  return matchMedia('(prefers-reduced-motion: reduce)').matches || !Element.prototype.animate
}
export function beforeSwitch() {
  const chart = $('.xl-chart')
  if (!chart?.clientWidth || reduced()) return
  return { rows: geometry(chart), order: chart.classList.contains('by-order') }
}
export function afterSwitch(x, from) {
  const chart = $('.xl-chart')
  if (!from || !chart?.clientWidth || chart.classList.contains('by-order') !== from.order) return
  const pending = []
  for (const [i, newSlot] of geometry(chart)) {
    const old = from.rows.get(i)
    if (!old || old.w < 3) continue
    const dx = old.x - newSlot.x,
      dy = old.y - newSlot.y
    if (Math.abs(dx) + Math.abs(dy) < 2 || Math.abs(dx) > chart.parentNode.clientWidth * 1.4) continue
    const btn = newSlot.btn
    pending.push(
      btn.animate(
        [
          { transform: `translate(${dx}px, ${dy}px)`, opacity: 0.56 },
          { transform: 'translate(0px,0px)', opacity: 1 },
        ],
        {
          duration: Math.min(410, 220 + Math.sqrt(dx * dx + dy * dy) * 0.52),
          easing: 'cubic-bezier(.22,.68,.22,1)',
        },
      ),
    )
  }
  if (!pending.length) return
  const paths = $('.xl-arrows', chart)
  if (paths) paths.style.visibility = 'hidden'
  function complete() {
    for (const item of pending) item.finish()
  }
  chart.addEventListener('pointerdown', complete, { once: true, capture: true })
  Promise.allSettled(pending.map((item) => item.finished)).then(() => {
    chart.removeEventListener('pointerdown', complete, true)
    if (!chart.isConnected) return
    if (paths) paths.style.visibility = ''
    redrawLinks(x)
  })
}
