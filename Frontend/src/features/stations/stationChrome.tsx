import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';

import type { StationView } from '@/api/production.api';
import { Modal } from '@/components/ui';
import { WHERE_THE_TABLE_PASSWORD_IS_SET } from '@/features/auth/signInWords';
import { StationLoginModal } from '@/features/workplace/StationLoginModal';
import { StationOccupiedModal } from '@/features/workplace/StationOccupiedModal';
import type { StationLoginQr } from '@/hooks/useStationLoginQr';

import { StationButton } from './StationButton';
import { StationCabinet } from './StationCabinet';
import StationLoginQrCard from './StationLoginQrCard';
import { useBadgeSeat, type BadgeSeat } from './useBadgeSeat';
import { useOutbox } from './useOutbox';
import type { OutboxState } from './scanOutbox';
import { stationBeatKind, useStationBeat } from './useStationBeat';

/**
 * «Р-27w-1» (P-217 W2): what a station screen's frame does besides drawing —
 * the badge, the beat, the outbox, the cabinet, the two sign-in windows — in
 * one hook, mounted once per screen whichever frame draws it.
 *
 * The header of every table (`StationHeader`) and the assembly desk
 * (`desk/StationDesk`) read it from `StationChromeContext`; the frame can
 * change under it (somebody sits down at an assembly table and the desk takes
 * the screen) without a second beat, a second badge listener, or a cabinet
 * that forgets it was open. `StationChromeLayer` draws the windows it opens,
 * once, outside both frames.
 */
export interface StationChrome {
    code: string;
    badge: BadgeSeat;
    /** The identity the beat came under («СК-29»), for the corner. */
    kioskId: string | null;
    /** «СК-20»: the scans this device still holds. */
    outbox: OutboxState;
    /** The wall clock, to the minute. */
    clock: string;
    /** The table's channel is live («СК-9a»). */
    isLive: boolean;
    /** The station's own poll failed. */
    isError: boolean;
    updatedAt: number | undefined;
    loginQr: StationLoginQr | undefined;
    /** The free table's work area is the code itself. */
    qrTileShown: boolean;
    /** The sticker's word about moving this PC («О-4»). */
    homing: ReactNode;
    /** «QR входу» is worth offering: the code is not on screen and the kiosk is not locked. */
    offerQr: boolean;
    cabinetOpen: boolean;
    openCabinet: () => void;
    closeCabinet: () => void;
    openLogin: () => void;
    openQr: () => void;
}

interface ChromeState {
    loginOpen: boolean;
    setLoginOpen: (open: boolean) => void;
    qrOpen: boolean;
    setQrOpen: (open: boolean) => void;
    cabinetFor: number | null;
    setCabinetFor: (id: number | null) => void;
}

export interface StationChromeOptions {
    code: string;
    view: StationView;
    isLive: boolean;
    isError: boolean;
    updatedAt: number | undefined;
    loginQr?: StationLoginQr | undefined;
    qrTileShown?: boolean | undefined;
    homing?: ReactNode;
}

/** The wall clock in the frame's corner, to the minute. */
export function useMinuteClock(): string {
    const read = () =>
        new Date().toLocaleTimeString('uk-UA', {
            timeZone: 'Europe/Kyiv',
            hour: '2-digit',
            minute: '2-digit',
        });
    const [now, setNow] = useState(read);
    useEffect(() => {
        const timer = setInterval(() => setNow(read()), 15_000);
        return () => clearInterval(timer);
    }, []);
    return now;
}

/** The hook and the state of its windows; the windows themselves are `StationChromeLayer`'s. */
export function useStationChrome({
    code,
    view,
    isLive,
    isError,
    updatedAt,
    loginQr,
    qrTileShown = false,
    homing = null,
}: StationChromeOptions): StationChrome & { state: ChromeState } {
    const bound = view.binding;
    // «З-5b»: the way in for a person whose phone is in a locker.
    const [loginOpen, setLoginOpen] = useState(false);
    const [qrOpen, setQrOpen] = useState(false);
    // «Т-2a»: whose cabinet is open. Held as the person's id, not a flag, so a
    // seat change closes it by itself — the next person never inherits the
    // previous one's panel.
    const [cabinetFor, setCabinetFor] = useState<number | null>(null);
    // «Т-1»: a badge on this table's scanner seats its person and opens
    // their cabinet; the same badge again only reopens it.
    const badge = useBadgeSeat({ code, onSeated: setCabinetFor });
    // «Т-2b» / «О-4b»: the page is also the device's row on «Пристрої».
    const kioskId = useStationBeat(
        stationBeatKind(),
        code,
        view.tablet_command_waiting,
        view.tablet_screen_mark ?? null,
    );
    const outbox = useOutbox();
    const clock = useMinuteClock();

    return {
        code,
        badge,
        kioskId,
        outbox,
        clock,
        isLive,
        isError,
        updatedAt,
        loginQr,
        qrTileShown,
        homing,
        offerQr: !qrTileShown && !(loginQr?.locked ?? false),
        cabinetOpen: bound !== null && cabinetFor === bound.worker_id,
        openCabinet: () => {
            if (bound) setCabinetFor(bound.worker_id);
        },
        closeCabinet: () => setCabinetFor(null),
        openLogin: () => {
            setQrOpen(false);
            setLoginOpen(true);
        },
        openQr: () => setQrOpen(true),
        state: { loginOpen, setLoginOpen, qrOpen, setQrOpen, cabinetFor, setCabinetFor },
    };
}

export const StationChromeContext = createContext<StationChrome | null>(null);

/** The frame's behaviour, for a frame drawn under `StationChromeProvider`. */
export function useChrome(): StationChrome | null {
    return useContext(StationChromeContext);
}

/**
 * The windows the frame opens, drawn once beside whichever frame is up: the
 * cabinet, the occupied table's question, «QR входу» and «Увійти паролем».
 */
export function StationChromeLayer({
    chrome,
    view,
}: {
    chrome: StationChrome & { state: ChromeState };
    view: StationView;
}) {
    const { badge, state, loginQr } = chrome;
    return (
        <>
            {chrome.cabinetOpen && (
                <StationCabinet
                    code={chrome.code}
                    view={view}
                    onClose={chrome.closeCabinet}
                    onAskPin={() => state.setLoginOpen(true)}
                />
            )}

            {badge.occupant && (
                <StationOccupiedModal
                    isOpen
                    tableLabel={view.workplace.label_uk}
                    occupant={badge.occupant}
                    occupantChanged={badge.occupantChanged}
                    pending={badge.pending}
                    onCancel={badge.cancel}
                    onDisplace={badge.displace}
                />
            )}

            <Modal
                isOpen={state.qrOpen}
                onClose={() => state.setQrOpen(false)}
                title={`Вхід за стіл «${view.workplace.label_uk}»`}
                size="md"
                footer={
                    <div className="flex flex-wrap justify-end gap-3">
                        <StationButton size="header" onClick={chrome.openLogin}>
                            Увійти паролем
                        </StationButton>
                        <StationButton size="header" onClick={() => state.setQrOpen(false)}>
                            Закрити
                        </StationButton>
                    </div>
                }
            >
                {loginQr ? (
                    <StationLoginQrCard qr={loginQr} />
                ) : (
                    <p className="text-st-body text-ink-muted">
                        Код входу з телефону ще не надійшов. Увійдіть паролем.
                    </p>
                )}
                {/* «СК-55», E10: right above «Увійти паролем» in the footer. */}
                <p className="mt-4 text-st-body text-ink-muted">
                    {WHERE_THE_TABLE_PASSWORD_IS_SET}
                </p>
            </Modal>

            <StationLoginModal
                isOpen={state.loginOpen}
                onClose={() => state.setLoginOpen(false)}
                code={chrome.code}
                tableLabel={view.workplace.label_uk}
            />
        </>
    );
}
