import { Action, ActionPanel, Form, showToast, Toast, useNavigation } from "@raycast/api";
import { useState } from "react";
import { apiPut } from "./api";
import { Stat } from "./types";

type ValueType = "number" | "text";

interface UpdateStatFormValues {
  statKey: string;
  valueType: ValueType;
  value: string;
  label: string;
  isPublic: boolean;
  funFactTemplate: string;
}

export interface UpdateStatProps {
  statKey?: string;
  initialValues?: {
    value: Stat["value"];
    label: string;
    isPublic: boolean;
    funFactTemplate: string;
  };
  onSuccess?: () => void;
}

// The form Get All Stats opens to edit a stat, or to create one if there's no key.
export function UpdateStat({ statKey, initialValues, onSuccess }: UpdateStatProps) {
  const { pop } = useNavigation();
  const [isLoading, setIsLoading] = useState(false);
  const isCreating = !statKey;

  async function handleSubmit(values: UpdateStatFormValues) {
    const key = statKey ?? values.statKey.trim();
    if (!key) {
      await showToast({ style: Toast.Style.Failure, title: "Stat key is required" });
      return;
    }

    const text = values.value.trim();
    if (!text) {
      await showToast({ style: Toast.Style.Failure, title: "Value is required" });
      return;
    }

    const value = values.valueType === "text" ? text : Number(text);
    if (typeof value === "number" && !Number.isInteger(value)) {
      await showToast({ style: Toast.Style.Failure, title: "Value must be a whole number" });
      return;
    }

    setIsLoading(true);
    try {
      await apiPut<Stat>(`/private/stats/${key}`, {
        value,
        label: values.label || key,
        public: values.isPublic,
        // Send a blank template only when there's an old one to clear.
        ...(values.funFactTemplate || initialValues?.funFactTemplate
          ? { fun_fact_template: values.funFactTemplate }
          : {}),
      });
      await showToast({ style: Toast.Style.Success, title: isCreating ? "Stat created" : "Stat updated" });
      onSuccess?.();
      pop();
    } finally {
      setIsLoading(false);
    }
  }

  return (
    <Form
      isLoading={isLoading}
      actions={
        <ActionPanel>
          <Action.SubmitForm title={isCreating ? "Create Stat" : "Update Stat"} onSubmit={handleSubmit} />
        </ActionPanel>
      }
    >
      {isCreating && <Form.TextField id="statKey" title="Stat Key" placeholder="e.g. fitness.strava.runs_total" />}
      <Form.Dropdown
        id="valueType"
        title="Value Type"
        defaultValue={typeof initialValues?.value === "string" ? "text" : "number"}
      >
        <Form.Dropdown.Item value="number" title="Number" />
        <Form.Dropdown.Item value="text" title="Text" />
      </Form.Dropdown>
      <Form.TextField
        id="value"
        title="Value"
        placeholder="e.g. 42"
        defaultValue={initialValues ? String(initialValues.value) : ""}
      />
      <Form.TextField
        id="label"
        title="Label"
        placeholder="e.g. Books Read"
        defaultValue={initialValues?.label ?? ""}
      />
      <Form.Checkbox id="isPublic" label="Public" defaultValue={initialValues?.isPublic ?? false} />
      <Form.TextField
        id="funFactTemplate"
        title="Fun Fact Template"
        placeholder="e.g. I've read {value} books!"
        defaultValue={initialValues?.funFactTemplate ?? ""}
      />
    </Form>
  );
}
