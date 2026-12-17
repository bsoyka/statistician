import { Action, ActionPanel, Form, popToRoot, showToast, Toast } from "@raycast/api";
import { useEffect, useState } from "react";
import { apiGetNullable, apiPut } from "./api";
import { Stat } from "./types";

interface FormValues {
  watching: string;
  reading: string;
}

type CurrentStats = Record<keyof FormValues, Stat | null>;

const LABELS: Record<keyof FormValues, string> = { watching: "Watching", reading: "Reading" };

// A private stat counts as cleared, so it's shown as blank.
function currentText(stat: Stat | null): string {
  return stat?.public ? String(stat.value) : "";
}

async function saveItem(name: keyof FormValues, text: string, stat: Stat | null) {
  if (text === currentText(stat)) return;

  const path = `/private/stats/now.${name}`;
  if (text) {
    await apiPut<Stat>(path, { value: text, public: true, ...(stat ? {} : { label: LABELS[name] }) });
  } else if (stat) {
    // Values can't be empty, so clearing an item makes it private and leaves its last value in place.
    await apiPut<Stat>(path, { value: stat.value, public: false });
  }
}

export default function SetNow() {
  const [current, setCurrent] = useState<CurrentStats | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    Promise.all([
      apiGetNullable<Stat>("/private/stats/now.watching"),
      apiGetNullable<Stat>("/private/stats/now.reading"),
    ])
      .then(([watching, reading]) => setCurrent({ watching, reading }))
      .catch(() => undefined)
      .finally(() => setIsLoading(false));
  }, []);

  // Hold off on the fields until the current values arrive, so that a failed
  // load can't be mistaken for (or saved as) blank items.
  if (!current) {
    return (
      <Form isLoading={isLoading} actions={<ActionPanel />}>
        {!isLoading && <Form.Description text="Couldn't load the current values. Reopen this command to try again." />}
      </Form>
    );
  }

  async function handleSubmit(values: FormValues) {
    if (!current) return;

    setIsLoading(true);
    try {
      await saveItem("watching", values.watching.trim(), current.watching);
      await saveItem("reading", values.reading.trim(), current.reading);
      await showToast({ style: Toast.Style.Success, title: "Now updated" });
      await popToRoot();
    } finally {
      setIsLoading(false);
    }
  }

  return (
    <Form
      isLoading={isLoading}
      actions={
        <ActionPanel>
          <Action.SubmitForm title="Save" onSubmit={handleSubmit} />
        </ActionPanel>
      }
    >
      <Form.TextField
        id="watching"
        title="Watching"
        placeholder="e.g. The Lincoln Lawyer"
        defaultValue={currentText(current.watching)}
      />
      <Form.TextField
        id="reading"
        title="Reading"
        placeholder="e.g. Project Hail Mary"
        defaultValue={currentText(current.reading)}
      />
      <Form.Description text="Saved items are public. Leave one blank to clear it, which makes it private." />
    </Form>
  );
}
