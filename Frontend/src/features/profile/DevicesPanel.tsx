import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Laptop, Monitor, Smartphone, Tablet } from 'lucide-react';

import { authApi, type Device } from '@/api/authService';
import { NetworkError } from '@/api/client';
import { authKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Collapsible,
    EmptyState,
    Skeleton,
    useConfirm,
    useToast,
} from '@/components/ui';
import { useLeaveSession } from '@/features/auth/hooks/useLogout';

import KnownPhones from './KnownPhones';
import { whenLabel } from './whenLabel';

/**
 * «Пристрої» — every device this account has signed in on, and the way out of
 * one of them.
 *
 * The owner, 26.08.2026: «нужно добавить устройства на которых человек заходил».
 * Until then the only revocation the system had was `workers.token_version` —
 * bump it and every cookie the person holds dies at once, so the foreman who
 * wanted a phone he no longer owns signed out had to sign himself out of the
 * tablet in his hand as well.
 *
 * The list answers the caller's OWN sessions and nothing else: the route reads
 * the cookie and takes no worker id, so this panel can never be pointed at
 * somebody else's devices. That is also why it lives here and not in the
 * dossier, where every other list is about a different person.
 *
 * Ended and expired rows stay in the list on purpose. «Вийшов о 14:20» is the
 * line somebody asking «а хто це заходив?» actually needs, and a list that
 * quietly drops them answers a different question.
 *
 * They are folded away, though. The owner, 29.08.2026:
 * «завершенные сеансы нужно скрывать во вкладке, и при розворачивании показовать».
 * The screen is opened to answer «що це за пристрій у моєму акаунті», and by
 * the second month that question was buried under a column of dead rows. The
 * nightly pass keeps thirty days of them; older ones are deleted rather than
 * folded.
 *
 * Since «СК-30» the tab has two lists, and they answer different questions:
 * which phones may sign in as this person (`KnownPhones`), and where a session
 * is open right now (this one).
 */

/**
 * The icon is read off the label the server already stored, not off a
 * user-agent parsed a second time here. The label is what the person
 * recognises the device by, so the picture beside it must agree with it — and
 * an unrecognised label gets the neutral monitor rather than a guess.
 */
function DeviceIcon({ label }: { label: string }) {
    const text = label.toLowerCase();
    if (text.includes('iphone') || text.includes('android'))
        return <Smartphone size={20} aria-hidden="true" className="shrink-0 text-ink-muted" />;
    if (text.includes('ipad'))
        return <Tablet size={20} aria-hidden="true" className="shrink-0 text-ink-muted" />;
    if (text.includes('mac') || text.includes('windows') || text.includes('linux'))
        return <Laptop size={20} aria-hidden="true" className="shrink-0 text-ink-muted" />;
    return <Monitor size={20} aria-hidden="true" className="shrink-0 text-ink-muted" />;
}

/** What a device list says about the place a phone signed in from. */
const OFF_PLANT = 'вхід не з заводу';

/**
 * «вхід не з заводу», then the server's position line («СК-24», «СК-25»).
 *
 * Composed, never computed: whether the address is the plant's and how far
 * the position is are the server's answers. Its far-away line already begins
 * with «вхід не з заводу», so the words are not said twice.
 */
function placeText(device: Device): string | null {
    const line = device.place_line ?? null;
    const parts: string[] = [];
    if (device.off_plant_network && !line?.startsWith(OFF_PLANT)) parts.push(OFF_PLANT);
    if (line) parts.push(line);
    return parts.length > 0 ? parts.join(', ') : null;
}

/**
 * One row, live or finished.
 *
 * Lifted out of the panel so the two lists cannot drift apart: a device says
 * the same things about itself whichever side of the fold it is on, and the
 * only difference is that a finished one has nothing left to press.
 */
function DeviceRow({
    device,
    onEnd,
    isEnding,
    isBusy,
}: {
    device: Device;
    onEnd: (device: Device) => void;
    isEnding: boolean;
    isBusy: boolean;
}) {
    const place = placeText(device);
    return (
        <li
            className={`flex flex-wrap items-start gap-3 rounded-md border p-3 ${
                device.is_current ? 'border-accent/40 bg-accent/5' : 'border-line bg-surface'
            }`}
        >
            <DeviceIcon label={device.device} />

            <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-ink">{device.device}</span>
                    {device.is_current && (
                        <Badge tone="accent" size="sm">
                            Цей пристрій
                        </Badge>
                    )}
                    {!device.is_live && (
                        <Badge tone="neutral" size="sm">
                            Сеанс завершено
                        </Badge>
                    )}
                </div>

                <div className="mt-1 text-xs text-ink-muted">
                    {device.is_live
                        ? `Востаннє: ${whenLabel(device.last_seen_at)}`
                        : `${device.ended_reason ?? 'Сеанс завершено'} · ${whenLabel(
                              device.ended_at ?? device.last_seen_at,
                          )}`}
                </div>
                <div className="text-xs text-ink-subtle">
                    Вхід: {whenLabel(device.created_at)}
                    {device.ip ? ` · ${device.ip}` : ''}
                </div>
                {place && <div className="text-xs font-semibold text-warning">{place}</div>}
            </div>

            {device.is_live && (
                <Button
                    variant="outline"
                    size="sm"
                    onClick={() => onEnd(device)}
                    isLoading={isEnding}
                    disabled={isBusy}
                >
                    {device.is_current ? 'Вийти тут' : 'Завершити'}
                </Button>
            )}
        </li>
    );
}

export default function DevicesPanel() {
    return (
        <div className="flex flex-col gap-6">
            <KnownPhones />
            <section aria-label="Сеанси" className="flex flex-col gap-3">
                <h3 className="m-0 text-base font-semibold tracking-tight text-ink">Сеанси</h3>
                <SessionList />
            </section>
        </div>
    );
}

function SessionList() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const leave = useLeaveSession();

    const {
        data: devices = [],
        isLoading,
        isError,
        error,
        refetch,
        isFetching,
    } = useQuery({
        queryKey: authKeys.myDevices(),
        queryFn: authApi.getDevices,
        // Nobody opens this screen to watch a list; they open it to check one
        // line and act on it. Fetched fresh each time it is opened, and left
        // alone after that.
        staleTime: 0,
        gcTime: 0,
    });

    const refresh = () => queryClient.invalidateQueries({ queryKey: authKeys.myDevices() });

    const endOne = useMutation({
        mutationFn: (id: number) => authApi.endDevice(id),
        onSuccess: (result) => {
            // Ending the device you are reading the list on is allowed, and on
            // a shared wall tablet it is the ordinary case. The cookie is gone
            // from that same response, so there is no list left to re-render —
            // the only honest thing to do is leave.
            if (result.ended_self) {
                leave();
                return;
            }
            void refresh();
            toast.success('Пристрій вийшов з акаунта');
        },
        onError: (e: Error) => toast.error(e.message || "Помилка з'єднання з сервером"),
    });

    const endOthers = useMutation({
        mutationFn: () => authApi.endOtherDevices(),
        onSuccess: (result) => {
            void refresh();
            toast.success(
                result.ended > 0
                    ? `Завершено сеансів: ${result.ended}. Цей пристрій лишився в акаунті`
                    : 'Інших пристроїв в акаунті не було',
            );
        },
        onError: (e: Error) => toast.error(e.message || "Помилка з'єднання з сервером"),
    });

    const askEndOne = async (device: Device) => {
        const ok = await confirm({
            title: device.is_current ? 'Вийти з цього пристрою?' : 'Завершити сеанс?',
            message: device.is_current
                ? 'Ви вийдете з акаунта просто зараз. Щоб повернутися, треба буде увійти знову.'
                : `«${device.device}» більше не матиме доступу до вашого акаунта. Щоб зайти з нього знову, треба буде увійти заново.`,
            confirmLabel: 'Завершити',
            danger: true,
        });
        if (ok) endOne.mutate(device.id);
    };

    const askEndOthers = async () => {
        const ok = await confirm({
            title: 'Вийти з усіх інших пристроїв?',
            message: 'Цей пристрій лишиться в акаунті. З усіх інших доведеться увійти заново.',
            confirmLabel: 'Вийти з інших',
            danger: true,
        });
        if (ok) endOthers.mutate();
    };

    if (isLoading) return <Skeleton lines={4} className="h-16 w-full" />;

    if (isError) {
        // «Перевірте зв'язок» only when there was no answer: a server that refused
        // has said why, and sending the person to check the network hides it.
        if (error instanceof NetworkError) {
            return (
                <EmptyState
                    title="Список пристроїв не завантажився"
                    description="Перевірте зв'язок і відкрийте вкладку ще раз."
                />
            );
        }
        return (
            <div className="flex flex-col items-start gap-2">
                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                    Список пристроїв не завантажився: {error.message}
                </p>
                <Button
                    variant="outline"
                    size="sm"
                    isLoading={isFetching}
                    onClick={() => void refetch()}
                >
                    Завантажити ще раз
                </Button>
            </div>
        );
    }

    if (devices.length === 0) {
        return (
            <EmptyState
                title="Пристроїв поки немає"
                // Not a failure, and the text must not read like one: every
                // cookie minted before this list existed is governed by the
                // old global revocation and simply does not appear here. They
                // age out within the week.
                description="Тут з'являться всі пристрої, з яких заходили у ваш акаунт. Наступний вхід додасть перший запис."
            />
        );
    }

    const live = devices.filter((device) => device.is_live);
    const finished = devices.filter((device) => !device.is_live);
    const liveCount = live.length;

    const row = (device: Device) => (
        <DeviceRow
            key={device.id}
            device={device}
            onEnd={(d) => void askEndOne(d)}
            isEnding={endOne.isPending && endOne.variables === device.id}
            isBusy={endOne.isPending || endOthers.isPending}
        />
    );

    return (
        <div className="flex flex-col gap-4">
            <p className="m-0 text-sm text-ink-muted">
                Якщо у списку є пристрій, з якого ви не заходили - завершіть його сеанс і змініть
                спосіб входу разом з кадровиком.
            </p>

            {liveCount > 0 && (
                <ul className="m-0 flex list-none flex-col gap-2 p-0">{live.map(row)}</ul>
            )}

            {/* Only when there is something behind it: an empty fold is a
                control that promises a list and opens onto nothing. */}
            {finished.length > 0 && (
                <Collapsible
                    title="Завершені сеанси"
                    storageKey="profile_ended_sessions"
                    badge={
                        <Badge tone="neutral" size="sm">
                            {finished.length}
                        </Badge>
                    }
                >
                    <ul className="m-0 flex list-none flex-col gap-2 p-0">{finished.map(row)}</ul>
                </Collapsible>
            )}

            {liveCount > 1 && (
                <Button
                    variant="danger"
                    size="md"
                    onClick={() => void askEndOthers()}
                    isLoading={endOthers.isPending}
                    disabled={endOne.isPending}
                >
                    Вийти з усіх інших пристроїв
                </Button>
            )}
        </div>
    );
}
