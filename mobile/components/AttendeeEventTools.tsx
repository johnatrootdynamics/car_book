import { router } from 'expo-router';
import { useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Button, Card, Field, ui } from '@/components/ui';
import { palette } from '@/lib/theme';
import type { TrackEvent } from '@/lib/types';
import { useAuth } from '@/providers/AuthProvider';

type HostDetails = { name: string; guest_notes: string | null };

export function AttendeeEventTools({ event, onDetailsSaved }: {
  event: TrackEvent;
  onDetailsSaved: (details: HostDetails) => void;
}) {
  const { api } = useAuth();
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState('');
  const [notes, setNotes] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const eventId = String(event.id);

  const openRuns = (action: 'live' | 'history') => router.push({
    pathname: '/event-tools/[id]/[action]',
    params: { id: eventId, action },
  });
  function edit() {
    setName(event.name);
    setNotes(event.guest_notes ?? '');
    setError('');
    setEditing(true);
  }
  async function save() {
    if (!name.trim() || saving) return;
    setSaving(true);
    setError('');
    try {
      const details = await api<HostDetails>(`/driver/events/${eventId}/private-details`, {
        method: 'PATCH',
        body: JSON.stringify({ name, guest_notes: notes }),
      });
      onDetailsSaved(details);
      setEditing(false);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Could not save these details.');
    } finally {
      setSaving(false);
    }
  }

  return <>
    {event.can_view_live_track ? <Card style={styles.card}>
      <Text accessibilityRole="header" style={ui.title}>Track activity</Text>
      <View style={styles.actions}>
        <View style={styles.action}><Button title="Live track" onPress={() => openRuns('live')} /></View>
        <View style={styles.action}><Button title="Run history" tone="secondary" onPress={() => openRuns('history')} /></View>
      </View>
    </Card> : null}
    {event.type === 'private' && (event.guest_notes || event.can_edit_private_day) ? <Card style={styles.card}>
      <View style={styles.header}>
        <Text accessibilityRole="header" style={ui.title}>Private day details</Text>
        {event.can_edit_private_day && !editing ? <Pressable accessibilityRole="button" onPress={edit} hitSlop={8}>
          <Text style={styles.link}>Edit</Text>
        </Pressable> : null}
      </View>
      {editing && event.can_edit_private_day ? <>
        <View>
          <Text style={ui.label}>Event name</Text>
          <Field accessibilityLabel="Event name" value={name} onChangeText={setName} maxLength={200} editable={!saving} />
        </View>
        <View>
          <Text style={ui.label}>Guest notes</Text>
          <Field accessibilityLabel="Guest notes" value={notes} onChangeText={setNotes} maxLength={600} editable={!saving}
            multiline placeholder="Add instructions for your drivers" style={styles.notes} />
        </View>
        {error ? <Text accessibilityRole="alert" style={styles.error}>{error}</Text> : null}
        <View style={styles.actions}>
          <View style={styles.action}><Button title="Cancel" tone="secondary" disabled={saving} onPress={() => setEditing(false)} /></View>
          <View style={styles.action}><Button title="Save details" disabled={saving || !name.trim()} onPress={() => void save()} /></View>
        </View>
      </> : event.guest_notes ? <>
        <Text style={ui.label}>Guest notes</Text>
        <Text style={ui.body}>{event.guest_notes}</Text>
      </> : null}
    </Card> : null}
  </>;
}

const styles = StyleSheet.create({
  card: { gap: 12 },
  header: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 10 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  action: { flexGrow: 1, flexBasis: 120 },
  link: { color: palette.accent, fontSize: 14, fontWeight: '800' },
  notes: { minHeight: 96, height: 96, textAlignVertical: 'top', paddingTop: 12 },
  error: { color: palette.red },
});
