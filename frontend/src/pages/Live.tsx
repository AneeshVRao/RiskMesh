import { useEffect, useMemo, useState, type ReactNode } from "react";
import { PauseIcon, PlayIcon } from "@phosphor-icons/react";
import { getLiveRun, getLiveRuns } from "../api/client";
import { useFetch } from "../hooks/useFetch";
import { fmt } from "../format";
import { Loading, ErrorState, EmptyState } from "../components/AsyncState";
import type { LiveEvent, LiveRunResponse } from "../api/types";

// Roadmap M6. Plays back a recorded live run (python -m riskmesh.live) one
// test day at a time: alerts raised, the analyst's end-of-day queue, merges
// and new hubs, the drift panel, and -- only when the API serves the ring
// overlay (RISKMESH_SHOW_LABELS=1) -- which rings were caught on which day.
// Everything here is read from the recorded files; nothing is recomputed.

const MIN_PER_DAY = 1440;

function hours(v: number | null | undefined) {
  return v === null || v === undefined ? "—" : `${v.toFixed(1)} h`;
}

function Tile({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="flex min-w-[150px] flex-1 flex-col border border-line bg-bg px-3 py-2">
      <span className="text-[10px] uppercase tracking-wide text-ink-3">{label}</span>
      <span className="num text-lg font-semibold">{value}</span>
      {note && <span className="text-[11px] text-ink-3">{note}</span>}
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="border border-line bg-bg">
      <h2 className="border-b border-line bg-ink px-2.5 py-1 text-[11px] font-semibold text-white">{title}</h2>
      {children}
    </section>
  );
}

export function Live() {
  const runs = useFetch(getLiveRuns, []);
  const [name, setName] = useState<string | null>(null);
  const selected = name ?? runs.data?.runs[0]?.name ?? null;

  if (runs.loading) return <Loading label="live runs" />;
  if (runs.error) return <ErrorState label="live runs" message={runs.error} onRetry={runs.reload} />;
  if (!runs.data || runs.data.runs.length === 0 || !selected)
    return <EmptyState>No recorded live runs. Record one with: python -m riskmesh.live</EmptyState>;

  return (
    <div className="flex flex-col gap-2 text-xs">
      <div className="flex flex-wrap items-center gap-2 border border-line bg-bg px-3 py-2">
        <label htmlFor="live-run" className="text-ink-2">
          Recorded run
        </label>
        <select
          id="live-run"
          value={selected}
          onChange={(e) => setName(e.target.value)}
          className="border border-line bg-bg px-1.5 py-0.5"
        >
          {runs.data.runs.map((r) => (
            <option key={r.name} value={r.name}>
              {r.name} ({r.rings_caught}/{r.rings_in_test} rings)
            </option>
          ))}
        </select>
      </div>
      <RunView key={selected} name={selected} />
    </div>
  );
}

function RunView({ name }: { name: string }) {
  const { data, loading, error, reload } = useFetch(() => getLiveRun(name), [name]);
  if (loading) return <Loading label="live run" />;
  if (error) return <ErrorState label="live run" message={error} onRetry={reload} />;
  if (!data || data.days.length === 0) return <EmptyState>This run has no events.</EmptyState>;
  return <Playback run={data} />;
}

function Playback({ run }: { run: LiveRunResponse }) {
  const days = run.days;
  const [idx, setIdx] = useState(0);
  const [playing, setPlaying] = useState(false);
  const day = days[Math.min(idx, days.length - 1)];
  const s = run.summary;

  useEffect(() => {
    if (!playing) return;
    if (idx >= days.length - 1) {
      setPlaying(false);
      return;
    }
    const id = window.setTimeout(() => setIdx((i) => i + 1), 1200);
    return () => window.clearTimeout(id);
  }, [playing, idx, days.length]);

  const view = useMemo(() => {
    const upTo = run.events.filter((e) => e.day <= day);
    const today = run.events.filter((e) => e.day === day);
    const reviewed = new Set<string>();
    const alerted = new Map<string, LiveEvent>();
    for (const e of upTo) {
      if (e.type === "alert" && e.component) alerted.set(e.component, e);
      if (e.type === "review" && e.component) reviewed.add(e.component);
      if (e.type === "merge" && e.absorbed) alerted.delete(e.absorbed);
    }
    const open = [...alerted.values()].filter((e) => !reviewed.has(e.component ?? ""));
    const count = (list: LiveEvent[], type: LiveEvent["type"]) => list.filter((e) => e.type === type).length;
    const reviewsToday = today.filter((e) => e.type === "review").sort((a, b) => (b.score ?? 0) - (a.score ?? 0));
    const confirmedSoFar = upTo.filter((e) => e.type === "review" && e.decision === "confirmed").length;
    return {
      alertsToday: count(today, "alert"),
      mergesToday: count(today, "merge"),
      hubsToday: count(today, "hub"),
      reviewsToday,
      open: open.length,
      confirmedSoFar,
    };
  }, [run.events, day]);

  const caughtSoFar = useMemo(() => {
    if (!run.rings) return null;
    return Object.entries(run.rings)
      .filter(([, r]) => r.caught_t !== null && Math.floor((r.caught_t - 1) / MIN_PER_DAY) <= day)
      .map(([id, r]) => ({ id, ...r, caughtDay: Math.floor(((r.caught_t ?? 0) - 1) / MIN_PER_DAY) }))
      .sort((a, b) => b.caughtDay - a.caughtDay || a.id.localeCompare(b.id));
  }, [run.rings, day]);

  const driftToday = s.drift.daily.find((d) => d.day === day);
  const signals = Object.keys(s.drift.lines);

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2 border border-line bg-bg px-3 py-2">
        <button
          type="button"
          onClick={() => {
            if (idx >= days.length - 1) setIdx(0);
            setPlaying((p) => !p);
          }}
          className="flex items-center gap-1 bg-red px-2 py-1 font-semibold text-white"
          aria-label={playing ? "Pause playback" : "Play the run day by day"}
        >
          {playing ? <PauseIcon size={14} aria-hidden /> : <PlayIcon size={14} aria-hidden />}
          {playing ? "Pause" : "Play"}
        </button>
        <label htmlFor="live-day" className="text-ink-2">
          Day
        </label>
        <input
          id="live-day"
          type="range"
          min={0}
          max={days.length - 1}
          value={idx}
          onChange={(e) => {
            setPlaying(false);
            setIdx(Number(e.target.value));
          }}
          className="w-64"
        />
        <span className="num font-semibold">
          {day} ({idx + 1} of {days.length})
        </span>
        <span className="ml-auto text-ink-3">
          {s.world_name} · scorer {s.scorer} · capacity {s.capacity.name} ({fmt.pct0(s.capacity.max_review_rate)}) ·{" "}
          {fmt.int(s.events_streamed)} transactions streamed
        </span>
      </div>

      <div className="flex flex-wrap gap-2">
        <Tile
          label="Latency per event"
          value={`${s.latency_ms.p95.toFixed(3)} ms`}
          note={`p95 · p50 ${s.latency_ms.p50.toFixed(3)} ms · p99 ${s.latency_ms.p99.toFixed(3)} ms`}
        />
        <Tile
          label="Time to detection"
          value={hours(s.time_to_detection_hours.median)}
          note={`median over ${s.time_to_detection_hours.n} caught rings · p90 ${hours(s.time_to_detection_hours.p90)}`}
        />
        <Tile
          label="Time to first alert"
          value={hours(s.time_to_alert_hours.median)}
          note={`median over ${s.time_to_alert_hours.n} alerted rings`}
        />
        <Tile
          label="Rings caught (whole run)"
          value={`${s.rings.caught} / ${s.rings.in_test}`}
          note={s.rings.caught_rate === null ? undefined : fmt.pct1(s.rings.caught_rate)}
        />
        <Tile
          label="Analyst budget"
          value={`${s.budget.k_per_day} / day`}
          note={`${s.budget.reviews} reviews over ${s.budget.days} days`}
        />
      </div>

      <div className="grid gap-2 lg:grid-cols-2">
        <Section title={`Day ${day}: stream and queue`}>
          <div className="flex flex-wrap gap-x-4 gap-y-1 border-b border-line-2 px-2.5 py-1.5 text-ink-2">
            <span>
              Alerts raised <b className="num">{view.alertsToday}</b>
            </span>
            <span>
              Merges <b className="num">{view.mergesToday}</b>
            </span>
            <span>
              New hubs cut <b className="num">{view.hubsToday}</b>
            </span>
            <span>
              Still open after review <b className="num">{view.open}</b>
            </span>
            <span>
              Confirmed so far <b className="num">{view.confirmedSoFar}</b>
            </span>
          </div>
          <table className="w-full border-collapse">
            <thead>
              <tr className="bg-fill text-right text-[10px] uppercase tracking-wide text-ink-3">
                <th className="border-b border-line px-2 py-1 text-left">End-of-day review</th>
                <th className="border-b border-line px-2 py-1">Score</th>
                <th className="border-b border-line px-2 py-1">Accounts</th>
                <th className="border-b border-line px-2 py-1">Decision</th>
              </tr>
            </thead>
            <tbody>
              {view.reviewsToday.length === 0 && (
                <tr>
                  <td colSpan={4} className="px-2 py-2 text-ink-3">
                    No reviews closed this day.
                  </td>
                </tr>
              )}
              {view.reviewsToday.slice(0, 15).map((e) => (
                <tr key={`${e.t}-${e.component}`} className="border-b border-line-2">
                  <td className="px-2 py-1 font-mono">{e.component}</td>
                  <td className="num px-2 py-1 text-right">{(e.score ?? 0).toFixed(3)}</td>
                  <td className="num px-2 py-1 text-right">{e.size}</td>
                  <td className="px-2 py-1 text-right">
                    <span
                      className={`px-1.5 py-0.5 text-[10px] font-bold uppercase text-white ${
                        e.decision === "confirmed" ? "bg-red" : "bg-quiet"
                      }`}
                    >
                      {e.decision}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {view.reviewsToday.length > 15 && (
            <p className="px-2.5 py-1 text-ink-3">Top 15 of {view.reviewsToday.length} reviews shown.</p>
          )}
        </Section>

        <Section title="Drift panel: input drift per signal (PSI against training days) and outcome drift">
          <table className="w-full border-collapse">
            <thead>
              <tr className="bg-fill text-right text-[10px] uppercase tracking-wide text-ink-3">
                <th className="border-b border-line px-2 py-1 text-left">Signal</th>
                <th className="border-b border-line px-2 py-1">Line</th>
                <th className="border-b border-line px-2 py-1">Day {day}</th>
              </tr>
            </thead>
            <tbody>
              {signals.map((sig) => {
                const v = driftToday?.psi[sig];
                const over = driftToday?.over.includes(sig) ?? false;
                return (
                  <tr key={sig} className="border-b border-line-2">
                    <td className="px-2 py-1">{sig.replace(/_/g, " ")}</td>
                    <td className="num px-2 py-1 text-right text-ink-2">{s.drift.lines[sig].toFixed(3)}</td>
                    <td className={`num px-2 py-1 text-right ${over ? "font-bold text-red" : ""}`}>
                      {v === undefined ? "—" : v.toFixed(3)}
                    </td>
                  </tr>
                );
              })}
              <tr className="border-b border-line-2 bg-fill">
                <td className="px-2 py-1 font-semibold">Analyst confirm rate</td>
                <td className="num px-2 py-1 text-right text-ink-2">
                  {s.drift.confirm_rate_mean === null ? "—" : fmt.pct0(s.drift.confirm_rate_mean)} mean
                </td>
                <td className="num px-2 py-1 text-right font-semibold">
                  {driftToday?.confirm_rate == null ? "—" : fmt.pct0(driftToday.confirm_rate)}
                </td>
              </tr>
            </tbody>
          </table>
          <p className="px-2.5 py-1.5 text-[11px] text-ink-3">
            Days flagged for input drift: {s.drift.days_flagged.length === 0 ? "none" : s.drift.days_flagged.join(", ")}.
            Each line is the largest PSI seen when one training day is held out. A drop in the confirm rate can show
            drift that the inputs do not.
          </p>
        </Section>
      </div>

      {caughtSoFar === null ? (
        <p className="border border-line-2 bg-fill p-2.5 text-[11px] text-ink-2">
          Which rings were caught is ground truth, so it is hidden. Run the API with RISKMESH_SHOW_LABELS=1 to see
          rings light up as they are caught.
        </p>
      ) : (
        <Section title={`Rings caught by the end of day ${day}: ${caughtSoFar.length} of ${s.rings.in_test}`}>
          <div className="flex flex-wrap gap-1 p-2.5">
            {caughtSoFar.map((r) => (
              <span
                key={r.id}
                title={`${r.type}, ${r.members} accounts, caught on day ${r.caughtDay}`}
                className={`px-1.5 py-0.5 font-mono text-[10px] ${
                  r.caughtDay === day ? "bg-red text-white" : "bg-fill-2 text-ink-2"
                }`}
              >
                {r.id} · {r.type}
              </span>
            ))}
          </div>
        </Section>
      )}
    </div>
  );
}
