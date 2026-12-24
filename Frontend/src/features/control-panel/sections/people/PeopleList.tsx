import { Fragment, useMemo, useState } from 'react';

import type { StaffMember } from '@/api/admin.api';
import type { PhotoOnlyRow } from '@/features/control-panel/sections/people/photoOnly';
import { Avatar, Badge, Input } from '@/components/ui';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { formatStartDate, hasStarted, todayKyivISO } from '@/lib/date';
import { EMPLOYMENT_LABELS, EMPLOYMENT_TONE } from '@/lib/employment';
import { compareWorkers } from '@/lib/roles';
import { useSpecLabels } from '@/features/staff/useSpecLabels';

interface PeopleListProps {
    workers: StaffMember[];
    selectedId: number | null;
    onSelect: (id: number) => void;
    /**
     * «Ж-16b»: people this reader opens for the photograph alone, with their
     * place among the staff (`placePhotoOnly`). Marked «лише фото», without a
     * number: the server sends none.
     */
    photoOnly?: readonly PhotoOnlyRow[];
    onSelectPhotoOnly?: ((id: number) => void) | undefined;
    className?: string;
}

const NOBODY: readonly PhotoOnlyRow[] = [];

type Row = { staff: StaffMember; photo?: undefined } | { staff?: undefined; photo: PhotoOnlyRow };

const isPartner = (row: Row | undefined): boolean => !!row?.staff?.is_external;

/**
 * Everybody on the plant, findable.
 *
 * There was no search anywhere: the staff no longer fits on a screen, and the
 * only way to a person was to scroll a roster until their name went past. Both
 * fields people actually know are searched — the surname and the payroll number
 * — because «хто такий 014» is asked as often as «де Петренко».
 *
 * The order is `compareWorkers` and nothing else: post, then surname, then id.
 * No count of marks, no output, nothing that changes during a shift — this list
 * must look the same at 08:00 and at 16:00 (invariant 28).
 *
 * One exception, and it is not an order of the staff: an outside partner
 * («У-1», the order manager from Dnipro) is listed after everybody, under
 * «Зовнішні партнери». He is on no other list of the plant, and the
 * programmer, who alone gives and takes his post, has to find the card here.
 */
export default function PeopleList({
    workers,
    selectedId,
    onSelect,
    photoOnly = NOBODY,
    onSelectPhotoOnly,
    className = '',
}: PeopleListProps) {
    const [query, setQuery] = useState('');
    // The roster carries the stored code and no label, so the post under each
    // name is named here — from the dictionary first, «Е5».
    const specLabel = useSpecLabels();
    // Read once per render rather than per row: sixty people would otherwise
    // each ask the Intl formatter what day it is in Kyiv.
    const today = todayKyivISO();

    const found = useMemo(() => {
        const needle = query.trim().toLowerCase();
        const matched = needle
            ? workers.filter(
                  (w) =>
                      w.full_name.toLowerCase().includes(needle) ||
                      w.unique_code.toLowerCase().includes(needle),
              )
            : workers;
        const faces = photoOnly.filter((p) => p.full_name.toLowerCase().includes(needle));
        // A copy: `workers` is the query's cached array, and sorting in place
        // would reorder it for every other panel reading the same object.
        const rows: Row[] = [
            ...matched.map((staff) => ({ staff })),
            ...faces.map((photo) => ({ photo })),
        ];
        return rows.sort(
            (a, b) =>
                Number(isPartner(a)) - Number(isPartner(b)) ||
                compareWorkers(a.staff ?? a.photo, b.staff ?? b.photo),
        );
    }, [workers, photoOnly, query]);

    return (
        <div className={`flex flex-col gap-3 ${className}`}>
            <Input
                inputSize="sm"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Прізвище або табельний номер"
                aria-label="Пошук працівника"
            />
            <p className="text-xs font-semibold text-ink-muted">
                {query.trim() ? `Знайдено: ${found.length}` : `Усього: ${found.length}`}
            </p>
            {/* Its own scroll box, not the page's: the card on the right is
                taller than this list on a wide screen and shorter on a narrow
                one, and neither should drag the other. */}
            <div className="flex max-h-[70vh] flex-col gap-1 overflow-y-auto pr-1">
                {found.map((row, index) => {
                    if (row.photo) {
                        const { photo } = row;
                        return (
                            <button
                                key={photo.id}
                                type="button"
                                onClick={() => onSelectPhotoOnly?.(photo.id)}
                                className="flex w-full items-center justify-between gap-3 rounded-md border border-transparent px-3 py-2 text-left transition-colors hover:border-line-strong hover:bg-surface-raised"
                            >
                                <Avatar
                                    name={photo.full_name}
                                    src={workerPhotoUrl(photo.id, 'thumb', photo.photo_version)}
                                    size="sm"
                                />
                                <span className="min-w-0 flex-1">
                                    <span className="block truncate text-sm font-semibold text-ink">
                                        {photo.full_name}
                                    </span>
                                    <span className="block truncate text-xs text-ink-muted">
                                        {photo.post_label ?? specLabel('')}
                                    </span>
                                </span>
                                <Badge tone="neutral" size="sm">
                                    лише фото
                                </Badge>
                            </button>
                        );
                    }
                    const w = row.staff;
                    const isSelected = w.id === selectedId;
                    const firstPartner = isPartner(row) && !isPartner(found[index - 1]);
                    return (
                        <Fragment key={w.id}>
                            {firstPartner && (
                                <h3 className="mt-3 px-3 text-xs font-semibold text-ink-muted">
                                    Зовнішні партнери
                                </h3>
                            )}
                            <button
                                type="button"
                                aria-current={isSelected}
                                onClick={() => onSelect(w.id)}
                                className={`flex w-full items-center justify-between gap-3 rounded-md border px-3 py-2 text-left transition-colors ${
                                    isSelected
                                        ? 'border-accent bg-accent/10'
                                        : 'border-transparent hover:border-line-strong hover:bg-surface-raised'
                                }`}
                            >
                                {/* No `fullSrc` here, and it is not an oversight:
                                the row itself is the button that opens the
                                person, and a second button nested inside it is
                                invalid markup the keyboard cannot resolve. The
                                face at full size is one click further on, in
                                the dossier this row opens. */}
                                <Avatar
                                    name={w.full_name}
                                    src={workerPhotoUrl(w.id, 'thumb', w.photo_version)}
                                    size="sm"
                                />
                                <span className="min-w-0 flex-1">
                                    <span className="block truncate text-sm font-semibold text-ink">
                                        {w.full_name}
                                    </span>
                                    <span className="block truncate text-xs text-ink-muted">
                                        {specLabel(w.specialization)}
                                    </span>
                                </span>
                                {/* The number and how the office files the person,
                                one under the other on the right. Both are
                                paperwork about the same person, and neither
                                may push the surname — the thing being searched
                                for — out of a 320px column.

                                A badge here and only a wash on the attendance
                                screens: those answer «хто сьогодні є», and
                                sixty pills would bury the badge that answers
                                it. This list answers «хто ця людина», where
                                the filing is one of the three facts a row has.
                                Nothing at all when the key is absent — the
                                column rides on export_salary, and «не вказано»
                                is HR's business, listed by name in
                                «До заповнення» rather than repeated sixty
                                times here. */}
                                <span className="flex shrink-0 flex-col items-end gap-1">
                                    <span className="font-mono text-xs text-ink-muted">
                                        {w.unique_code}
                                    </span>
                                    {/* The one status word «Штат» carries, and the
                                    only one on any live screen («К-N16b»,
                                    owner 12.09.2026). A hire entered for next
                                    Monday is on this list and on no foreman's
                                    roster, which used to read as a person who
                                    had simply gone missing. Everybody else is
                                    here because they work here, and a badge
                                    saying «Працює» sixty times says nothing. */}
                                    {!hasStarted(w.starts_on, today) && w.starts_on && (
                                        <Badge tone="info" size="sm">
                                            Вийде {formatStartDate(w.starts_on)}
                                        </Badge>
                                    )}
                                    {w.employment_kind && (
                                        <Badge tone={EMPLOYMENT_TONE[w.employment_kind]} size="sm">
                                            {EMPLOYMENT_LABELS[w.employment_kind]}
                                        </Badge>
                                    )}
                                </span>
                            </button>
                        </Fragment>
                    );
                })}
                {found.length === 0 && (
                    <p className="px-3 py-6 text-center text-sm text-ink-muted">
                        Нікого не знайдено. Спробуйте частину прізвища або табельний номер.
                    </p>
                )}
            </div>
        </div>
    );
}
