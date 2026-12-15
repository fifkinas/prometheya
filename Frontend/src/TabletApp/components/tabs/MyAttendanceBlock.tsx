import { Lock } from 'lucide-react';

import { Avatar, Input, Select, Switch } from '@/components/ui';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { getWorkerSpec } from '@/lib/roles';
import type { WorkerInfo } from '@/types';

import type { AttendanceRecord } from '@/TabletApp/components/tabs/AttendanceTab';

interface MyAttendanceBlockProps {
    /** The person holding the tablet. Rendered only when the roster has them. */
    me: WorkerInfo;
    record: AttendanceRecord | undefined;
    minuteOptions: { value: number; label: string }[];
    toggleAttendance: (workerId: number) => void;
    handleHoursChange: (workerId: number, value: string) => void;
    handleHoursBlur: (workerId: number) => void;
    handleMinutesChange: (workerId: number, value: number) => void;
}

/**
 * «Моя явка»: the foreman's own hours, above the crew rather than inside it.
 *
 * Until 27.08.2026 a foreman's presence was written for him by the act of
 * submitting the shift — nine hours, every time, whatever the day had actually
 * been. Seniors and anyone who runs the plant from a desk had no row at all.
 * The owner's instruction that day was that they record their own hours like
 * everybody else.
 *
 * Above the list and not a row in it, for two reasons. It is the one line on
 * this screen the reader is answerable for themselves, and a row inside the
 * roster can be hidden by a post filter or a search — a day quietly missing
 * from the timesheet because a chip was tapped last week is exactly the
 * failure the tablet's persisted filters have caused before.
 *
 * No separate write path: the same handlers the crew rows use, so the mark
 * lands through /shift/{id}/attendance/{worker_id} with its post stamp, its
 * `marked_at` and its journal line, and it goes to the export with the shift.
 */
export default function MyAttendanceBlock({
    me,
    record,
    minuteOptions,
    toggleAttendance,
    handleHoursChange,
    handleHoursBlur,
    handleMinutesChange,
}: MyAttendanceBlockProps) {
    // No row means the question has not been answered — never «present, nine
    // hours». It used to read `record?.isPresent ?? true`, so an untouched
    // block drew itself switched on and full: the one line on this screen the
    // reader is answerable for was the one line that answered itself. Since
    // 28.08.2026 the shift will not go in until this is filled, so the block
    // has to look unfilled when it is.
    const isMarked = record !== undefined;
    const isPresent = record?.isPresent ?? false;
    const isLocked = Boolean(record?.lockedAt);

    return (
        <section
            aria-label="Моя явка"
            className={`mb-4 rounded-lg border p-3 sm:p-4 ${
                isMarked ? 'border-accent/30 bg-accent/5' : 'border-2 border-warning bg-warning/10'
            }`}
        >
            <div className="flex flex-wrap items-center gap-3">
                <Avatar
                    name={me.full_name}
                    src={workerPhotoUrl(me.id, 'thumb', me.photo_version)}
                    fullSrc={workerPhotoUrl(me.id, 'full', me.photo_version)}
                    size="md"
                />
                {/* A basis lets the hours and the switch drop to a second line
                    on a phone instead of cutting the name to three letters. */}
                <div className="min-w-0 grow basis-40">
                    <p
                        className={`mb-0 flex items-center gap-2 text-sm font-semibold ${
                            isMarked ? 'text-ink' : 'text-warning'
                        }`}
                    >
                        {isMarked ? 'Моя явка' : 'Відмітьте свою явку'}
                        {isLocked && (
                            <Lock size={14} aria-hidden="true" className="shrink-0 text-warning" />
                        )}
                    </p>
                    <p className="mb-0 truncate text-xs text-ink-muted">
                        {me.full_name} · {getWorkerSpec(me)}
                    </p>
                </div>

                <div className="ml-auto flex shrink-0 items-center gap-2">
                    {isPresent && (
                        <>
                            <div className="w-16">
                                <Input
                                    inputSize="sm"
                                    aria-label="Мої години"
                                    type="text"
                                    inputMode="numeric"
                                    pattern="[0-9]*"
                                    disabled={isLocked}
                                    value={record?.hours ?? 9}
                                    onChange={(e) => handleHoursChange(me.id, e.target.value)}
                                    onBlur={() => handleHoursBlur(me.id)}
                                    className="tnum h-11 px-2 text-center"
                                />
                            </div>
                            <span
                                aria-hidden="true"
                                className="text-sm font-semibold text-ink-muted"
                            >
                                :
                            </span>
                            <div className="w-[4.75rem]">
                                <Select
                                    selectSize="sm"
                                    aria-label="Мої хвилини"
                                    disabled={isLocked}
                                    value={record?.minutes ?? 0}
                                    onChange={(e) =>
                                        handleMinutesChange(me.id, parseInt(e.target.value))
                                    }
                                    options={minuteOptions}
                                    className="tnum h-11 pl-2 pr-7 text-center"
                                />
                            </div>
                        </>
                    )}
                    <Switch
                        className="shrink-0"
                        label={<span className="sr-only">Я сьогодні на роботі</span>}
                        disabled={isLocked}
                        checked={isPresent}
                        onChange={() => toggleAttendance(me.id)}
                    />
                </div>
            </div>

            {isLocked && (
                <p className="mt-2 mb-0 text-xs text-warning">
                    Вашу явку закріпив керівник: змінити її може лише він.
                </p>
            )}

            {/* Says what the refusal at «Зберегти зміну» will say, before the
                foreman walks into it at the end of the day. */}
            {!isMarked && !isLocked && (
                <p className="mt-2 mb-0 text-xs text-ink-muted">
                    Поки ви не відмітили себе, зміну здати не вийде.
                </p>
            )}
        </section>
    );
}
