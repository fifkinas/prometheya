import { useId, useMemo, useState } from 'react';

import { Avatar, Button, Input, Skeleton } from '@/components/ui';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { compareWorkers } from '@/lib/roles';
import type { WorkerInfo } from '@/types';

/**
 * Whom the worker labels are printed for, and the three answers that travel
 * with that choice.
 *
 * It lived inside `PrintPanel.tsx` until «Л-1» (12.09.2026), when the cabinet's
 * «Друк» tab grew the same list: a senior prints for his own people from his
 * own phone now, and the panel on the wall tablet is no longer the only place
 * that asks the question. Two screens asking it with two lists would be two
 * lists to keep in step. The three answers that travel beside the picker — the
 * two label roles, the run clamp and the sentence under «Роль» — live in
 * `printTargets.ts`, which both screens import with it.
 *
 * It was a `<Select>` of «ПІБ — № код» until «К-N8» (owner, 11.09.2026,
 * question 13 (a)): faces, names and numbers, searchable, and picking one is
 * all it does. The rows are the roster `GET /foreman/workers` already sends —
 * narrowed by `foreman_service.reach_of`, the same rule the print route reads,
 * so no row is a person the printer will refuse.
 *
 * Choosing only, never editing. A post is changed by the foreman or HR from
 * the dossier (`register_workers`), and nothing here suggests otherwise: the
 * row opens nothing and there is no pencil on it. The «Роль» dropdown under
 * the list says it in words too (review of «К-N8», 11.09.2026): its two
 * options are the post labels of `solderer` and `welder` letter for letter,
 * so a senior who has just tapped a face can read «Роль: Зварник» as setting
 * that man's post, when all it picks is which of the two stickers comes out.
 *
 * Ordered by `compareWorkers`, like every list of people (invariant 28). The
 * dropdown sorted by the name alone and without the 'uk' locale.
 *
 * Three states before the rows, and they are told apart (review of «К-N8»,
 * 11.09.2026): no answer yet is a skeleton, a failed load says so with the
 * server's sentence and a way to ask again, and only a roster that came back
 * empty says nobody has been added. The panel used to show that last line for
 * all three, sending a senior whose request had failed to HR for people who
 * were already there. A roster already on screen stays when a later refetch
 * fails, since it is still the list he was choosing from.
 *
 * «Ч-4» (owner, 15.10.2026): the holder himself is the FIRST row, «Я — …»,
 * whenever the screen passes `self`. The roster is the attendance list, which
 * drops the holder's own row unless «Може відмічати себе» is on — so a senior
 * with the switch off had no row of his own and walked to the phone for every
 * label of his. The server always prints for oneself
 * (`printer_service.assert_may_print_for`); the row is built from the session,
 * not the roster, and his own row is left out of the roster below it so he is
 * never offered twice. `showRoster={false}` is the screen with no reach: the
 * self row alone, no search and no roster states.
 */

export default function PrintTargetList({
    workers,
    loadError,
    onRetry,
    selectedCode,
    onSelect,
    error,
    self = null,
    showRoster = true,
}: {
    /** `undefined` until the roster has arrived. */
    workers: WorkerInfo[] | undefined;
    loadError: Error | null;
    onRetry: () => void;
    selectedCode: string;
    onSelect: (code: string) => void;
    error: string | null;
    /** The holder, from the session — drawn first as «Я — …» («Ч-4»). */
    self?: { code: string; fullName: string } | null;
    /** False when the holder prints for nobody else: the self row alone. */
    showRoster?: boolean;
}) {
    const [query, setQuery] = useState('');
    const labelId = useId();
    const errorId = useId();

    // Hidden people and rows without a code are nobody a label can carry —
    // and neither is a row the server has flagged as outside this caller's
    // print reach («Р-2»). The roster arrives as the attendance list, which
    // carries management so that the director's day can be marked, so a senior
    // was offered the director's card with a «Друк» button under it. `!== false`
    // rather than `=== true`: an older server sends no flag at all, and a
    // silent empty list would be the worse of the two wrongs.
    const roster = useMemo(
        () =>
            (Array.isArray(workers) ? workers : []).filter(
                (w: WorkerInfo) =>
                    w &&
                    !w.is_hidden &&
                    w.unique_code &&
                    w.can_print_for !== false &&
                    // His own row, when the switch put him in the roster, is
                    // the «Я — …» row above it.
                    w.unique_code !== self?.code,
            ),
        [workers, self?.code],
    );

    // Whom the labels will go to, looked up in the whole roster rather than
    // the filtered rows: a search can hide the picked card, and a pick can be
    // scrolled out of the list box, while the print button still prints for
    // him.
    const picked = selectedCode ? roster.find((w) => w.unique_code === selectedCode) : undefined;
    const pickedSelf = selectedCode !== '' && selectedCode === self?.code;

    const found = useMemo(() => {
        // «№ 014» is how the number is printed, so it is also how somebody may
        // type it.
        const needle = query.trim().toLowerCase().replace(/^№\s*/, '');
        const matched = needle
            ? roster.filter(
                  (w) =>
                      w.full_name.toLowerCase().includes(needle) ||
                      w.unique_code.toLowerCase().includes(needle),
              )
            : roster;
        // A copy: with no needle `matched` is the memo above, and sorting it in
        // place would reorder the list the filter reads next time.
        return [...matched].sort(compareWorkers);
    }, [roster, query]);

    return (
        <div
            role="group"
            aria-labelledby={labelId}
            aria-describedby={error ? errorId : undefined}
            className="flex w-full min-w-0 flex-col gap-2"
        >
            <span id={labelId} className="pl-2 overline">
                Працівник
            </span>

            {/* The holder first, whatever the roster holds or whether it came
                at all: no photo is fetched, the session carries no id for it. */}
            {self && (
                <ul aria-label="Ваші етикетки" className="m-0 flex list-none flex-col p-1">
                    <li
                        className={`flex min-h-14 items-center gap-3 rounded-md border px-3 py-2 transition-colors ${
                            pickedSelf
                                ? 'border-accent bg-accent/10'
                                : 'border-line hover:border-line-strong hover:bg-surface-raised'
                        }`}
                    >
                        <Avatar name={self.fullName} size="md" />
                        <button
                            type="button"
                            aria-pressed={pickedSelf}
                            onClick={() => onSelect(self.code)}
                            className="-my-2 min-w-0 flex-1 rounded-md py-2 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                        >
                            <span className="block truncate text-base font-semibold text-ink">
                                Я - {self.fullName}
                            </span>
                            <span className="tnum block text-sm text-ink-muted">№ {self.code}</span>
                        </button>
                    </li>
                </ul>
            )}

            {showRoster && (
                <>
                    {/* No autofocus: on a phone the keyboard would open over the list
                this field exists to narrow down. */}
                    <Input
                        type="search"
                        inputMode="search"
                        aria-label="Пошук працівника за прізвищем або табельним номером"
                        placeholder="Пошук: прізвище або номер…"
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                        onKeyDown={(e) => {
                            // Enter in a field inside a form submits the form, which
                            // here would print for whoever was picked before the
                            // search. It picks the only match instead, and with more
                            // than one on screen it leaves the choice to a tap.
                            if (e.key !== 'Enter') return;
                            e.preventDefault();
                            const only = found.length === 1 ? found[0] : undefined;
                            if (only) onSelect(only.unique_code);
                        }}
                    />

                    {workers === undefined && loadError ? (
                        // The server's own sentence, word for word (invariant 29), with
                        // the way to ask again directly under it. `type="button"`: a
                        // kit button inside the print form would otherwise submit it.
                        <div className="flex flex-col items-start gap-2 px-2 py-2">
                            <p className="m-0 text-sm font-semibold text-danger">
                                Список працівників не завантажився: {loadError.message}
                            </p>
                            <Button type="button" variant="secondary" size="sm" onClick={onRetry}>
                                Спробувати ще раз
                            </Button>
                        </div>
                    ) : workers === undefined ? (
                        <Skeleton lines={3} className="h-14 w-full" />
                    ) : roster.length === 0 ? (
                        <p className="m-0 px-2 py-4 text-sm text-ink-muted">
                            У списку ще нікого немає. Працівників додає бригадир або відділ кадрів.
                        </p>
                    ) : found.length === 0 ? (
                        <p className="m-0 px-2 py-4 text-sm text-ink-muted">
                            Нікого не знайдено. Спробуйте частину прізвища або табельний номер.
                        </p>
                    ) : (
                        // Its own scroll box: the director's roster is the whole plant,
                        // and the role, the run and the preview below have to stay a
                        // short scroll away on a phone. The padding keeps the focus
                        // ring of the first and last row inside the clipped box.
                        <ul
                            aria-labelledby={labelId}
                            className="m-0 flex max-h-[50vh] list-none flex-col gap-2 overflow-y-auto p-1"
                        >
                            {found.map((w) => {
                                const isSelected = w.unique_code === selectedCode;
                                // A 56px row with a 48px face: tapped with a thumb,
                                // often in a glove. The face is its own button beside
                                // the row rather than inside it («Р-11») — a button
                                // within a button is markup the keyboard cannot
                                // resolve, so the row lost its outer element and the
                                // two controls became siblings. The border and the
                                // hover live on the `li` now, so the row still reads
                                // and highlights as one thing.
                                return (
                                    <li
                                        key={w.id}
                                        className={`flex min-h-14 items-center gap-3 rounded-md border px-3 py-2 transition-colors ${
                                            isSelected
                                                ? 'border-accent bg-accent/10'
                                                : 'border-line hover:border-line-strong hover:bg-surface-raised'
                                        }`}
                                    >
                                        <Avatar
                                            name={w.full_name}
                                            src={workerPhotoUrl(w.id, 'thumb', w.photo_version)}
                                            fullSrc={workerPhotoUrl(w.id, 'full', w.photo_version)}
                                            size="md"
                                        />
                                        <button
                                            type="button"
                                            aria-pressed={isSelected}
                                            onClick={() => onSelect(w.unique_code)}
                                            className="-my-2 min-w-0 flex-1 rounded-md py-2 text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                                        >
                                            <span className="block truncate text-base font-semibold text-ink">
                                                {w.full_name}
                                            </span>
                                            <span className="tnum block text-sm text-ink-muted">
                                                № {w.unique_code}
                                            </span>
                                        </button>
                                    </li>
                                );
                            })}
                        </ul>
                    )}
                </>
            )}

            {/* Always mounted, only the sentence inside it conditional: a live
                region inserted in the same commit as its text is routinely not
                announced, and this line exists to be heard exactly when a
                search has hidden the picked card (review of «К-N8»,
                11.09.2026). Empty, it is a flex item of no height. */}
            <p aria-live="polite" className="m-0 pl-2 text-sm text-ink">
                {pickedSelf && self && (
                    <>
                        Обрано: <span className="font-semibold">ви самі</span>,{' '}
                        <span className="tnum">№ {self.code}</span>
                    </>
                )}
                {picked && (
                    <>
                        Обрано: <span className="font-semibold">{picked.full_name}</span>,{' '}
                        <span className="tnum">№ {picked.unique_code}</span>
                    </>
                )}
            </p>

            {error && (
                <p id={errorId} role="alert" className="pl-2 text-xs font-semibold text-danger">
                    {error}
                </p>
            )}
        </div>
    );
}
