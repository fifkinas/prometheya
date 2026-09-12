import { useQuery } from '@tanstack/react-query';
import { Gauge } from 'lucide-react';

import { directorApi, type HostLoad } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Card, CardHeader, Meter, Skeleton } from '@/components/ui';
import { LEVEL_TONE } from '@/lib/levelTone';

/**
 * «Навантаження сервера» — the first card of «Система» («К-N13», 11.09.2026).
 *
 * Three meters and one verdict. The thresholds are the server's
 * (`services/host_metrics.py`: CPU and memory 75/90 %, disk 80/90 %) and so is
 * the rule that the card is as red as its reddest meter; this component only
 * draws what it is told. At critical it says the one thing the owner asked the
 * card to say — that it is time to plan a second server — and nothing louder.
 *
 * Polled every 10 s rather than pushed: the signal socket carries no data, and
 * a poll is one read of `/proc` on the server.
 *
 * The disk meter is labelled for what it measures. Until compose mounts the
 * host's root (the owner's question 16) that is the container's filesystem,
 * not the SSD, and the label says «Диск контейнера» instead of implying more.
 * That mount and its `DISK_METRICS_PATH` are set by hand in two files, so the
 * server answers an unreadable path with `available: false` rather than a
 * failed request: the meter it could not draw is replaced by the path it tried
 * and the mount to repair, and CPU and memory stay on screen beside it.
 */

const POLL_MS = 10_000;

const percentText = (percent: number): string =>
    `${percent.toLocaleString('uk-UA', { maximumFractionDigits: 0 })}%`;

const gigabytes = (bytes: number): string =>
    (bytes / 1024 ** 3).toLocaleString('uk-UA', { maximumFractionDigits: 1 });

const capacityText = (used: number, total: number): string =>
    `${gigabytes(used)} з ${gigabytes(total)} ГБ`;

function Meters({ load }: { load: HostLoad }) {
    const { disk } = load;
    const containerDisk = disk.scope === 'container';
    return (
        <>
            <Meter
                label="Процесор"
                value={load.cpu.percent}
                valueText={percentText(load.cpu.percent)}
                tone={LEVEL_TONE[load.cpu.level]}
            />
            <Meter
                label="Оперативна пам'ять"
                value={load.memory.percent}
                valueText={percentText(load.memory.percent)}
                tone={LEVEL_TONE[load.memory.level]}
                hint={capacityText(load.memory.used_bytes, load.memory.total_bytes)}
            />
            {disk.available ? (
                <Meter
                    label={containerDisk ? 'Диск контейнера' : 'Диск сервера'}
                    value={disk.percent}
                    valueText={percentText(disk.percent)}
                    tone={LEVEL_TONE[disk.level]}
                    hint={
                        containerDisk
                            ? `${capacityText(disk.used_bytes, disk.total_bytes)} · файлова система контейнера застосунку, не весь SSD сервера`
                            : capacityText(disk.used_bytes, disk.total_bytes)
                    }
                />
            ) : (
                <p className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    Диск не прочитано: шлях {disk.path} недоступний у контейнері. Додайте його
                    монтування в docker-compose.yml або приберіть змінну DISK_METRICS_PATH.
                </p>
            )}
        </>
    );
}

export default function HostLoadPanel() {
    const { data, isLoading, isError } = useQuery({
        queryKey: directorKeys.hostLoad(),
        queryFn: directorApi.getHostLoad,
        refetchInterval: POLL_MS,
    });

    return (
        <Card padding="lg">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Gauge size={16} aria-hidden="true" />
                        Навантаження сервера
                    </span>
                }
                subtitle="Процесор і пам'ять — усього сервера. Оновлюється кожні 10 секунд."
            />

            {isLoading && <Skeleton lines={3} />}

            {!isLoading && !data && isError && (
                <p className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                    Не вдалося прочитати навантаження: сервер не відповів. Картка спробує ще раз за
                    10 секунд.
                </p>
            )}

            {data && (
                <div className="flex flex-col gap-4">
                    {data.level === 'critical' && (
                        <p
                            role="status"
                            className="rounded-lg border border-danger/30 bg-danger/10 px-4 py-3 text-sm font-medium text-ink"
                        >
                            Сервер працює на межі. Час планувати другий сервер.
                        </p>
                    )}
                    <Meters load={data} />
                    {/* A failed poll keeps the last figures on screen, and says
                        they are the last ones rather than letting them pass for
                        live. */}
                    {isError && (
                        <p className="text-sm text-warning">
                            Показники не оновлюються: сервер не відповів. Видно останні отримані.
                        </p>
                    )}
                </div>
            )}
        </Card>
    );
}
