import { useEffect, useState } from "react";
import type { FieldManualContent } from "@/api/types";
import { Button } from "@/components/ui/button";
import { REFERENCE_CONTENT, type ReferenceTermId } from "@/data/reference";

export type ManualTab = "how" | "hints" | "parallel" | "reference";
const TABS: { id: ManualTab; label: string }[] = [
  { id: "how", label: "How to Play" },
  { id: "hints", label: "Stage Hints" },
  { id: "parallel", label: "Real-World Parallel" },
  { id: "reference", label: "Reference" },
];

const SUBSYSTEM_TERMS_RE = /(switchboard room|pendulum|escapement gear|chime regulator)/g;
const REFERENCE_TERM_RE =
  /\b(time-ball circuits?|time-balls?|marine chronometers?|master regulators?|master-clocks?)\b/gi;

function mapPhraseToTermId(phrase: string): ReferenceTermId | null {
  const normalized = phrase.toLowerCase().replace(/s$/, "");
  if (normalized === "time-ball circuit" || normalized === "time-ball") {
    return "time-ball-circuit";
  }
  if (normalized === "marine chronometer") return "marine-chronometer";
  if (normalized === "master regulator" || normalized === "master-clock") {
    return "master-regulator";
  }
  return null;
}

function renderWithReferenceLinks(
  text: string | undefined,
  onSelect: (termId: ReferenceTermId) => void,
) {
  if (!text) return null;
  return text.split(REFERENCE_TERM_RE).map((part, idx) => {
    const termId = idx % 2 === 1 ? mapPhraseToTermId(part) : null;
    if (!termId) return part;
    return (
      <button
        key={idx}
        type="button"
        onClick={() => onSelect(termId)}
        className="inline cursor-pointer font-inherit underline decoration-dotted decoration-brass-700 underline-offset-4 hover:text-ink-950 hover:decoration-solid"
      >
        {part}
      </button>
    );
  });
}

function renderSubsystemEmphasis(text: string) {
  return text.split(SUBSYSTEM_TERMS_RE).map((part, idx) =>
    idx % 2 === 1 ? (
      <strong key={idx} className="font-medium text-ink-950">
        {part}
      </strong>
    ) : (
      part
    ),
  );
}

export function FieldManual({
  manual,
  tab,
  onTab,
  completed,
  stageId,
  onNextStage,
  advancing,
}: {
  manual: FieldManualContent;
  tab: ManualTab;
  onTab: (t: ManualTab) => void;
  completed: boolean;
  stageId: number;
  onNextStage: () => void;
  advancing: boolean;
}) {
  const [pendingConcept, setPendingConcept] = useState<ReferenceTermId | null>(null);
  const [highlightedConcept, setHighlightedConcept] = useState<ReferenceTermId | null>(null);

  useEffect(() => {
    if (tab !== "reference" || !pendingConcept) return;
    const el = document.getElementById(pendingConcept);
    el?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    setHighlightedConcept(pendingConcept);
    setPendingConcept(null);
  }, [tab, pendingConcept]);

  useEffect(() => {
    if (!highlightedConcept) return;
    const timer = window.setTimeout(() => setHighlightedConcept(null), 2000);
    return () => window.clearTimeout(timer);
  }, [highlightedConcept]);

  const handleReferenceJump = (termId: ReferenceTermId) => {
    setPendingConcept(termId);
    if (tab !== "reference") {
      onTab("reference");
    }
  };

  return (
    <section aria-label="Engineer's Field Manual" className="relative flex h-full font-serif">
      <div className="binder-spine flex w-7 shrink-0 flex-col items-center justify-around rounded-l-sm py-8">
        {[0, 1, 2, 3].map((i) => (
          <span key={i} className="binder-ring" />
        ))}
      </div>
      <div className="parchment relative flex min-w-0 flex-1 flex-col rounded-r-sm">
        <div className="absolute -right-[2px] top-10 flex translate-x-full flex-col gap-1 max-md:hidden">
          {TABS.map((t) => (
            <button
              key={t.id}
              onClick={() => onTab(t.id)}
              className={`rounded-r-sm px-2 py-3 font-mono text-[10px] tracking-[0.08em] [writing-mode:vertical-rl] ${tab === t.id ? "bg-paper-400 text-ink-950" : "bg-paper-700 text-ink-700 hover:bg-paper-600"}`}
            >
              {t.label.toUpperCase()}
            </button>
          ))}
        </div>
        <div className="flex gap-1 border-b border-paper-700 px-4 pt-3 md:hidden">
          {TABS.map((t) => (
            <button
              key={t.id}
              onClick={() => onTab(t.id)}
              className={`px-2 py-1.5 font-mono text-[10px] tracking-[0.08em] ${tab === t.id ? "border-b-2 border-teak-700 text-ink-950" : "text-ink-500"}`}
            >
              {t.label.toUpperCase()}
            </button>
          ))}
        </div>
        <div className="flex-1 overflow-y-auto px-6 py-6 sm:px-10 sm:py-8">
          <p className="font-mono text-[10px] tracking-[0.14em] text-ink-500">
            ENGINEER'S FIELD MANUAL · VOL. I
          </p>
          <h2 className="mt-2 text-3xl font-medium leading-tight tracking-tight text-ink-950">
            {manual.stage_title}
          </h2>
          {manual.stage_subtitle && (
            <p className="mt-1 text-lg font-light italic text-ink-500">{manual.stage_subtitle}</p>
          )}
          <hr className="my-5 border-paper-800" />
          {completed && (
            <div
              className="mb-6 border-l-4 bg-paper-300/70 px-4 py-3"
              style={{ borderColor: "var(--color-phosphor-dim)" }}
            >
              <p className="font-mono text-[10px] tracking-[0.14em] text-ink-500">
                STAGE LOGGED COMPLETE
              </p>
              <p className="mt-1 text-[17px] leading-relaxed">
                {manual.real_world_parallel.completion_takeaway}
              </p>
            </div>
          )}
          {tab === "how" && (
            <div className="max-w-[68ch] space-y-6">
              {(manual.premise || manual.objective) && (
                <>
                  <div className="space-y-4 text-[17px] leading-[1.7]">
                    {manual.premise && (
                      <div>
                        <p className="font-mono text-[10px] tracking-[0.14em] text-ink-500">
                          PREMISE
                        </p>
                        <p className="mt-1">
                          {renderWithReferenceLinks(manual.premise, handleReferenceJump)}
                        </p>
                      </div>
                    )}
                    {manual.objective && (
                      <div>
                        <p className="font-mono text-[10px] tracking-[0.14em] text-ink-500">
                          OBJECTIVE
                        </p>
                        <p className="mt-1 font-medium text-ink-950">
                          {renderWithReferenceLinks(manual.objective, handleReferenceJump)}
                        </p>
                      </div>
                    )}
                  </div>
                  <hr className="border-paper-800" />
                </>
              )}
              <div>
                <p className="mb-3 font-mono text-[10px] tracking-[0.14em] text-ink-500">
                  HOW TO PLAY
                </p>
                <Ordered items={manual.how_to_play} />
              </div>
            </div>
          )}
          {tab === "hints" && (
            <Ordered items={manual.stage_hints} hint onReferenceClick={handleReferenceJump} />
          )}
          {tab === "parallel" && (
            <div className="max-w-[68ch] space-y-4 text-[17px] leading-[1.7]">
              <h3 className="text-xl font-medium text-ink-950">
                {manual.real_world_parallel.title}
              </h3>
              <p>{manual.real_world_parallel.summary}</p>
              {!completed && (
                <p className="text-sm italic text-ink-500">
                  Finish the stage to read the closing note.
                </p>
              )}
            </div>
          )}
          {tab === "reference" && (
            <div className="max-w-[68ch] space-y-6 text-[17px] leading-[1.7]">
              <div className="space-y-4">
                <h3 className="text-xl font-medium text-ink-950">{REFERENCE_CONTENT.title}</h3>
                {REFERENCE_CONTENT.introParagraphs.map((paragraph, idx) => (
                  <p key={idx}>{idx === 2 ? renderSubsystemEmphasis(paragraph) : paragraph}</p>
                ))}
              </div>
              <hr className="border-paper-800" />
              <div>
                <p className="mb-3 font-mono text-[10px] tracking-[0.14em] text-ink-500">
                  KEY CONCEPTS
                </p>
                <dl className="space-y-4">
                  {REFERENCE_CONTENT.keyConcepts.map((concept) => (
                    <div
                      key={concept.id}
                      id={concept.id}
                      data-highlighted={highlightedConcept === concept.id ? "true" : undefined}
                      className={`-mx-2 rounded-sm px-2 py-1.5 transition-colors duration-500 ${
                        highlightedConcept === concept.id
                          ? "bg-brass-300/45 ring-1 ring-brass-700/50"
                          : ""
                      }`}
                    >
                      <dt className="font-medium text-ink-950">{concept.term}</dt>
                      <dd className="mt-1">{concept.definition}</dd>
                    </div>
                  ))}
                </dl>
              </div>
              <hr className="border-paper-800" />
              <div>
                <p className="mb-3 font-mono text-[10px] tracking-[0.14em] text-ink-500">
                  FURTHER READING
                </p>
                <ul className="space-y-2.5">
                  {REFERENCE_CONTENT.furtherReading.map((item) => (
                    <li key={item.url}>
                      <a
                        href={item.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="font-medium text-ink-950 underline decoration-ink-500/50 underline-offset-4 hover:decoration-ink-950"
                      >
                        {item.title}
                      </a>
                      <span className="ml-2 font-mono text-xs text-ink-500">· {item.source}</span>
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          )}
        </div>
        {completed && stageId < 5 && (
          <div className="flex justify-end border-t border-paper-700 px-6 py-3">
            <Button
              variant="hardware"
              onClick={stageId === 1 || advancing ? undefined : onNextStage}
              disabled={stageId === 1 || advancing}
              aria-disabled={stageId === 1 || advancing}
              className="h-11 px-6 font-mono text-xs uppercase tracking-[0.16em] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {advancing ? "WINDING…" : "NEXT STAGE"}
            </Button>
          </div>
        )}
        <p className="border-t border-paper-700 px-6 py-2 font-mono text-[10px] tracking-[0.12em] text-ink-500">
          PRESS ESC TO RETURN TO THE CONSOLE
        </p>
      </div>
    </section>
  );
}

function Ordered({
  items,
  hint,
  onReferenceClick,
}: {
  items: string[];
  hint?: boolean;
  onReferenceClick?: (termId: ReferenceTermId) => void;
}) {
  return (
    <ol className="max-w-[68ch] space-y-4 text-[17px] leading-[1.7]">
      {items.map((t, i) => (
        <li key={i} className="flex gap-4">
          <span className="font-mono text-xs tabular-nums text-ink-500 pt-1">
            {hint ? `H${i + 1}` : `§${i + 1}`}
          </span>
          {hint ? (
            <details className="group">
              <summary className="cursor-pointer text-ink-500 group-open:hidden">
                Reveal hint {i + 1}
              </summary>
              <span>{onReferenceClick ? renderWithReferenceLinks(t, onReferenceClick) : t}</span>
            </details>
          ) : (
            <span>{t}</span>
          )}
        </li>
      ))}
    </ol>
  );
}
