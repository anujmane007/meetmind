import type { FormEvent } from "react";
import { api, type StatusUpdate } from "../api";
import { useAction } from "../useAction";
import { ErrorText } from "./ErrorText";

interface Props {
  onUploaded: (id: string) => Promise<void>;
  /** A meeting can be saved even though queueing it failed, so refresh the list. */
  onFailed: () => Promise<void>;
}

export function UploadForm({ onUploaded, onFailed }: Props) {
  const { busy, error, run } = useAction();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    run(async () => {
      let created: StatusUpdate;
      try {
        created = await api.upload(new FormData(form));
      } catch (cause) {
        await onFailed();
        throw cause;
      }
      form.reset();
      await onUploaded(created.id);
    });
  }

  return (
    <section>
      <h2>Upload a recording</h2>
      <form onSubmit={submit}>
        <label>
          Audio file
          <input name="file" type="file" accept=".mp3,.wav,.m4a,.ogg,.webm,.flac" required />
        </label>
        <label>
          Title
          <input name="title" maxLength={200} required />
        </label>
        <label>
          Email results to (optional, comma-separated)
          <input name="notify_emails" />
        </label>
        <ErrorText message={error} />
        <button disabled={busy}>{busy ? "Uploading…" : "Upload"}</button>
      </form>
    </section>
  );
}
