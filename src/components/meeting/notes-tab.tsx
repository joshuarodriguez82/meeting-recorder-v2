import Button from "@cloudscape-design/components/button";
import FormField from "@cloudscape-design/components/form-field";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Textarea from "@cloudscape-design/components/textarea";
import type { MeetingFormState } from "./use-meeting-form";

export function NotesTab({ form }: { form: MeetingFormState }) {
  const { notes } = form.values;
  return (
    <SpaceBetween size="s">
      <FormField
        label="Your notes"
        description="What the transcript does not have: context, reminders, promises made off the call. The AI reads them when it writes the summary, action items, decisions and requirements, so run those again after a change."
        constraintText={`${notes.length.toLocaleString()} characters`}
        stretch
      >
        <Textarea
          value={notes}
          onChange={({ detail }) => form.set({ notes: detail.value })}
          placeholder="Jane mentioned after the call that legal needs the statement of work by Friday."
          rows={16}
        />
      </FormField>
      <Button
        variant="primary"
        loading={form.saving}
        disabled={!form.unsaved}
        onClick={() => void form.save()}
      >
        Save
      </Button>
    </SpaceBetween>
  );
}
