import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Star, RefreshCw } from "lucide-react";
import { api, type Detail, time, date, words } from "./api";

export function Delivery({ id }: { id: string }) {
  const q = useQuery({
    queryKey: ["delivery", id],
    queryFn: () =>
      api<{
        status: string;
        checked: string;
        events: { event: string; at: string | null }[];
      }>("/cases/" + id + "/delivery"),
    refetchInterval: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    staleTime: 30000,
  });
  return (
    <div className="courier">
      <div className="line">
        <b>{q.data ? words(q.data.status.toLowerCase()) : "Courier history"}</b>
        <button disabled={q.isFetching} onClick={() => q.refetch()}>
          <RefreshCw />
          Refresh
        </button>
      </div>
      {q.isFetching && <p>Checking shipment…</p>}
      {q.error && <p role="alert">{q.error.message}</p>}
      {q.data && (
        <>
          <small>
            Checked {time(q.data.checked)} IST · Shipment history from the TMS
          </small>
          <ol className="timeline">
            {q.data.events.map((e, i) => (
              <li key={i}>
                <time>{e.at ? date(e.at) + " " + time(e.at) : "—"}</time>
                {words(e.event.toLowerCase())}
              </li>
            ))}
          </ol>
        </>
      )}
    </div>
  );
}

type Action = (path: string, body: object, ask?: string) => Promise<boolean>;
const copy: Record<string, string[]> = {
  en: [
    "Rate this chat",
    "Optional comment",
    "Submit",
    "Thanks for your feedback.",
    "Request restart",
    "Restart requested · Messages remain stopped until review",
    "No, thanks",
    "More help",
    "Correct address",
    "House and street",
    "Landmark",
    "City",
    "PIN code",
    "Check address",
    "Cancel",
    "Your message will go to the support queue.",
    "Your messages go to",
  ],
  hinglish: [
    "Chat ko rate karein",
    "Comment (optional)",
    "Bhejein",
    "Feedback ke liye shukriya.",
    "Restart ki request",
    "Review tak messages band hain",
    "Nahi",
    "Madad",
    "Pata badlein",
    "Ghar aur gali",
    "Landmark",
    "Shehar",
    "PIN",
    "Pata check karein",
    "Band karein",
    "Message support team ko jayega.",
    "Aapka message jayega",
  ],
  hi: [
    "चैट को रेट करें",
    "टिप्पणी (वैकल्पिक)",
    "भेजें",
    "प्रतिक्रिया के लिए धन्यवाद।",
    "फिर शुरू करने का अनुरोध",
    "अनुरोध मिल गया। समीक्षा तक संदेश बंद हैं।",
    "नहीं",
    "सहायता",
    "पता सुधारें",
    "मकान और गली",
    "पहचान",
    "शहर",
    "पिनकोड",
    "पता जाँचें",
    "बंद करें",
    "संदेश सहायता टीम के पास जाएगा।",
    "संदेश यहाँ जाएगा",
  ],
  ta: [
    "மதிப்பிடுங்கள்",
    "கருத்து (விருப்பம்)",
    "அனுப்பு",
    "கருத்துக்கு நன்றி.",
    "மீண்டும் தொடங்கக் கோருங்கள்",
    "கோரிக்கை பதிவானது. ஆய்வு வரை செய்திகள் நிறுத்தப்பட்டன.",
    "இல்லை",
    "உதவி",
    "முகவரியை மாற்று",
    "வீடு மற்றும் தெரு",
    "அடையாளம்",
    "நகரம்",
    "அஞ்சல் குறியீடு",
    "முகவரியைச் சரிபார்",
    "மூடு",
    "உதவிக் குழுவிற்குச் செய்தி அனுப்பப்படும்.",
    "செய்தி செல்பவர்",
  ],
};
export function phrases(c: Detail) {
  return copy[c.language] || copy.en;
}
export function Rating({
  c,
  disabled,
  act,
}: {
  c: Detail;
  disabled: boolean;
  act: Action;
}) {
  const [stars, setStars] = useState(0),
    [comment, setComment] = useState("");
  const t = phrases(c);
  return (
    <div className="ratingBox">
      {c.feedback ? (
        <span>
          {t[3]} · {c.feedback.stars}/5
        </span>
      ) : (
        <>
          <strong>{t[0]}</strong>
          <div className="stars">
            {[1, 2, 3, 4, 5].map((n) => (
              <button
                disabled={disabled}
                key={n}
                aria-label={n + " stars"}
                aria-pressed={stars === n}
                onClick={() => setStars(n)}
              >
                <Star fill={n <= stars ? "currentColor" : "none"} />
              </button>
            ))}
          </div>
          {stars > 0 && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                act("/cases/" + c.id + "/feedback", { stars, comment });
              }}
            >
              <input
                maxLength={600}
                aria-label={t[1]}
                placeholder={t[1]}
                value={comment}
                onChange={(e) => setComment(e.target.value)}
              />
              <button disabled={disabled} className="primary">
                {t[2]}
              </button>
            </form>
          )}
        </>
      )}
      {c.blocked &&
        (c.restart ? (
          <p role="status">{t[5]}</p>
        ) : (
          <button
            disabled={disabled}
            onClick={() => act("/cases/" + c.id + "/restart", {})}
          >
            {t[4]}
          </button>
        ))}
    </div>
  );
}
export function Address({
  c,
  disabled,
  send,
  demo,
}: {
  c: Detail;
  disabled: boolean;
  send: (v: string) => Promise<boolean>;
  demo: boolean;
}) {
  const [open, setOpen] = useState(false);
  const t = phrases(c);
  if (!open)
    return (
      <button disabled={disabled} onClick={() => setOpen(true)}>
        {t[8]}
      </button>
    );
  return (
    <form
      className="addr"
      onSubmit={async (e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        const [line, landmark, city, pin] = [9, 10, 11, 12].map((n) =>
          String(form.get(String(n))).trim(),
        );
        if (
          await send(
            "Address: " +
              line +
              ", near " +
              landmark +
              ", " +
              pin +
              ", city " +
              city,
          )
        )
          setOpen(false);
      }}
    >
      {["12 Lake Road", "Park", "Bengaluru", "560001"].map((label, i) => (
        <label key={i}>
          {t[9 + i]}
          <input
            name={String(i + 9)}
            required
            maxLength={i === 3 ? 6 : 120}
            inputMode={i === 3 ? "numeric" : "text"}
            placeholder={demo ? label : undefined}
            pattern={
              i === 3 ? "[1-9][0-9]{5}" : i === 0 ? ".*[0-9].*" : ".*\\S.*"
            }
          />
        </label>
      ))}
      <button type="button" onClick={() => setOpen(false)}>
        {t[14]}
      </button>
      <button disabled={disabled} className="primary">
        {t[13]}
      </button>
    </form>
  );
}
