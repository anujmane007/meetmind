import { isFinished, type MeetingStatus } from "../api";

const LABELS: Record<MeetingStatus, string> = {
  uploaded: "Waiting to start",
  transcribing: "Transcribing",
  summarizing: "Summarizing",
  extracting: "Finding action items",
  notifying: "Sending results",
  completed: "Completed",
  failed: "Failed",
};

export function Status({ status }: { status: MeetingStatus }) {
  return (
    <span className={`status ${status}`}>
      {LABELS[status]}
      {!isFinished(status) && "…"}
    </span>
  );
}
