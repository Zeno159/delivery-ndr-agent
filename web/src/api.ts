export type Row = {
  id: string;
  awb: string;
  reason: string;
  state: string;
  brand: string;
  language: string;
  owner: string | null;
  failed: string;
  write?: string;
  current: boolean;
  eligible: boolean;
  feedback?: {
    stars: number;
    sentiment: string | null;
    issue: string | null;
    source: string | null;
  } | null;
  restart?: boolean;
  action?: string;
};
export type Detail = Row & {
  version: string;
  blocked: boolean;
  hold: boolean;
  timedOut: boolean;
  followup: boolean;
  alias: string | null;
  comment: string | null;
  reminder: string | null;
  deadline: string | null;
  question: string;
  templates: Record<string, string>;
  messages: { at: string; role: string; text: string; route: string }[];
  events: {
    at: string;
    step: string;
    attempt: number;
    revision: number;
    previous: boolean;
  }[];
};
export type Desk = {
  cases: Row[];
  access: "reader" | "operator" | "admin";
  cohorts: {
    failed: string;
    reason: string;
    rescued: boolean;
    responded: boolean;
  }[];
  demo: boolean;
  now: string;
  paused: boolean;
  locked: boolean;
  nextDay: string;
  metrics: {
    retried: number;
    reconciled: number;
    eligible: number;
    contacted: number;
    responded: number;
    resolved: number;
    rescued: number;
    seconds: number | null;
    hour: number;
    recent: number;
    pending: number;
    errors: Record<string, number>;
  };
  health: { tms: string; model: string };
};
export const reasons: Record<string, string> = {
  CUSTOMER_NOT_REACHABLE: "Unreachable",
  ADDRESS_ISSUE: "Address issue",
  FUTURE_DELIVERY_REQUESTED: "New slot",
  COD_NOT_READY: "Cash unavailable",
  CUSTOMER_REFUSED: "Refused",
};
export const languages: Record<string, string> = {
  en: "English",
  hi: "हिंदी",
  ta: "தமிழ்",
  hinglish: "Hinglish",
};
export const states: Record<string, string> = {
  collecting: "Awaiting reply",
  review: "Needs review",
  confirmed: "Confirmed",
  received: "New report",
  pending: "Verifying",
  suppressed: "Opted out",
  awaiting: "Confirm slot",
  closed: "Closed",
  cancelled: "Cancelled",
  rejected: "Rejected",
};
export const title = (r: Row) =>
  r.owner
    ? "With operator"
    : r.state === "awaiting"
      ? "Confirming"
      : states[r.state] || r.state;
export const words = (s: string) =>
  s.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
export const time = (at: string) =>
  new Date(at).toLocaleTimeString("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Asia/Kolkata",
  });
export const date = (at: string) =>
  new Date(at).toLocaleDateString("en-GB", {
    weekday: "short",
    day: "numeric",
    month: "short",
    timeZone: "Asia/Kolkata",
  });
export const rate = (x: number, y: number) =>
  y ? Math.round((100 * x) / y) + "%" : "—";
export function problem(status: number) {
  return (
    (
      {
        400: "Check the information you entered.",
        401: "Sign in to open the desk.",
        403: "Access denied. Check your desk credentials or assigned role.",
        404: "Shipment or endpoint unavailable.",
        405: "This action is unavailable.",
        408: "The request timed out. Verify the timeline before retrying.",
        409: "This conversation changed. Check the latest message before trying again.",
        410: "This session has expired.",
        413: "Message too long.",
        415: "Unsupported message format.",
        422: "Check the information you entered.",
        429: "Request limit reached. Wait before trying again.",
        500: "Server error. Check the timeline before retrying.",
        502: "The upstream service could not respond.",
        503: "Service temporarily unavailable.",
        504: "Upstream timeout. Check the timeline before retrying.",
      } as Record<number, string>
    )[status] ||
    (status >= 500
      ? "Service error. Check the timeline before retrying."
      : status >= 400
        ? "Request rejected."
        : "Unexpected redirect. Check the server address.")
  );
}

export async function api<T>(path: string, body?: unknown): Promise<T> {
  let r: Response;
  try {
    r = await fetch("/api/desk" + path, {
      method: body ? "POST" : "GET",
      headers: { "Content-Type": "application/json", "X-Desk": "1" },
      body: body ? JSON.stringify(body) : undefined,
      redirect: "manual",
      signal: AbortSignal.timeout(60000),
    });
  } catch {
    throw new Error(
      "Connection interrupted. Check the timeline before sending again.",
    );
  }
  if (r.type === "opaqueredirect")
    throw new Error("Unexpected redirect. Check the server address.");
  if (!r.ok) {
    const wait = r.headers.get("retry-after");
    throw new Error(
      problem(r.status) +
        " (" +
        r.status +
        ")" +
        (wait && /^\d+$/.test(wait) ? " Retry after " + wait + "s." : ""),
    );
  }
  if (r.status === 204 || r.status === 205) return {} as T;
  if (!r.headers.get("content-type")?.includes("application/json"))
    throw new Error("Unexpected server response. Check the timeline.");
  return r.json();
}
