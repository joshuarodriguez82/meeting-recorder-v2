import { useEffect, useRef } from "react";
import type { RecordingStatus } from "@/lib/api";
import { captureAnnouncement, capturesRecovered } from "@/lib/capture-warning";
import { nativeNotify } from "@/lib/native-notify";
import { toast } from "@/lib/notify";

/**
 * Says, once each, what someone in a call has to know about its
 * recording: that one started by itself, that one was skipped and why,
 * and that one is losing audio.
 *
 * Belongs in the shell, which is on every screen. A banner on the Record
 * screen alone goes unseen for a whole meeting when the recording started
 * by itself (field report 2026-09-15).
 */
export function useRecordingNotices(
  status: RecordingStatus | null, onOpenRecord: () => void,
): void {
  const autoSession = useRef<string | null>(null);
  const skipReason = useRef<string | null>(null);
  // One entry per recording and problem: see lib/capture-warning.
  const announced = useRef<Set<string>>(new Set());

  useEffect(() => {
    if (!status) return;

    if (status.is_recording && status.auto_record_subject && status.session_id
        && autoSession.current !== status.session_id) {
      autoSession.current = status.session_id;
      toast.message("Auto-recording started", { description: status.auto_record_subject });
      void nativeNotify("Auto-recording started", status.auto_record_subject);
    }

    for (const over of capturesRecovered(status, announced.current)) {
      announced.current.delete(over.key);
      // The same id, so it takes the place of the warning.
      toast.success(over.title, { id: over.key, duration: 10_000 });
    }

    const capture = captureAnnouncement(status, announced.current);
    if (capture) {
      announced.current.add(capture.key);
      toast.error(capture.title, {
        id: capture.key,
        description: capture.body,
        duration: Infinity,
        action: { label: "Open Record", onClick: onOpenRecord },
      });
      void nativeNotify(capture.title, capture.body);
    }

    // The backend clears it after one read.
    if (status.auto_record_skip_reason
        && status.auto_record_skip_reason !== skipReason.current) {
      skipReason.current = status.auto_record_skip_reason;
      toast.warning(status.auto_record_skip_reason);
      void nativeNotify("Auto-record skipped", status.auto_record_skip_reason);
    }
  }, [status, onOpenRecord]);
}
