import type React from 'react';
import { AlertTriangle, Eraser, Lock, MessageSquare, RefreshCw } from 'lucide-react';

import type { AttendanceHistoryEntry, DayExported, LiveAttendanceRow } from '@/api/director.api';
import { Badge, Button, Input, Select } from '@/components/ui';
import {
    REASON_LABELS,
    formatTime,
    markAuthor,
    shortenName,
} from '@/features/control-panel/sections/director.utils';
import {
    REASON_OPTIONS,
    draftFromMark,
    formatHistoryStamp,
    groupMarks,
    type OverrideDraft,
} from '@/features/control-panel/sections/dossier/attendance.utils';
import ExportedDayConfirm from '@/features/control-panel/sections/payments/ExportedDayConfirm';
import { formatFullDate } from '@/lib/date';

interface DossierAttendanceProps {
    /** The marks as they were when the dossier opened — a snapshot, on purpose. */
    record: LiveAttendanceRow | undefined;
    /** The durable log: who reset or overrode this person's days, and when. */
    history: AttendanceHistoryEntry[];
    /** The day the whole panel is showing — «Скинути явку» acts on it. */
    attDate: string;
    /**
     * Whether `attDate` is today («Р-27m»): today's block keeps its wording
     * and its 24-hour change list; another day is named in every line.
     */
    isToday?: boolean;
    /** The marks of a newly chosen day are still being read. */
    marksPending?: boolean;
    /** Whether `history` is the chosen day's whole list rather than the last 24 hours. */
    historyByDay?: boolean;
    /** «Х-9»: a write refused because the day is on Drive — its consequences. */
    exported?: DayExported | null;
    /** Resends the refused write with the confirmation and this reason. */
    onConfirmCorrection?: (reason: string) => void;
    isCorrecting?: boolean;
    /** The server's sentence after a confirmed correction. */
    corrected?: string | null;
    /** Whether the viewer holds `override_attendance` (batch 19). */
    canOverride: boolean;
    onRefresh: () => void;
    onReset: () => void;
    isResetting: boolean;
    /** The correction form, or null when there is no mark to start from. */
    draft: OverrideDraft | null;
    setDraft: (draft: OverrideDraft) => void;
    /**
     * «ДФ-3», D8: opens the form on a day nobody has marked, seeded present
     * at 9 hours («Присутній»). Without it an empty day offers no form at all.
     */
    onSeedDraft?: () => void;
    onSubmitOverride: () => void;
    /** «Закріпити цей варіант»: the lock, written with that variant's values. */
    onPickVariant: (draft: OverrideDraft) => void;
    isSubmitting: boolean;
    /** «ХК-6»: the door's line for the day (`DossierDoorLine`), drawn above the marks. */
    door?: React.ReactNode;
}

/**
 * Everything the dossier says about one person's day: what each foreman
 * marked, who has corrected it since, and the form that corrects it again.
 *
 * Presentational — every piece of state and every mutation stays in
 * `useWorkerDossier`, which owns the snapshot semantics these three blocks
 * depend on.
 */
export default function DossierAttendance({
    record,
    history,
    attDate,
    canOverride,
    onRefresh,
    onReset,
    isResetting,
    draft,
    setDraft,
    onSeedDraft,
    onSubmitOverride,
    onPickVariant,
    isSubmitting,
    door,
    isToday = true,
    marksPending = false,
    historyByDay = false,
    exported = null,
    onConfirmCorrection,
    isCorrecting = false,
    corrected = null,
}: DossierAttendanceProps) {
    // «Р-27m» (P-156 D4): a day is named «16.11.2026», never the ISO string.
    const day = formatFullDate(attDate);
    const groups = groupMarks(record);
    const marked = groups.some((group) => group.wins);
    // «ДФ-3», D8: nothing is being overwritten on a day nobody marked, so the
    // form says it writes the day rather than rewrites every foreman's mark.
    const emptyDay = groups.length === 0;
    // Offered only while the foremen still disagree: a locked day is already
    // settled (`has_conflict` is false under a lock), and one answer leaves
    // nothing to choose between.
    const pickable = canOverride && !!record?.has_conflict && groups.length > 1;

    return (
        <>
            {/* ATTENDANCE HISTORY */}
            <div className="bg-surface p-4 rounded-lg border border-surface-hover mb-6 shadow-inner">
                <div className="mb-3 flex items-center justify-between gap-2">
                    <span className="overline">
                        {isToday ? 'Відмітки за сьогодні' : `Відмітки за ${day}`}
                    </span>
                    {/* The dossier shows a snapshot from when it opened; this
                        pulls the marks the dashboard holds right now. */}
                    <Button variant="ghost" size="sm" onClick={onRefresh}>
                        <RefreshCw size={14} aria-hidden="true" />
                        Оновити
                    </Button>
                </div>
                {door}
                {/* The merge settles a disputed day by the director's rule
                    («Р-22»: «Система» → «Правила злиття явки»), and the variant
                    it settles to is marked below. The export itself says
                    nothing about the choice, so the disagreement has to be loud
                    here: the day to fix it is today, not when the report is
                    already out. */}
                {marksPending ? (
                    <p className="py-2 text-center text-sm text-ink-muted">
                        Читаємо відмітки за {day}…
                    </p>
                ) : (
                    <>
                        {record?.has_conflict && (
                            <div className="mb-3 flex items-start gap-2 rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-xs font-semibold text-danger">
                                <AlertTriangle
                                    size={14}
                                    aria-hidden="true"
                                    className="mt-0.5 shrink-0"
                                />
                                <span>
                                    {marked
                                        ? 'Бригадири не згодні. У звіт піде позначений варіант — так вирішує правило злиття явки.'
                                        : 'Бригадири не згодні. У звіт піде варіант за правилом злиття явки.'}
                                    {canOverride
                                        ? ' Якщо це не те, що потрібно, закріпіть інший варіант кнопкою в його рядку або перезапишіть явку нижче.'
                                        : ' Закріпити інший варіант може той, хто має право «Виправляє чужу явку, скидає день».'}
                                </span>
                            </div>
                        )}
                        {groups.length > 0 ? (
                            <div className="flex flex-col gap-2">
                                {groups.map((group) => {
                                    // Every mark in a group says the same thing; the
                                    // first carries the value for all of them.
                                    const m = group.first;
                                    const many = group.marks.length > 1;
                                    const locked = group.marks.find((mark) => mark.locked_at);
                                    const reasonKey = m.absence_reason || 'truancy';
                                    let absColor = 'border-danger text-danger';
                                    if (reasonKey === 'sick') absColor = 'border-info text-info';
                                    else if (reasonKey === 'vacation')
                                        absColor = 'border-success text-success';
                                    else if (reasonKey === 'personal')
                                        absColor = 'border-accent text-accent-text';

                                    const b = m.is_present
                                        ? {
                                              classes: 'border-success text-success',
                                              text: `Є (${formatTime(m.hours, m.minutes)})`,
                                          }
                                        : {
                                              classes: absColor,
                                              text: REASON_LABELS[reasonKey] || 'Прогул',
                                          };

                                    return (
                                        // The first mark's att_id: one attendance row
                                        // per foreman, so it is unique across groups.
                                        <div
                                            key={m.att_id}
                                            className={`bg-canvas px-4 py-2.5 rounded-md border-l-4 ${b.classes}`}
                                        >
                                            <div className="flex justify-between items-center gap-2">
                                                <span className="min-w-0 text-ink-muted text-sm font-semibold">
                                                    {group.marks
                                                        .map((mark) => markAuthor(mark))
                                                        .join(', ')}
                                                </span>
                                                <span className="flex shrink-0 items-center gap-2 whitespace-nowrap font-semibold text-sm">
                                                    {group.wins && (
                                                        <Badge tone="accent" size="sm">
                                                            У звіт піде
                                                        </Badge>
                                                    )}
                                                    {b.text}
                                                </span>
                                            </div>
                                            {group.marks
                                                .filter((mark) => mark.comment)
                                                .map((mark) => (
                                                    <div
                                                        key={mark.att_id}
                                                        className="mt-1 flex items-start gap-1 text-xs text-ink-muted"
                                                    >
                                                        <MessageSquare
                                                            size={12}
                                                            aria-hidden="true"
                                                            className="mt-0.5 shrink-0"
                                                        />
                                                        <span>
                                                            {many ? `${markAuthor(mark)}: ` : ''}
                                                            {mark.comment}
                                                        </span>
                                                    </div>
                                                ))}
                                            {/* «Перезаписати явку» used to look like it
                                        did nothing: the tablet's next autosave
                                        overwrote the mark within seconds and
                                        the screen said nothing about it. The
                                        mark is now immune, and this is where
                                        that is visible. Since «Х-8» (07.10.2026)
                                        the line names who overwrote it: the
                                        foremen above it are the shifts the
                                        lock landed in, nobody else's. */}
                                            {locked?.locked_at && (
                                                <div className="mt-1 flex items-start gap-1 text-xs font-semibold text-accent-text">
                                                    <Lock
                                                        size={12}
                                                        aria-hidden="true"
                                                        className="mt-0.5 shrink-0"
                                                    />
                                                    <span>
                                                        Перезаписано:{' '}
                                                        {locked.locked_by_name
                                                            ? shortenName(locked.locked_by_name)
                                                            : 'керівництво'}
                                                        , {formatHistoryStamp(locked.locked_at)} →{' '}
                                                        {b.text}. Бригадири більше не перезапишуть.
                                                    </span>
                                                </div>
                                            )}
                                            {pickable && (
                                                <Button
                                                    variant="outline"
                                                    size="sm"
                                                    className="mt-2"
                                                    onClick={() => onPickVariant(draftFromMark(m))}
                                                    disabled={isSubmitting}
                                                    aria-label={`Закріпити варіант «${b.text}» — ${group.marks
                                                        .map((mark) => markAuthor(mark))
                                                        .join(', ')}`}
                                                >
                                                    <Lock size={14} aria-hidden="true" />
                                                    Закріпити цей варіант
                                                </Button>
                                            )}
                                        </div>
                                    );
                                })}
                            </div>
                        ) : (
                            <div className="py-2 text-center">
                                <div className="text-ink-subtle text-sm font-semibold italic">
                                    {isToday
                                        ? 'Ніхто з бригадирів ще не відмітив працівника.'
                                        : `За ${day} відміток немає.`}
                                </div>
                                {/* «ДФ-3», D8: one person can be counted without a hand-in —
                            the route behind the form already writes a mark for a
                            person no shift holds («Х-8»). */}
                                {canOverride && !draft && onSeedDraft && (
                                    <Button size="sm" className="mt-3" onClick={onSeedDraft}>
                                        Поставити явку за {day}
                                    </Button>
                                )}
                            </div>
                        )}
                        {/* Offered whether there are marks or none — even an unmarked
                    day gets a tombstone, so the «авто-явка» cannot re-add the
                    person — but only to whoever may actually erase a day. */}
                        {canOverride && (
                            <Button
                                variant="outline"
                                size="sm"
                                className="mt-3 w-full"
                                onClick={onReset}
                                isLoading={isResetting}
                            >
                                <Eraser size={14} aria-hidden="true" />
                                Скинути явку за {day}
                            </Button>
                        )}
                    </>
                )}
            </div>

            {/* «Х-9» on the card («Р-27m», D6): a write on a day already on
                Drive comes back with its consequences, and this block is the
                confirmation — the same one «Оплати» draws. Never over
                another day's read: its button resends the refused write. */}
            {marksPending ? null : corrected ? (
                <p role="status" className="mb-6 text-sm font-semibold text-success">
                    {corrected}
                </p>
            ) : (
                exported &&
                onConfirmCorrection && (
                    <div className="mb-6">
                        <ExportedDayConfirm
                            facts={exported}
                            pending={isCorrecting}
                            onConfirm={onConfirmCorrection}
                        />
                    </div>
                )
            )}

            {/* CHANGE LOG — the worker-keyed history that survives the marks
                being deleted: every reset and override names its actor, so
                the director on duty is always findable.

                One day of it since 03.09.2026 (owner). The block answers
                «хто щойно це переписав», and a month of corrections turned
                that into a list to scroll; the line under it says where the
                rest went, because a list that quietly shortened is a list
                somebody thinks has lost something. */}
            {history.length > 0 && (
                <div className="bg-surface p-4 rounded-lg border border-surface-hover mb-6 shadow-inner">
                    <span className="overline mb-3 block">
                        {historyByDay ? `Зміни явки за ${day}` : 'Історія змін явки'}
                    </span>
                    <div className="flex flex-col gap-2">
                        {history.map((entry) => (
                            <div
                                key={entry.id}
                                className="bg-canvas px-4 py-2.5 rounded-md border-l-4 border-accent/60"
                            >
                                <div className="flex justify-between items-center gap-2">
                                    <span className="min-w-0 truncate text-sm font-semibold">
                                        {shortenName(entry.actor_name)}
                                    </span>
                                    <span className="text-xs text-ink-muted font-semibold shrink-0">
                                        {formatHistoryStamp(entry.created_at)}
                                    </span>
                                </div>
                                <div className="text-sm text-ink-muted mt-0.5">{entry.details}</div>
                            </div>
                        ))}
                    </div>
                    {/* «Журнал» is a tab of the person's card in «Люди», and
                        this block is also drawn inside the dashboard's dossier
                        dialog, which has no such tab — so the line names the
                        journal itself rather than a tab that may not be on
                        the screen the reader is looking at. */}
                    <p className="mt-3 text-xs text-ink-subtle">
                        {historyByDay
                            ? 'Показано всі зміни явки за цей день — решта в «Журналі» цієї людини.'
                            : 'Показано зміни за останню добу — давніші лишаються в «Журналі» цієї людини.'}
                    </p>
                </div>
            )}

            {/* ATTENDANCE CORRECTION — writes into EVERY foreman's shift */}
            {canOverride && draft && !marksPending && (
                <div className="bg-accent/5 p-5 rounded-lg border border-accent/30 mb-6">
                    <span className="overline mb-4 block">
                        {emptyDay ? `Явка за ${day}` : `Корекція явки за ${day} (всі бригадири)`}
                    </span>

                    <div className="flex gap-3 mb-4">
                        <Button
                            variant={draft.is_present ? 'success' : 'secondary'}
                            size="sm"
                            className="flex-1"
                            aria-pressed={draft.is_present}
                            onClick={() =>
                                setDraft({ ...draft, is_present: true, absence_reason: '' })
                            }
                        >
                            Присутній
                        </Button>
                        <Button
                            variant={!draft.is_present ? 'danger' : 'secondary'}
                            size="sm"
                            className="flex-1"
                            aria-pressed={!draft.is_present}
                            onClick={() =>
                                setDraft({ ...draft, is_present: false, hours: 0, minutes: 0 })
                            }
                        >
                            Відсутній
                        </Button>
                    </div>

                    {draft.is_present ? (
                        <div className="flex gap-3">
                            <Input
                                label="Годин:"
                                type="number"
                                inputSize="sm"
                                className="font-semibold"
                                value={draft.hours === 0 ? '' : draft.hours}
                                onChange={(e) =>
                                    setDraft({ ...draft, hours: Number(e.target.value) })
                                }
                            />
                            <Input
                                label="Хвилин:"
                                type="number"
                                inputSize="sm"
                                className="font-semibold"
                                value={draft.minutes === 0 ? '' : draft.minutes}
                                onChange={(e) =>
                                    setDraft({ ...draft, minutes: Number(e.target.value) })
                                }
                            />
                        </div>
                    ) : (
                        <div className="mt-2">
                            <Select
                                label="Причина відсутності:"
                                selectSize="sm"
                                className="font-semibold"
                                options={REASON_OPTIONS}
                                value={draft.absence_reason || 'sick'}
                                onChange={(e) =>
                                    setDraft({ ...draft, absence_reason: e.target.value })
                                }
                            />
                        </div>
                    )}

                    <Button
                        variant="outline"
                        className="mt-5 w-full"
                        onClick={onSubmitOverride}
                        isLoading={isSubmitting}
                    >
                        {emptyDay
                            ? `Записати явку за ${day}`
                            : `Перезаписати явку за ${day} в усіх бригадирів`}
                    </Button>
                </div>
            )}
        </>
    );
}
