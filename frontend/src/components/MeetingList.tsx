import { PAGE_SIZE, type MeetingPage } from "../api";
import { ErrorText } from "./ErrorText";
import { Status } from "./Status";

interface Props {
  meetings: MeetingPage | null;
  error: string | null;
  page: number;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onPageChange: (page: number) => void;
}

const dates = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

export function MeetingList({ meetings, error, page, selectedId, onSelect, onPageChange }: Props) {
  return (
    <section>
      <h2>Meetings</h2>
      <ErrorText message={error} />
      {!meetings && !error && <p className="muted">Loading…</p>}
      {meetings?.items.length === 0 && <p className="muted">No meetings yet.</p>}
      <ul className="meetings">
        {meetings?.items.map((meeting) => (
          <li key={meeting.id}>
            <button aria-current={meeting.id === selectedId} onClick={() => onSelect(meeting.id)}>
              {meeting.title}
              <small>
                {dates.format(new Date(meeting.created_at))} · <Status status={meeting.status} />
              </small>
            </button>
          </li>
        ))}
      </ul>
      {meetings && meetings.total > PAGE_SIZE && (
        <div className="row">
          <button className="plain" disabled={page === 1} onClick={() => onPageChange(page - 1)}>
            Newer
          </button>
          <button
            className="plain"
            disabled={page * PAGE_SIZE >= meetings.total}
            onClick={() => onPageChange(page + 1)}
          >
            Older
          </button>
        </div>
      )}
    </section>
  );
}
