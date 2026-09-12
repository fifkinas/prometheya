import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { directorApi, type UploadDay } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Input, Switch, useToast } from '@/components/ui';
import { plural } from '@/lib/plural';

/**
 * «Вивантаження на Google Диск» — inside the «Закриття дня» fold.
 *
 * The owner, 29.08.2026, asked for two controls at once: a way to say «not
 * today» before the evening export runs, and a standing choice of the weekdays
 * whose reports go to Google Drive at all.
 *
 * Both controls stop the UPLOAD and nothing else. The day is still closed, the
 * workbooks are still built and the office copy is still printed — a skipped
 * day is a quiet folder, not a day the plant did no paperwork. The helper text
 * under the switches says so, because «пропустити» read on its own is exactly
 * the sentence somebody would expect to mean the opposite.
 *
 * It lives here rather than in a settings screen because the question is asked
 * while looking at the day: the person who has just decided not to send today's
 * report is standing at «Закриття дня» when they decide it.
 *
 * «К-N1» (owner, 11.09.2026) added the third control: a pause of up to two
 * weeks, set in one press. While it runs, the card says which day the files
 * come back on rather than that today was skipped — «до 14.09» is the thing
 * somebody looking for a missing report needs, and «сьогодні пропущено» said
 * four evenings running answers nothing. The one-day button stays because it
 * is the press the plant makes most often.
 */
const DAYS: readonly { id: UploadDay; label: string; full: string }[] = [
    { id: 'upload_mon', label: 'Пн', full: 'понеділок' },
    { id: 'upload_tue', label: 'Вт', full: 'вівторок' },
    { id: 'upload_wed', label: 'Ср', full: 'середа' },
    { id: 'upload_thu', label: 'Чт', full: 'четвер' },
    { id: 'upload_fri', label: 'Пт', full: "п'ятниця" },
    { id: 'upload_sat', label: 'Сб', full: 'субота' },
    { id: 'upload_sun', label: 'Нд', full: 'неділя' },
];

// The bounds the server refuses outside of, stated here as well so the panel
// can say so before the request rather than after it.
const MIN_PAUSE = 1;
const MAX_PAUSE = 14;

/** «2026-09-14» as «14.09» — how a date is written on a Ukrainian screen. */
const dayMonth = (iso: string) => `${iso.slice(8, 10)}.${iso.slice(5, 7)}`;

export default function DriveUploadSchedule() {
    const toast = useToast();
    const queryClient = useQueryClient();

    const { data: settings } = useQuery({
        queryKey: directorKeys.exportSettings(),
        queryFn: () => directorApi.getExportSettings(),
    });

    const save = useMutation({
        // Wrapped rather than passed by reference: react-query hands the
        // mutation function a second argument of its own, and this one would
        // then be one optional parameter away from receiving it as a payload.
        mutationFn: (patch: Parameters<typeof directorApi.saveExportSettings>[0]) =>
            directorApi.saveExportSettings(patch),
        // The answer is the whole row, so the cache is set from what the server
        // confirmed rather than from what was clicked (invariant 29). A refused
        // write leaves every switch exactly where it was.
        onSuccess: (data) => queryClient.setQueryData(directorKeys.exportSettings(), data),
        onError: (error: Error) => toast.error(error.message || 'Не вдалося зберегти', 6000),
    });

    // A string and not a number: an emptied number field reads as NaN, and a
    // field that refuses to be emptied cannot be retyped.
    const [pauseDays, setPauseDays] = useState('');

    if (!settings) return null;

    // The pair is a closed range and an absent end means that one day — the
    // shape every row written before «К-N1» has, and the same resolution the
    // service does on its side.
    //
    // Closed at BOTH ends here too, and that is the whole care of these three
    // lines. `upload_blocked_reason` still refuses the upload on the last day
    // of a pause, so a card that read the range half-open would spend that one
    // day offering «Пропустити сьогодні» over a pause the server is still
    // keeping — on the day somebody is most likely to be asking when the
    // reports come back.
    const start = settings.skip_upload_date;
    const end = settings.skip_upload_until ?? start;
    const inPause = Boolean(start && end && start <= settings.today && settings.today <= end);
    // A pause of exactly one day is «Пропустити сьогодні» and keeps that
    // wording; anything longer is named by the day the files come back.
    const skippedToday = inPause && start === end;
    const pausedUntil = inPause && start !== end ? end : null;

    const days = Number(pauseDays);
    const daysValid = Number.isInteger(days) && days >= MIN_PAUSE && days <= MAX_PAUSE;

    const toggleDay = (day: UploadDay, next: boolean) => {
        save.mutate({ days: { [day]: next } });
        toast.success(
            next
                ? `Вивантаження у ${DAYS.find((d) => d.id === day)?.full} увімкнено`
                : `Вивантаження у ${DAYS.find((d) => d.id === day)?.full} вимкнено`,
        );
    };

    return (
        <div>
            <p className="text-xs font-semibold text-ink-muted mb-2">Вивантаження на Google Диск</p>
            <div className="flex flex-wrap gap-x-5 gap-y-2">
                {DAYS.map((day) => (
                    <Switch
                        key={day.id}
                        label={day.label}
                        checked={settings.days[day.id]}
                        onChange={(next) => toggleDay(day.id, next)}
                        disabled={save.isPending}
                    />
                ))}
            </div>

            {!pausedUntil && (
                <div className="mt-3 flex flex-wrap items-center gap-3">
                    <Button
                        variant={skippedToday ? 'outline' : 'ghost'}
                        onClick={() => save.mutate({ skip_today: !skippedToday })}
                        isLoading={save.isPending}
                    >
                        {skippedToday ? 'Скасувати пропуск' : 'Пропустити сьогодні'}
                    </Button>
                    {skippedToday && (
                        <span className="text-sm font-semibold text-warning">
                            Сьогодні пропущено
                        </span>
                    )}
                </div>
            )}

            {pausedUntil ? (
                <div className="mt-3 flex flex-wrap items-center gap-3">
                    <span className="text-sm font-semibold text-warning">
                        Звіти не йдуть на Drive до {dayMonth(pausedUntil)}
                    </span>
                    {/* No confirmation: ending a pause early sends the next
                        report, and a report too many is undone by deleting a
                        file — nothing here is irreversible. */}
                    <Button
                        variant="outline"
                        onClick={() => save.mutate({ skip_today: false })}
                        isLoading={save.isPending}
                    >
                        Скасувати паузу
                    </Button>
                </div>
            ) : (
                <div className="mt-3 flex flex-wrap items-end gap-3">
                    <div className="w-44">
                        <Input
                            label="Пауза на N днів"
                            type="number"
                            inputSize="sm"
                            min={MIN_PAUSE}
                            max={MAX_PAUSE}
                            value={pauseDays}
                            onChange={(e) => setPauseDays(e.target.value)}
                            error={
                                pauseDays !== '' && !daysValid
                                    ? `Пауза — від ${MIN_PAUSE} до ${MAX_PAUSE} днів`
                                    : undefined
                            }
                        />
                    </div>
                    <Button
                        variant="secondary"
                        disabled={!daysValid}
                        isLoading={save.isPending}
                        onClick={() => save.mutate({ skip_days: days })}
                    >
                        {daysValid
                            ? `Призупинити на ${days} ${plural(days, 'день', 'дні', 'днів')}`
                            : 'Призупинити'}
                    </Button>
                </div>
            )}

            <p className="mt-2 text-xs text-ink-muted">
                Вимкнений день зупиняє лише відправку файлів на Диск. Зміни все одно буде закрито,
                звіти сформовано і паперову копію надруковано, а «Фінальне зведення дня» вивантажує
                попри розклад.
            </p>
            <p className="mt-1 text-xs text-ink-muted">
                Нічні резервні копії це не зупиняє — вони вивантажуються завжди.
            </p>
        </div>
    );
}
