import { useQuery } from '@tanstack/react-query';

import { devicesApi, type NotFromPlantKind, type NotFromPlantPage } from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import { Badge, Button, Card, CardHeader, Collapsible, Skeleton } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { kyivDayClock } from '../production/kyivClock';

type Login = NotFromPlantPage['logins'][number];

const KIND_WORDS: Record<NotFromPlantKind, string> = {
    first: 'перший телефон',
    new_device: 'новий телефон',
    login: 'вхід',
    seat: 'скан коду',
};

/** Past this many rows the list starts folded: 300 of them bury every card below. */
const OPEN_UP_TO = 20;

/**
 * «Не з заводу» («СК-33», cards «В-75», «В-78»): the logins of the last fortnight
 * the phone's position does not place at the plant. A signal for the chief
 * reading a disputed seat, never a gate, so the card offers nothing to press:
 * ending a phone is «Забути пристрій» on the phone's own row.
 *
 * A log and not a list of people, so the order is the time («Порядок людей»
 * is about rosters). Refetched every five minutes, as the fortnight's touches
 * are: the read walks two weeks of sessions, and the page polls for its own
 * reasons often enough. A refetch that fails keeps the list it could not
 * replace, and says so.
 */
export default function NotFromPlant() {
    const query = useQuery({
        queryKey: staffKeys.loginsNotFromPlant(),
        queryFn: devicesApi.getLoginsNotFromPlant,
        refetchInterval: 300_000,
    });
    const retry = () => void query.refetch();

    return (
        <Card padding="md" className="min-w-0">
            <CardHeader
                title="Не з заводу"
                subtitle="Входи з коду за 14 днів, де телефон був далеко від заводу, відмовив у геопозиції або не надіслав її. Вхід це не зупиняє, список лише показує."
            />
            {query.data ? (
                <div className="flex flex-col gap-3">
                    {query.isError && (
                        <LoadFailed
                            text={`Список не оновився, показано останній: ${stationErrorText(query.error)}`}
                            onRetry={retry}
                        />
                    )}
                    <NotFromPlantList page={query.data} />
                </div>
            ) : query.isError ? (
                <LoadFailed
                    text={`Список не завантажився: ${stationErrorText(query.error)}`}
                    onRetry={retry}
                />
            ) : (
                <Skeleton lines={3} className="h-6" />
            )}
        </Card>
    );
}

function LoadFailed({ text, onRetry }: { text: string; onRetry: () => void }) {
    return (
        <div className="flex flex-col items-start gap-2">
            <p role="alert" className="m-0 text-sm font-semibold text-danger">
                {text}
            </p>
            <Button variant="outline" size="sm" onClick={onRetry}>
                Завантажити ще раз
            </Button>
        </div>
    );
}

function placeTone(login: Login): string {
    return login.far_m !== null ? 'font-semibold text-danger' : 'text-ink-muted';
}

function whatItWas(login: Login): string {
    // `validate` hands the raw answer on a mismatch, so a newer server's kind can arrive here.
    const kind = KIND_WORDS[login.kind] ?? 'вхід';
    return login.table ? `${kind}, стіл ${login.table}` : kind;
}

function Person({ login }: { login: Login }) {
    if (!login.archived) return <>{login.worker_name}</>;
    return (
        <>
            {login.worker_name} <span className="font-normal text-ink-muted">(в архіві)</span>
        </>
    );
}

export function NotFromPlantList({ page }: { page: NotFromPlantPage }) {
    const { logins, plant_known: plantKnown, truncated } = page;
    const far = logins.filter((login) => login.far_m !== null).length;
    const denied = logins.filter((login) => login.place === 'відмовлено').length;

    return (
        <div className="flex flex-col gap-3">
            {!plantKnown && (
                <p className="m-0 rounded-md border border-warning/30 bg-warning/8 px-3 py-2 text-sm font-semibold text-ink">
                    Точку заводу на сервері не задано, тому відстань не рахується: у списку лише
                    входи без геопозиції. Задає програміст.
                </p>
            )}
            {logins.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">
                    {plantKnown
                        ? 'За 14 днів таких входів не було.'
                        : 'За 14 днів входів без геопозиції не було. Чи були далекі, без точки заводу не сказати.'}
                </p>
            ) : (
                <>
                    <p className="m-0 text-sm text-ink-muted">
                        {plantKnown && `Далеко: ${far}. `}
                        Відмовлено: {denied}. Немає: {logins.length - far - denied}.
                        {truncated && ` Показано лише найновіші ${logins.length}.`}
                    </p>
                    <Collapsible
                        title="Входи"
                        storageKey="devices_not_from_plant"
                        defaultOpen={logins.length <= OPEN_UP_TO}
                        badge={
                            <Badge tone="neutral" size="sm">
                                {logins.length}
                            </Badge>
                        }
                    >
                        {/* Five columns do not fit a phone, and scrolling them takes the
                            name away from its row: below `sm` each login is its own block. */}
                        <ul className="m-0 list-none divide-y divide-line p-0 text-sm sm:hidden">
                            {logins.map((login) => (
                                <li key={login.session_id} className="flex flex-col gap-0.5 py-2">
                                    <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                                        <span className="min-w-0 font-semibold text-ink [overflow-wrap:anywhere]">
                                            <Person login={login} />
                                        </span>
                                        <span className="whitespace-nowrap tabular-nums text-ink-muted">
                                            {kyivDayClock(login.at)}
                                        </span>
                                    </div>
                                    <span className="text-ink-muted">
                                        Геопозиція:{' '}
                                        <span className={placeTone(login)}>{login.place}</span>
                                    </span>
                                    <span className="text-ink">{whatItWas(login)}</span>
                                    <span className="text-ink-muted">{login.device}</span>
                                </li>
                            ))}
                        </ul>
                        <div className="hidden overflow-x-auto sm:block">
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
                                                className="min-w-40 py-1.5 pr-4 text-left font-normal text-ink [overflow-wrap:anywhere]"
                                            >
                                                <Person login={login} />
                                            </th>
                                            <td className="whitespace-nowrap py-1.5 pr-4 tabular-nums text-ink-muted">
                                                {kyivDayClock(login.at)}
                                            </td>
                                            <td
                                                className={`whitespace-nowrap py-1.5 pr-4 ${placeTone(login)}`}
                                            >
                                                {login.place}
                                            </td>
                                            <td className="py-1.5 pr-4 text-ink-muted">
                                                {login.device}
                                            </td>
                                            <td className="whitespace-nowrap py-1.5 text-ink">
                                                {whatItWas(login)}
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    </Collapsible>
                </>
            )}
        </div>
    );
}
