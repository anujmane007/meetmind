import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorMessage, isFinished, type MeetingPage, type StatusUpdate } from "../api";
import { MeetingDetail } from "./MeetingDetail";
import { MeetingList } from "./MeetingList";
import { UploadForm } from "./UploadForm";

const POLL_MS = 3000;

export function Dashboard() {
  const [page, setPage] = useState(1);
  const [meetings, setMeetings] = useState<MeetingPage | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const latestLoad = useRef(0);

  const load = useCallback(async (wanted: number) => {
    const current = ++latestLoad.current;
    try {
      const result = await api.listMeetings(wanted);
      if (current !== latestLoad.current) return; // A newer load has started.
      setMeetings(result);
      setError(null);
    } catch (cause) {
      if (current === latestLoad.current) setError(errorMessage(cause));
    }
  }, []);

  useEffect(() => {
    load(page);
  }, [load, page]);

  const applyStatus = useCallback((update: StatusUpdate) => {
    setMeetings(
      (current) =>
        current && {
          ...current,
          items: current.items.map((m) => (m.id === update.id ? { ...m, ...update } : m)),
        },
    );
  }, []);

  // A string, so that polling only restarts when the set of meetings changes.
  const pending = (meetings?.items ?? [])
    .filter((m) => !isFinished(m.status))
    .map((m) => m.id)
    .join();

  useEffect(() => {
    if (!pending) return;
    const timer = setInterval(() => {
      for (const id of pending.split(",")) {
        // A failed poll is simply repeated by the next one.
        api.getStatus(id).then(applyStatus, () => {});
      }
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [pending, applyStatus]);

  // Changing the page triggers a load; staying on page 1 needs an explicit one.
  async function showNewest() {
    if (page === 1) await load(1);
    else setPage(1);
  }

  const selected = meetings?.items.find((m) => m.id === selectedId);

  return (
    <div className="columns">
      <div>
        <UploadForm
          onUploaded={async (id) => {
            setSelectedId(id);
            await showNewest();
          }}
          onFailed={showNewest}
        />
        <MeetingList
          meetings={meetings}
          error={error}
          page={page}
          selectedId={selectedId}
          onSelect={setSelectedId}
          onPageChange={setPage}
        />
      </div>
      <section className="detail">
        {selected ? (
          <MeetingDetail
            key={selected.id}
            id={selected.id}
            status={selected.status}
            onStatus={applyStatus}
            onDeleted={async () => {
              setSelectedId(null);
              // Step back if this was the last meeting on the page.
              if (page > 1 && meetings?.items.length === 1) setPage(page - 1);
              else await load(page);
            }}
          />
        ) : (
          <p className="muted">Select a meeting to see its results.</p>
        )}
      </section>
    </div>
  );
}
