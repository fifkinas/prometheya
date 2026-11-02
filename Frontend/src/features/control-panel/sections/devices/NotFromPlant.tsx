import { useQuery } from '@tanstack/react-query';

import { devicesApi, type NotFromPlantKind, type NotFromPlantPage } from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import { Card, CardHeader, Skeleton } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { kyivDayClock } from '../production/kyivClock';

const KIND_WORDS: Record<NotFromPlantKind, string> = {
    first: 'перший телефон',
    new_device: 'новий телефон',
    login: 'вхід',
    seat: 'скан коду',
};

/**
 * «Не з заводу» («СК-33», cards «В-75», «В-78»): the logins of the last fortnight
 * the phone's position does not place at the plant. A signal for the chief
 * reading a disputed seat, never a gate, so the card offers nothing to press:
 * ending a phone is «Забути пристрій» on the phone's own row.
 *
 * A log and not a list of people, so the order is the time («Порядок людей»
 * is about rosters). Refetched every five minutes, as the fortnight's touches
 * are: the read walks two weeks of sessions, and the page polls for its own
 * reasons often enough.
 */
export default function NotFromPlant() {
    const query = useQuery({
        queryKey: staffKeys.loginsNotFromPlant(),
        queryFn: devicesApi.getLoginsNotFromPlant,
        refetchInterval: 300_000,
    });

    return (
        <Card padding="md" className="min-w-0">
            <CardHeader
                title="Не з заводу"
                subtitle="Входи з коду за 14 днів, де телефон був далеко від заводу, відмовив у геопозиції або не надіслав її. Вхід це не зупиняє, список лише показує."
            />
            {query.isPending ? (
                <Skeleton lines={3} className="h-[96px]" />
            ) : query.isError ? (
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    {stationErrorText(query.error)}
                </p>
            ) : (
                <NotFromPlantList page={query.data} />
            )}
        </Card>
    );
}

export function NotFromPlantList({ page }: { page: NotFromPlantPage }) {
    const { logins, plant_known: plantKnown, truncated } = page;
    const far = logins.filter((login) => login.far_m !== null).length;
    const denied = logins.filter((login) => login.place === 'відмовлено').length;

    return (
        <div className="flex flex-col gap-3">
            {!plantKnown && (
                <p className="m-0 text-sm font-semibold text-warning">
                    Точку заводу на сервері не задано (PLANT_LAT, PLANT_LON), тому відстань не
                    рахується: у списку лише входи без геопозиції. Задає програміст.
                </p>
            )}
            {logins.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">За 14 днів таких входів не було.</p>
            ) : (
                <>
                    <p className="m-0 text-sm text-ink-muted">
                        Далеко: {far}. Відмовлено: {denied}. Немає: {logins.length - far - denied}.
                        {truncated && ` Показано лише найновіші ${logins.length}.`}
                    </p>
                    <div className="overflow-x-auto">
                        <table className="w-full border-collapse text-sm">
                            <thead>
                                <tr className="border-b border-line text-left text-ink-muted">
                                    <th scope="col" className="py-2 pr-4 font-semibold">
                                        Людина
                                    </th>
                                    <th scope="col" className="py-2 pr-4 font-semibold">
                                        Час
                                    </th>
                                    <th scope="col" className="py-2 pr-4 font-semibold">
                                        Геопозиція
                                    </th>
                                    <th scope="col" className="py-2 pr-4 font-semibold">
                                        Телефон
                                    </th>
                                    <th scope="col" className="py-2 font-semibold">
                                        Що це
                                    </th>
                                </tr>
                            </thead>
                            <tbody>
                                {logins.map((login) => (
                                    <tr key={login.session_id} className="border-b border-line">
                                        <th
                                            scope="row"
                                            className="py-1.5 pr-4 text-left font-normal text-ink"
                                        >
                                            {login.worker_name}
                                        </th>
                                        <td className="whitespace-nowrap py-1.5 pr-4 tabular-nums text-ink-muted">
                                            {kyivDayClock(login.at)}
                                        </td>
                                        <td
                                            className={
                                                login.far_m !== null
                                                    ? 'whitespace-nowrap py-1.5 pr-4 font-semibold text-danger'
                                                    : 'whitespace-nowrap py-1.5 pr-4 text-ink-muted'
                                            }
                                        >
                                            {login.place}
                                        </td>
                                        <td className="py-1.5 pr-4 text-ink-muted">
                                            {login.device}
                                        </td>
                                        <td className="whitespace-nowrap py-1.5 text-ink">
                                            {KIND_WORDS[login.kind]}
                                            {login.table ? `, стіл ${login.table}` : ''}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </>
            )}
        </div>
    );
}
