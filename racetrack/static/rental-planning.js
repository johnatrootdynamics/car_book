const previewForm = document.querySelector('[data-rental-policy-form]')
const previewButton = document.querySelector('[data-rental-preview]')
const previewMessage = document.querySelector('[data-rental-preview-message]')
const calendarDays = document.querySelectorAll('[data-rental-preview-day]')

if (previewForm && previewButton && previewMessage) {
  const clearPreview = () => {
    for (const day of calendarDays) day.classList.remove('is-preview-open')
    previewMessage.hidden = true
  }
  previewForm.addEventListener('input', clearPreview)
  previewButton.addEventListener('click', () => {
    if (!previewForm.reportValidity()) return
    clearPreview()
    const days = Number(previewForm.elements.namedItem('booking_days').value)
    const today = previewForm.dataset.today
    const last = new Date(`${today}T12:00:00Z`)
    last.setUTCDate(last.getUTCDate() + days - 1)
    const end = last.toISOString().slice(0, 10)
    let available = 0
    for (const cell of calendarDays) {
      const day = cell.dataset.rentalPreviewDay
      if (day >= today && day <= end && cell.dataset.rentalPreviewClosed === 'false') {
        cell.classList.add('is-preview-open')
        available += 1
      }
    }
    previewMessage.textContent = `Booking window through ${last.toLocaleDateString('en-US', { timeZone: 'UTC' })}. ${available} open dates are highlighted in this calendar view.`
    previewMessage.hidden = false
  })
}
