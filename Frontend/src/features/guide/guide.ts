/**
 * «Допомога за столом» («ПГ-5b», plan P-174): the guide's one source and the
 * few rules every face of it shares.
 *
 * The cards live in `guide.uk.json`, inside the app: the station's drawer, the
 * phone's `/help` and the paper (`/help/print`) are drawn from that one file,
 * so a sentence on the wall is the sentence on the screen. It ships in the
 * station's precached code (D2): the card about a lost connection has to
 * open when there is no server. `scripts/check_worker_guide.py` keeps it honest in CI.
 */
import { plural } from '@/lib/plural';

import source from './guide.uk.json';

/** How the screen draws a sentence a card quotes, so the card draws it the same way. */
export type GuideLook = 'strip' | 'warn' | 'red' | 'plain';
/** A device a card is about; a table without it hides the card (D4). */
export type GuideNeed = 'pc' | 'printer';

export interface GuideSentence {
    text: string;
    file: string;
}

export interface GuideMark {
    n: number;
    x: number;
    y: number;
}

export interface GuidePicture {
    kind: 'photo' | 'screen' | 'outline';
    /** A file in `./pictures` (photo, screen). */
    file?: string;
    /** The photo's own pixel size, which the marks' coordinates are in. */
    w?: number;
    h?: number;
    /** A drawn outline where the maker's photo is not to be had (D8). */
    outline?: 'pc' | 'scanner';
    marks?: GuideMark[];
    /** Frames around what a mark points at: [x, y, width, height]. */
    boxes?: [number, number, number, number][];
    /** A corner too small to see, enlarged beside the photo: region, the framed key, its number. */
    lens?: {
        region: [number, number, number, number];
        box: [number, number, number, number];
        n: number;
    };
    alt: string;
}

export interface GuideCard {
    id: string;
    kind: 'step' | 'trouble';
    group: string;
    title: string;
    /** A step: its one line. */
    line?: string;
    /** A trouble: what the hand does, numbered 1–3. */
    do?: string[];
    /** A trouble: one line said before the actions. */
    first?: string;
    needs?: GuideNeed;
    sees?: GuideSentence[];
    look?: GuideLook;
    picture?: GuidePicture;
    next?: string[];
    asks?: string[];
}

export interface GuideGroup {
    id: string;
    title: string;
    needs?: GuideNeed;
}

interface GuideSource {
    title: string;
    last: string;
    checkCode: string;
    groups: GuideGroup[];
    afterShift: { text: string };
    home: { text: string };
    cards: GuideCard[];
}

export const GUIDE = source as GuideSource;

export const START_GROUP = 'start';

/** What a table has, for hiding the cards about what it has not (D4). */
export interface GuideDevices {
    printer: boolean;
    pc: boolean;
}

/** The phone and the paper show every card: they do not know the table. */
export const ALL_DEVICES: GuideDevices = { printer: true, pc: true };

const fits = (needs: GuideNeed | undefined, devices: GuideDevices): boolean =>
    needs === undefined || devices[needs];

const BY_ID = new Map(GUIDE.cards.map((card) => [card.id, card]));

export const guideCardById = (id: string): GuideCard | undefined => BY_ID.get(id);

export const groupTitle = (id: string): string =>
    GUIDE.groups.find((group) => group.id === id)?.title ?? '';

/** The groups a table shows, «Початок зміни» first. */
export function visibleGroups(devices: GuideDevices): GuideGroup[] {
    return GUIDE.groups.filter((group) => fits(group.needs, devices));
}

/** The groups this table hides, for the one line that says why. */
export function hiddenGroups(devices: GuideDevices): GuideGroup[] {
    return GUIDE.groups.filter((group) => !fits(group.needs, devices));
}

export function cardsOf(group: string, devices: GuideDevices): GuideCard[] {
    return GUIDE.cards.filter((card) => card.group === group && fits(card.needs, devices));
}

/**
 * A «Що робити?» pair: the sentence on a screen and the card about it.
 *
 * The id is a literal at the call site on purpose: `check_worker_guide.py`
 * reads every `guideCard('…')` under `src/` and fails CI when one names no
 * card, so a renamed card cannot leave a press that opens nothing.
 */
export interface GuideCardRef {
    readonly cardId: string;
}

export const guideCard = (cardId: string): GuideCardRef => ({ cardId });

/** «6 кроків», «4 випадки». */
export const countOfGroup = (group: string, n: number): string =>
    `${n} ${group === START_GROUP ? plural(n, 'крок', 'кроки', 'кроків') : plural(n, 'випадок', 'випадки', 'випадків')}`;

const fold = (text: string): string =>
    text
        .toLocaleLowerCase('uk')
        .replace(/[’ʼ`]/g, "'")
        .replace(/[«»"„“.,:;!?()—–-]/g, ' ')
        .replace(/\s+/g, ' ')
        .trim();

/**
 * The plain search of `/help` (D10): over titles, screen sentences and the
 * ways a worker says it (`asks`). Every word of three letters or more must be
 * found; a query of short words only is matched as a whole. «ПМ-1» reads the
 * same cards later.
 */
export function searchGuide(query: string, devices: GuideDevices = ALL_DEVICES): GuideCard[] {
    const q = fold(query);
    if (!q) return [];
    const words = q.split(' ').filter((word) => word.length >= 3);
    return GUIDE.cards
        .filter((card) => fits(card.needs, devices))
        .map((card) => {
            const title = fold(card.title);
            const rest = fold(
                [
                    ...(card.sees ?? []).map((s) => s.text),
                    ...(card.asks ?? []),
                    card.line ?? '',
                    ...(card.do ?? []),
                ].join(' | '),
            );
            const all = `${title} | ${rest}`;
            const whole = all.includes(q);
            const every = words.length > 0 && words.every((word) => all.includes(word));
            if (!whole && !every) return null;
            // A hit in the title or the worker's own words ranks first.
            const asks = fold((card.asks ?? []).join(' | '));
            const rank = (title.includes(q) ? 0 : 2) + (asks.includes(q) ? 0 : 1);
            return { card, rank };
        })
        .filter((hit): hit is { card: GuideCard; rank: number } => hit !== null)
        .sort((a, b) => a.rank - b.rank)
        .map((hit) => hit.card);
}

/**
 * The card that quotes a server's sentence (D5 as corrected), or null when no
 * card quotes it: the caller names its own fallback with a literal
 * `guideCard('...')`, so CI still resolves every press.
 */
export function cardForSentence(sentence: string | null | undefined): GuideCardRef | null {
    if (!sentence) return null;
    const wanted = fold(sentence);
    const hit = GUIDE.cards.find((card) =>
        (card.sees ?? []).some((s) => {
            const parts = fold(s.text)
                .split('…')
                .map((p) => p.trim())
                .filter(Boolean);
            return parts.length > 0 && parts.every((p) => wanted.includes(p));
        }),
    );
    return hit ? guideCard(hit.id) : null;
}

/** The paper's pages 2–3 (D7): the twelve commonest cards, in this order. */
export const PAPER_CARDS: string[] = [
    'printer-pc-off',
    'printer-not-ready',
    'scanner-silent',
    'screen-no-link',
    'login-code-failed',
    'login-nobody',
    'printer-stopped',
    'work-offline',
    'screen-deaf',
    'printer-unseen',
    'login-occupied',
    'login-new-phone',
];
