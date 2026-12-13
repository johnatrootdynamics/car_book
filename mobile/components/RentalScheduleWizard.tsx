import { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { NativeDateTimeField } from '@/components/planning';
import { Button, Card, Field, Screen, ui } from '@/components/ui';
import { calendarDateRange, dateFromValue, dateValue } from '@/lib/calendar';
import { palette } from '@/lib/theme';

export type ScheduleSession = { start_time: string; end_time: string; price: string; driver_limit: string | number };
export type ScheduleMode = 'dates' | 'rolling';
export type RentalSchedule = {
  mode: ScheduleMode; dates: string[]; booking_days: string; sessions: ScheduleSession[];
};
type DateRange = { id: number; first: string; last?: string };

const steps = ['Choose dates', 'How many sessions per day?', 'Enter session times', 'Set prices'];

export function RentalScheduleWizard({ day, today, initialMode, defaults, bookingDays, limit, busy, error, onSave, onClose, onDisable }: {
  day: string; today: string; initialMode: ScheduleMode; defaults: ScheduleSession[]; bookingDays: number;
  limit: number; busy: boolean; error: string; onSave: (schedule: RentalSchedule) => void; onClose: () => void;
  onDisable?: () => void;
}) {
  const maxDate = dateFromValue(today);
  maxDate.setDate(maxDate.getDate() + limit);
  const initialDate = day < today || day > dateValue(maxDate) ? today : day;
  const [step, setStep] = useState(0);
  const [mode, setMode] = useState(initialMode);
  const [ranges, setRanges] = useState<DateRange[]>([{ id: 0, first: initialDate }]);
  const [rangeId, setRangeId] = useState(1);
  const [window, setWindow] = useState(String(bookingDays));
  const [count, setCount] = useState(String(initialMode === 'rolling' ? defaults.length : 1));
  const [sessions, setSessions] = useState(initialMode === 'rolling' ? defaults : defaults.slice(0, 1));
  const [dates, setDates] = useState<string[]>([]);
  const [feedback, setFeedback] = useState('');

  function changeMode(value: ScheduleMode) {
    setMode(value);
    setCount(String(value === 'rolling' ? defaults.length : 1));
    setSessions(value === 'rolling' ? defaults : defaults.slice(0, 1));
    setFeedback('');
  }

  function changeRange(id: number, changes: Partial<DateRange>) {
    setRanges(previous => previous.map(range => range.id === id ? { ...range, ...changes } : range));
  }

  function changeSession(index: number, changes: Partial<ScheduleSession>) {
    setSessions(previous => previous.map((session, position) => position === index ? { ...session, ...changes } : session));
  }

  function advance() {
    setFeedback('');
    if (step === 0 && mode === 'rolling' && !wholeNumber(window, 1, 365)) {
      setFeedback('Enter 1 to 365 days.');
      return;
    }
    if (step === 0 && mode === 'dates') {
      const allDates = new Set<string>();
      for (const range of ranges) {
        const days = calendarDateRange(range.first, range.last || range.first, limit);
        if (!days) {
          setFeedback(`Select up to ${limit} dates.`);
          return;
        }
        for (const date of days) allDates.add(date);
      }
      if (allDates.size > limit) {
        setFeedback(`Select up to ${limit} dates.`);
        return;
      }
      setDates([...allDates].sort());
    }
    if (step === 1) {
      if (!wholeNumber(count, 1, 12)) {
        setFeedback('Enter 1 to 12 sessions.');
        return;
      }
      setSessions(previous => Array.from({ length: Number(count) }, (_, index) => previous[index] || {
        ...defaults[0], start_time: '09:00', end_time: '17:00',
      }));
    }
    if (step === 2) {
      if (sessions.some(session => session.end_time <= session.start_time)) {
        setFeedback('Each session must end after it starts.');
        return;
      }
      const ordered = [...sessions].sort((first, second) => first.start_time.localeCompare(second.start_time));
      if (ordered.some((session, index) => index > 0 && ordered[index - 1].end_time > session.start_time)) {
        setFeedback('Session times must not overlap.');
        return;
      }
    }
    if (step === 3) {
      if (sessions.some(session => !/^\d+(\.\d{1,2})?$/.test(session.price) || Number(session.price) > 10_000_000
        || !wholeNumber(String(session.driver_limit), 1, 500))) {
        setFeedback('Enter a price and a driver limit from 1 to 500 for each session.');
        return;
      }
      onSave({ mode, dates, booking_days: window, sessions });
      return;
    }
    setStep(previous => previous + 1);
  }

  return <Screen>
    <Pressable accessibilityRole="button" style={styles.link} onPress={onClose} disabled={busy}><Text style={styles.linkText}>‹ Availability calendar</Text></Pressable>
    <Card style={styles.card}>
      <Text style={styles.progress} accessibilityLiveRegion="polite">Step {step + 1} of {steps.length}</Text>
      <Text accessibilityRole="header" style={styles.heading}>{steps[step]}</Text>
      {step === 0 ? <>
        <View style={styles.row}>
          <View style={styles.column}><Button title="Specific dates" tone={mode === 'dates' ? 'primary' : 'secondary'} onPress={() => changeMode('dates')} /></View>
          <View style={styles.column}><Button title="Rolling availability" tone={mode === 'rolling' ? 'primary' : 'secondary'} onPress={() => changeMode('rolling')} /></View>
        </View>
        {mode === 'rolling' ? <>
          <NumberField label="Days available in advance" value={window} onChangeText={setWindow} maxLength={3} />
          <Text style={ui.body}>New dates open automatically as the window moves forward.</Text>
        </> : <>
          {ranges.map(range => <View key={range.id} style={styles.group}>
            <NativeDateTimeField label="First date" mode="date" value={dateFromValue(range.first)} minimumDate={dateFromValue(today)} maximumDate={maxDate}
              onChange={value => {
                if (!value) return;
                const first = dateValue(value);
                changeRange(range.id, { first, last: range.last && range.last >= first ? range.last : undefined });
              }} />
            {range.last ? <NativeDateTimeField label="Last date" mode="date" value={dateFromValue(range.last)} minimumDate={dateFromValue(range.first)} maximumDate={maxDate}
              onChange={value => value && changeRange(range.id, { last: dateValue(value) })} /> :
              <Pressable accessibilityRole="button" style={styles.link} onPress={() => changeRange(range.id, { last: range.first })}><Text style={styles.linkText}>Add an end date</Text></Pressable>}
            {ranges.length > 1 ? <Pressable accessibilityRole="button" style={styles.link} onPress={() => setRanges(previous => previous.filter(item => item.id !== range.id))}><Text style={styles.linkText}>Remove date or range</Text></Pressable> : null}
          </View>)}
          <Button title="Add another date or range" tone="secondary" onPress={() => {
            setRanges(previous => [...previous, { id: rangeId, first: initialDate }]);
            setRangeId(previous => previous + 1);
          }} />
        </>}
      </> : null}
      {step === 1 ? <NumberField label="Sessions per day" value={count} onChangeText={setCount} maxLength={2} /> : null}
      {step === 2 ? sessions.map((session, index) => <View key={index} style={styles.group}>
        <Text style={ui.title}>Session {index + 1}</Text>
        <View style={styles.row}>
          <View style={styles.column}><NativeDateTimeField label="Start time" mode="time" minuteInterval={1} value={timeFromValue(session.start_time)}
            onChange={value => value && changeSession(index, { start_time: timeValue(value) })} /></View>
          <View style={styles.column}><NativeDateTimeField label="End time" mode="time" minuteInterval={1} value={timeFromValue(session.end_time)}
            onChange={value => value && changeSession(index, { end_time: timeValue(value) })} /></View>
        </View>
      </View>) : null}
      {step === 3 ? sessions.map((session, index) => <View key={index} style={styles.group}>
        <Text style={ui.title}>Session {index + 1}</Text>
        <Text style={ui.body}>{timeFromValue(session.start_time).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}–{timeFromValue(session.end_time).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}</Text>
        <View style={styles.row}>
          <View style={styles.column}><NumberField label="Price (USD)" value={session.price} onChangeText={price => changeSession(index, { price })} decimal /></View>
          <View style={styles.column}><NumberField label="Driver limit" value={String(session.driver_limit)} onChangeText={driver_limit => changeSession(index, { driver_limit })} maxLength={3} /></View>
        </View>
      </View>) : null}
      {feedback || error ? <Text accessibilityRole="alert" style={styles.error}>{feedback || error}</Text> : null}
      <Button title={busy ? 'Saving…' : step === 3 ? 'Save availability' : 'Continue'} onPress={advance} disabled={busy} />
      {step > 0 ? <Button title="Back" tone="secondary" onPress={() => { setFeedback(''); setStep(previous => previous - 1); }} disabled={busy} /> : null}
    </Card>
    {step === 0 && mode === 'rolling' && onDisable ? <Button title="Turn off automatic availability" tone="secondary" onPress={onDisable} disabled={busy} /> : null}
  </Screen>;
}

function NumberField({ label, value, onChangeText, maxLength, decimal }: {
  label: string; value: string; onChangeText: (value: string) => void; maxLength?: number; decimal?: boolean;
}) {
  return <View><Text style={ui.label}>{label}</Text><Field accessibilityLabel={label} value={value} onChangeText={onChangeText}
    maxLength={maxLength} keyboardType={decimal ? 'decimal-pad' : 'number-pad'} /></View>;
}

function wholeNumber(value: string, min: number, max: number) {
  const number = Number(value);
  return Number.isInteger(number) && number >= min && number <= max;
}

function timeFromValue(value: string) {
  const [hour, minute] = value.split(':').map(Number);
  const date = new Date();
  date.setHours(hour, minute, 0, 0);
  return date;
}

function timeValue(date: Date) {
  return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
}

const styles = StyleSheet.create({
  card: { gap: 16 },
  heading: { color: palette.ink, fontSize: 22, fontWeight: '800' },
  progress: { color: palette.accent, fontWeight: '800' },
  link: { minHeight: 40, justifyContent: 'center', alignSelf: 'flex-start' },
  linkText: { color: palette.accent, fontWeight: '800' },
  row: { flexDirection: 'row', gap: 10 },
  column: { flex: 1, minWidth: 0 },
  group: { gap: 10, borderTopWidth: 1, borderTopColor: palette.line, paddingTop: 12 },
  error: { color: palette.red, fontWeight: '700' },
});
