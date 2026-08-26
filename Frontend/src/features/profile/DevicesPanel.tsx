import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Laptop, Monitor, Smartphone, Tablet } from 'lucide-react';

import { authApi, type Device } from '@/api/authService';
import { authKeys } from '@/api/queryKeys';
import { Badge, Button, EmptyState, Skeleton, useConfirm, useToast } from '@/components/ui';
import { useLeaveSession } from '@/features/auth/hooks/useLogout';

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
 */

/** «сьогодні о 14:20», «вчора о 09:05», «21.08 о 14:20». */
function whenLabel(iso: string | null): string {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';

    const time = d.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit' });
    const day = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const dayMs = 24 * 60 * 60 * 1000;

    if (day === today) return `сьогодні о ${time}`;
    if (day === today - dayMs) return `вчора о ${time}`;
    return `${d.toLocaleDateString('uk-UA', { day: '2-digit', month: '2-digit' })} о ${time}`;
}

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

export default function DevicesPanel() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const leave = useLeaveSession();

    const {
        data: devices = [],
        isLoading,
        isError,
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
        return (
            <EmptyState
                title="Список пристроїв не завантажився"
                description="Перевірте зв'язок і відкрийте вкладку ще раз."
            />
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

    const liveCount = devices.filter((device) => device.is_live).length;

    return (
        <div className="flex flex-col gap-4">
            <p className="m-0 text-sm text-ink-muted">
                Якщо у списку є пристрій, з якого ви не заходили — завершіть його сеанс і змініть
                спосіб входу разом з кадровиком.
            </p>

            <ul className="m-0 flex list-none flex-col gap-2 p-0">
                {devices.map((device) => (
                    <li
                        key={device.id}
                        className={`flex flex-wrap items-start gap-3 rounded-md border p-3 ${
                            device.is_current
                                ? 'border-accent/40 bg-accent/5'
                                : 'border-line bg-surface'
                        }`}
                    >
                        <DeviceIcon label={device.device} />

                        <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                                <span className="text-sm font-semibold text-ink">
                                    {device.device}
                                </span>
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
                        </div>

                        {device.is_live && (
                            <Button
                                variant="outline"
                                size="sm"
                                onClick={() => void askEndOne(device)}
                                isLoading={endOne.isPending && endOne.variables === device.id}
                                disabled={endOne.isPending || endOthers.isPending}
                            >
                                {device.is_current ? 'Вийти тут' : 'Завершити'}
                            </Button>
                        )}
                    </li>
                ))}
            </ul>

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
