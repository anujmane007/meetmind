import { useEffect, useState } from "react";
import { api, errorMessage, type Meeting, type MeetingStatus, type StatusUpdate } from "../api";
import { useAction } from "../useAction";
import { ActionItems } from "./ActionItems";
import { ErrorText } from "./ErrorText";
import { Status } from "./Status";

interface Props {
  id: string;
  status: MeetingStatus;
  onStatus: (update: StatusUpdate) => void;
  onDeleted: () => Promise<void>;
}

export function MeetingDetail({ id, status, onStatus, onDeleted }: Props) {
  const [meeting, setMeeting] = useState<Meeting | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const { busy, error, run } = useAction();

  // Each status change can bring new results, so load again.
  useEffect(() => {
    let current = true;
    api.getMeeting(id).then(
      (loaded) => {
        if (!current) return;
        setMeeting(loaded);
        setLoadError(null);
      },
      (cause) => {
        if (current) setLoadError(errorMessage(cause));
      },
    );
    return () => {
      current = false;
    };
  }, [id, status]);

  function remove(title: string) {
    if (!confirm(`Delete "${title}" and its results?`)) return;
    run(async () => {
      await api.deleteMeeting(id);
      await onDeleted();
    });
  }

  const problem = error ?? loadError;
  if (!meeting) {
    return problem ? <ErrorText message={problem} /> : <p className="muted">Loading…</p>;
  }
  return (
    <>
      <ErrorText message={problem} />
      <div className="title">
        <div>
          <h2>{meeting.title}</h2>
          <Status status={status} />
        </div>
        <div className="row">
          {status === "failed" && (
            <button disabled={busy} onClick={() => run(async () => onStatus(await api.retry(id)))}>
              Retry
            </button>
          )}
          <button className="danger" disabled={busy} onClick={() => remove(meeting.title)}>
            Delete
          </button>
        </div>
      </div>
      {status === "failed" && <ErrorText message={meeting.error_message} />}

      {meeting.summary && (
        <>
          <h3>Summary</h3>
          <p>{meeting.summary}</p>
        </>
      )}
      {meeting.key_decisions && (
        <>
          <h3>Key decisions</h3>
          {meeting.key_decisions.length === 0 && (
            <p className="muted">No decisions were recorded.</p>
          )}
          <ul>
            {meeting.key_decisions.map((decision, index) => (
              <li key={index}>{decision}</li>
            ))}
          </ul>
        </>
      )}
      {meeting.status === "completed" && (
        <>
          <h3>Action items</h3>
          <ActionItems
            items={meeting.action_items}
            onChange={(changed) =>
              setMeeting({
                ...meeting,
                action_items: meeting.action_items.map((item) =>
                  item.id === changed.id ? changed : item,
                ),
              })
            }
          />
        </>
      )}
      {meeting.transcript && (
        <>
          <h3>Transcript</h3>
          <pre>{meeting.transcript}</pre>
        </>
      )}
    </>
  );
}
