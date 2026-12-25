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
};
export type Detail = Row & {
  version: string;
  blocked: boolean;
  hold: boolean;
  reminder: string | null;
  deadline: string | null;
  question: string;
  templates: Record<string, string>;
  messages: { at: string; role: string; text: string }[];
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
  demo: boolean;
  now: string;
  paused: boolean;
  locked: boolean;
  nextDay: string;
  metrics: {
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
export async function api<T>(path: string, body?: unknown): Promise<T> {
  const r = await fetch("/api/desk" + path, {
    method: body ? "POST" : "GET",
    headers: { "Content-Type": "application/json", "X-Desk": "1" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok)
    throw new Error(
      (
        {
          401: "Sign in to open the desk.",
          403: "Access denied. Check your desk token.",
          404: "Shipment unavailable.",
          409: "This conversation changed. Check the latest message before trying again.",
          429: "This practice desk reached its limit. Try again later.",
          422: "Check the information you entered.",
        } as Record<number, string>
      )[r.status] ||
        "Could not verify the result. Refresh before trying again.",
    );
  return r.json();
}
