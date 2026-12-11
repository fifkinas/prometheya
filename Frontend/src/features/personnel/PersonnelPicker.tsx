import type { StaffMember } from '@/api/admin.api';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { Avatar, Button, Input, LoadFailed, Skeleton } from '@/components/ui';
import { shortenName } from '@/features/control-panel/sections/director.utils';
import type { PickerGroup } from './personnelCodes';

interface PersonnelPickerProps {
    groups: PickerGroup[];
    query: string;
    onQuery: (query: string) => void;
    onPick: (worker: StaffMember) => void;
    onDone: () => void;
    loading: boolean;
    /** The roster's own refusal or a lost connection, said as it is. */
    failure: string | null;
    /** A list was read before: a failure then stands over it and does not replace it. */
    hasList: boolean;
    retrying: boolean;
    onRetry: () => void;
    /** «И-6d»: how many of the offered people the day's plan puts at a table. */
    counts?: { placed: number; total: number; without: number };
    /** The table a planned person is at, in words. */
    seatLabel?: (seat: NonNullable<PickerGroup['people'][number]['seat']>) => string;
}

/**
 * «Додати людину» («И-6»): the plant's people by post, in the roster's order.
 *
 * It stays open while cards are placed — a brigade is twenty people, and a
 * picker that closed after each one would be opened twenty times. Somebody
 * already on the board stays in the list, muted, with the reason.
 */
export default function PersonnelPicker({
    groups,
    query,
    onQuery,
    onPick,
    onDone,
    loading,
    failure,
    hasList,
    retrying,
    onRetry,
    counts,
    seatLabel,
}: PersonnelPickerProps) {
    return (
        <section aria-label="Додати людину" className="flex flex-col gap-3">
            <div className="flex items-center justify-between gap-2">
                <h2 className="m-0 text-sm font-semibold text-ink">Додати людину</h2>
                <Button size="sm" variant="secondary" onClick={onDone}>
                    Готово
                </Button>
            </div>
            <p className="m-0 text-xs text-ink-muted">
                Картка стає туди, де ви востаннє клацнули на дошці, наступна — під нею.
            </p>
            {counts && (
                <p className="m-0 text-sm font-semibold text-ink tnum">
                    {`Розставлено ${counts.placed} з ${counts.total}; без столу: ${counts.without}`}
                </p>
            )}
            <Input
                label="Пошук за прізвищем"
                inputSize="sm"
                value={query}
                onChange={(e) => onQuery(e.target.value)}
                autoComplete="off"
            />
            {failure && hasList && (
                <LoadFailed
                    text={`Список людей не оновився, показано останній: ${failure}`}
                    onRetry={onRetry}
                    busy={retrying}
                />
            )}
            {failure && !hasList ? (
                <LoadFailed text={`Список людей не завантажився: ${failure}`} onRetry={onRetry} />
            ) : loading ? (
                <Skeleton lines={6} />
            ) : groups.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">
                    {query.trim()
                        ? `Нікого з «${query.trim()}» у прізвищі чи імені.`
                        : 'У списку працівників нікого немає.'}
                </p>
            ) : (
                <div className="flex flex-col gap-4">
                    {groups.map((group) => (
                        <div key={group.label} className="flex flex-col gap-1">
                            <h3 className="m-0 text-xs font-medium uppercase tracking-wide text-ink-muted">
                                {group.label}
                            </h3>
                            <ul className="m-0 flex list-none flex-col gap-1 p-0">
                                {group.people.map(({ worker, placed, seat }) => (
                                    <li key={worker.id}>
                                        <button
                                            type="button"
                                            disabled={placed}
                                            onClick={() => onPick(worker)}
                                            className={`flex min-h-11 w-full items-center gap-2 rounded-md px-2 text-left text-sm hover:bg-surface-hover disabled:cursor-default disabled:text-ink-subtle disabled:hover:bg-transparent md:min-h-9 ${seat ? 'text-ink-subtle' : 'text-ink'}`}
                                        >
                                            <Avatar
                                                name={worker.full_name}
                                                src={workerPhotoUrl(
                                                    worker.id,
                                                    'thumb',
                                                    worker.photo_version,
                                                )}
                                                size="sm"
                                            />
                                            <span className="min-w-0 flex-1 truncate">
                                                {shortenName(worker.full_name)}
                                            </span>
                                            {seat ? (
                                                <span className="truncate text-xs text-ink-subtle">
                                                    {seatLabel ? seatLabel(seat) : 'за столом'}
                                                </span>
                                            ) : (
                                                placed && (
                                                    <span className="text-xs text-ink-subtle">
                                                        вже на дошці
                                                    </span>
                                                )
                                            )}
                                        </button>
                                    </li>
                                ))}
                            </ul>
                        </div>
                    ))}
                </div>
            )}
        </section>
    );
}
