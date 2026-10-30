import { useId, useMemo, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { AlertTriangle, ChevronDown, FileSpreadsheet } from 'lucide-react';

import {
    changesApi,
    exportFileName,
    type ChangeEntry,
    type ChangesFilter,
} from '@/api/changes.api';
import {
    Badge,
    Button,
    Card,
    EmptyState,
    Input,
    Select,
    Skeleton,
    useToast,
} from '@/components/ui';
import {
    filterEntries,
    groupByDay,
    KIND_TONE,
    kyivParts,
    shortStamp,
    versionLine,
} from '@/features/control-panel/changes/changesCodes';
import { useChanges } from '@/features/control-panel/changes/useChanges';
import { daysBeforeISO, todayKyivISO } from '@/lib/date';
import { plural } from '@/lib/plural';

/** The period the tab opens on: the last thirty days, today included. */
export const DEFAULT_DAYS = 30;

const defaultFilter = (today: string): ChangesFilter => ({
    from: daysBeforeISO(today, DEFAULT_DAYS - 1),
    to: today,
    kind: '',
    section: '',
});

/**
 * «Нововведення» — the director's and the programmer's section («Ю»).
 *
 * Every change on the site with its date, weekday, time, kind, section and
 * author, newest first and grouped by day; the version on top; a filter by
 * period, kind and section; and the same filter as a workbook. Nothing to
 * mark read here: this is the whole list, not a notice.
 */
export default function ChangesTab() {
    const toast = useToast();
    const today = todayKyivISO();
    const [filter, setFilter] = useState<ChangesFilter>(() => defaultFilter(today));
    const { data, isLoading, isError, error, refetch } = useChanges();

    const sectionNames = useMemo(
        () => new Map((data?.sections ?? []).map((s) => [s.id, s.label])),
        [data],
    );
    const kindNames = useMemo(
        () => new Map((data?.kinds ?? []).map((k) => [k.id, k.label])),
        [data],
    );
    const shown = useMemo(() => filterEntries(data?.entries ?? [], filter), [data, filter]);
    const groups = useMemo(() => groupByDay(shown), [shown]);

    const oldest = data?.entries[data.entries.length - 1];
    const download = useMutation({
        mutationFn: () =>
            changesApi.exportXlsx(
                filter,
                exportFileName(filter, oldest ? kyivParts(oldest.at).day : today, today),
            ),
        onError: (failure: Error) =>
            toast.error(
                failure.message || 'Не вдалося вивантажити нововведення. Спробуйте ще раз.',
                6000,
            ),
    });

    const set = (patch: Partial<ChangesFilter>) => setFilter((old) => ({ ...old, ...patch }));
    const badPeriod = filter.from !== '' && filter.to !== '' && filter.from > filter.to;

    if (isLoading) return <Skeleton lines={8} />;
    if (isError || !data) {
        return (
            <Card padding="md">
                <EmptyState
                    icon={<AlertTriangle size={20} aria-hidden="true" />}
                    title="Не вдалося завантажити нововведення"
                    description={error?.message || "Немає зв'язку із сервером."}
                    action={
                        <Button variant="secondary" onClick={() => void refetch()}>
                            Спробувати ще раз
                        </Button>
                    }
                />
            </Card>
        );
    }

    const newest = data.entries[0];
    return (
        <div className="flex min-w-0 flex-col gap-4">
            <Card padding="md">
                <h2 className="m-0 text-base font-semibold text-ink">
                    {versionLine(data.version, data.built_at)}
                </h2>
                <p className="m-0 mt-1 text-sm text-ink-muted">
                    {newest ? `Остання зміна ${shortStamp(newest.at)}` : 'Змін ще не записано'}
                </p>
            </Card>

            <Card padding="md">
                <div className="flex flex-col gap-4 lg:flex-row lg:flex-wrap lg:items-end">
                    <fieldset className="m-0 flex min-w-0 flex-col gap-2 border-0 p-0">
                        <legend className="mb-2 pl-2 overline">Період</legend>
                        <div className="flex flex-wrap items-center gap-2">
                            <div className="flex items-center gap-2 whitespace-nowrap">
                                <span className="text-sm text-ink-muted">від</span>
                                <div className="w-40">
                                    <Input
                                        type="date"
                                        inputSize="sm"
                                        aria-label="Період від"
                                        value={filter.from}
                                        max={filter.to || today}
                                        onChange={(e) => set({ from: e.target.value })}
                                    />
                                </div>
                            </div>
                            <div className="flex items-center gap-2 whitespace-nowrap">
                                <span className="text-sm text-ink-muted">до</span>
                                <div className="w-40">
                                    <Input
                                        type="date"
                                        inputSize="sm"
                                        aria-label="Період до"
                                        value={filter.to}
                                        min={filter.from || undefined}
                                        max={today}
                                        onChange={(e) => set({ to: e.target.value })}
                                    />
                                </div>
                            </div>
                            <Button
                                variant="ghost"
                                size="sm"
                                onClick={() => set({ from: '', to: '' })}
                                disabled={filter.from === '' && filter.to === ''}
                            >
                                весь час
                            </Button>
                        </div>
                    </fieldset>
                    <div className="w-full lg:w-48">
                        <Select
                            label="Тип"
                            selectSize="sm"
                            value={filter.kind}
                            onChange={(e) => set({ kind: e.target.value })}
                            options={[
                                { value: '', label: 'усі' },
                                ...data.kinds.map((k) => ({ value: k.id, label: k.label })),
                            ]}
                        />
                    </div>
                    <div className="w-full lg:w-56">
                        <Select
                            label="Розділ"
                            selectSize="sm"
                            value={filter.section}
                            onChange={(e) => set({ section: e.target.value })}
                            options={[
                                { value: '', label: 'усі' },
                                ...data.sections.map((s) => ({ value: s.id, label: s.label })),
                            ]}
                        />
                    </div>
                    <Button
                        variant="secondary"
                        className="lg:ml-auto"
                        isLoading={download.isPending}
                        disabled={badPeriod}
                        onClick={() => download.mutate()}
                    >
                        <FileSpreadsheet size={16} aria-hidden="true" />
                        Завантажити Excel
                    </Button>
                </div>
                {badPeriod && (
                    <p role="alert" className="m-0 mt-3 text-sm text-danger">
                        Початок періоду пізніше за кінець — виправте одну з дат.
                    </p>
                )}
                {!badPeriod && (
                    <p className="m-0 mt-3 text-sm text-ink-muted">
                        {`${shown.length} ${plural(shown.length, 'запис', 'записи', 'записів')} за цим фільтром`}
                    </p>
                )}
            </Card>

            {groups.length === 0 ? (
                <Card padding="md">
                    <EmptyState
                        title="За цей період змін не було"
                        description="Змініть період, тип чи розділ, або натисніть «весь час»."
                    />
                </Card>
            ) : (
                groups.map((group) => (
                    <section key={group.day} aria-label={group.heading}>
                        <h3 className="m-0 mb-2 text-sm font-semibold text-ink">{group.heading}</h3>
                        <Card padding="none">
                            <ul className="m-0 list-none p-0">
                                {group.entries.map((entry) => (
                                    <ChangeRow
                                        key={`${entry.at} ${entry.text}`}
                                        entry={entry}
                                        kindName={kindNames.get(entry.kind) ?? entry.kind}
                                        sectionName={
                                            sectionNames.get(entry.section) ?? entry.section
                                        }
                                    />
                                ))}
                            </ul>
                        </Card>
                    </section>
                ))
            )}
        </div>
    );
}

interface ChangeRowProps {
    entry: ChangeEntry;
    kindName: string;
    sectionName: string;
}

/**
 * One entry: time, kind chip, section, the one sentence and the signature
 * («Ю-8»). An entry with details ends in «Докладніше», which opens its lines
 * in place under the sentence; the open state lives here and is never kept.
 */
function ChangeRow({ entry, kindName, sectionName }: ChangeRowProps) {
    const [open, setOpen] = useState(false);
    const lines = entry.details ? entry.details.split('\n') : [];
    const detailsId = useId();
    return (
        <li className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-line px-4 py-3 text-sm last:border-b-0">
            <span className="tnum w-12 shrink-0 text-ink-muted">{kyivParts(entry.at).time}</span>
            <span className="shrink-0 md:w-28">
                <Badge tone={KIND_TONE[entry.kind] ?? 'neutral'} size="sm">
                    {kindName}
                </Badge>
            </span>
            <span className="shrink-0 font-semibold text-ink-muted md:w-40">{sectionName}</span>
            <span className="min-w-0 basis-full text-ink md:basis-0 md:flex-1">{entry.text}</span>
            <span className="shrink-0 text-ink-subtle">{entry.by}</span>
            {lines.length > 0 && (
                <Button
                    variant="ghost"
                    size="sm"
                    className="shrink-0"
                    aria-expanded={open}
                    aria-controls={detailsId}
                    onClick={() => setOpen((was) => !was)}
                >
                    {open ? 'Згорнути' : 'Докладніше'}
                    <ChevronDown
                        size={14}
                        aria-hidden="true"
                        className={open ? 'rotate-180' : undefined}
                    />
                </Button>
            )}
            {open && (
                <ul
                    id={detailsId}
                    className="m-0 basis-full list-disc pl-5 text-ink-muted md:ml-[calc(3rem+7rem+10rem+2.25rem)]"
                >
                    {lines.map((line, index) => (
                        // The lines never move; their order is their identity.
                        <li key={index}>{line}</li>
                    ))}
                </ul>
            )}
        </li>
    );
}
