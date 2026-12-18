(() => {
  const bell = document.querySelector('[data-notification-bell]');
  if (!bell) return;
  const badge = bell.querySelector('[data-unread-badge]');
  const inbox = document.querySelector('[data-notification-inbox]');
  const url = new URL(bell.dataset.notificationBell, window.location.origin);
  if (inbox) url.searchParams.set('inbox', '1');
  let loading = false;
  let lastInboxHtml;

  async function refreshNotifications() {
    if (loading || document.hidden) return;
    loading = true;
    try {
      const response = await fetch(url, { cache: 'no-store', headers: { Accept: 'application/json' } });
      if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) return;
      const body = await response.json();
      const unread = body.unread_count;
      badge.hidden = unread === 0;
      badge.textContent = unread > 99 ? '99+' : String(unread);
      bell.setAttribute('aria-label', unread ? `Notifications, ${unread} unread` : 'Notifications');
      if (inbox && typeof body.inbox_html === 'string' && body.inbox_html !== lastInboxHtml
          && !inbox.contains(document.activeElement)) {
        inbox.innerHTML = body.inbox_html;
        lastInboxHtml = body.inbox_html;
      }
    } catch {
      // Keep the last confirmed state until the next refresh.
    } finally {
      loading = false;
    }
  }

  window.setInterval(refreshNotifications, 8000);
  document.addEventListener('visibilitychange', refreshNotifications);
  window.addEventListener('pageshow', refreshNotifications);
  void refreshNotifications();
})();
