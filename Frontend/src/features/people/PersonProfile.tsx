import { useState, type ReactNode } from 'react';
import { QrCode } from 'lucide-react';

import { ApiError, isRetriable } from '@/api/client';
import type { PersonProfileData } from '@/api/people.api';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { Avatar, Badge, Button } from '@/components/ui';
import { MyBadge } from '@/MobileAuth/components/MyBadge';
import { describeSessionFailure } from '@/features/auth/sessionFailure';
import { shiftsWord, shortDay } from '@/MobileAuth/components/cabinetWords';
import { kyivClock, kyivISODate } from '@/features/control-panel/sections/production/kyivClock';
import { monthLabel } from '@/features/control-panel/sections/payments/payments.utils';
import { todayKyivISO } from '@/lib/date';
import { money } from '@/lib/money';

/**
 * Where the card is drawn: the drawer over any screen, the full page
 * (`/panel/people/:id`) and the phone's own «Профіль».
 */
export type ProfileMode = 'drawer' | 'page' | 'self';

interface PersonProfileProps {
    data: PersonProfileData;
    mode: ProfileMode;
}

/** «5,9» — a tempo in minutes with one decimal and the Ukrainian comma. */
function minutes(value: number): string {
    return value.toFixed(1).replace('.', ',');
}

/** «сьогодні 07:52» for today's line, «05.11 17:40» for an older one, Kyiv time. */
function journalStamp(iso: string | null): string {
    if (!iso) return '';
    const day = kyivISODate(iso);
    const time = kyivClock(iso);
    if (day === todayKyivISO()) return `сьогодні ${time}`;
    const [, month, date] = day.split('-');
    return `${date}.${month} ${time}`;
}

/** «Листопад, 6 змін» — the month's name to start a line, then its shifts. */
function monthLine(month: string, shifts: number): string {
    const [name = month] = monthLabel(`${month}-01`).split(' ');
    return `${name.charAt(0).toUpperCase()}${name.slice(1)}, ${shiftsWord(shifts)}`;
}

/** «Зварка 1_0 з 07:52» — the table the person holds and since when. */
function tableLine(table: PersonProfileData['person']['table']): string | null {
    return table ? `${table.label} з ${kyivClock(table.since)}` : null;
}

/** «12.11.2026» from the server's `YYYY-MM-DD`. */
function dayMonthYear(iso: string): string {
    const [year, month, date] = iso.split('-');
    return `${date}.${month}.${year}`;
}

/**
 * The one line an off-the-floor card carries under the name («Р-27k»): why
 * the person is on nobody's roster today, in place of the day block the
 * server does not send for them.
 */
function offRosterLine(off: NonNullable<PersonProfileData['off_roster']>): string {
    switch (off.reason) {
        case 'archived':
            // «К-N16b»: a failed trainee is a category of its own, and the
            // word «архів» is never written about him.
            if (off.archive_reason === 'internship_failed') {
                return off.since
                    ? `Не пройшов стажування, ${dayMonthYear(off.since)}`
                    : 'Не пройшов стажування';
            }
            return off.since ? `В архіві з ${dayMonthYear(off.since)}` : 'В архіві';
        case 'hidden':
            return 'Прихована у списках';
        case 'not_started':
            return off.since ? `Перший день — ${dayMonthYear(off.since)}` : 'Перший день попереду';
        case 'partner':
            return 'Партнер, не у штаті';
    }
}

interface ProfileLoadErrorProps {
    error: Error;
    onRetry: () => void;
    retrying: boolean;
    /** The phone's «Профіль» draws it a step smaller. */
    compact?: boolean;
}

/**
 * Why the card did not come, and a way out only where one exists («Р-27k»).
 *
 * A 4xx is the server's decision — a refusal says its cause in its own
 * sentence, and asking again would get the same sentence, so there is no
 * button for it (the frame's «Закрити» stays). A network failure or a 5xx
 * (nginx during a deploy swap, the application falling) is the server not
 * deciding, and «Спробувати ще раз» is the repair — `isRetriable`, the same
 * line invariant 29 draws for writes. A 5xx is said in the session screen's
 * words rather than as «API Error: 502».
 */
export function ProfileLoadError({ error, onRetry, retrying, compact }: ProfileLoadErrorProps) {
    const answered = !isRetriable(error);
    const message =
        error instanceof ApiError && error.status >= 500
            ? describeSessionFailure(error)
            : error.message;
    return (
        <div className={`flex flex-col items-start ${compact ? 'gap-2' : 'gap-3'}`}>
            <p
                role="alert"
                className={`m-0 font-semibold text-danger ${compact ? 'text-sm' : 'text-[15px]'}`}
            >
                {message}
            </p>
            {!answered && (
                <Button variant="secondary" size="sm" onClick={onRetry} isLoading={retrying}>
                    Спробувати ще раз
                </Button>
            )}
        </div>
    );
}

/** A section of the card: a small caps heading with a note on its right, then its lines. */
function Section({
    label,
    note,
    children,
}: {
    label: string;
    note?: string | undefined;
    children: ReactNode;
}) {
    return (
        <section aria-label={label} className="flex flex-col gap-2 border-t border-line pt-3.5">
            <h3 className="m-0 flex items-baseline justify-between gap-2 text-[11px] leading-tight font-semibold tracking-[0.08em] text-ink-subtle uppercase">
                {label}
                {note && (
                    <span className="font-medium tracking-normal tabular-nums normal-case">
                        {note}
                    </span>
                )}
            </h3>
            {children}
        </section>
    );
}

/** One «name · value» line of the rates. */
function Pair({ name, value }: { name: string; value: string }) {
    return (
        <div className="flex items-baseline justify-between gap-3 py-1 text-[14.5px] tabular-nums">
            <span className="min-w-0 text-ink-muted">{name}</span>
            <b className="shrink-0 font-semibold text-ink">{value}</b>
        </div>
    );
}

/**
 * One person, one card («Р-27» pass 3, S8c and S8 `self`).
 *
 * Every section is drawn only when its key arrived: the server leaves a key
 * `null` for a viewer without the right to it (`services/person_profile.py`),
 * so a foreman's card simply has no «Ставки» and nobody reads a dash as «0 ₴».
 * Nothing here is computed but the wording: the day is the roster's read, the
 * rates are «Щ»'s, the month is the phone's «Оплата» card's.
 *
 * A person off the floor today — archived, hidden, a first day ahead, an
 * outside partner — arrives with `off_roster` and no `today` («Р-27k»): one
 * line under the name says which, and there is no day block to draw.
 *
 * The badge is offered only where the server says a code may be shown — your
 * own phone badge, opened full-screen as on «Сьогодні». Nothing in the product
 * shows another person's code, so another person's card has no such button.
 */
export function PersonProfile({ data, mode }: PersonProfileProps) {
    const [badgeOpen, setBadgeOpen] = useState(false);
    const self = mode === 'self';
    const { person, today } = data;
    const post = person.posts[0];
    const photo = (size: 'thumb' | 'full') => workerPhotoUrl(person.id, size, person.photo_version);
    const table = tableLine(person.table);

    const meta = self
        ? [post, person.tab_no && `табельний № ${person.tab_no}`]
        : [
              person.tab_no && `табельний № ${person.tab_no}`,
              table,
              person.foreman && `бригадир ${person.foreman.full_name}`,
          ];
    const metaLine = meta.filter(Boolean).join(' · ');

    return (
        <div className={`flex min-w-0 flex-col ${self ? 'gap-3' : 'gap-4'}`}>
            <div className="flex min-w-0 items-center gap-4">
                <Avatar
                    name={person.full_name}
                    src={photo(self ? 'thumb' : 'full')}
                    {...(person.photo_version != null && { fullSrc: photo('full') })}
                    size={self ? 'lg' : 'xl'}
                />
                <div className="min-w-0 flex-1">
                    <h2
                        id="person-card-name"
                        className={`m-0 leading-tight font-bold tracking-[-0.01em] break-words text-ink ${
                            self ? 'text-xl' : 'text-[22px]'
                        }`}
                    >
                        {person.full_name}
                    </h2>
                    {data.off_roster && (
                        <p
                            data-off-roster
                            className="m-0 mt-1 text-[14.5px] leading-snug font-semibold text-ink-muted tabular-nums"
                        >
                            {offRosterLine(data.off_roster)}
                        </p>
                    )}
                    {!self && person.posts.length > 0 && (
                        <div className="mt-1.5 flex flex-wrap gap-1.5">
                            {person.posts.map((name) => (
                                <Badge key={name} size="sm" className="shrink-0 whitespace-nowrap">
                                    {name}
                                </Badge>
                            ))}
                        </div>
                    )}
                    {metaLine && (
                        <p className="m-0 mt-1.5 text-[13.5px] leading-snug text-ink-subtle tabular-nums">
                            {metaLine}
                        </p>
                    )}
                </div>
            </div>

            {data.badge.available &&
                (self ? (
                    <button
                        type="button"
                        onClick={() => setBadgeOpen(true)}
                        aria-label="Мій бейдж"
                        aria-describedby="profile-badge-helper"
                        className="flex min-h-[60px] w-full items-center gap-3.5 rounded-md bg-accent px-[18px] text-left text-on-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                    >
                        <QrCode size={28} aria-hidden="true" className="shrink-0" />
                        <span className="flex min-w-0 flex-col">
                            <span className="text-[19px] leading-tight font-bold">Мій бейдж</span>
                            <small
                                id="profile-badge-helper"
                                className="text-base leading-snug font-semibold"
                            >
                                показати код сканеру на столі
                            </small>
                        </span>
                    </button>
                ) : (
                    <Button
                        variant="secondary"
                        className="w-full"
                        onClick={() => setBadgeOpen(true)}
                    >
                        <QrCode size={16} aria-hidden="true" />
                        Бейдж — показати код
                    </Button>
                ))}

            {today && (
                <Section label={self ? 'Мій день' : 'Сьогодні'} note={shortDay(today.date)}>
                    <p className="m-0 flex flex-wrap items-baseline gap-x-2 tabular-nums">
                        <b
                            data-hero
                            className={`leading-none font-extrabold tracking-[-0.02em] text-ink ${
                                self ? 'text-[30px]' : 'text-[34px]'
                            }`}
                        >
                            {today.done}
                        </b>
                        <span className="text-[15px] font-semibold text-ink-muted">
                            {today.norm !== null
                                ? `з ${today.norm}${self ? '' : ' шт'} · норма ${today.unit_word}`
                                : `шт · ${today.unit_word} · норму для цього виробу не задано`}
                        </span>
                    </p>
                    {today.norm !== null && today.norm > 0 && (
                        <div
                            aria-hidden="true"
                            className="h-2.5 overflow-hidden rounded-sm bg-line"
                        >
                            <i
                                className="block h-full origin-left rounded-sm bg-accent"
                                style={{
                                    transform: `scaleX(${Math.min(1, today.done / today.norm)})`,
                                }}
                            />
                        </div>
                    )}
                    {self ? (
                        (table || today.tempo_min !== null) && (
                            <p className="m-0 text-sm text-ink-muted tabular-nums">
                                {table}
                                {table && today.tempo_min !== null && ' · '}
                                {today.tempo_min !== null && (
                                    <>
                                        темп{' '}
                                        <b className="font-semibold text-ink">
                                            {minutes(today.tempo_min)} хв/шт
                                        </b>
                                    </>
                                )}
                            </p>
                        )
                    ) : (
                        <>
                            {today.tempo_min !== null && (
                                <p className="m-0 text-sm text-ink-muted tabular-nums">
                                    Темп{' '}
                                    <b className="font-semibold text-ink">
                                        {minutes(today.tempo_min)} хв/шт
                                    </b>
                                </p>
                            )}
                            {today.forecast && (
                                <p
                                    data-forecast
                                    className="m-0 text-[13.5px] text-ink-subtle tabular-nums"
                                >
                                    {`за темпом норма о ${today.forecast.at_tempo} · з поправкою на вечір ≈ ${today.forecast.with_evening}`}
                                </p>
                            )}
                        </>
                    )}
                </Section>
            )}

            {(data.rates || data.month) && (
                <Section
                    label={self ? 'Мої ставки' : 'Ставки'}
                    note={self ? undefined : 'видно з правом «Оплати»'}
                >
                    {data.rates?.map((rate) => (
                        <Pair
                            key={`${rate.post ?? ''}-${rate.grade}`}
                            name={[rate.post, rate.grade].filter(Boolean).join(' · ')}
                            value={`${money(rate.hourly)}/год`}
                        />
                    ))}
                    {data.month && (
                        <Pair
                            name={monthLine(data.month.month, data.month.shifts)}
                            value={money(data.month.total)}
                        />
                    )}
                </Section>
            )}

            {data.journal && (
                <Section label="Журнал" note="останні три">
                    {data.journal.length === 0 ? (
                        <p className="m-0 text-sm text-ink-muted">Записів у журналі ще немає.</p>
                    ) : (
                        <ul className="m-0 flex list-none flex-col p-0">
                            {data.journal.map((line, index) => (
                                <li
                                    key={`${line.at ?? ''}-${index}`}
                                    className="grid grid-cols-[108px_minmax(0,1fr)] gap-2.5 py-1 text-[13.5px] leading-snug"
                                >
                                    <span className="whitespace-nowrap text-ink-subtle tabular-nums">
                                        {journalStamp(line.at)}
                                    </span>
                                    <span className="font-medium break-words text-ink">
                                        {line.text}
                                    </span>
                                </li>
                            ))}
                        </ul>
                    )}
                </Section>
            )}

            {badgeOpen && (
                <MyBadge
                    name={person.full_name}
                    post={post}
                    photoSrc={photo('full')}
                    onClose={() => setBadgeOpen(false)}
                />
            )}
        </div>
    );
}
