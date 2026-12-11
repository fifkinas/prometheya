import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { productionApi, type Seat } from '@/api/production.api';
import { authKeys } from '@/api/queryKeys';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { Avatar, Button, Card } from '@/components/ui';
import { SCREEN_SHOWS_NO_CODE } from '@/features/auth/signInWords';
import { cardForSentence, guideCard } from '@/features/guide/guide';
import { WhatToDo } from '@/features/guide/WhatToDo';
import { positionBody, positionFor } from '@/lib/position';

import { OccupiedDialog } from './OccupiedDialog';
import { OCCUPIED_COPY } from './occupiedCopy';
import { refusalText } from './useTakeTable';

/**
 * What the phone says after a table's one code («СК-23», P-10 D5): the scan
 * signed the person in, and the code either seated them or says why not.
 *
 * - **bound** — «Ви за столом «…»», and the cabinet opens on its «Стіл» tab by
 *   itself a moment later;
 * - **occupied** — the person at the table is named before anything is
 *   offered (the sticker page's rule), and «Пересісти сюди» re-sends the same
 *   code with that person's id, within the code's claim window, from this
 *   device only;
 * - **refused / used / gone** — the server's own sentence, as it came, and the
 *   way on to the cabinet. «Вас сьогодні не відмічено…» is something the
 *   person can act on, so it stays on screen rather than fading as a toast.
 *
 * The station learns nothing of a refused phone; this screen is the only
 * place the refusal is said.
 */

/** Long enough to read the table's name, short enough that nobody thinks the phone stopped. */
export const SEATED_HANDOVER_MS = 1500;

const OFFLINE = "Немає зв'язку із сервером. Спробуйте ще раз.";

interface TableSeatScreenProps {
    seat: Seat;
    /** The scanned code, which «Пересісти сюди» sends again. */
    sessionId: string;
    /** Leave this screen for the cabinet; `atTable` opens it on «Стіл». */
    onOpenCabinet: (atTable: boolean) => void;
}

export function TableSeatScreen({ seat: first, sessionId, onOpenCabinet }: TableSeatScreenProps) {
    const queryClient = useQueryClient();
    const [seat, setSeat] = useState<Seat>(first);
    /** The occupant the dialog was opened for; a later answer naming somebody else says so. */
    const [shownId, setShownId] = useState<number | null>(first.occupant?.worker_id ?? null);
    /** «Скасувати» on the occupied step: the person chose to stay where they are. */
    const [declined, setDeclined] = useState(false);

    const displace = useMutation({
        mutationFn: async (occupantId: number) =>
            productionApi.bindWithCode({
                workplace_code: seat.workplace?.code ?? '',
                session_id: sessionId,
                displace: true,
                expected_occupant_id: occupantId,
                ...positionBody(await positionFor(sessionId)),
            }),
        onSuccess: (next) => {
            setSeat(next);
            void queryClient.invalidateQueries({ queryKey: authKeys.myTable() });
            void queryClient.invalidateQueries({ queryKey: authKeys.myTables() });
        },
    });

    const bound = seat.result === 'bound';
    useEffect(() => {
        if (!bound) return;
        const timer = setTimeout(() => onOpenCabinet(true), SEATED_HANDOVER_MS);
        return () => clearTimeout(timer);
    }, [bound, onOpenCabinet]);

    const label = seat.workplace?.label_uk ?? '';

    if (bound) {
        return (
            <Screen>
                {seat.moved_from && (
                    <p
                        role="status"
                        className="rounded-md border border-info/30 bg-info/15 p-3 text-base font-semibold text-info"
                    >
                        Вас переміщено зі столу {seat.moved_from.label_uk}
                    </p>
                )}
                <Card padding="lg">
                    <h1 className="text-3xl font-semibold tracking-tight text-ink">
                        {`Ви за столом «${label}»`}
                    </h1>
                    <p className="mt-3 text-base leading-relaxed text-ink-muted">
                        Сканування на цьому столі зараховуються вам.
                    </p>
                    <p role="status" className="mt-6 text-base font-semibold text-ink">
                        Відкриваємо ваш кабінет…
                    </p>
                    <Button size="xl" className="mt-4" onClick={() => onOpenCabinet(true)}>
                        Відкрити кабінет
                    </Button>
                </Card>
            </Screen>
        );
    }

    if (seat.result === 'occupied' && seat.occupant) {
        const occupant = seat.occupant;
        return (
            <Screen>
                <Card padding="lg">
                    <h1 className="text-3xl font-semibold tracking-tight text-ink">
                        {OCCUPIED_COPY.title(label)}
                    </h1>
                    <div className="mt-6 flex items-center gap-3">
                        <Avatar
                            name={occupant.full_name}
                            src={workerPhotoUrl(
                                occupant.worker_id,
                                'thumb',
                                occupant.photo_version,
                            )}
                            size="md"
                        />
                        <div className="min-w-0">
                            <p className="text-sm text-ink-muted">Зараз за столом</p>
                            <p className="font-semibold text-ink">{occupant.full_name}</p>
                        </div>
                    </div>
                    <p className="mt-5 text-base leading-relaxed text-ink-muted">
                        Ви увійшли в систему, але стіл не зайняли.
                    </p>
                    {declined && (
                        <Button
                            size="xl"
                            variant="secondary"
                            className="mt-6"
                            onClick={() => setDeclined(false)}
                        >
                            {OCCUPIED_COPY.displace}
                        </Button>
                    )}
                    <Button size="xl" className="mt-3" onClick={() => onOpenCabinet(false)}>
                        Відкрити кабінет
                    </Button>
                </Card>

                <OccupiedDialog
                    occupant={declined ? null : occupant}
                    occupantChanged={shownId !== null && shownId !== occupant.worker_id}
                    tableLabel={label}
                    isPending={displace.isPending}
                    error={displace.error ? refusalText(displace.error, OFFLINE) : null}
                    onDisplace={() => {
                        setShownId(occupant.worker_id);
                        displace.mutate(occupant.worker_id);
                    }}
                    onCancel={() => {
                        displace.reset();
                        setDeclined(true);
                    }}
                />
            </Screen>
        );
    }

    // refused, used, gone — the server's sentence, never one of ours.
    return (
        <Screen>
            <Card padding="lg">
                <h1 className="text-3xl font-semibold tracking-tight text-ink">
                    {label || 'Код не спрацював'}
                </h1>
                <p
                    role="alert"
                    className="mt-4 rounded-md border border-danger/30 bg-danger/15 p-3 text-base font-semibold text-danger"
                >
                    {seat.detail ?? SCREEN_SHOWS_NO_CODE}
                </p>
                <p className="mt-5 text-base leading-relaxed text-ink-muted">
                    Ви увійшли в систему, але стіл не зайняли.
                </p>
                <div className="mt-4 flex">
                    <WhatToDo
                        on="phone"
                        card={cardForSentence(seat.detail) ?? guideCard('login-code-failed')}
                    />
                </div>
                <Button size="xl" className="mt-6" onClick={() => onOpenCabinet(false)}>
                    Відкрити кабінет
                </Button>
            </Card>
        </Screen>
    );
}

/** The sticker page's phone screen: a 16 px gutter, the card where the thumb starts. */
function Screen({ children }: { children: ReactNode }) {
    return (
        <div className="min-h-screen bg-canvas px-4 py-6">
            <div className="mx-auto flex w-full max-w-lg flex-col gap-4">{children}</div>
        </div>
    );
}
