const wizard = document.querySelector('[data-rental-wizard]')

if (wizard) {
  const policy = JSON.parse(wizard.dataset.policy)
  const draft = JSON.parse(wizard.dataset.draft)
  const steps = [...wizard.querySelectorAll('[data-rental-step]')]
  const datesPanel = wizard.querySelector('[data-date-ranges]')
  const datesList = wizard.querySelector('[data-date-fields]')
  const rollingPanel = wizard.querySelector('[data-rolling-days]')
  const countField = wizard.elements.namedItem('session_count')
  const daysField = wizard.elements.namedItem('booking_days')
  const modeFields = wizard.elements.namedItem('schedule-mode')
  const next = wizard.querySelector('[data-wizard-next]')
  const back = wizard.querySelector('[data-wizard-back]')
  const feedback = wizard.querySelector('[data-wizard-error]')
  const times = wizard.querySelector('[data-session-times]')
  const prices = wizard.querySelector('[data-session-prices]')
  const dateRows = () => [...datesList.querySelectorAll('.rental-date-range')]
  let step = 0
  let sessions = []
  let dates = []

  function addRange(start = '', end = '') {
    const node = wizard.querySelector('[data-date-template]').content.cloneNode(true)
    node.querySelector('[data-range-start]').value = start
    node.querySelector('[data-range-end]').value = end
    node.querySelector('[data-remove-range]').addEventListener('click', event => {
      event.currentTarget.closest('.rental-date-range').remove()
      dateRows()[0].querySelector('[data-remove-range]').hidden = dateRows().length === 1
    })
    datesList.append(node)
    for (const row of dateRows()) row.querySelector('[data-remove-range]').hidden = dateRows().length === 1
  }

  function selectMode() {
    const rolling = modeFields.value === 'rolling'
    rollingPanel.hidden = !rolling
    datesPanel.hidden = rolling
  }

  function initialSessions() {
    return modeFields.value === 'rolling' ? policy.sessions : [policy.sessions[0]]
  }

  function changeCount() {
    sessions = Array.from({ length: Number(countField.value) }, (_, index) => (
      sessions[index] || { start_time: '', end_time: '', price: policy.price, driver_limit: policy.driver_limit }
    ))
  }

  function renderSessions(container, template, fields) {
    container.replaceChildren()
    for (const [index, session] of sessions.entries()) {
      const node = wizard.querySelector(template).content.cloneNode(true)
      node.querySelector('legend').textContent = container === prices
        ? `Session ${index + 1} · ${session.start_time}–${session.end_time}`
        : `Session ${index + 1}`
      for (const [selector, key] of fields) {
        const input = node.querySelector(selector)
        input.value = session[key]
        input.addEventListener('input', () => { session[key] = input.value })
      }
      container.append(node)
    }
  }

  function showStep(index, focus = true) {
    step = index
    for (const [position, section] of steps.entries()) section.hidden = position !== step
    wizard.querySelector('[data-progress]').textContent = `Step ${step + 1} of ${steps.length}`
    back.hidden = step === 0
    next.textContent = step === 3 ? 'Save availability' : 'Continue'
    if (step === 2) renderSessions(times, '[data-time-template]', [['[data-session-start]', 'start_time'], ['[data-session-end]', 'end_time']])
    if (step === 3) renderSessions(prices, '[data-price-template]', [['[data-session-price]', 'price'], ['[data-session-limit]', 'driver_limit']])
    if (focus) {
      const heading = steps[step].querySelector('h3')
      heading.tabIndex = -1
      heading.focus()
    }
  }

  function selectedDates() {
    const selected = new Set()
    for (const row of dateRows()) {
      const start = row.querySelector('[data-range-start]').value
      const end = row.querySelector('[data-range-end]').value || start
      if (end < start) throw new Error('The last date must be on or after the first date.')
      const date = new Date(`${start}T00:00:00Z`)
      for (let day = start; day <= end; day = date.toISOString().slice(0, 10)) {
        selected.add(day)
        if (selected.size > 366) throw new Error('Select up to 366 dates.')
        date.setUTCDate(date.getUTCDate() + 1)
      }
    }
    return [...selected].sort()
  }

  function validateStep() {
    for (const input of steps[step].querySelectorAll('input')) {
      if (!input.closest('[hidden]') && !input.reportValidity()) return false
    }
    if (step === 0 && modeFields.value === 'dates') dates = selectedDates()
    if (step === 1) changeCount()
    if (step === 2) {
      const ordered = [...sessions].sort((first, second) => first.start_time.localeCompare(second.start_time))
      if (ordered.some(session => session.end_time <= session.start_time)) throw new Error('Each session must end after it starts.')
      if (ordered.some((session, index) => index && ordered[index - 1].end_time > session.start_time)) throw new Error('Session times must not overlap.')
    }
    return true
  }

  if (draft?.mode === 'dates' || draft?.mode === 'rolling') modeFields.value = draft.mode
  const initialDates = draft?.dates ?? JSON.parse(wizard.dataset.pickedDates)
  dates = Array.isArray(initialDates) ? [...new Set(initialDates.filter(date => typeof date === 'string'
    && /^\d{4}-\d{2}-\d{2}$/.test(date) && date >= wizard.dataset.today && date <= wizard.dataset.lastDay
    && !Number.isNaN(Date.parse(date))))].sort() : []
  if (dates.length) {
    let first = dates[0]
    let last = first
    for (const day of dates.slice(1)) {
      const tomorrow = new Date(`${last}T00:00:00Z`)
      tomorrow.setUTCDate(tomorrow.getUTCDate() + 1)
      if (day !== tomorrow.toISOString().slice(0, 10)) {
        addRange(first, last === first ? '' : last)
        first = day
      }
      last = day
    }
    addRange(first, last === first ? '' : last)
  } else addRange(wizard.dataset.selected)
  daysField.value = draft?.booking_days ?? policy.booking_days
  const restored = Array.isArray(draft?.sessions) && draft.sessions.length && draft.sessions.length <= 12
  sessions = (restored ? draft.sessions : initialSessions()).map(row => ({ ...row }))
  countField.value = sessions.length
  selectMode()
  showStep(restored ? 3 : 0, false)

  wizard.querySelector('[data-add-range]').addEventListener('click', () => {
    addRange()
    dateRows().at(-1).querySelector('[data-range-start]').focus()
  })
  for (const field of modeFields) field.addEventListener('change', () => {
    selectMode()
    sessions = initialSessions().map(row => ({ ...row }))
    countField.value = sessions.length
  })
  back.addEventListener('click', () => {
    feedback.hidden = true
    showStep(step - 1)
  })
  wizard.addEventListener('submit', event => {
    feedback.hidden = true
    try {
      if (validateStep()) {
        if (step === 3) {
          wizard.elements.namedItem('schedule').value = JSON.stringify({
            mode: modeFields.value, dates, booking_days: daysField.value, sessions,
          })
          next.disabled = true
          return
        }
        showStep(step + 1)
      }
    } catch (error) {
      feedback.textContent = error.message
      feedback.hidden = false
    }
    event.preventDefault()
  })
}

const reopen = document.querySelector('[data-reopen-dates]')

if (reopen) {
  const dates = [...reopen.querySelectorAll('input[type="checkbox"]')]
  const selectAll = reopen.querySelector('[data-select-all-closed]')
  const submit = reopen.querySelector('[data-reopen-submit]')

  function updateSelection() {
    selectAll.textContent = dates.every(date => date.checked) ? 'Clear selection' : 'Select all closed dates'
    submit.disabled = !dates.some(date => date.checked)
  }

  selectAll.hidden = false
  selectAll.addEventListener('click', () => {
    const checked = !dates.every(date => date.checked)
    for (const date of dates) date.checked = checked
    updateSelection()
  })
  reopen.addEventListener('change', updateSelection)
  updateSelection()
}
