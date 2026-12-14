import { api, type ActionItem } from "../api";
import { useAction } from "../useAction";
import { ErrorText } from "./ErrorText";

interface Props {
  items: ActionItem[];
  onChange: (item: ActionItem) => void;
}

export function ActionItems({ items, onChange }: Props) {
  const { busy, error, run } = useAction();
  if (items.length === 0) return <p className="muted">No action items were recorded.</p>;

  return (
    <>
      <ErrorText message={error} />
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th>Done</th>
              <th>Task</th>
              <th>Owner</th>
              <th>Deadline</th>
              <th>Priority</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.id} className={item.status}>
                <td>
                  <input
                    type="checkbox"
                    aria-label={`Done: ${item.task}`}
                    checked={item.status === "done"}
                    disabled={busy}
                    onChange={(event) => {
                      const status = event.target.checked ? "done" : "open";
                      run(async () => onChange(await api.setItemStatus(item.id, status)));
                    }}
                  />
                </td>
                <td>{item.task}</td>
                <td>{item.owner ?? "Unassigned"}</td>
                <td>{item.deadline ?? "None"}</td>
                <td>{item.priority}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
