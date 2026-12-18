import { useEffect, useState } from 'react';
import { useQuery, useQueryClient, type QueryKey } from '@tanstack/react-query';
import { Banknote, Gauge, LogOut, UserRound } from 'lucide-react';

import { ApiError } from '@/api/client';
import { homeApi, type HomeCheck } from '@/api/home.api';
import { dropHomeReads } from '@/api/homeCache';
import { homeKeys } from '@/api/queryKeys';
import { Button, Card, ThemeToggleButton, TabPanel, useConfirm, useToast } from '@/components/ui';
import { monthStart } from '@/features/control-panel/sections/payments/payments.utils';
import { OwnRequestList } from '@/features/requests/OwnRequestList';
import { isWritten } from '@/features/requests/requestWords';
import { formatKyivDate } from '@/features/workplace/kyivTime';
import { todayKyivISO } from '@/lib/date';
import { CabinetReadsContext, HOME_READS } from '@/MobileAuth/cabinetReads';
import { CabinetDayField } from './CabinetDayField';
import { CabinetDock, type DockScreen } from './CabinetDock';
import { CabinetIdentity } from './CabinetIdentity';
import { MyProductionBlock } from './MyProductionBlock';
import { WorkerPayTab } from './WorkerPayTab';

type HomeScreen = 'pay' | 'output' | 'profile';

const HOME_SCREENS: DockScreen<HomeScreen>[] = [
    { id: 'pay', label: 'Виплати', icon: Banknote },
    { id: 'output', label: 'Виробіток і норма', icon: Gauge },
    { id: 'profile', label: 'Профіль', icon: UserRound },
];

interface HomeCabinetProps {
    /** `GET /home/check`: whose session this is and the day it ends. */
    check: HomeCheck;
}

/**
 * The home cabinet («СК-45», D7, D9, P-151 A1): a worker's own pay and output,
 * read from home, and nothing else.
 *
 * Three screens, drawn by the floor cabinet's own components through
 * `HOME_READS` — «Виплати» is `WorkerPayTab`, «Виробіток і норма» is
 * `MyProductionBlock` — so the figures cannot drift from what the phone shows at
 * the plant. No badge, no table, no attendance mark, no «Нововведення», no asks,
 * no socket: none of them has a route under `/home`, and a control that can only
 * be refused is not drawn. «Мої звернення» («ЗК-2», P-180 D3) is read here and
 * written at the plant — the sentence on the card says where.
 *
 * When any read answers 401 the session has ended (a new password, a changed
 * chat, the plant's switch, day 90): the cabinet asks `/home/check` again, and
 * the login page takes over with the server's sentence.
 */
export function HomeCabinet({ check }: HomeCabinetProps) {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const toast = useToast();
    const [screen, setScreen] = useState<HomeScreen>('pay');
    const [day, setDay] = useState<string>(todayKyivISO());
    const [payMonth, setPayMonth] = useState<string>(monthStart(todayKyivISO()));
    const [leaving, setLeaving] = useState(false);

    const profile = useQuery({ queryKey: homeKeys.profile(), queryFn: homeApi.profile });
    const requests = useQuery({
        queryKey: homeKeys.requests(),
        queryFn: homeApi.requests,
        enabled: screen === 'profile',
    });

    // A 401 on any home read is the end of this session, whichever read it was.
    useEffect(() => {
        return queryClient.getQueryCache().subscribe((event) => {
            if (event.type !== 'updated') return;
            const key = event.query.queryKey as QueryKey;
            const error: unknown = event.query.state.error;
            if (
                key[0] === homeKeys.all[0] &&
                key[1] !== homeKeys.session()[1] &&
                error instanceof ApiError &&
                error.status === 401
            ) {
                void queryClient.invalidateQueries({ queryKey: homeKeys.session() });
            }
        });
    }, [queryClient]);

    // Whatever ends this cabinet, its reads end with it: the next person in
    // this tab starts from the server, never from this person's cache.
    useEffect(() => () => dropHomeReads(queryClient), [queryClient]);

    const leave = async () => {
        const yes = await confirm({
            title: 'Вийти з кабінету вдома?',
            message:
                'Щоб повернутися, знадобиться пароль для входу з дому і підтвердження в Telegram.',
            confirmLabel: 'Вийти',
            danger: true,
        });
        if (!yes) return;
        setLeaving(true);
        try {
            await homeApi.logout();
            queryClient.removeQueries({ queryKey: homeKeys.all });
            queryClient.setQueryData(homeKeys.session(), { kind: 'none', notice: null });
        } catch (error) {
            toast.error(error instanceof Error ? error.message : "Помилка з'єднання з сервером");
            setLeaving(false);
        }
    };

    const post = check.specialization_label;
    // The pay asks have their own list on «Виплати»; this card is «Звернення».
    const appeals = requests.data?.filter((request) => isWritten(request.kind));

    return (
        <CabinetReadsContext.Provider value={HOME_READS}>
            <div className="mx-auto flex min-h-dvh w-full max-w-3xl flex-col bg-canvas px-4 pt-3 pb-28">
                <header className="mb-4 flex flex-col gap-2">
                    <div className="min-w-0">
                        <h1 className="m-0 text-[17px] leading-tight font-bold break-words text-ink">
                            {check.full_name}
                        </h1>
                        {post && <p className="m-0 text-[13px] text-ink-muted">{post}</p>}
                    </div>
                    {/* P-151 A1, word for word: where this screen stands and until when. */}
                    <p className="m-0 rounded-md border border-line bg-surface-raised p-3 text-sm font-semibold text-ink">
                        {`Ви вдома - лише перегляд. Вхід діє до ${formatKyivDate(check.expires_at)}.`}
                    </p>
                </header>

                <TabPanel id="pay" active={screen}>
                    <WorkerPayTab month={payMonth} onMonthChange={setPayMonth} />
                </TabPanel>

                <TabPanel id="output" active={screen}>
                    <div className="flex flex-col gap-4">
                        <CabinetDayField day={day} onChange={setDay} />
                        <MyProductionBlock day={day} />
                    </div>
                </TabPanel>

                <TabPanel id="profile" active={screen}>
                    <div className="flex flex-col gap-4">
                        <h2 className="m-0 text-[22px] leading-tight font-bold text-ink">
                            Мій профіль
                        </h2>
                        <CabinetIdentity
                            name={profile.data?.full_name ?? check.full_name}
                            post={profile.data?.specialization_label ?? post}
                            workerNumber={profile.data?.unique_code}
                        />
                        {profile.isError ? (
                            <p role="alert" className="m-0 text-sm font-semibold text-danger">
                                {profile.error.message}
                            </p>
                        ) : profile.data ? (
                            <dl className="m-0 grid grid-cols-1 gap-3 rounded-md border border-line bg-surface-raised p-4 sm:grid-cols-2">
                                <div className="min-w-0">
                                    <dt className="overline">Телефон</dt>
                                    <dd className="m-0 truncate text-sm font-semibold text-ink">
                                        {profile.data.phone ?? 'не вказано'}
                                    </dd>
                                </div>
                                <div className="min-w-0">
                                    <dt className="overline">Пошта</dt>
                                    <dd className="m-0 truncate text-sm font-semibold text-ink">
                                        {profile.data.email ?? 'не вказано'}
                                    </dd>
                                </div>
                            </dl>
                        ) : (
                            <p className="m-0 text-sm text-ink-muted">Читаємо ваш профіль…</p>
                        )}
                        <Card padding="md" className="flex flex-col gap-3">
                            <h3 className="m-0 text-base font-semibold text-ink">Мої звернення</h3>
                            <p className="m-0 text-sm text-ink-muted">
                                Написати керівництву можна із заводу: увійдіть через код на столі.
                            </p>
                            {requests.isError ? (
                                <p role="alert" className="m-0 text-sm font-semibold text-danger">
                                    {requests.error.message}
                                </p>
                            ) : appeals ? (
                                appeals.length > 0 ? (
                                    <OwnRequestList requests={appeals} home />
                                ) : (
                                    <p className="m-0 text-sm text-ink-muted">
                                        Ви ще нічого не надсилали керівництву.
                                    </p>
                                )
                            ) : (
                                <p className="m-0 text-sm text-ink-muted">
                                    Читаємо ваші звернення…
                                </p>
                            )}
                        </Card>
                        <Card padding="md" className="flex items-center justify-between gap-3">
                            <span className="text-sm font-semibold text-ink">Тема екрана</span>
                            <ThemeToggleButton />
                        </Card>
                        <Button
                            variant="ghost"
                            size="lg"
                            className="w-full"
                            isLoading={leaving}
                            onClick={() => void leave()}
                        >
                            <LogOut size={16} aria-hidden="true" />
                            Вийти
                        </Button>
                    </div>
                </TabPanel>

                <CabinetDock active={screen} onChange={setScreen} screens={HOME_SCREENS} />
            </div>
        </CabinetReadsContext.Provider>
    );
}
