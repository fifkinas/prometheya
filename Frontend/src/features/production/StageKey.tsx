import { STAGE_LOOK, type BarStage } from './stageColors';

/**
 * The key of a stage («ЗВ-2a», P-99a §9): a piece of the bar, 14 × 8 px and
 * fully rounded — never a dot (that is the article's colour, «Ж-8») and never
 * a square. Decorative: the word beside it carries the meaning, so it is
 * hidden from a screen reader.
 *
 * `tone` draws the same piece for what is not a stage: «Не розпочато» on the
 * track's colour, «Брак» in the danger colour, «Відправлено» neutral («ЗВ-1»).
 */
export function StageKey({
    stage,
    tone,
    className = '',
}: {
    stage?: BarStage;
    tone?: 'idle' | 'danger' | 'shipped';
    className?: string;
}) {
    const fill =
        tone === 'danger'
            ? 'bg-danger'
            : tone === 'shipped'
              ? 'bg-ink-subtle'
              : tone === 'idle' || stage === undefined
                ? 'bg-surface-hover ring-1 ring-line-strong ring-inset'
                : STAGE_LOOK[stage].bg;
    return (
        <span
            aria-hidden="true"
            data-stage-key={stage ?? tone}
            className={`inline-block h-2 w-3.5 shrink-0 rounded-full ${fill} ${className}`}
        />
    );
}
