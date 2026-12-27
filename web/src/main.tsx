import { useState, useRef, useEffect } from "react";
import { createRoot } from "react-dom/client";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import {
  ArrowLeft,
  ArrowUpRight,
  Activity,
  ChartNoAxesColumn,
  Inbox,
  Pause,
  Play,
  Search,
  SlidersHorizontal,
  MessagesSquare,
  UserRoundCheck,
  Clock3,
  CheckCheck,
  SendHorizontal,
  Globe2,
  ChevronDown,
  X,
  Headphones,
  RefreshCw,
  PackageCheck,
  MessageCircle,
  Package,
  Timer,
  CheckCircle2,
  LockKeyhole,
  LogOut,
} from "lucide-react";
import {
  api,
  time,
  date,
  rate,
  reasons,
  languages,
  title,
  words,
  type Row,
  type Detail,
  type Desk,
} from "./api";
import "@fontsource-variable/manrope";
import "@fontsource/ibm-plex-sans/latin-400.css";
import "@fontsource/ibm-plex-sans/latin-500.css";
import "@fontsource/ibm-plex-sans/latin-600.css";
import "@fontsource/noto-sans-devanagari/devanagari-400.css";
import "@fontsource/noto-sans-tamil/tamil-400.css";
import "./style.css";

const client = new QueryClient({
  defaultOptions: { queries: { retry: false, refetchInterval: 5000 } },
});
const chat = location.pathname === "/chat";
const initial = new URLSearchParams(location.search).get("case") || "";
const Logo = () => (
  <strong className="logo">
    <i />
    Dellivery
  </strong>
);
const badge = (r: Row) => (
  <span className={"badge " + (r.owner ? "owned" : r.state)}>{title(r)}</span>
);
import { FeedbackPanel, Outcomes } from "./insights";
import { Rating, Delivery, Address, phrases } from "./support";
import { Star, Truck } from "lucide-react";
const tabNames = ["Queue", "Outcomes", "Feedback", "Health"];
const tabs = [Inbox, ChartNoAxesColumn, Star, Activity];
type Act = (path: string, body: object, ask?: string) => Promise<boolean>;

function Login({
  cancel,
  entra,
}: {
  cancel?: () => void;
  entra?: boolean;
}) {
  const [error, setError] = useState("");
  if (entra)
    return (
      <div className="login">
        <form onSubmit={(e) => e.preventDefault()}>
          <h2>Operator sign-in</h2>
          <p>Use your organization Microsoft account to access the desk.</p>
          <a
            className="button primary"
            href="/.auth/login/aad?post_login_redirect_uri=%2Fops"
          >
            Sign in with Microsoft
          </a>
          {cancel && (
            <button type="button" onClick={cancel}>
              Cancel
            </button>
          )}
        </form>
      </div>
    );
  return (
    <div className="login">
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          try {
            await api("/session", {
              token: new FormData(e.currentTarget).get("token"),
            });
            location.assign("/ops");
          } catch {
            setError("Check your operator access token.");
          }
        }}
      >
        <h2>Sandbox desk</h2>
        <p>Use your configured operator token.</p>
        <input
          required
          name="token"
          aria-label="Operator token"
          placeholder="Operator token"
          type="password"
          autoComplete="off"
        />
        {error && <p role="alert">{error}</p>}
        <button className="primary">Sign in</button>
        {cancel && (
          <button type="button" onClick={cancel}>
            Cancel
          </button>
        )}
      </form>
    </div>
  );
}
function App() {
  const [tab, setTab] = useState(0),
    [id, setId] = useState(initial),
    [show, setShow] = useState(!!initial),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [login, setLogin] = useState(false);
  const [query, setQuery] = useState(""),
    [filters, setFilters] = useState<Record<string, string>>({}),
    [more, setMore] = useState(false);
  const authMode = useQuery({
    queryKey: ["auth-mode"],
    queryFn: () => api<{ mode: string }>("/auth-mode"),
    staleTime: Infinity,
    refetchInterval: false,
  });
  const entraMode = authMode.data?.mode === "entra";
  const session = useQuery({
    queryKey: ["session"],
    queryFn: () => api("/session", {}),
    staleTime: Infinity,
    refetchInterval: false,
    enabled: authMode.isSuccess,
  });
  const desk = useQuery({
    queryKey: ["desk"],
    queryFn: () => api<Desk>(""),
    enabled: session.isSuccess,
    refetchInterval: chat ? 20000 : 5000,
  });
  const d = desk.data;
  const rows = (d?.cases || [])
    .slice()
    .sort(
      (a, b) =>
        Number(["confirmed", "closed", "suppressed"].includes(a.state)) -
          Number(["confirmed", "closed", "suppressed"].includes(b.state)) ||
        a.failed.localeCompare(b.failed),
    );
  const fields: Record<string, (r: Row) => string> = {
    brands: (r) => r.brand,
    languages: (r) => languages[r.language],
    statuses: title,
    reasons: (r) => reasons[r.reason] || r.reason,
    owners: (r) => r.owner || "Unassigned",
    ratings: (r) => (r.feedback ? r.feedback.stars + " stars" : "Unrated"),
    "write states": (r) => r.write || "No write",
  };
  const visible = chat
    ? rows
    : rows.filter(
        (r) =>
          [r.awb, r.brand]
            .join(" ")
            .toLowerCase()
            .includes(query.trim().toLowerCase()) &&
          Object.entries(filters).every(([k, v]) => !v || fields[k](r) === v),
      );
  const selected =
    visible.find((r) => r.id === id) ||
    (chat ? visible.find((r) => r.current) : visible[0]);
  const cid = selected?.id;
  useEffect(() => {
    if (cid && cid !== id && !busy) setId(cid);
  }, [cid, id, busy]);
  const path = "/cases/" + cid;
  const detail = useQuery({
    queryKey: ["case", cid],
    queryFn: () => api<Detail>(path),
    enabled: !!cid && tab === 0,
    refetchInterval: (q) =>
      chat && q.state.data?.state === "pending" ? 1500 : 5000,
  });
  const c = detail.data;
  const stale = desk.isError || detail.isError;
  const act: Act = async (suffix, body, ask) => {
    if (busy || stale || (ask && !confirm(ask))) return false;
    setBusy(true);
    setError("");
    try {
      const result = await api<{ id?: string; checked?: number }>(suffix, body);
      if (result.id) {
        setQuery("");
        setFilters({});
        setId(result.id);
        setShow(true);
        setTab(0);
      }
      if (result.checked !== undefined)
        setError(
          "Checked " +
            result.checked +
            " due writes. See the updated queue for results.",
        );
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    } finally {
      if (suffix === "/open") await desk.refetch();
      else {
        // Give the conversation priority over aggregate metrics on a small DB pool.
        if (cid && tab === 0) await detail.refetch();
        if (!chat || !suffix.endsWith("/messages")) void desk.refetch();
      }
      setBusy(false);
    }
  };
  const selectCase = (next: string) => {
    setId(next);
    setShow(true);
    setError("");
    history.replaceState(null, "", location.pathname + "?case=" + next);
  };
  if (login || session.error?.message.startsWith("Sign in"))
    return (
      <Login
        entra={entraMode}
        cancel={login ? () => setLogin(false) : undefined}
      />
    );
  if (!d)
    return (
      <div className="login">
        {authMode.isError || session.isError || desk.isError ? (
          <button onClick={() => location.reload()}>
            {authMode.error?.message ||
              session.error?.message ||
              desk.error?.message}{" "}
            · Reload
          </button>
        ) : (
          "Opening the rescue desk…"
        )}
      </div>
    );
  const notice = (stale || error) && (
    <div className="notice" role="alert">
      {stale ? (desk.error || detail.error)?.message : error}
      <button
        onClick={() => (stale ? location.reload() : setError(""))}
        aria-label={stale ? "Reload" : "Dismiss"}
      >
        {stale ? <RefreshCw /> : <X />}
      </button>
    </div>
  );
  const disabled = busy || stale;
  if (chat)
    return (
      <div className="chatPage">
        <div className="phone">
          <div className="bar">
            <a href={"/ops?case=" + (cid || "")}>
              <ArrowLeft />
              Queue
            </a>
            <span>
              {d.demo ? "Demo · Simulated TMS" : "Sandbox · Writes enabled"}
            </span>
          </div>
          {notice}
          {c ? (
            <Customer
              key={cid}
              {...{
                d,
                c,
                disabled: disabled || d.access === "reader",
                act,
                selectCase,
              }}
            />
          ) : (
            <p>
              {cid
                ? "Opening conversation…"
                : "Open a shipment in the queue first."}
            </p>
          )}
        </div>
      </div>
    );
  const m = d.metrics;
  return (
    <>
      <header>
        <div className="max">
          <div className="brand">
            <Logo />
            <span>Rescue operations</span>
          </div>
          <nav>
            {tabs.map((Icon, i) => (
              <button
                key={i}
                className={tab === i ? "on" : ""}
                onClick={() => {
                  setTab(i);
                  setShow(false);
                }}
              >
                <Icon />
                {tabNames[i]}
              </button>
            ))}
          </nav>
          <button
            className="access"
            title={
              d.demo
                ? entraMode
                  ? "Open Microsoft sign-in"
                  : "Open sandbox sign-in"
                : "Sign out"
            }
            onClick={() =>
              d.demo
                ? setLogin(true)
                : confirm("Sign out of this desk?") &&
                  api("/logout", {}).then(() =>
                    location.assign(
                      entraMode
                        ? "/.auth/logout?post_logout_redirect_uri=%2F"
                        : "/",
                    ),
                  )
            }
          >
            {d.demo ? <LockKeyhole /> : <LogOut />}
            {d.demo
              ? entraMode
                ? "Operator sign-in"
                : "Sandbox sign-in"
              : "Sign out"}
          </button>
        </div>
      </header>
      <main className={"max " + (show && c && tab === 0 ? "focused" : "")}>
        {notice}
        <div className="heading">
          <div>
            <h1>
              {
                [
                  "Rescue queue",
                  "Outcomes",
                  "Customer feedback",
                  "System health",
                ][tab]
              }
            </h1>
            <div className="sub">
              <span className={stale || d.paused ? "dot warn" : "dot"} />
              {stale
                ? "Disconnected"
                : d.paused
                  ? "Outbound paused"
                  : "Live"} ·{" "}
              {d.demo ? "Sample shipments · Simulated TMS" : "Sandbox TMS"} ·{" "}
              {time(d.now)} IST
            </div>
          </div>
          <div className="actions">
            {d.access === "admin" && (
              <button
                disabled={disabled || d.locked}
                onClick={() =>
                  act(
                    "/pause",
                    { paused: !d.paused },
                    d.paused
                      ? "Resume outbound messaging for this desk?"
                      : "Pause outbound messaging for this desk? STOP will still work.",
                  )
                }
              >
                {d.paused ? <Play /> : <Pause />}
                {d.paused ? "Resume outbound" : "Pause outbound"}
              </button>
            )}
            {cid && (
              <a className="button primary" href={"/chat?case=" + cid}>
                Customer chat <ArrowUpRight />
              </a>
            )}
          </div>
        </div>
        {tab === 0 ? (
          <>
            <div className="stats">
              {(
                [
                  ["Eligible", m.eligible, Package],
                  ["Contacted", m.contacted, MessageCircle],
                  ["Resolved", m.resolved, CheckCircle2],
                  ["Rescued", rate(m.rescued, m.eligible), PackageCheck],
                  [
                    "Median resolution",
                    m.seconds == null
                      ? "—"
                      : Math.round(m.seconds / 60) + " min",
                    Timer,
                  ],
                ] as const
              ).map(([label, value, Icon], i) => (
                <div key={i}>
                  <span>
                    <Icon />
                    {label as string}
                  </span>
                  <strong>{value as string}</strong>
                  <small>
                    {
                      [
                        d.cases.filter((r) => r.state === "review" && !r.owner)
                          .length + " need review",
                        m.responded + " replied",
                        m.pending + " pending writes",
                        m.rescued + " of " + m.eligible + " accepted",
                        "Failure to confirmation",
                      ][i]
                    }
                  </small>
                </div>
              ))}
            </div>
            {!d.demo && d.access !== "reader" && (
              <form
                className="open"
                onSubmit={(e) => {
                  e.preventDefault();
                  act("/open", {
                    awb: new FormData(e.currentTarget).get("awb"),
                  });
                }}
              >
                <input
                  aria-label="Sandbox AWB"
                  placeholder="Sandbox AWB"
                  name="awb"
                  required
                />
                <button className="primary" disabled={disabled || d.paused}>
                  {busy ? "Checking…" : "Open shipment"}
                </button>
                <small>
                  Enter the AWB printed by the sandbox setup command.
                </small>
              </form>
            )}
            <div className="filters">
              <label className="search">
                <Search />
                <input
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search shipment or brand"
                  aria-label="Search shipments"
                />
              </label>
              {Object.entries(fields).map(
                ([label, get], i) =>
                  (i < 3 || more || filters[label]) && (
                    <label key={label} className="dropdown">
                      <select
                        aria-label={"Filter " + label}
                        value={filters[label] || ""}
                        onChange={(e) =>
                          setFilters({ ...filters, [label]: e.target.value })
                        }
                      >
                        <option value="">All {label}</option>
                        {Array.from(new Set(rows.map(get))).map((v) => (
                          <option key={v}>{v}</option>
                        ))}
                      </select>
                      <ChevronDown />
                    </label>
                  ),
              )}
              <button
                className={more ? "tint" : ""}
                onClick={() => setMore(!more)}
                aria-expanded={more}
              >
                <SlidersHorizontal />
                {more ? "Less" : "More filters"}
              </button>
              {(query || Object.values(filters).some(Boolean)) && (
                <button
                  onClick={() => {
                    setQuery("");
                    setFilters({});
                  }}
                >
                  Clear
                </button>
              )}
            </div>
            <div className="split">
              <section className="queue">
                <div className="columns">
                  <span>Shipment · {visible.length}</span>
                  <span>Reason</span>
                  <span>Status</span>
                  <span>Age</span>
                </div>
                <div className="list">
                  {visible.map((r) => (
                    <button
                      key={r.id}
                      aria-pressed={r.id === cid}
                      onClick={() => selectCase(r.id)}
                    >
                      <span>
                        <b>{r.awb}</b>
                        <small>
                          {r.brand}
                          {r.feedback ? " · " + r.feedback.stars + " ★" : ""}
                        </small>
                      </span>
                      <span>{reasons[r.reason] || r.reason}</span>
                      <span>
                        {r.restart ? (
                          <span className="badge review">Restart request</span>
                        ) : (
                          badge(r)
                        )}
                      </span>
                      <span>{age(d.now, r.failed)}</span>
                    </button>
                  ))}
                  {!visible.length && <p>No matching shipments</p>}
                </div>
              </section>
              {c ? (
                <CasePane
                  key={c.id}
                  {...{ c, d, act, disabled: disabled || d.access === "reader" }}
                  back={() => setShow(false)}
                />
              ) : (
                <p>
                  {cid
                    ? "Opening case…"
                    : "Select a shipment to view its history."}
                </p>
              )}
            </div>
          </>
        ) : (
          <Report {...{ tab, d, act, disabled }} />
        )}
      </main>
    </>
  );
}
function age(now: string, then: string) {
  const m = Math.max(
    0,
    Math.floor((Date.parse(now) - Date.parse(then)) / 60000),
  );
  return m >= 1440
    ? Math.floor(m / 1440) + "d"
    : m >= 60
      ? Math.floor(m / 60) + "h"
      : m + "m";
}

type Props = { c: Detail; d: Desk; act: Act; disabled: boolean };
function routeLabel(route: string) {
  const labels: Record<string, string> = {
    small: "Groq small",
    large: "Groq large",
    gemini: "Gemini",
    local: "Rules",
    sample: "Sample",
    fallback: "Menu fallback",
  };
  return route
    .split("+")
    .map((code) => labels[code] || "Rules")
    .join(" → ");
}
function Thread({
  c,
  customer = false,
  pending,
}: {
  c: Detail;
  customer?: boolean;
  pending?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [c.messages.length, pending]);
  return (
    <div className="thread" ref={ref} role="log">
      {c.messages.map((m, i) => {
        const own = (m.role === "customer") === customer;
        return (
          <div key={i}>
            {(!i || date(c.messages[i - 1].at) !== date(m.at)) && (
              <div className="date">{date(m.at)}</div>
            )}
            <div className={own ? "msg mine" : "msg"}>
              <span>
                {m.role === "customer"
                  ? customer
                    ? "You"
                    : "Customer"
                  : m.role === "operator"
                    ? "Operator"
                    : customer
                      ? "Dellivery"
                      : "Rescue agent"}{" "}
                · {time(m.at)} {own && <CheckCheck />}
                {!customer && m.role === "agent" && (
                  <span> · {routeLabel(m.route)}</span>
                )}
              </span>
              <div>{m.text}</div>
            </div>
          </div>
        );
      })}
      {pending && (
        <div className="msg mine" role="status">
          <span>Sending · Checking request…</span>
          <div>{pending}</div>
        </div>
      )}
      {!c.messages.length && (
        <p>
          {c.state === "received"
            ? "This report was imported. Open the shipment to check eligibility and begin the chat."
            : "No messages yet."}
        </p>
      )}
    </div>
  );
}
function CasePane({ c, d, act, disabled, back }: Props & { back: () => void }) {
  const [history, setHistory] = useState("chat"),
    [reply, setReply] = useState("menu"),
    [reason, setReason] = useState("no_reply");
  const control = (action: string, ask?: string) =>
    act(
      "/cases/" + c.id + "/control",
      { version: c.version, action, template: reply, reason },
      ask,
    );
  const canClaim =
    !c.blocked &&
    c.current &&
    !c.owner &&
    [
      "review",
      "awaiting",
      "collecting",
      "pending",
      "confirmed",
      "cancelled",
      "rejected",
    ].includes(c.state);
  const mine = c.owner === "you" && !c.blocked;
  return (
    <section className="case">
      <div className="caseHead">
        <div>
          <button className="back" onClick={back}>
            <ArrowLeft />
            Queue
          </button>
          <h2>{c.awb}</h2>
          <span>
            {c.brand} · {languages[c.language]} ·{" "}
            {c.owner === "you"
              ? "You · " + c.alias
              : c.owner
                ? "Assigned"
                : "Unassigned"}
          </span>
        </div>
        {c.state === "received" && !d.demo && !c.blocked ? (
          <button
            className="primary"
            disabled={disabled || d.paused}
            onClick={() => act("/open", { awb: c.awb })}
          >
            Open shipment
          </button>
        ) : canClaim ? (
          <button
            className="primary"
            disabled={disabled}
            onClick={() => control("claim")}
          >
            <UserRoundCheck />
            Take over
          </button>
        ) : c.owner === "other" && !c.blocked && !d.demo ? (
          <button
            disabled={disabled}
            onClick={() =>
              control(
                "transfer",
                "Transfer ownership from another operator to this desk?",
              )
            }
          >
            Transfer to me
          </button>
        ) : mine && c.hold ? (
          <button disabled={disabled} onClick={() => control("handoff")}>
            Unassign
          </button>
        ) : mine ? (
          <button
            disabled={disabled || d.paused}
            onClick={() =>
              control("release", "Resume automation and send a fresh question?")
            }
          >
            Resume bot
          </button>
        ) : (
          badge(c)
        )}
      </div>
      <div className="sectionTabs">
        <button
          className={history === "chat" ? "chosen" : ""}
          onClick={() => setHistory("chat")}
        >
          <MessagesSquare />
          Conversation
        </button>
        <button
          className={history === "log" ? "chosen" : ""}
          onClick={() => setHistory("log")}
        >
          <Clock3 />
          Timeline
        </button>
        <button
          className={history === "delivery" ? "chosen" : ""}
          onClick={() => setHistory("delivery")}
        >
          <Truck />
          Delivery
        </button>
      </div>
      {c.question === "address_review" && (
        <div className="flag">
          Address change requested · Review the courier record before any
          change.
        </div>
      )}
      {c.restart && (
        <div className="flag">
          Restart requested · Outbound remains blocked pending consent review.
        </div>
      )}
      {c.feedback && (
        <details className="flag">
          <summary>
            {c.feedback.stars} / 5 ·{" "}
            {c.feedback.sentiment || "Analysis pending"} · View feedback
          </summary>
          {c.comment || "No comment"}
        </details>
      )}
      {history === "delivery" ? (
        <Delivery id={c.id} />
      ) : history === "log" ? (
        <ol className="timeline">
          {c.events.map((e, i) => (
            <li key={i}>
              <time>{time(e.at)}</time>
              <span>
                {words(e.step)}
                {e.previous ? " · Earlier report" : ""}
              </span>
              <small>
                {e.attempt ? "Try " + e.attempt : "Rev " + e.revision}
              </small>
            </li>
          ))}
        </ol>
      ) : (
        <Thread c={c} />
      )}
      {mine && c.hold && !c.followup ? (
        <div className="foot">
          Write history protected · Check the timeline. No further changes
          allowed.
        </div>
      ) : mine ? (
        <div className="manual">
          <select
            aria-label="Approved response"
            value={reply}
            onChange={(e) => setReply(e.target.value)}
          >
            {Object.entries(c.templates).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
          <div className="manualOptions">
            <button disabled={disabled} onClick={() => control("handoff")}>
              Unassign
            </button>
            <select
              aria-label="Closure reason"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            >
              <option value="no_reply">No reply</option>
              <option value="duplicate">Duplicate case</option>
              <option value="disputed">Disputed</option>
              <option value="other">Other</option>
            </select>
            <button
              disabled={disabled}
              onClick={() =>
                control("close", "Close without changing this shipment?")
              }
            >
              Close case
            </button>
            <button
              className="primary"
              disabled={disabled || d.paused}
              onClick={() => control("send")}
            >
              <SendHorizontal />
              Send reply
            </button>
          </div>
        </div>
      ) : (
        <div className="foot">
          <span>
            {c.blocked
              ? "Customer opted out"
              : c.reminder
                ? "Reminder at " + time(c.reminder) + " IST"
                : c.deadline
                  ? "Review at " + time(c.deadline) + " IST"
                  : title(c)}
          </span>
          {c.current && (
            <a href={"/chat?case=" + c.id}>
              View as customer <ArrowUpRight />
            </a>
          )}
        </div>
      )}
    </section>
  );
}
const strings: Record<string, string[]> = {
  en: [
    "Yes, confirm",
    "Change",
    "Type a message",
    "Get help",
    "Messages stopped",
    "morning",
    "evening",
    "Prepaid",
    "Return",
    "Stop messages",
  ],
  hi: [
    "हाँ",
    "नहीं",
    "संदेश लिखें",
    "सहायता",
    "संदेश बंद हैं",
    "सुबह",
    "शाम",
    "ऑनलाइन",
    "वापस",
    "संदेश बंद करें",
  ],
  ta: [
    "ஆம்",
    "இல்லை",
    "செய்தி எழுதுங்கள்",
    "உதவி",
    "செய்திகள் நிறுத்தப்பட்டன",
    "காலை",
    "மாலை",
    "ஆன்லைன்",
    "திருப்பி அனுப்பு",
    "செய்திகளை நிறுத்து",
  ],
  hinglish: [
    "Haan",
    "Badlein",
    "Message likhein",
    "Madad",
    "Messages band hain",
    "subah",
    "shaam",
    "Prepaid",
    "Wapas",
    "Messages band karein",
  ],
};
function Customer({
  d,
  c,
  act,
  disabled,
  selectCase,
}: Props & { selectCase: (id: string) => void }) {
  const [draft, setDraft] = useState(""),
    [sending, setSending] = useState(false);
  const [inflight, setInflight] = useState<{
    text: string;
    count: number;
  } | null>(null);
  const lang = phrases(c);
  const composed = useRef({ version: c.version, id: crypto.randomUUID() });
  const t = strings[c.language] || strings.en;
  const send = async (value: string, typed = false) => {
    if (!value.trim() || disabled || sending) return false;
    setSending(true);
    setInflight({ text: value, count: c.messages.length });
    const ok = await act("/cases/" + c.id + "/messages", {
      text: value.trim(),
      acknowledge_early: !d.demo,
      version: typed ? composed.current.version : c.version,
      client_id: typed ? composed.current.id : crypto.randomUUID(),
    });
    if (ok && typed) setDraft("");
    setInflight(null);
    setSending(false);
    return ok;
  };
  const available =
    c.current &&
    !c.blocked &&
    !["closed", "rejected", "cancelled"].includes(c.state);
  const active =
    available &&
    !d.paused &&
    !c.owner &&
    (c.timedOut || !["review", "confirmed", "pending"].includes(c.state));
  const after = available && !c.owner && c.state === "confirmed" && !d.paused;
  const showRating =
    c.blocked ||
    ["closed", "cancelled", "rejected"].includes(c.state) ||
    (after && c.question === "thanks");

  const choices =
    c.state === "awaiting"
      ? [
          [t[0], c.language === "en" ? "yes" : t[0]],
          [t[1], t[1]],
        ]
      : c.reason === "ADDRESS_ISSUE"
        ? []
        : [
            ...(c.reason === "COD_NOT_READY"
              ? [[t[7], t[7]]]
              : c.reason === "CUSTOMER_REFUSED"
                ? [[t[8], t[8]]]
                : []),
            ...[t[5], t[6]].map((slot) => [
              date(d.nextDay) + " · " + slot,
              d.nextDay + " " + slot,
            ]),
          ];
  return (
    <>
      <div className="chatHead">
        <div>
          <Logo />
          <div>
            {c.brand} · {c.awb}
          </div>
        </div>
        <label className="dropdown">
          <Globe2 />
          <select
            aria-label="Language"
            disabled={!available || disabled || d.paused}
            value={c.language === "hinglish" ? "" : c.language}
            onChange={(e) => send(languages[e.target.value])}
          >
            {c.language === "hinglish" && (
              <option value="" disabled hidden>
                Auto
              </option>
            )}
            {Object.entries(languages)
              .filter(([k]) => k !== "hinglish")
              .map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
          </select>
          <ChevronDown />
        </label>
      </div>
      <div className="parcel">
        <Package />
        <select
          aria-label="Switch shipment"
          value={c.id}
          onChange={(e) => selectCase(e.target.value)}
        >
          {d.cases
            .filter((r) => r.current)
            .map((r) => (
              <option key={r.id} value={r.id}>
                {r.awb} · {reasons[r.reason]}
              </option>
            ))}
        </select>
        <ChevronDown />
      </div>
      <Thread
        c={c}
        customer
        pending={
          inflight?.count === c.messages.length ? inflight.text : undefined
        }
      />
      {showRating && <Rating {...{ c, act, disabled }} />}
      {available ? (
        <>
          <div className="quick">
            {after && c.question !== "thanks" && (
              <>
                <button disabled={disabled} onClick={() => send("no")}>
                  {lang[6]}
                </button>
                <button disabled={disabled} onClick={() => send("human")}>
                  {lang[7]}
                </button>
              </>
            )}
            {active &&
              (c.reason === "ADDRESS_ISSUE" ||
                ["ADDRESS_ISSUE", "city", "landmark", "pin"].includes(
                  c.question,
                )) &&
              c.state !== "awaiting" && (
                <Address c={c} disabled={disabled} send={send} demo={d.demo} />
              )}
            {active &&
              choices.map(([label, value], i) => (
                <button
                  key={value}
                  className={!i && c.state === "awaiting" ? "primary" : ""}
                  disabled={disabled}
                  onClick={() => send(value)}
                >
                  {label}
                </button>
              ))}
          </div>
          <div className="tools">
            {active && (
              <button
                disabled={disabled}
                onClick={() => send(t[3] === "Get help" ? "human" : t[3])}
              >
                <Headphones />
                {t[3]}
              </button>
            )}
            {!active && (
              <span role="status">
                {d.paused
                  ? "Replies paused"
                  : c.owner
                    ? lang[16] + " " + c.alias
                    : c.state === "review"
                      ? lang[15]
                      : c.state === "pending"
                        ? "Checking TMS · no confirmation yet"
                        : title(c)}
              </span>
            )}
            <button disabled={disabled} onClick={() => send("STOP")}>
              {t[9]}
            </button>
          </div>
          <form
            className="composer"
            onSubmit={(e) => {
              e.preventDefault();
              send(draft, true);
            }}
          >
            <input
              maxLength={2000}
              value={draft}
              readOnly={sending}
              onChange={(e) => {
                composed.current = {
                  version: c.version,
                  id: crypto.randomUUID(),
                };
                setDraft(e.target.value);
              }}
              placeholder={t[2]}
              aria-label="Message"
            />
            <button
              className="primary"
              disabled={disabled || !draft.trim()}
              aria-label="Send"
            >
              <SendHorizontal />
            </button>
          </form>
        </>
      ) : (
        <p>{c.blocked ? t[4] : "Conversation closed"}</p>
      )}
    </>
  );
}
function Report({ d, act, disabled, tab }: Omit<Props, "c"> & { tab: number }) {
  const m = d.metrics;
  const issues = d.cases.filter((r) =>
    ["review", "rejected", "cancelled"].includes(r.state),
  );
  if (tab === 1) return <Outcomes d={d} />;
  if (tab === 2) return <FeedbackPanel d={d} />;
  return (
    <div className="report">
      <section>
        <h2>Service status</h2>
        <p>
          Extraction <b>{d.health.model}</b>
        </p>
        <p>
          TMS circuit {d.demo ? "· simulated" : ""}
          <b>{d.health.tms}</b>
        </p>
        <p>
          Pending writes <b>{m.pending}</b>
        </p>
        <p>
          Waiting for an operator <b>{issues.filter((r) => !r.owner).length}</b>
        </p>
        <p>
          With operators <b>{issues.filter((r) => r.owner).length}</b>
        </p>
        <p>
          Writes retried <b>{m.retried}</b>
        </p>
        <p>
          Receipts recovered <b>{m.reconciled}</b>
        </p>
        {d.access === "admin" && (
          <button
            disabled={!m.pending || disabled || d.paused}
            onClick={() =>
              act(
                "/retry",
                {},
                "Check up to five due writes and retry only after verifying TMS state?",
              )
            }
          >
            <RefreshCw />
            Retry due writes
          </button>
        )}
      </section>
      <section>
        <h2>Write errors</h2>
        {Object.entries(m.errors).map(([k, v]) => (
          <p key={k}>
            {words(k)}
            <b>{v}</b>
          </p>
        ))}
        {!Object.keys(m.errors).length && (
          <p>No write errors recorded for this desk.</p>
        )}
        <h2>Restart requests</h2>
        {d.cases
          .filter((r) => r.restart)
          .map((r) => (
            <p key={r.id}>
              <a href={"/ops?case=" + r.id}>
                {r.awb} · {r.brand}
              </a>
              Consent review
            </p>
          ))}
        {!d.cases.some((r) => r.restart) && <p>No requests pending.</p>}
        <h2>Review queue</h2>
        {issues.map((r) => (
          <p key={r.id}>
            <a href={"/ops?case=" + r.id}>
              {r.awb} · {r.brand} <ArrowUpRight />
            </a>
            {badge(r)}
          </p>
        ))}
      </section>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <QueryClientProvider client={client}>
    <App />
  </QueryClientProvider>,
);
