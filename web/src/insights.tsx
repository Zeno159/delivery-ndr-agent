import { useState } from "react";
import { ArrowUpRight, ChevronRight, Star } from "lucide-react";
import { type Desk, type Row, rate, reasons, time, words } from "./api";

export function FeedbackPanel({ d }: { d: Desk }) {
  const [filter, setFilter] = useState<number | null>(null);
  const rated = d.cases.filter((r) => r.feedback);
  const count = rated.length;
  const average = count
    ? rated.reduce((n, r) => n + r.feedback!.stars, 0) / count
    : null;
  const analysed = rated.filter((r) => r.feedback!.sentiment);
  const pending = count - analysed.length;
  const topics = analysed.reduce<Record<string, Row[]>>((out, r) => {
    const key = r.feedback!.issue;
    if (key && key !== "none") (out[key] ??= []).push(r);
    return out;
  }, {});
  return (
    <div className="insights">
      <div className="insightGrid">
        <section>
          <div className="kicker">Customer satisfaction</div>
          <h2 className="measure">
            {average?.toFixed(1) ?? "—"} <small> / 5 · {count} ratings</small>
          </h2>
          <p>Choose a rating to inspect its conversations.</p>
          {[5, 4, 3, 2, 1].map((n) => {
            const total = rated.filter((r) => r.feedback!.stars === n).length;
            return (
              <button
                className="ratingRow"
                key={n}
                aria-expanded={filter === n}
                onClick={() => setFilter(filter === n ? null : n)}
              >
                <b>
                  {n} <Star size={14} />
                </b>
                <span className="track">
                  <span style={{ width: count ? rate(total, count) : 0 }} />
                </span>
                <b>{total}</b>
                <ChevronRight />
              </button>
            );
          })}
          <div className="line">
            Rated 4 or 5 stars{" "}
            <b>
              {rate(rated.filter((r) => r.feedback!.stars >= 4).length, count)}
            </b>
          </div>
        </section>
        <section>
          <div className="kicker">Sentiment · {analysed.length} analysed</div>
          <div className="distribution">
            {["positive", "neutral", "negative"].map((k) => (
              <div
                key={k}
                className={k}
                style={{
                  flex: analysed.filter((r) => r.feedback!.sentiment === k)
                    .length,
                }}
              />
            ))}
          </div>
          <div className="legend">
            {["positive", "neutral", "negative"].map((k) => (
              <span key={k}>
                <i className={k} />
                {words(k)}{" "}
                <b>
                  {analysed.filter((r) => r.feedback!.sentiment === k).length}
                </b>
              </span>
            ))}
          </div>
          <p>
            {pending} pending · Reviews are processed in batches after two
            minutes. Ratings inform the estimate when comments lack detail.
          </p>
          <h2>Possible issues</h2>
          {Object.entries(topics)
            .sort((a, b) => b[1].length - a[1].length)
            .map(([k, rs]) => (
              <details key={k}>
                <summary>
                  {words(k)} · {rs.length}
                </summary>
                <Links rows={rs} />
              </details>
            ))}
          {!Object.keys(topics).length && (
            <p>
              No issue signals yet. A flagged comment needs operator review
              before it counts as a defect.
            </p>
          )}
        </section>
      </div>
      {filter !== null && (
        <section>
          <div className="line">
            <h2>{filter}-star conversations</h2>
            <button onClick={() => setFilter(null)}>Hide</button>
          </div>
          <Links rows={rated.filter((r) => r.feedback!.stars === filter)} />
        </section>
      )}
    </div>
  );
}
function Links({ rows }: { rows: Row[] }) {
  return rows.length ? (
    <div className="reviewLinks">
      {rows.map((r) => (
        <a key={r.id} href={"/ops?case=" + r.id}>
          {r.awb} · {r.brand}{" "}
          <span>
            {r.feedback?.sentiment ?? "Pending"} <ArrowUpRight />
          </span>
        </a>
      ))}
    </div>
  ) : (
    <p>No chats with this rating.</p>
  );
}

export function Outcomes({ d }: { d: Desk }) {
  const [hours, setHours] = useState(1);
  const m = d.metrics;
  const now = Date.parse(d.now);
  const groups = Array.from({ length: 12 }, (_, i) => {
    const from = now - (12 - i) * hours * 300000;
    const rows = d.cohorts.filter(
      (c) =>
        Date.parse(c.failed) >= from &&
        Date.parse(c.failed) < from + hours * 300000,
    );
    return {
      label: time(new Date(from).toISOString()),
      count: rows.length,
      n: rows.filter((c) => c.rescued).length,
    };
  });
  const peak = Math.max(1, ...groups.map((g) => g.count));
  const rows = groups.reduce((a, g) => a + g.count, 0);
  const won = groups.reduce((a, g) => a + g.n, 0);
  return (
    <div className="insights">
      <div className="insightGrid wide">
        <section>
          <div className="line">
            <div>
              <div className="kicker">Eligible shipments by failure time</div>
              <h2 className="measure">
                {rate(won, rows)}{" "}
                <small>
                  {won} of {rows} rescued
                </small>
              </h2>
            </div>
            <select
              aria-label="Time range"
              value={hours}
              onChange={(e) => setHours(+e.target.value)}
            >
              <option value={1}>Last hour</option>
              <option value={6}>Last 6 hours</option>
              <option value={24}>Last 24 hours</option>
            </select>
          </div>
          <div className="histogram">
            {groups.map((g, i) => (
              <div
                className="bucket"
                key={i}
                tabIndex={0}
                aria-label={g.label + " IST " + g.n + " rescued of " + g.count}
              >
                <div
                  className="barArea"
                  style={{ height: (g.count / peak) * 100 + "%" }}
                >
                  <div
                    style={{
                      height: g.count ? (g.n * 100) / g.count + "%" : 0,
                    }}
                  />
                  <b>{g.count || ""}</b>
                </div>
                <span>{i % 3 === 0 ? g.label : ""}</span>
                <small>
                  {g.label} IST · {g.n}/{g.count} rescued
                </small>
              </div>
            ))}
          </div>
          <div className="legend">
            <span>
              <i className="positive" />
              Rescued
            </span>
            <span>
              <i className="rest" />
              Other eligible
            </span>
            <span>{5 * hours} min intervals · IST</span>
          </div>
        </section>
        <section>
          <div className="kicker">Conversion · All time</div>
          {Object.entries({
            Eligible: m.eligible,
            Contacted: m.contacted,
            Responded: m.responded,
            Resolved: m.resolved,
            Rescued: m.rescued,
          }).map(([k, v]) => (
            <div className="funnel" key={k}>
              <div>
                {k}
                <b>
                  {v} · {rate(v, m.eligible)}
                </b>
              </div>
              <div className="track">
                <span style={{ width: m.eligible ? rate(v, m.eligible) : 0 }} />
              </div>
            </div>
          ))}
          <p>
            Resolved after confirmation. Rescued after TMS acceptance. Delivery
            needs separate courier evidence.
          </p>
        </section>
      </div>
      <div className="insightGrid wide">
        <section>
          <div className="kicker">Rescues by failure reason · All time</div>
          {Object.entries(reasons).map(([key, label]) => {
            const all = d.cohorts.filter((r) => r.reason === key),
              resc = all.filter((r) => r.rescued).length;
            return (
              <div className="breakdown" key={key}>
                {label}
                <span className="track">
                  <span
                    style={{ width: all.length ? rate(resc, all.length) : 0 }}
                  />
                </span>
                <b>
                  {resc}/{all.length} · {rate(resc, all.length)}
                </b>
              </div>
            );
          })}
        </section>
        <section>
          <div className="kicker">Recovery quality · All time</div>
          <div className="line">
            Median to confirmation{" "}
            <b>
              {m.seconds === null ? "—" : Math.round(m.seconds / 60) + " min"}
            </b>
          </div>
          <div className="line">
            Rescued among contacted <b>{rate(m.rescued, m.contacted)}</b>
          </div>
          <div className="line">
            Rescued among respondents <b>{rate(m.rescued, m.responded)}</b>
          </div>
          <div className="line">
            Reconciled after missing receipt <b>{m.reconciled}</b>
          </div>
          <div className="line">
            Retried writes <b>{m.retried}</b>
          </div>
          <div className="line">
            Awaiting TMS verification <b>{m.pending}</b>
          </div>
        </section>
      </div>
    </div>
  );
}
