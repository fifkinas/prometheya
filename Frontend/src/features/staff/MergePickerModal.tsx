import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { staffKeys } from '@/api/queryKeys';
import { staffApi } from '@/api/staff.api';
import { Button, EmptyState, Input, LoadFailed, Modal, Skeleton } from '@/components/ui';
import { useStaffQuery } from '@/features/staff/api/staffQueries';
import { compareWorkers } from '@/lib/roles';

interface Candidate {
    id: number;
    full_name: string;
    unique_code: string;
    archived: boolean;
}

interface MergePickerModalProps {
    isOpen: boolean;
    /** The card the merge starts from — the one that goes. */
    workerId: number;
    workerName: string;
    onClose: () => void;
    onPick: (keptId: number) => void;
}

/**
 * «Об’єднати з іншою карткою…» (P-159 amendment 2, S3) asks which card stays:
 * the matcher's candidates first, then a search over the roster by name or
 * number. The pick opens «Об’єднання карток».
 */
export default function MergePickerModal({
    isOpen,
    workerId,
    workerName,
    onClose,
    onPick,
}: MergePickerModalProps) {
    const [query, setQuery] = useState('');
    const similar = useQuery({
        queryKey: staffKeys.similar(workerName, workerId),
        queryFn: () => staffApi.findSimilar(workerName, workerId),
        enabled: isOpen,
    });
    const roster = useStaffQuery(isOpen);

    const candidates: Candidate[] = useMemo(
        () =>
            (similar.data?.matches ?? []).map((m) => ({
                id: m.id,
                full_name: m.full_name,
                unique_code: m.unique_code,
                archived: m.archived,
            })),
        [similar.data],
    );
    const found: Candidate[] = useMemo(() => {
        const needle = query.trim().toLowerCase();
        if (!needle) return [];
        const offered = new Set(candidates.map((c) => c.id));
        return [...(roster.data ?? [])]
            .filter((w) => w.id !== workerId && !offered.has(w.id))
            .filter((w) => `${w.full_name} ${w.unique_code}`.toLowerCase().includes(needle))
            .sort(compareWorkers)
            .slice(0, 20)
            .map((w) => ({
                id: w.id,
                full_name: w.full_name,
                unique_code: w.unique_code,
                archived: false,
            }));
    }, [roster.data, query, candidates, workerId]);

    const row = (c: Candidate) => (
        <li key={c.id}>
            <button
                type="button"
                onClick={() => onPick(c.id)}
                className="flex min-h-11 w-full items-center justify-between gap-3 rounded-md border border-line bg-surface-raised px-3 py-2 text-left hover:bg-surface-hover focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
            >
                <span className="min-w-0 break-words text-ink">{c.full_name}</span>
                <span className="shrink-0 font-mono text-sm text-ink-muted">
                    № {c.unique_code}
                    {c.archived && ' · в архіві'}
                </span>
            </button>
        </li>
    );

    return (
        <Modal
            isOpen={isOpen}
            onClose={onClose}
            title="Яка картка залишається?"
            description={`Картка «${workerName}» буде видалена, її записи перейдуть на вибрану.`}
            size="md"
            footer={
                <Button variant="secondary" onClick={onClose}>
                    Не об’єднувати
                </Button>
            }
        >
            <div className="flex flex-col gap-4">
                <section className="flex flex-col gap-2">
                    <h3 className="m-0 text-sm font-semibold text-ink">Схожі картки</h3>
                    {similar.isLoading && <Skeleton lines={2} />}
                    {similar.isError && (
                        <LoadFailed
                            text={`Не вдалося знайти схожі картки: ${similar.error.message}`}
                            busy={similar.isFetching}
                            onRetry={() => void similar.refetch()}
                        />
                    )}
                    {similar.isSuccess && candidates.length === 0 && (
                        <p className="m-0 text-sm text-ink-muted">Схожих карток немає</p>
                    )}
                    {candidates.length > 0 && (
                        <ul className="m-0 flex list-none flex-col gap-2 p-0">
                            {candidates.map(row)}
                        </ul>
                    )}
                </section>
                <section className="flex flex-col gap-2">
                    <Input
                        inputSize="sm"
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                        placeholder="Прізвище або табельний номер"
                        aria-label="Пошук картки, що залишається"
                    />
                    {query.trim() !== '' && found.length === 0 && !roster.isLoading && (
                        <EmptyState
                            title="Нікого не знайдено"
                            description={`За запитом «${query.trim()}» у списку нікого немає.`}
                        />
                    )}
                    {found.length > 0 && (
                        <ul className="m-0 flex list-none flex-col gap-2 p-0">{found.map(row)}</ul>
                    )}
                </section>
            </div>
        </Modal>
    );
}
