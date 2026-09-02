import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { directorApi, type UploadDay } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Button, Switch, useToast } from '@/components/ui';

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

    if (!settings) return null;

    const skippedToday = settings.skip_upload_date === settings.today;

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

            <div className="mt-3 flex flex-wrap items-center gap-3">
                <Button
                    variant={skippedToday ? 'outline' : 'ghost'}
                    onClick={() => save.mutate({ skip_today: !skippedToday })}
                    isLoading={save.isPending}
                >
                    {skippedToday ? 'Скасувати пропуск' : 'Пропустити сьогодні'}
                </Button>
                {skippedToday && (
                    <span className="text-sm font-semibold text-warning">Сьогодні пропущено</span>
                )}
            </div>

            <p className="mt-2 text-xs text-ink-muted">
                Вимкнений день зупиняє лише відправку файлів на Диск. Зміни все одно буде закрито,
                звіти сформовано і паперову копію надруковано, а «Фінальне зведення дня» вивантажує
                попри розклад.
            </p>
        </div>
    );
}
