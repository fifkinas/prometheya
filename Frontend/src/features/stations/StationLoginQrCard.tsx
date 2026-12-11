import { useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { QRCodeSVG } from 'qrcode.react';

import type { TablePlan } from '@/api/production.api';
import { stationPersonPhotoUrl } from '@/api/workerPhotos.api';
import { AvatarInitials } from '@/components/ui/Avatar';
import { guideCard } from '@/features/guide/guide';
import { WhatToDo } from '@/features/guide/WhatToDo';
import type { StationLoginQr } from '@/hooks/useStationLoginQr';

import { signedInText, useStationLogin } from './stationLogin';

// The phone's login page reads `?session=` (the string the retired wall kiosk
// drew, kept since «СК-23»): the code behind it is the table's, so the same
// page signs the phone in and seats it.
const FRONTEND_URL = `${location.protocol}//${location.host}`;

/**
 * Intrinsic size of the symbol. The box it sits in decides the size on
 * screen; this only has to be large enough that the browser never scales a
 * small bitmap up.
 */
const QR_SIZE = 512;

function LoginSymbol({
    sessionId,
    size,
    side,
}: {
    sessionId: string | null;
    size: string;
    /** «Р-27n»: an exact side in pixels, measured from the tile's box. */
    side?: number;
}) {
    // White, and not a token: a camera reads the symbol off the quiet zone
    // around it, whatever theme the wall is set to.
    return (
        <div
            data-testid="login-symbol"
            className={`aspect-square shrink-0 rounded-lg bg-white p-[2vmin] ${size}`}
            style={side === undefined ? undefined : { width: side, height: side }}
        >
            {sessionId ? (
                <QRCodeSVG
                    value={`${FRONTEND_URL}/?session=${sessionId}`}
                    size={QR_SIZE}
                    title="QR-код столу для входу з телефону"
                    className="h-full w-full"
                />
            ) : (
                // The same box while the code is on its way, so nothing
                // around it moves when it arrives.
                <div className="h-full w-full" />
            )}
        </div>
    );
}

function LoginCaption({ qr }: { qr: StationLoginQr }) {
    if (qr.signedIn) {
        return (
            <p role="status" className="text-st-header font-semibold text-success">
                {signedInText(qr.signedIn.name, qr.signedIn.seated)}
            </p>
        );
    }
    if (qr.error) {
        // The server's own sentence: which repair it is is the server's to say.
        return (
            <p role="alert" className="text-st-header font-semibold text-danger">
                {qr.error}
            </p>
        );
    }
    if (qr.sessionId) return <p className="text-st-body text-ink-muted">Код оновлюється сам</p>;
    // «ПГ-5b»: no code is a lasting problem, so its card is one press away.
    return (
        <div className="flex flex-wrap items-center gap-[2vmin]">
            <p className="text-st-body text-ink-muted">
                Код з&apos;явиться, щойно стіл з&apos;єднається з сервером
            </p>
            <WhatToDo card={guideCard('screen-no-link')} />
        </div>
    );
}

/**
 * The table's one code («СК-23», P-10 D1) as the header's «QR входу» window
 * shows it («СК-17»): at an occupied table, and wherever the work area is
 * busy. The same code as the free table's tile — a phone that scans it signs
 * in and sits down here, or is shown who holds the table and asked whether
 * to take it.
 *
 * Gone when the server says the kiosk is locked: the page's lock card takes
 * the screen, and a code nobody can use is not left beside it.
 */
export default function StationLoginQrCard({ qr }: { qr: StationLoginQr }) {
    if (qr.locked) return null;

    return (
        <section aria-label="Код столу" className="flex flex-col items-center gap-4">
            <LoginSymbol sessionId={qr.sessionId} size="h-[min(52vmin,420px)]" />
            <div className="flex max-w-[36ch] flex-col gap-1 text-center">
                <p className="text-st-header font-semibold text-ink">
                    Сісти за цей стіл з телефону
                </p>
                <p className="text-st-body text-ink">
                    Наведіть камеру телефона на код. Якщо стіл зайнятий, телефон запитає, чи
                    пересісти.
                </p>
                <LoginCaption qr={qr} />
            </div>
        </section>
    );
}

/** The how-to under the free table's name, word for word since «СК-23». */
const HOW_TO =
    'Наведіть камеру телефона на цей код — ви увійдете і сядете за цей стіл. Першого разу телефон попросить ваш номер. Без телефона — прикладіть бейдж до сканера столу або натисніть «Увійти паролем».';

/*
 * Grid B's measures («Р-27n», the approved picture F-B, P-165 D2): the band
 * above the code that holds the table's name and the overline on the right,
 * and the one line under the code. The code takes what is left of the height,
 * at most 46 % of the width and 56 % of the screen's height (the picture's
 * code was 52 % of it at 1280×800 — never less than that, and the rest of
 * the width goes to the name, so a patronymic stands beside the photo on the
 * tablet); the photo is as tall as the code, 3:4.
 */
const HEAD_PX = 96;
const UNDER_PX = 44;
const ROW_GAP_PX = 16;
/** The narrowest name column beside the photo; narrower, the name goes under it. */
const NAME_BESIDE_MIN_PX = 220;
/** A bold Cyrillic letter of `text-st-title` is at most this share of the font size wide. */
const LETTER_EM = 0.62;

/**
 * Whether the name may stand beside the photo in a column this wide: the
 * column is at least `NAME_BESIDE_MIN_PX`, and the longest word of the name
 * fits on one line at the title size (`--text-st-title`, clamp(22px, 4vmin,
 * 48px)) — a long double surname goes under the photo rather than being cut
 * mid-word.
 */
function nameFitsBeside(name: string, column: number): boolean {
    if (column < NAME_BESIDE_MIN_PX) return false;
    const titlePx = Math.min(
        48,
        Math.max(22, 0.04 * Math.min(window.innerWidth, window.innerHeight)),
    );
    const longest = Math.max(0, ...name.split(/[\s-]+/).map((word) => word.length));
    return longest * LETTER_EM * titlePx <= column;
}
/** What the name and the post take under the photo when they cannot stand beside it. */
const NAME_UNDER_PX = 120;
/** One line for the plan's note and «Розсадив: …» when it is not beside the face. */
const META_PX = 40;

interface Box {
    width: number;
    height: number;
}

/**
 * The tile's own box, read before paint and again on every resize. Before it
 * can be read (or where nothing lays out, as in jsdom) the window stands in.
 */
function useTileBox(ref: RefObject<HTMLElement | null>): Box {
    const [box, setBox] = useState<Box>(() => ({
        width: Math.round(window.innerWidth * 0.95),
        height: Math.round(window.innerHeight * 0.8),
    }));
    useLayoutEffect(() => {
        const el = ref.current;
        if (!el) return;
        const measure = () => {
            const rect = el.getBoundingClientRect();
            const width = Math.floor(rect.width);
            const height = Math.floor(rect.height);
            if (width <= 0 || height <= 0) return;
            setBox((prev) =>
                prev.width === width && prev.height === height ? prev : { width, height },
            );
        };
        measure();
        const observer = new ResizeObserver(measure);
        observer.observe(el);
        window.addEventListener('resize', measure);
        return () => {
            observer.disconnect();
            window.removeEventListener('resize', measure);
        };
    }, [ref]);
    return box;
}

type PlannedPerson = TablePlan['people'][number];

/**
 * The planned person's face, as tall as the code (P-165 D3): the photo through
 * the kiosk's narrow route, or the initials in the same box when there is no
 * photo — or when the route refuses it (a plan changed a minute ago), never a
 * torn image. `aria-hidden`: the name stands beside it in text.
 */
function PlannedFace({
    person,
    code,
    width,
    height,
}: {
    person: PlannedPerson;
    code: string | undefined;
    width: number;
    height: number;
}) {
    const src = code
        ? stationPersonPhotoUrl(code, person.worker_id, person.photo_version)
        : undefined;
    const [brokenSrc, setBrokenSrc] = useState<string | null>(null);
    const size = { width, height };
    if (src && brokenSrc !== src) {
        return (
            <img
                src={src}
                alt=""
                aria-hidden="true"
                decoding="async"
                width={width}
                height={height}
                onError={() => setBrokenSrc(src)}
                data-testid="planned-photo"
                className="shrink-0 rounded-lg border border-line bg-surface-raised object-cover"
                style={size}
            />
        );
    }
    return (
        <span
            data-testid="planned-initials"
            className="flex shrink-0"
            style={{ ...size, fontSize: Math.round(height * 0.32) }}
        >
            <AvatarInitials
                name={person.full_name}
                className="h-full w-full rounded-lg leading-none"
            />
        </span>
    );
}

/** The name, wrapping and never cut, and the post under it (P-165 D4). */
function PlannedWho({ person, meta }: { person: PlannedPerson; meta?: string | null }) {
    return (
        <div className="flex min-w-0 flex-col gap-[0.8vmin]">
            <p className="text-st-title leading-[1.15] font-bold break-words text-ink">
                {person.full_name}
            </p>
            {person.post_label && (
                <p className="text-st-header leading-[1.2] text-ink-muted">{person.post_label}</p>
            )}
            {meta && <p className="text-st-body text-ink-muted">{meta}</p>}
        </div>
    );
}

/** The note and «Розсадив: …», when the plan says either. */
function metaOf(plan: TablePlan): string | null {
    const parts = [plan.note, plan.seated_by ? `Розсадив: ${plan.seated_by}` : null].filter(
        (part): part is string => Boolean(part),
    );
    return parts.length > 0 ? parts.join(' · ') : null;
}

/**
 * The free table with somebody planned for it — grid B, «дві половини», the
 * owner's pick on card «В-129» (26.11.2026): the code on the left with one line
 * under it; on the right the table's name, «Сьогодні за цим столом», and the
 * person large — the photo as tall as the code, the name beside it, or under
 * it where the half is too narrow (1024 px). Two or three people share the
 * code's height in equal rows; the code never shrinks for them (D5).
 */
function PlannedTile({
    qr,
    tableLabel,
    code,
    plan,
}: {
    qr: StationLoginQr;
    tableLabel: string;
    code: string | undefined;
    plan: TablePlan;
}) {
    const ref = useRef<HTMLElement>(null);
    const { width, height } = useTileBox(ref);
    const gap = Math.round(Math.min(window.innerWidth, window.innerHeight) * 0.04);
    const side = Math.max(
        0,
        Math.min(
            height - HEAD_PX - UNDER_PX,
            Math.round(width * 0.46),
            Math.round(window.innerHeight * 0.56),
        ),
    );
    const rightW = width - side - gap;
    const people = plan.people;
    const meta = metaOf(plan);
    const metaRoom = meta ? META_PX : 0;

    let block;
    const first = people[0];
    if (people.length === 1 && first) {
        const besideW = Math.round(side * 0.75);
        if (nameFitsBeside(first.full_name, rightW - besideW - 24)) {
            block = (
                <div
                    data-testid="planned-row"
                    data-name="beside"
                    className="flex min-w-0 items-start gap-[2vmin]"
                >
                    <PlannedFace person={first} code={code} width={besideW} height={side} />
                    <PlannedWho person={first} meta={meta} />
                </div>
            );
        } else {
            const ph = Math.max(0, side - NAME_UNDER_PX - metaRoom);
            const pw = Math.min(rightW, Math.round(ph * 0.75));
            block = (
                <div
                    data-testid="planned-row"
                    data-name="under"
                    className="flex min-w-0 flex-col gap-[1.5vmin]"
                >
                    <PlannedFace person={first} code={code} width={pw} height={ph} />
                    <PlannedWho person={first} meta={meta} />
                </div>
            );
        }
    } else {
        const rh = Math.max(
            0,
            Math.floor((side - metaRoom - ROW_GAP_PX * (people.length - 1)) / people.length),
        );
        const pw = Math.round(rh * 0.75);
        block = (
            <>
                {people.map((person) => (
                    <div
                        key={person.worker_id}
                        data-testid="planned-row"
                        className="flex min-w-0 items-start gap-[2vmin]"
                        style={{ height: rh }}
                    >
                        <PlannedFace person={person} code={code} width={pw} height={rh} />
                        <PlannedWho person={person} />
                    </div>
                ))}
                {meta && <p className="text-st-body text-ink-muted">{meta}</p>}
            </>
        );
    }

    // The one line under the code: what to do, or — the moment there is one —
    // the server's word about a sign-in or a refusal, in its place.
    const under =
        qr.signedIn || qr.error ? (
            <LoginCaption qr={qr} />
        ) : (
            <p className="text-st-header font-semibold text-ink">Сісти за стіл з телефону</p>
        );

    return (
        <section
            ref={ref}
            aria-label="Код столу"
            data-testid="free-table-planned"
            className="grid h-full min-h-0 items-start"
            style={{ gridTemplateColumns: `${side}px minmax(0,1fr)`, columnGap: gap }}
        >
            <div className="flex flex-col gap-[1vmin]" style={{ paddingTop: HEAD_PX }}>
                <LoginSymbol sessionId={qr.sessionId} size="" side={side} />
                {under}
            </div>
            <div className="flex min-w-0 flex-col gap-[1.5vmin]">
                <p
                    className="flex items-end text-st-title font-bold text-ink"
                    style={{ minHeight: HEAD_PX - 40 }}
                >
                    {`Стіл «${tableLabel}» вільний`}
                </p>
                <span className="overline">Сьогодні за цим столом</span>
                {block}
            </div>
        </section>
    );
}

/**
 * The free table's whole work area («СК-17», the owner, 29.10.2026): with
 * nobody at the table, the table's one code IS the screen — large, with the
 * table's name and what to do next. The first seat replaces it, and the
 * header's «QR входу» takes over.
 *
 * Since «СК-23» one scan of it signs the phone in AND seats it here; the
 * badge and the password are the two ways in without a phone.
 *
 * Since «Р-27n» (P-165) it has two states. Nobody planned: the code in the
 * centre, the table's name, how to sit down, and who may
 * («Сідає будь-хто з постом: …»). Somebody planned: grid B (`PlannedTile`). A hidden or
 * archived person never reaches the plan block, so is neither named nor shown.
 */
export function LoginQrTile() {
    const login = useStationLogin();
    const setTileShown = login?.setTileShown;

    // Told before paint, so the header never draws «QR входу» for one frame
    // beside the code itself.
    useLayoutEffect(() => {
        if (!setTileShown) return;
        setTileShown(true);
        return () => setTileShown(false);
    }, [setTileShown]);

    if (!login || login.qr.locked) return null;

    const plan = login.plan ?? null;
    if (plan && plan.people.length > 0) {
        return (
            <PlannedTile
                qr={login.qr}
                tableLabel={login.tableLabel}
                code={login.code}
                plan={plan}
            />
        );
    }

    const posts = login.posts ?? [];
    return (
        <section
            aria-label="Код столу"
            data-testid="free-table-open"
            className="flex h-full min-h-0 items-center justify-center gap-[5vmin] portrait:flex-col"
        >
            <LoginSymbol
                sessionId={login.qr.sessionId}
                size="h-[min(60vmin,100%)] portrait:h-auto portrait:w-[min(60vmin,100%)]"
            />
            <div className="flex max-w-[34ch] flex-col gap-[2vmin]">
                <p className="text-st-battery font-bold text-ink">
                    {`Стіл «${login.tableLabel}» вільний`}
                </p>
                <p className="text-st-header font-semibold text-ink">Сісти за стіл з телефону</p>
                <p className="text-st-body text-ink">{HOW_TO}</p>
                {posts.length > 0 && (
                    <p className="text-st-body text-ink">
                        {`Сідає будь-хто з постом: ${posts.join(', ')}.`}
                    </p>
                )}
                {plan?.note && <p className="text-st-body text-ink-muted">{plan.note}</p>}
                <LoginCaption qr={login.qr} />
            </div>
        </section>
    );
}
