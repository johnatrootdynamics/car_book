export function dateValue(value: Date) {
  return `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, '0')}-${String(value.getDate()).padStart(2, '0')}`;
}

export function dateFromValue(value: string) {
  const [year, month, day] = value.split('-').map(Number);
  return new Date(year, month - 1, day, 12);
}

export function calendarDays(monthValue: string) {
  const first = dateFromValue(`${monthValue}-01`);
  const start = new Date(first);
  start.setDate(1 - first.getDay());
  const last = new Date(first.getFullYear(), first.getMonth() + 1, 0, 12);
  const count = Math.ceil((first.getDay() + last.getDate()) / 7) * 7;
  return Array.from({ length: count }, (_, index) => {
    const value = new Date(start);
    value.setDate(start.getDate() + index);
    return { value: dateValue(value), day: value.getDate(), inMonth: value.getMonth() === first.getMonth() };
  });
}

export function shiftMonth(month: string, offset: number) {
  const date = dateFromValue(`${month}-01`);
  date.setMonth(date.getMonth() + offset);
  return dateValue(date).slice(0, 7);
}

export function calendarDateRange(first: string, last: string, limit: number) {
  const [start, end] = first <= last ? [first, last] : [last, first];
  const date = dateFromValue(start);
  const dates: string[] = [];
  for (let value = start; value <= end; value = dateValue(date)) {
    if (dates.length === limit) return null;
    dates.push(value);
    date.setDate(date.getDate() + 1);
  }
  return dates;
}
