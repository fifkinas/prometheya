import { useEffect, useRef, type ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { ApiError } from '@/api/client';
import { authApi } from '@/api/authService';
import type { StationView } from '@/api/production.api';
import { authKeys, productionKeys } from '@/api/queryKeys';
import { Button } from '@/components/ui';
import { eventStageLabel } from '@/features/production/stageLabels';
import { TableTab } from '@/MobileAuth/components/TableTab';

import { PACKED_TODAY } from './stationDayText';
import { stationErrorText } from './stationErrors';

/**
 * How long the open cabinet waits for a touch before it closes («Т-2a»).
 *
 * Three minutes is one pack, not a lunch: long enough to read the numbers and
 * print a run, short enough that a person who walked off leaves no cabinet open
 * on a shared screen for the next pair of hands. Only the panel closes — the
 * seat stays, because production credit never depended on a menu being open.
 */
export const TABLET_IDLE_SECONDS = 180;

/** What counts as somebody at the screen. A scanner burst is keys, never a touch. */
const TOUCH_EVENTS = ['pointerdown', 'wheel'] as const;

/** Today's figure at this table for the stage it records, worded for the read half. */
function todayLine(view: StationView): string | null {
    const today = view.today;
    switch (view.effective_kind) {
        case 'assembly':
            return `${eventStageLabel('assembled')} на цьому столі сьогодні: ${today.assembled}`;
        case 'welding':
            return `${eventStageLabel('welded')} на цьому столі сьогодні: ${today.welded}`;
        case 'soldering':
            return `${eventStageLabel('soldered')} на цьому столі сьогодні: ${today.soldered}`;
        case 'testing':
            return `Перевірено на цьому столі сьогодні: ${today.tested_ok + today.tested_defect}`;
        case 'packing':
            return `${PACKED_TODAY}: ${today.packed ?? 0}`;
        case null:
            return null;
    }
}

interface StationCabinetProps {
    code: string;
    view: StationView;
    onClose: () => void;
    /** Opens the table PIN («З-5b») — the key that turns the read half into the cabinet. */
    onAskPin: () => void;
}

/**
 * «Мій кабінет» on the station page: the seated person's own table, on the
 * table's screen («Т-2a», option C of the comparison of 02.10.2026).
 *
 * The seat opens the reads, the key opens the writes. Whoever sits at the table
 * — by the phone at the sticker or by the PIN — is named here with the table's
 * count. The phone's «Стіл» tab (release, the own print run, today's scans)
 * mounts only when THIS browser holds that person's own session for THIS
 * table: the 12-hour «Стіл {code}» session the PIN or the badge («Т-1») opens.
 * A person seated by phone holds no session here, so the screen never acts as
 * somebody who did not touch it — they scan their badge, type the PIN once, or
 * keep using the phone, as before.
 *
 * A side panel, not a dialog: the scan surface stays live and visible beside
 * it. A burst while the cabinet is open still records the pack and flashes its
 * result line, because a pack in hand outranks a menu — and a Modal would
 * freeze and cover the very line the person checks against the label.
 */
export function StationCabinet({ code, view, onClose, onAskPin }: StationCabinetProps) {
    const queryClient = useQueryClient();
    const seated = view.binding;

    // Keyed by the table and the person the station draws, so a cabinet read
    // for somebody who has since left this table is never shown to the next
    // one, not even for the frame before the refetch lands.
    const table = useQuery({
        queryKey: authKeys.myTableAtStation(code, seated?.worker_id ?? null),
        queryFn: () => authApi.getMyTable(),
        // A 401 is the answer «nobody signed in on this screen», not a fault
        // worth asking again three times.
        retry: false,
        staleTime: 0,
        refetchInterval: 30_000,
    });

    const onCloseRef = useRef(onClose);
    useEffect(() => {
        onCloseRef.current = onClose;
    }, [onClose]);

    useEffect(() => {
        let timer = window.setTimeout(() => onCloseRef.current(), TABLET_IDLE_SECONDS * 1000);
        const touched = () => {
            window.clearTimeout(timer);
            timer = window.setTimeout(() => onCloseRef.current(), TABLET_IDLE_SECONDS * 1000);
        };
        for (const name of TOUCH_EVENTS) document.addEventListener(name, touched, true);
        return () => {
            window.clearTimeout(timer);
            for (const name of TOUCH_EVENTS) document.removeEventListener(name, touched, true);
        };
    }, []);

    if (!seated) return null;

    const holdsThisTable = table.data?.binding?.workplace.code === code;
    const signedOut = table.error instanceof ApiError && table.error.status === 401;
    const line = todayLine(view);

    let body: ReactNode;
    if (table.isPending) {
        body = <p className="text-lg text-ink-muted">Перевіряємо вхід на цьому столі…</p>;
    } else if (holdsThisTable && table.data) {
        body = (
            <TableTab
                table={table.data}
                atStation
                seatedWorkerId={seated.worker_id}
                onReleased={() => {
                    void queryClient.invalidateQueries({
                        queryKey: productionKeys.station(code),
                    });
                    onClose();
                }}
            />
        );
    } else if (table.isError && !signedOut) {
        body = (
            <div className="flex flex-col gap-3">
                <p className="text-lg font-semibold text-danger">
                    {`Не вдалося перевірити вхід: ${stationErrorText(table.error)}`}
                </p>
                <Button variant="secondary" size="lg" onClick={() => void table.refetch()}>
                    Перевірити ще раз
                </Button>
            </div>
        );
    } else {
        body = (
            <div className="flex flex-col gap-4">
                {line && <p className="text-xl text-ink">{line}</p>}
                <p className="text-lg text-ink">
                    Щоб звільнити стіл або друкувати свої етикетки з цього екрана, відскануйте свій
                    бейдж або введіть табельний номер і PIN стола. Вхід діє, поки ви за цим столом.
                </p>
                <Button size="lg" onClick={onAskPin}>
                    Ввести PIN
                </Button>
            </div>
        );
    }

    return (
        <aside
            aria-label="Мій кабінет"
            className="fixed inset-y-0 right-0 z-40 flex w-full max-w-xl flex-col gap-5 overflow-y-auto overscroll-contain touch-pan-y border-l border-line bg-surface p-5 shadow-3"
        >
            <div className="flex items-start justify-between gap-4">
                <div className="min-w-0">
                    <span className="overline">Мій кабінет</span>
                    <p className="truncate text-2xl font-semibold text-ink">{seated.full_name}</p>
                    {seated.post_label && (
                        <p className="truncate text-lg text-ink-muted">{seated.post_label}</p>
                    )}
                </div>
                <Button variant="secondary" size="lg" onClick={onClose}>
                    Закрити
                </Button>
            </div>

            {body}

            <p className="mt-auto text-base text-ink-muted">
                Сканер працює і з відкритим кабінетом. Без дотику кабінет закриється сам за 3
                хвилини, стіл залишиться за вами.
            </p>
        </aside>
    );
}
