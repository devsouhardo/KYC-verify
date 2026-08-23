import { useEffect, useState } from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";
import { Veritas, type EventType, type EventPayload } from "@veritas/react-native";

// Supply these through the native build configuration in a real host app.
// They are intentionally not committed with a session token or API key.
const SESSION_TOKEN = process.env.VERITAS_SESSION_TOKEN ?? "";
const BASE_URL = process.env.VERITAS_BASE_URL ?? "http://10.0.2.2:8000";

type LogEntry = {
  at: string;
  type: EventType;
  payload: EventPayload;
};

export default function App() {
  const [events, setEvents] = useState<LogEntry[]>([]);

  useEffect(() => {
    const verification = Veritas.start({
      token: SESSION_TOKEN,
      baseURL: BASE_URL,
      autoCapture: true,
      onEvent: (type, payload) => {
        setEvents((previous) => [
          ...previous,
          { at: new Date().toISOString(), type, payload },
        ]);
      },
      onError: ({ code }) => {
        // Keep this callback in the example so host apps can route the
        // contract's error payload into their retry UI.
        console.warn(`Veritas error: ${code}`);
      },
    });
    return () => verification.unmount();
  }, []);

  return (
    <View style={styles.screen}>
      <Text style={styles.title}>Veritas sandbox event log</Text>
      <Text style={styles.note}>Native capture is supplied by VeritasNative.</Text>
      <ScrollView contentContainerStyle={styles.log}>
        {events.map((event, index) => (
          <Text key={`${event.at}-${index}`} style={styles.entry}>
            {event.at} {event.type} {JSON.stringify(event.payload)}
          </Text>
        ))}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, padding: 24, backgroundColor: "#101510" },
  title: { color: "#e7f4df", fontSize: 22, fontWeight: "600", marginBottom: 8 },
  note: { color: "#a9bb9e", marginBottom: 12 },
  log: { gap: 8, paddingBottom: 24 },
  entry: { color: "#9fe870", fontFamily: "monospace", fontSize: 12 },
});
