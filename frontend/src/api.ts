export type MeetingStatus =
  | "uploaded"
  | "transcribing"
  | "summarizing"
  | "extracting"
  | "notifying"
  | "completed"
  | "failed";

export interface StatusUpdate {
  id: string;
  status: MeetingStatus;
  error_message: string | null;
}

export interface MeetingListItem extends StatusUpdate {
  title: string;
  created_at: string;
}

export interface ActionItem {
  id: string;
  task: string;
  owner: string | null;
  deadline: string | null;
  priority: "high" | "medium" | "low";
  status: "open" | "done";
}

export interface Meeting extends MeetingListItem {
  transcript: string | null;
  summary: string | null;
  key_decisions: string[] | null;
  action_items: ActionItem[];
}

export interface MeetingPage {
  items: MeetingListItem[];
  total: number;
}

export const PAGE_SIZE = 20;
const TOKEN_KEY = "token";

export const isFinished = (status: MeetingStatus) => status === "completed" || status === "failed";

export const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Something went wrong";

export const isLoggedIn = () => sessionStorage.getItem(TOKEN_KEY) !== null;
export const clearToken = () => sessionStorage.removeItem(TOKEN_KEY);

let onSessionExpired = () => {};
export const setSessionExpiredHandler = (handler: () => void) => {
  onSessionExpired = handler;
};

async function request<T>(path: string, method = "GET", body?: FormData | object): Promise<T> {
  const headers: Record<string, string> = {};
  const token = sessionStorage.getItem(TOKEN_KEY);
  if (token) headers.Authorization = `Bearer ${token}`;
  const isForm = body instanceof FormData;
  if (body && !isForm) headers["Content-Type"] = "application/json";

  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers,
      body: isForm ? body : body && JSON.stringify(body),
    });
  } catch {
    throw new Error("Could not reach the server. Check that it is running.");
  }
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 401 && token) onSessionExpired();
    // Without a JSON body, the error comes from nginx: the API did not answer.
    const fallback =
      response.status >= 502
        ? "The server is unavailable. Try again in a moment."
        : `The server returned an error (${response.status})`;
    throw new Error(data?.error?.message ?? fallback);
  }
  return data as T;
}

export const api = {
  register: (email: string, password: string) =>
    request("/auth/register", "POST", { email, password }),
  async login(email: string, password: string) {
    const result = await request<{ access_token: string }>("/auth/login", "POST", {
      email,
      password,
    });
    sessionStorage.setItem(TOKEN_KEY, result.access_token);
  },
  listMeetings: (page: number) =>
    request<MeetingPage>(`/meetings?page=${page}&size=${PAGE_SIZE}`),
  getMeeting: (id: string) => request<Meeting>(`/meetings/${id}`),
  getStatus: (id: string) => request<StatusUpdate>(`/meetings/${id}/status`),
  upload: (form: FormData) => request<StatusUpdate>("/meetings", "POST", form),
  retry: (id: string) => request<StatusUpdate>(`/meetings/${id}/retry`, "POST"),
  deleteMeeting: (id: string) => request<void>(`/meetings/${id}`, "DELETE"),
  setItemStatus: (id: string, status: ActionItem["status"]) =>
    request<ActionItem>(`/action-items/${id}`, "PATCH", { status }),
};
