import Link from "@cloudscape-design/components/link";
import type { OpenMeeting } from "@/lib/meeting-tabs";

export function MeetingLink({ id, name, onOpen }: { id: string; name: string; onOpen: OpenMeeting }) {
  return (
    <Link href="#" onFollow={(e) => { e.preventDefault(); onOpen(id); }}>
      {name || "Untitled meeting"}
    </Link>
  );
}
