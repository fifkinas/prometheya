import type { ReactNode } from 'react';
import { ChevronRight } from 'lucide-react';

import {
    GUIDE,
    START_GROUP,
    cardsOf,
    countOfGroup,
    groupTitle,
    guideCardById,
    hiddenGroups,
    visibleGroups,
    type GuideCard,
    type GuideDevices,
    type GuideLook,
    type GuideSentence,
} from './guide';
import { GuidePicture } from './GuidePicture';

/**
 * The guide's screens, shared by the station's drawer and the phone's
 * `/help` (P-174 D5): the top with «Початок зміни» and the five groups, the
 * steps, a group's cards, one card. The surface only sets the type scale —
 * the station's arm's-length sizes or the phone's — so the two faces say the
 * same words in the same order. The paper (`HelpPrint`) draws the same cards
 * with the `paper` sizes, in points.
 */
export type GuideSurface = 'station' | 'phone' | 'paper';

/** Where a press inside the guide goes. */
export type GuideTarget =
    { kind: 'start' } | { kind: 'group'; id: string } | { kind: 'card'; id: string };

interface Sizes {
    body: string;
    title: string;
    heading: string;
    small: string;
    /** The round number of an action. */
    number: string;
}

const SIZES: Record<GuideSurface, Sizes> = {
    station: {
        body: 'text-st-body',
        title: 'text-st-title',
        heading: 'text-st-header',
        small: 'text-st-small',
        number: 'size-7 text-sm',
    },
    phone: {
        body: 'text-base',
        title: 'text-3xl',
        heading: 'text-xl',
        small: 'text-sm',
        number: 'size-7 text-sm',
    },
    paper: {
        body: 'text-[10pt] leading-snug',
        title: 'text-[13pt] leading-tight',
        heading: 'text-[13pt]',
        small: 'text-[8pt]',
        number: 'size-[5mm] text-[8pt]',
    },
};

const LOOK: Record<GuideLook, string> = {
    strip: 'font-semibold text-warning',
    warn: 'rounded-md border-2 border-warning bg-warning/10 px-3 py-2 font-semibold text-warning',
    red: 'rounded-md border-2 border-danger bg-danger/10 px-3 py-2 font-semibold text-danger',
    plain: 'font-semibold text-ink',
};

/** A screen sentence drawn the way the screen draws it (D8). */
export function GuideSentenceLine({
    sentence,
    look,
}: {
    sentence: GuideSentence;
    look: GuideLook;
}) {
    return <p className={LOOK[look]}>{sentence.text}</p>;
}

function Row({
    title,
    hint,
    onClick,
    strong = false,
    surface,
    eyebrow,
}: {
    title: string;
    hint?: string;
    onClick: () => void;
    strong?: boolean;
    surface: GuideSurface;
    eyebrow?: string;
}) {
    const size = SIZES[surface];
    return (
        <button
            type="button"
            onClick={onClick}
            className={`flex min-h-14 w-full items-center gap-3 rounded-lg bg-surface px-4 py-3 text-left transition-colors hover:bg-surface-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${
                strong ? 'border-2 border-ink' : 'border border-line'
            }`}
        >
            <span className="min-w-0 flex-1">
                {eyebrow && (
                    <span
                        className={`block font-semibold tracking-wide text-ink-muted uppercase ${size.small}`}
                    >
                        {eyebrow}
                    </span>
                )}
                <span
                    className={`block font-semibold text-ink ${strong ? size.heading : size.body}`}
                >
                    {title}
                </span>
            </span>
            {hint && <span className={`shrink-0 text-ink-muted tnum ${size.body}`}>{hint}</span>}
            <ChevronRight aria-hidden="true" className="size-5 shrink-0 text-ink-muted" />
        </button>
    );
}

interface ViewProps {
    devices: GuideDevices;
    surface: GuideSurface;
    onOpen: (target: GuideTarget) => void;
}

/** The top: «Початок зміни» first, then the groups with their counts. */
export function GuideHome({
    devices,
    surface,
    onOpen,
    heading = true,
}: ViewProps & { heading?: boolean }) {
    const size = SIZES[surface];
    const groups = visibleGroups(devices);
    const hidden = hiddenGroups(devices);
    const start = cardsOf(START_GROUP, devices);
    return (
        <section aria-label={GUIDE.title} className="flex flex-col gap-3">
            {heading && <h3 className={`font-semibold text-ink ${size.heading}`}>{GUIDE.title}</h3>}
            <Row
                strong
                surface={surface}
                title={groupTitle(START_GROUP)}
                hint={countOfGroup(START_GROUP, start.length)}
                onClick={() => onOpen({ kind: 'start' })}
            />
            {surface === 'phone' && (
                <h2 className={`mt-3 font-semibold text-ink-muted ${size.body}`}>Якщо не працює</h2>
            )}
            {groups
                .filter((group) => group.id !== START_GROUP)
                .map((group) => (
                    <Row
                        key={group.id}
                        surface={surface}
                        title={group.title}
                        hint={countOfGroup(group.id, cardsOf(group.id, devices).length)}
                        onClick={() => onOpen({ kind: 'group', id: group.id })}
                    />
                ))}
            {hidden.some((group) => group.id === 'printer') && (
                <p className={`text-ink-muted ${size.body}`}>
                    Цей стіл без принтера — розділ «ПК столу і принтер» сховано.
                </p>
            )}
        </section>
    );
}

/** «Початок зміни»: each step a picture and one line, then the after-shift line. */
export function GuideStart({ devices, surface }: Omit<ViewProps, 'onOpen'>) {
    const size = SIZES[surface];
    const steps = cardsOf(START_GROUP, devices);
    return (
        <section className="flex flex-col gap-3">
            <h3 className={`font-semibold text-ink ${size.heading}`}>{groupTitle(START_GROUP)}</h3>
            <ol className="flex flex-col gap-3">
                {steps.map((step, index) => (
                    <li
                        key={step.id}
                        className={
                            surface === 'station'
                                ? 'grid grid-cols-[2rem_minmax(0,14rem)_minmax(0,1fr)] items-center gap-3'
                                : 'flex flex-col gap-2'
                        }
                    >
                        <span className={`font-semibold text-ink tnum ${size.heading}`}>
                            {index + 1}
                        </span>
                        {step.picture && <StepPicture card={step} />}
                        <p className={`text-ink ${size.body}`}>
                            <span className="block font-semibold">{step.title}</span>
                            {step.line}
                        </p>
                    </li>
                ))}
            </ol>
            <p className={`border-t border-line pt-3 text-ink ${size.body}`}>
                {GUIDE.afterShift.text}
            </p>
        </section>
    );
}

/**
 * A step's picture; the PC step shows the strip it waits for above the
 * outline. `fill="height"` on the paper, where each step has a box of its own.
 */
export function StepPicture({
    card,
    fill = 'width',
}: {
    card: GuideCard;
    fill?: 'width' | 'height';
}) {
    if (!card.picture) return null;
    const strip = card.look === 'strip' ? card.sees?.[0] : undefined;
    if (strip) {
        return (
            <div
                className={`flex flex-col gap-1 rounded-md border border-line bg-surface p-2 ${fill === 'height' ? 'h-full' : ''}`}
            >
                <GuideSentenceLine sentence={strip} look="strip" />
                {fill === 'height' ? (
                    <div className="flex min-h-0 flex-1 justify-center">
                        <GuidePicture picture={card.picture} fill="height" className="border-0" />
                    </div>
                ) : (
                    <GuidePicture picture={card.picture} className="mx-auto max-h-28 border-0" />
                )}
            </div>
        );
    }
    return <GuidePicture picture={card.picture} fill={fill} />;
}

/** A group: its cards, one row each. */
export function GuideGroupList({ group, devices, surface, onOpen }: ViewProps & { group: string }) {
    const size = SIZES[surface];
    return (
        <section className="flex flex-col gap-3">
            <h3 className={`font-semibold text-ink ${size.heading}`}>{groupTitle(group)}</h3>
            {cardsOf(group, devices).map((card) => (
                <Row
                    key={card.id}
                    surface={surface}
                    title={card.title}
                    onClick={() => onOpen({ kind: 'card', id: card.id })}
                />
            ))}
        </section>
    );
}

/** What the screen says, in a box headed «На екрані». */
export function OnScreen({ card, surface }: { card: GuideCard; surface: GuideSurface }) {
    const sees = card.sees ?? [];
    const look = card.look;
    if (sees.length === 0 || !look) return null;
    const size = SIZES[surface];
    return (
        <div
            className={`flex flex-col gap-2 rounded-lg border border-line bg-canvas p-3 ${size.body}`}
        >
            <p className={`font-semibold text-ink-muted ${size.small}`}>На екрані</p>
            {sees.map((sentence) => (
                <GuideSentenceLine key={sentence.text} sentence={sentence} look={look} />
            ))}
        </div>
    );
}

/** The numbered actions; a number with a mark on the picture is filled. */
export function Actions({ card, surface }: { card: GuideCard; surface: GuideSurface }) {
    const size = SIZES[surface];
    const marked = new Set([
        ...(card.picture?.marks ?? []).map((mark) => mark.n),
        ...(card.picture?.lens ? [card.picture.lens.n] : []),
    ]);
    return (
        <ol className={`flex flex-col ${surface === 'paper' ? 'gap-[1mm]' : 'gap-2'} ${size.body}`}>
            {(card.do ?? []).map((action, index) => (
                <li key={action} className="flex items-start gap-3">
                    <span
                        aria-hidden="true"
                        className={`mt-[0.1em] flex shrink-0 items-center justify-center rounded-full border-2 border-ink font-semibold tnum ${size.number} ${
                            marked.has(index + 1) ? 'bg-ink text-surface' : 'text-ink'
                        }`}
                    >
                        {index + 1}
                    </span>
                    <span className="sr-only">{`${index + 1}. `}</span>
                    <span className="min-w-0 text-ink">{action}</span>
                </li>
            ))}
        </ol>
    );
}

/** One card: the sentence on the screen, the picture, at most three actions, where next. */
export function GuideCardView({
    card,
    surface,
    onOpen,
    footer,
}: {
    card: GuideCard;
    surface: GuideSurface;
    onOpen: (target: GuideTarget) => void;
    footer?: ReactNode;
}) {
    const size = SIZES[surface];
    const next = (card.next ?? [])
        .map(guideCardById)
        .filter((c): c is GuideCard => c !== undefined);
    const wide = surface === 'station' && card.picture !== undefined;
    return (
        <article className="flex flex-col gap-3">
            <div>
                <p className={`font-semibold tracking-wide text-ink-muted uppercase ${size.small}`}>
                    {groupTitle(card.group)}
                </p>
                <h3 className={`font-semibold tracking-tight text-ink ${size.title}`}>
                    {card.title}
                </h3>
            </div>
            {card.kind === 'step' ? (
                <>
                    {card.picture && <StepPicture card={card} />}
                    <p className={`text-ink ${size.body}`}>{card.line}</p>
                </>
            ) : (
                <>
                    {card.first && (
                        <p className={`font-semibold text-ink ${size.body}`}>{card.first}</p>
                    )}
                    <OnScreen card={card} surface={surface} />
                    <div
                        className={
                            wide
                                ? 'grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] items-start gap-4'
                                : 'flex flex-col gap-3'
                        }
                    >
                        {card.picture && (
                            <GuidePicture picture={card.picture} large={surface === 'phone'} />
                        )}
                        <Actions card={card} surface={surface} />
                    </div>
                </>
            )}
            {next.length > 0 && (
                <div className="flex flex-col gap-2">
                    <p className={`font-semibold text-ink-muted ${size.small}`}>Не допомогло?</p>
                    {next.map((target) => (
                        <Row
                            key={target.id}
                            surface={surface}
                            title={target.title}
                            onClick={() => onOpen({ kind: 'card', id: target.id })}
                        />
                    ))}
                </div>
            )}
            <p className={`font-semibold text-ink ${size.body}`}>{GUIDE.last}</p>
            {footer}
        </article>
    );
}
