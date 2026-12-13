const calendar = document.querySelector('[data-event-calendar]')

if (calendar) {
  const dayCells = [...calendar.querySelectorAll('[data-calendar-date]')]
  const grid = calendar.querySelector('.unified-calendar-grid')
  const controls = calendar.querySelector('[data-calendar-actions]')
  const toggle = calendar.querySelector('[data-calendar-select]')
  const clear = controls.querySelector('[data-calendar-clear]')
  const count = controls.querySelector('[data-calendar-count]')
  const error = controls.querySelector('[data-calendar-error]')
  const actions = [...controls.querySelectorAll('button[type="submit"]')]
  const reopen = controls.querySelector('[data-calendar-reopen]')
  const closedDates = new Set(JSON.parse(calendar.dataset.reopenableDates))
  const links = [...calendar.querySelectorAll('nav a')].map(link => [link, link.href])
  const limit = 366
  const dayLength = 86400000
  const dateParam = new URLSearchParams(location.search).get('selected') || ''
  let selected = new Set(dateParam.split(',').filter(validDate).slice(0, limit))
  let selecting = selected.size > 0
  let anchor = ''
  let drag = null
  let suppressClick = false

  function validDate(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false
    const parsed = new Date(`${value}T00:00:00Z`)
    return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value
  }

  function showError(message = '') {
    error.hidden = !message
    error.textContent = message
  }

  function render(displayed = selected) {
    controls.hidden = !selecting
    toggle.textContent = selecting ? 'Exit selection' : 'Select dates'
    toggle.setAttribute('aria-pressed', String(selecting))
    calendar.classList.toggle('is-selecting', selecting)
    const dates = [...displayed].sort().join(',')
    controls.elements.namedItem('dates').value = dates
    count.textContent = `${displayed.size} ${displayed.size === 1 ? 'date' : 'dates'} selected`
    clear.disabled = !displayed.size
    for (const action of actions) action.disabled = !displayed.size
    const canReopen = [...displayed].some(day => closedDates.has(day))
    reopen.hidden = !canReopen
    reopen.disabled = !canReopen
    for (const cell of dayCells) {
      const chosen = selecting && displayed.has(cell.dataset.calendarDate)
      const button = cell.querySelector('[data-calendar-day-button]')
      cell.classList.toggle('is-chosen', chosen)
      button.hidden = !selecting
      button.setAttribute('aria-pressed', String(chosen))
      cell.querySelector('time').hidden = selecting
      cell.querySelector('.rental-day-slots').toggleAttribute('inert', selecting)
    }
    for (const [link, original] of links) {
      const url = new URL(original)
      if (selecting && dates) url.searchParams.set('selected', dates)
      link.href = url.href
    }
  }

  function rangeSelection(first, last) {
    const start = Date.parse(first + 'T00:00:00Z')
    const end = Date.parse(last + 'T00:00:00Z')
    const days = Math.abs(end - start) / dayLength + 1
    if (days > limit) return null
    const output = new Set(selected)
    for (let day = Math.min(start, end); day <= Math.max(start, end); day += dayLength) {
      output.add(new Date(day).toISOString().slice(0, 10))
    }
    return output.size <= limit ? output : null
  }

  function addRange(first, last) {
    const result = rangeSelection(first, last)
    if (!result) {
      showError(`Select up to ${limit} dates at once.`)
      return
    }
    selected = result
    anchor = last
    showError()
    render()
  }

  function reset() {
    selected.clear()
    anchor = ''
    showError()
    render()
  }

  toggle.hidden = false
  toggle.addEventListener('click', () => {
    selecting = !selecting
    if (selecting) render()
    else reset()
  })
  clear.addEventListener('click', reset)

  controls.querySelector('[data-calendar-range]').addEventListener('click', () => {
    const first = controls.querySelector('[data-calendar-from]').value
    const last = controls.querySelector('[data-calendar-through]').value
    if (!validDate(first) || !validDate(last) || first > last) {
      showError('Choose a start date and an end date on or after it.')
      return
    }
    addRange(first, last)
  })

  controls.addEventListener('keydown', event => {
    if (event.key === 'Enter' && event.target.type === 'date') {
      event.preventDefault()
      controls.querySelector('[data-calendar-range]').click()
    }
  })

  grid.addEventListener('click', event => {
    if (!selecting) return
    const cell = event.target.closest('[data-calendar-date]')
    if (!cell) return
    event.preventDefault()
    if (suppressClick && event.detail) return
    const day = cell.dataset.calendarDate
    if (event.shiftKey && anchor) {
      addRange(anchor, day)
    } else if (selected.delete(day)) {
      anchor = day
      showError()
      render()
    } else {
      addRange(day, day)
    }
  })

  grid.addEventListener('pointerdown', event => {
    suppressClick = false
    if (!selecting || event.button !== 0 || event.pointerType !== 'mouse') return
    const cell = event.target.closest('[data-calendar-date]')
    if (cell) drag = { first: cell.dataset.calendarDate, last: cell.dataset.calendarDate, moved: false }
  })

  window.addEventListener('pointermove', event => {
    if (!drag) return
    const cell = document.elementFromPoint(event.clientX, event.clientY)?.closest('[data-calendar-date]')
    const last = cell?.dataset.calendarDate
    if (!last || last === drag.last) return
    drag.last = last
    drag.moved = true
    const preview = rangeSelection(drag.first, last)
    if (preview) render(preview)
  })

  window.addEventListener('pointerup', () => {
    if (!drag) return
    const { first, last, moved } = drag
    drag = null
    if (moved) {
      suppressClick = true
      render()
      addRange(first, last)
    }
  })

  window.addEventListener('pointercancel', () => {
    if (!drag) return
    drag = null
    render()
  })

  render()
}
